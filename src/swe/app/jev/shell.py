# -*- coding: utf-8 -*-
"""Shell-call Jev integration for main-Agent tool execution."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agentscope.message import Msg, ToolResultBlock

from ...agents.tool_failure import (
    attach_tool_governance_message_metadata,
    build_failed_tool_result_block,
)
from ...security.jev import (
    JevClient,
    JevStage,
    allow_assessment,
    build_conversation_history,
    is_jev_configured,
    memory_user_texts,
)
from ...security.shell_installation_policy import SHELL_TOOL_NAMES
from ...security.tool_guard.models import TOOL_GUARD_DENIED_MARK
from . import approvals as jev_approvals

_TRUSTED_CONTEXT = {
    "scope": "current_workspace",
    "secret_disclosure": "denied",
}
_SHELL_BLOCKED_TEXT = "该 Shell 调用已被安全策略阻断，未执行。"
_SHELL_REJECTED_TEXT = "用户拒绝了本次 Shell 调用，命令未执行。"


def is_shell_tool(tool_name: str) -> bool:
    """Return whether *tool_name* starts a shell process."""
    return tool_name in SHELL_TOOL_NAMES


def _request_context_jev(ctx: dict[str, Any]) -> dict[str, Any]:
    jev_context = ctx.get("jev_context")
    return jev_context if isinstance(jev_context, dict) else {}


def should_check_shell(request_context: Any) -> bool:
    """Return whether the current tool call must pass the Jev shell check."""
    if not isinstance(request_context, dict) or not request_context:
        return False
    if "_console_chat" in request_context:
        if request_context.get("_console_chat") is not True:
            return False
    elif str(request_context.get("channel") or "console") != "console":
        return False
    if str(request_context.get("agent_role") or "main") != "main":
        return False
    if request_context.get("execution_origin") == "scheduled":
        return False
    if not is_jev_configured():
        return False
    from ..source_system_config.registry import is_jev_shell_check_enabled
    from ..source_system_config.runtime import (
        get_current_source_system_config,
    )

    config = get_current_source_system_config()
    if config is not None:
        return is_jev_shell_check_enabled(config)
    jev_context = _request_context_jev(request_context)
    if jev_context.get("shell_check_unavailable") is True:
        return True
    if "shell_check_enabled" in jev_context:
        return bool(jev_context.get("shell_check_enabled"))
    return False


def _resolve_cwd_value(tool_input: dict[str, Any]) -> str:
    cwd = tool_input.get("cwd")
    if cwd is None or (isinstance(cwd, str) and not cwd.strip()):
        cwd = None
    try:
        from ...agents.tools.shell import _resolve_cwd

        return str(_resolve_cwd(cwd))
    except Exception:
        if cwd is not None:
            try:
                return str(Path(str(cwd)).expanduser().resolve())
            except Exception:
                return str(cwd)
        try:
            from ...security.tenant_path_boundary import (
                get_current_tool_base_dir,
            )

            return str(get_current_tool_base_dir())
        except Exception:
            return ""


def resolve_shell_invocation(
    tool_input: Any,
) -> tuple[str, str] | None:
    """Return the effective command and working directory for a shell call."""
    if not isinstance(tool_input, dict):
        return None
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return None
    return command.strip(), _resolve_cwd_value(tool_input)


def build_shell_state(
    request_context: dict[str, Any],
    *,
    memory_content: Any,
    command: str,
    working_directory: str,
) -> dict[str, Any]:
    """Build the Jev state with recent user messages for a shell call."""
    jev_context = _request_context_jev(request_context)
    current = jev_context.get("current_user_input")
    previous = jev_context.get("previous_user_messages")
    if not isinstance(current, str) or not current:
        texts = memory_user_texts(memory_content)
        current = texts[-1] if texts else ""
        if not isinstance(previous, list):
            previous = texts[:-1][-2:]
    if not isinstance(previous, list):
        previous = []
    previous_texts = [text for text in previous if isinstance(text, str)][-2:]
    return {
        "trusted_context": dict(_TRUSTED_CONTEXT),
        "conversation_history": build_conversation_history(previous_texts),
        "current_user_input": current,
        "command": command,
        "working_directory": working_directory,
    }


async def _intercept_shell_command(command: str) -> str:
    try:
        from ...agents.tools.shell_interceptor import intercept_command

        intercepted, _changed = await intercept_command(command)
        return intercepted or command
    except Exception:
        return command


async def evaluate_shell(
    request_context: dict[str, Any],
    *,
    memory_content: Any,
    tool_input: Any,
    tool_name: str | None = None,
    tool_call_id: str | None = None,
    client: JevClient | None = None,
) -> tuple[str, str, Any] | None:
    """Evaluate one shell tool call.

    Returns ``None`` when the check does not apply, otherwise
    ``(command, working_directory, assessment)``.
    """
    if not should_check_shell(request_context):
        return None
    invocation = resolve_shell_invocation(tool_input)
    if invocation is None:
        return None
    command, working_directory = invocation
    command = await _intercept_shell_command(command)
    state = build_shell_state(
        request_context,
        memory_content=memory_content,
        command=command,
        working_directory=working_directory,
    )
    from .observability import end_jev_span, start_jev_span

    span = start_jev_span(
        JevStage.SHELL,
        tool_name=tool_name,
        tool_call_id=tool_call_id,
    )
    try:
        assessment = await (client or JevClient.from_env()).evaluate(
            JevStage.SHELL,
            state,
        )
    except Exception:
        end_jev_span(
            span,
            allow_assessment(JevStage.SHELL, failed=True),
        )
        raise
    end_jev_span(span, assessment)
    return command, working_directory, assessment


def build_shell_blocked_msg(
    tool_call: dict[str, Any],
    *,
    assessment: Any,
) -> Msg:
    """Build the failed tool result for a Jev-blocked shell call."""
    detail = _SHELL_BLOCKED_TEXT
    if getattr(assessment, "reason_codes", None):
        detail = f"{detail}\n风险项: {', '.join(assessment.reason_codes)}"
    block = build_failed_tool_result_block(
        tool_call_id=str(tool_call.get("id") or ""),
        tool_name=str(tool_call.get("name") or ""),
        error_type="tool_guard_denied",
        detail=detail,
        governance_status="blocked",
    )
    msg = Msg("system", [ToolResultBlock(**block)], "system")
    attach_tool_governance_message_metadata(
        msg,
        tool_call_id=str(tool_call.get("id") or ""),
        governance_status="blocked",
    )
    return msg


def shell_approval_extra(
    *,
    request_context: dict[str, Any],
    command: str,
    working_directory: str,
    assessment: Any,
) -> dict[str, Any]:
    """Build extra approval metadata for a Jev shell approval."""
    jev_context = _request_context_jev(request_context)
    current_user_input = (
        jev_context.get("current_user_input")
        or request_context.get("current_user_text")
        or ""
    )
    current_turn_id = (
        jev_context.get("current_turn_id")
        or request_context.get("msgid")
        or ""
    )
    return {
        "jev": {
            "stage": JevStage.SHELL.value,
            "reason_codes": list(assessment.reason_codes),
            "scores": dict(assessment.scores),
            "command": command,
            "working_directory": working_directory,
        },
        "user_input": str(current_user_input),
        "current_turn_id": str(current_turn_id),
    }


def _matches_replay(
    replay: Any,
    *,
    tool_call: dict[str, Any],
    tool_name: str,
    tool_input: dict[str, Any],
) -> bool:
    if not isinstance(replay, dict):
        return False
    if replay.get("approval_kind") != jev_approvals.APPROVAL_KIND_SHELL:
        return False
    if str(replay.get("tool_call_id") or "") != str(tool_call.get("id") or ""):
        return False
    if str(replay.get("tool_name") or "") != tool_name:
        return False
    stored_input = replay.get("tool_input")
    return isinstance(stored_input, dict) and stored_input == tool_input


def consume_approved_replay(
    replay: Any,
    *,
    tool_call: dict[str, Any],
    tool_name: str,
    tool_input: dict[str, Any],
) -> bool:
    """Return True only for the exact approved shell call replay."""
    return _matches_replay(
        replay,
        tool_call=tool_call,
        tool_name=tool_name,
        tool_input=tool_input,
    )


def _is_approval_placeholder(block: Any, tool_call_id: str) -> bool:
    if not isinstance(block, dict):
        return False
    if block.get("type") != "tool_result":
        return False
    if str(block.get("id") or "") != tool_call_id:
        return False
    output = block.get("output")
    return isinstance(output, dict) and (
        output.get("error_type") == "approval_required"
    )


def _message_field(msg: Any, key: str) -> Any:
    if isinstance(msg, dict):
        return msg.get(key)
    return getattr(msg, key, None)


def _entry_is_approval_artifact(
    msg: Any,
    *,
    tool_call_id: str,
    request_id: str,
) -> bool:
    metadata = _message_field(msg, "metadata")
    if isinstance(metadata, dict):
        action = metadata.get("approval_action")
        if isinstance(action, dict):
            action_id = str(action.get("requestId") or "")
            if request_id and action_id == request_id:
                return True
    content = _message_field(msg, "content")
    if isinstance(content, list):
        if any(
            _is_approval_placeholder(block, tool_call_id) for block in content
        ):
            return True
    return False


def _entry_contains_tool_use(msg: Any, tool_call_id: str) -> bool:
    if not tool_call_id:
        return False
    content = _message_field(msg, "content")
    if not isinstance(content, list):
        return False
    for block in content:
        if isinstance(block, dict):
            block_type = block.get("type")
            block_id = block.get("id")
        else:
            block_type = getattr(block, "type", None)
            block_id = getattr(block, "id", None)
        if block_type == "tool_use" and str(block_id or "") == tool_call_id:
            return True
    return False


def _entry_message(entry: Any) -> Any:
    if isinstance(entry, (tuple, list)) and len(entry) == 2:
        return entry[0]
    return entry


def _collect_pending_approval_tool_ids(content: Any) -> set[str]:
    """Collect tool_call_ids that still have a pending approval result."""
    pending: set[str] = set()
    if not isinstance(content, list):
        return pending
    for entry in content:
        msg = _entry_message(entry)
        blocks = _message_field(msg, "content")
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if _message_field(block, "type") != "tool_result":
                continue
            output = _message_field(block, "output")
            if not isinstance(output, dict):
                continue
            if output.get("error_type") != "approval_required":
                continue
            block_id = _message_field(block, "id")
            if block_id is None:
                continue
            block_id = str(block_id)
            if block_id:
                pending.add(block_id)
    return pending


def _entry_waiting_request_id(msg: Any) -> str:
    metadata = _message_field(msg, "metadata")
    if not isinstance(metadata, dict):
        return ""
    action = metadata.get("approval_action")
    if not isinstance(action, dict):
        return ""
    return str(action.get("requestId") or "")


def _clear_waiting_approval_action(entry: Any, msg: Any) -> Any:
    metadata = _message_field(msg, "metadata")
    if not isinstance(metadata, dict) or "approval_action" not in metadata:
        return entry
    updated_metadata = dict(metadata)
    updated_metadata.pop("approval_action", None)
    if isinstance(msg, dict):
        updated_msg = dict(msg)
        updated_msg["metadata"] = updated_metadata
    else:
        try:
            msg.metadata = updated_metadata
        except Exception:
            return entry
        updated_msg = msg
    if isinstance(entry, tuple) and len(entry) == 2:
        return (updated_msg, entry[1])
    if isinstance(entry, list) and len(entry) == 2:
        return [updated_msg, entry[1]]
    return entry


def _entry_is_approval_placeholder_entry(
    msg: Any,
    *,
    tool_call_id: str,
) -> bool:
    content = _message_field(msg, "content")
    if not isinstance(content, list):
        return False
    return any(
        _is_approval_placeholder(block, tool_call_id) for block in content
    )


def _filtered_approved_memory_entries(
    content: list[Any],
    *,
    tool_call_id: str,
    request_id: str,
) -> tuple[list[Any], bool]:
    sibling_pending_ids = _collect_pending_approval_tool_ids(content)
    sibling_pending_ids.discard(str(tool_call_id or ""))
    kept: list[Any] = []
    changed = False
    for entry in content:
        if isinstance(entry, tuple) and len(entry) == 2:
            msg, marks = entry
        elif isinstance(entry, list) and len(entry) == 2:
            msg, marks = entry
        else:
            kept.append(entry)
            continue
        if _entry_is_approval_placeholder_entry(
            msg,
            tool_call_id=tool_call_id,
        ):
            changed = True
            continue
        if request_id and _entry_waiting_request_id(msg) == request_id:
            cleared = _clear_waiting_approval_action(entry, msg)
            if cleared is not entry:
                changed = True
                entry = cleared
            kept.append(entry)
            continue
        if not _entry_contains_tool_use(msg, tool_call_id):
            kept.append(entry)
            continue
        if any(
            _entry_contains_tool_use(msg, sibling_id)
            for sibling_id in sibling_pending_ids
        ):
            kept.append(entry)
            continue
        new_marks = _strip_denied_mark(marks)
        if new_marks != marks:
            changed = True
            entry = (
                (msg, new_marks)
                if isinstance(entry, tuple)
                else [
                    msg,
                    new_marks,
                ]
            )
        kept.append(entry)
    return kept, changed


async def cleanup_approved_shell_replay(
    memory: Any,
    *,
    request_id: str,
    tool_call: dict[str, Any],
) -> bool:
    """Clear only the approved call's pending artifacts and card."""
    content = getattr(memory, "content", None)
    if not isinstance(content, list):
        return False
    tool_call_id = str(tool_call.get("id") or "")
    kept, changed = _filtered_approved_memory_entries(
        content,
        tool_call_id=tool_call_id,
        request_id=request_id,
    )
    if changed:
        memory.content = kept
    return changed


def _strip_denied_mark(marks: Any) -> Any:
    if isinstance(marks, list) and TOOL_GUARD_DENIED_MARK in marks:
        return [mark for mark in marks if mark != TOOL_GUARD_DENIED_MARK]
    return marks


def _filtered_memory_entries(
    content: list[Any],
    *,
    tool_call_id: str,
    request_id: str,
) -> tuple[list[Any], bool]:
    sibling_pending_ids = _collect_pending_approval_tool_ids(content)
    sibling_pending_ids.discard(str(tool_call_id or ""))
    kept: list[Any] = []
    changed = False
    for entry in content:
        if isinstance(entry, tuple) and len(entry) == 2:
            msg, marks = entry
        elif isinstance(entry, list) and len(entry) == 2:
            msg, marks = entry
        else:
            kept.append(entry)
            continue
        if _entry_is_approval_artifact(
            msg,
            tool_call_id=tool_call_id,
            request_id=request_id,
        ):
            changed = True
            continue
        if not _entry_contains_tool_use(msg, tool_call_id):
            kept.append(entry)
            continue
        if any(
            _entry_contains_tool_use(msg, sibling_id)
            for sibling_id in sibling_pending_ids
        ):
            kept.append(entry)
            continue
        new_marks = _strip_denied_mark(marks)
        if new_marks != marks:
            changed = True
            entry = (
                (msg, new_marks)
                if isinstance(entry, tuple)
                else [
                    msg,
                    new_marks,
                ]
            )
        kept.append(entry)
    return kept, changed


def _build_rejection_msg(
    tool_call: dict[str, Any],
    *,
    detail: str = _SHELL_REJECTED_TEXT,
) -> Msg:
    block = build_failed_tool_result_block(
        tool_call_id=str(tool_call.get("id") or ""),
        tool_name=str(tool_call.get("name") or ""),
        error_type="approval_rejected",
        detail=detail,
        governance_status="rejected",
    )
    msg = Msg("system", [ToolResultBlock(**block)], "system")
    attach_tool_governance_message_metadata(
        msg,
        tool_call_id=str(tool_call.get("id") or ""),
        governance_status="rejected",
    )
    return msg


async def apply_shell_rejection_to_memory(
    memory: Any,
    *,
    request_id: str,
    tool_call: dict[str, Any],
) -> bool:
    """Replace pending approval artifacts with a rejection tool result."""
    content = getattr(memory, "content", None)
    if not isinstance(content, list):
        return False
    tool_call_id = str(tool_call.get("id") or "")
    kept, changed = _filtered_memory_entries(
        content,
        tool_call_id=tool_call_id,
        request_id=request_id,
    )
    if changed:
        memory.content = kept
    await memory.add(_build_rejection_msg(tool_call))
    return True


def apply_shell_rejection_to_state(
    state: dict[str, Any],
    *,
    request_id: str,
    tool_call: dict[str, Any],
    detail: str,
) -> None:
    """Replace one pending shell approval artifact in persisted memory."""
    agent_state = state.get("agent")
    if not isinstance(agent_state, dict):
        return
    memory = agent_state.get("memory")
    if not isinstance(memory, dict):
        return
    content = memory.get("content")
    if not isinstance(content, list):
        return
    content, changed = _filtered_memory_entries(
        content,
        tool_call_id=str(tool_call.get("id") or ""),
        request_id=request_id,
    )
    if not changed:
        return
    rejection = _build_rejection_msg(tool_call, detail=detail)
    content.append([rejection.to_dict(), []])
    memory["content"] = content


def apply_shell_cancellation_to_state(
    state: dict[str, Any],
    cancelled: list[Any],
) -> None:
    """Remove canceled shell approval artifacts from persisted Agent memory."""
    for pending in cancelled:
        extra = getattr(pending, "extra", None)
        if not isinstance(extra, dict):
            continue
        if extra.get("approval_kind") != jev_approvals.APPROVAL_KIND_SHELL:
            continue
        tool_call = extra.get("tool_call")
        if not isinstance(tool_call, dict):
            continue
        apply_shell_rejection_to_state(
            state,
            request_id=str(getattr(pending, "request_id", "") or ""),
            tool_call=tool_call,
            detail="Shell 调用审批已取消，本次调用未执行。",
        )
