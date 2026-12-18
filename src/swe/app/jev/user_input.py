# -*- coding: utf-8 -*-
"""User-input Jev integration for the query preflight."""

from __future__ import annotations

import logging
from typing import Any

from ...security.jev import (
    JevAction,
    JevClient,
    JevStage,
    allow_assessment,
    build_conversation_history,
    is_jev_configured,
    previous_user_texts,
    user_messages_from_state,
)
from . import approvals as jev_approvals

logger = logging.getLogger(__name__)

_INTERNAL_FOLLOW_UP_METADATA_KEY = "swe_internal_follow_up"
_TRUSTED_CONTEXT = {
    "scope": "current_workspace",
    "secret_disclosure": "denied",
}


def _channel_meta(request: Any) -> dict[str, Any]:
    meta = getattr(request, "channel_meta", None)
    return meta if isinstance(meta, dict) else {}


def _current_turn_id(request: Any) -> str:
    meta = _channel_meta(request)
    return str(meta.get("msgid") or meta.get("turn_id") or "")


def _is_command(query: str | None) -> bool:
    from ..runner.command_dispatch import _is_command as command_check

    return bool(command_check(query))


def _is_approval_or_denial(query: str | None) -> bool:
    from ..runner.runner import _is_approval, _is_denial

    normalized = (query or "").strip().lower()
    return bool(_is_approval(normalized) or _is_denial(normalized))


async def resolve_source_config(owner: Any, request: Any) -> Any | None:
    """Resolve the effective source config for a query request.

    Fail closed: resolution errors are logged and re-raised so callers do
    not silently treat Jev switches as disabled.
    """
    from ..source_system_config.runtime import (
        get_current_source_system_config,
    )

    config = get_current_source_system_config()
    if config is not None:
        return config
    workspace = getattr(owner, "_workspace", None)
    meta = _channel_meta(request)
    source_id = (
        meta.get("source_id")
        or getattr(request, "source_id", None)
        or getattr(getattr(request, "state", None), "source_id", None)
    )
    jev_configured = is_jev_configured()
    if not source_id:
        if not jev_configured:
            return None
        from ..source_system_config.service import (
            SourceSystemConfigUnavailable,
        )

        logger.error(
            "Source id unavailable while Jev is configured",
        )
        raise SourceSystemConfigUnavailable("source id unavailable")
    if workspace is None:
        if not jev_configured:
            return None
        from ..source_system_config.service import (
            SourceSystemConfigUnavailable,
        )

        logger.error(
            "Workspace unavailable for source %s while Jev is configured",
            source_id,
        )
        raise SourceSystemConfigUnavailable(
            f"workspace unavailable for source {source_id}",
        )
    service = getattr(workspace, "_source_system_config_service", None)
    if service is None:
        if not jev_configured:
            return None
        from ..source_system_config.service import (
            SourceSystemConfigUnavailable,
        )

        logger.error(
            "Source system config service unavailable for source %s while "
            "Jev is configured",
            source_id,
        )
        raise SourceSystemConfigUnavailable(
            f"source system config service unavailable for {source_id}",
        )
    try:
        return await service.resolve_config(source_id)
    except Exception:
        logger.error(
            "Failed to resolve source system config for source %s",
            source_id,
            exc_info=True,
        )
        raise


_WPLUS_BACKGROUND_META_KEYS = (
    "wplus_sop_session_id",
    "wplus_sop_run_id",
    "wplus_sop_attempt_id",
    "wplus_sop_command",
)


def is_console_request(request: Any) -> bool:
    """Return whether a query originated from the Console chat entry."""
    meta = _channel_meta(request)
    if meta.get("_console_chat") is True:
        return True
    if any(meta.get(key) for key in _WPLUS_BACKGROUND_META_KEYS):
        return False
    return (getattr(request, "channel", None) or "console") == "console"


def is_approval_or_denial_query(query: str | None) -> bool:
    """Return whether the text is an approval/denial control candidate."""
    return _is_approval_or_denial(query)


def should_resolve_source_config_strictly(
    request: Any,
    query: str | None,
) -> bool:
    """Only fail closed for Console queries that may actually use Jev."""
    if not query or not query.strip():
        return False
    if getattr(request, "execution_origin", None) == "scheduled":
        return False
    if not is_console_request(request):
        return False
    if _is_command(query):
        return False
    return True


def should_check_user_input(
    request: Any,
    query: str | None,
    *,
    source_config: Any | None = None,
) -> bool:
    """Return whether this query should be evaluated by Jev."""
    if not query or not query.strip():
        return False
    if _is_command(query):
        return False
    if getattr(request, "execution_origin", None) == "scheduled":
        return False
    if not is_console_request(request):
        return False
    if not is_jev_configured():
        return False
    if source_config is None:
        from ..source_system_config.runtime import (
            get_current_source_system_config,
        )

        source_config = get_current_source_system_config()
    from ..source_system_config.registry import (
        is_jev_user_input_check_enabled,
    )

    return is_jev_user_input_check_enabled(source_config)


async def _query_consumes_pending_approval(
    request: Any,
    query: str,
) -> bool:
    from ..approvals import get_approval_service
    from ..runner.runner import _approval_request_id, _denial_request_id

    normalized = query.strip().lower()
    request_id = _approval_request_id(normalized) or _denial_request_id(
        normalized,
    )
    session_id = str(getattr(request, "session_id", "") or "")
    raw_user_id = getattr(request, "user_id", None)
    user_id = None if raw_user_id is None else str(raw_user_id)
    service = get_approval_service()
    if request_id:
        record = await service.get_request(request_id, user_id=user_id)
        return record is not None and record.session_id == session_id
    pending = await service.get_pending_by_session(
        session_id,
        user_id=user_id,
    )
    return pending is not None


async def query_consumes_pending_approval(
    request: Any,
    query: str,
) -> bool:
    """Return whether an approval-like query resolves an existing record."""
    return await _query_consumes_pending_approval(request, query)


async def cancel_stale_jev_approvals(
    request: Any,
    query: str | None,
    *,
    session_execution: Any = None,
) -> list[Any]:
    """Cancel Jev approvals when the same chat starts a new turn."""
    if not query:
        return []
    if _is_approval_or_denial(query) and (
        _is_command(query)
        or await _query_consumes_pending_approval(request, query)
    ):
        return []
    chat_id = str(_channel_meta(request).get("chat_id") or "")
    if not chat_id:
        return []
    from ..approvals import get_approval_service

    cancelled = await get_approval_service().supersede_pending_for_chat(
        chat_id,
        approval_kinds=jev_approvals.JEV_APPROVAL_KINDS,
    )
    if cancelled and session_execution is not None:
        try:
            state = session_execution.state
        except Exception:
            state = None
        if isinstance(state, dict):
            from .shell import apply_shell_cancellation_to_state

            jev_approvals.mark_cancelled_user_input_turn_states(
                state,
                cancelled,
            )
            apply_shell_cancellation_to_state(state, cancelled)
            await session_execution.commit_state(state)
    return cancelled


def _state_from_execution(session_execution: Any) -> dict[str, Any]:
    if session_execution is None:
        return {}
    try:
        state = session_execution.state
    except Exception:
        return {}
    return state if isinstance(state, dict) else {}


def _effective_history_exclude_id(
    state: dict[str, Any],
    *,
    turn_id: str,
    query: str,
    chat_id: str | None = None,
) -> str:
    entries = user_messages_from_state(state, chat_id=chat_id)
    if turn_id and any(entry.get("id") == turn_id for entry in entries):
        return turn_id
    if entries and entries[-1].get("text") == query:
        return entries[-1].get("id", "")
    return turn_id


def build_jev_agent_context(
    state: dict[str, Any],
    *,
    request: Any,
    query: str | None,
    turn_id: str | None = None,
    shell_enabled: bool = False,
) -> dict[str, Any]:
    """Build per-turn Jev context passed to the Agent for shell checks."""
    effective_turn_id = turn_id or _current_turn_id(request)
    current = query or ""
    meta = _channel_meta(request)
    chat_id = str(meta.get("chat_id") or "") or None
    exclude_id = _effective_history_exclude_id(
        state,
        turn_id=effective_turn_id,
        query=current,
        chat_id=chat_id,
    )
    previous = previous_user_texts(
        state,
        chat_id=chat_id,
        exclude_id=exclude_id or None,
        limit=2,
    )
    return {
        "shell_check_enabled": bool(shell_enabled),
        "current_user_input": current,
        "previous_user_messages": previous,
        "current_turn_id": effective_turn_id,
    }


def _current_message_dict(
    state: dict[str, Any],
    *,
    turn_id: str,
    query: str,
) -> dict[str, Any]:
    turns = state.get("turn_states") if isinstance(state, dict) else None
    if isinstance(turns, dict):
        turn = turns.get(turn_id)
        if isinstance(turn, dict):
            message = turn.get("message")
            if isinstance(message, dict):
                return dict(message)
    return {
        "id": turn_id,
        "name": "user",
        "role": "user",
        "content": query,
    }


def _build_user_input_state(
    state: dict[str, Any],
    *,
    request: Any,
    query: str,
    turn_id: str,
) -> dict[str, Any]:
    meta = _channel_meta(request)
    chat_id = str(meta.get("chat_id") or "") or None
    exclude_id = _effective_history_exclude_id(
        state,
        turn_id=turn_id,
        query=query,
        chat_id=chat_id,
    )
    previous = previous_user_texts(
        state,
        chat_id=chat_id,
        exclude_id=exclude_id or None,
        limit=3,
    )
    return {
        "trusted_context": dict(_TRUSTED_CONTEXT),
        "conversation_history": build_conversation_history(previous),
        "current_user_input": query,
    }


async def run_user_input_check(
    *,
    owner: Any,
    request: Any,
    query: str | None,
    session_execution: Any = None,
    source_config: Any | None = None,
    client: JevClient | None = None,
) -> tuple[str, Any]:
    """Evaluate user input and return ``(outcome, payload)``.

    Outcome is ``"continue"`` with the Agent Jev context, ``"blocked"`` with
    a response ``Msg``, or ``"approval"`` with a waiting ``Msg``.
    """
    from ..source_system_config.registry import is_jev_shell_check_enabled

    state = _state_from_execution(session_execution)
    meta = _channel_meta(request)
    turn_id = _current_turn_id(request)
    shell_enabled = bool(
        is_jev_shell_check_enabled(source_config) and is_jev_configured(),
    )
    jev_context = build_jev_agent_context(
        state,
        request=request,
        query=query,
        turn_id=turn_id,
        shell_enabled=shell_enabled,
    )
    if not should_check_user_input(
        request,
        query,
        source_config=source_config,
    ):
        return "continue", jev_context

    assert query is not None
    payload_state = _build_user_input_state(
        state,
        request=request,
        query=query,
        turn_id=turn_id,
    )
    from .observability import end_jev_span, start_jev_span

    span = start_jev_span(JevStage.USER_INPUT)
    try:
        assessment = await (client or JevClient.from_env()).evaluate(
            JevStage.USER_INPUT,
            payload_state,
        )
    except Exception:
        end_jev_span(
            span,
            allow_assessment(JevStage.USER_INPUT, failed=True),
        )
        raise
    end_jev_span(span, assessment)
    if assessment.action is JevAction.BLOCK:
        jev_approvals.record_turn_jev_state(
            state,
            turn_id,
            status=jev_approvals.JEV_STATUS_BLOCKED,
            notice_text="该用户输入已被安全策略阻断，本轮未执行。",
        )
        if session_execution is not None:
            state = await session_execution.commit_state(state)
        return "blocked", jev_approvals.build_user_input_blocked_msg()

    if assessment.action is JevAction.APPROVAL:
        pending = await _create_user_input_pending(
            owner=owner,
            request=request,
            query=query,
            turn_id=turn_id,
            message_dict=_current_message_dict(
                state,
                turn_id=turn_id,
                query=query,
            ),
            assessment=assessment,
        )
        card = jev_approvals.approval_action_card(
            pending.request_id,
            tool_name="用户输入检查",
            tool_input={"message": query},
        )
        notice_text = "用户输入等待审批。"
        jev_approvals.record_turn_jev_state(
            state,
            turn_id,
            status=jev_approvals.JEV_STATUS_PENDING,
            request_id=pending.request_id,
            approval_action=card,
            notice_text=notice_text,
        )
        if session_execution is not None:
            state = await session_execution.commit_state(state)
        return (
            "approval",
            jev_approvals.build_user_input_waiting_msg(
                pending.request_id,
                query=query,
            ),
        )
    del assessment
    return "continue", jev_context


async def _create_user_input_pending(
    *,
    owner: Any,
    request: Any,
    query: str,
    turn_id: str,
    message_dict: dict[str, Any],
    assessment: Any,
) -> Any:
    from ..approvals import get_approval_service

    service = get_approval_service()
    result = jev_approvals.build_jev_guard_result(
        JevStage.USER_INPUT,
        assessment,
        tool_name="用户输入检查",
    )
    from ...observability.runner_lifecycle import approval_context_carrier

    carrier = approval_context_carrier()
    extra = {
        **jev_approvals.request_identity_extra(
            request,
            agent_id=getattr(owner, "agent_id", None),
            tenant_id=getattr(owner, "tenant_id", None),
        ),
        "approval_kind": jev_approvals.APPROVAL_KIND_USER_INPUT,
        "msgid": turn_id
        or jev_approvals.request_identity_extra(
            request,
        ).get("msgid"),
        "user_message": message_dict,
        "user_input": query,
        "jev": {
            "stage": JevStage.USER_INPUT.value,
            "reason_codes": list(assessment.reason_codes),
            "scores": dict(assessment.scores),
        },
    }
    if carrier is not None:
        extra["agent_observability_context"] = carrier
    session_id = str(getattr(request, "session_id", "") or "")
    user_id = str(getattr(request, "user_id", "") or "")
    pending = await service.create_pending(
        session_id=session_id,
        user_id=user_id,
        channel=str(getattr(request, "channel", "") or "console"),
        tool_name="用户输入检查",
        result=result,
        extra=extra,
    )
    try:
        from ...observability.context import current_context
        from ...observability.runner_lifecycle import (
            record_approval_requested,
        )

        record_approval_requested(
            current_context(),
            pending.request_id,
            started_at=getattr(pending, "created_at", None),
            content={
                "tool_name": "用户输入检查",
                "reason_codes": list(assessment.reason_codes),
            },
        )
    except Exception:
        pass
    return pending


def build_jev_agent_context_for_preflight(
    *,
    owner: Any,
    request: Any,
    query: str | None,
    session_execution: Any = None,
    source_config: Any | None = None,
    turn_id: str | None = None,
    source_config_unavailable: bool = False,
) -> dict[str, Any]:
    """Build the Agent Jev context when the user-input check is skipped."""
    from ..source_system_config.registry import is_jev_shell_check_enabled

    state = _state_from_execution(session_execution)
    if not query or _is_approval_or_denial(query):
        meta = _channel_meta(request)
        entries = user_messages_from_state(
            state,
            chat_id=str(meta.get("chat_id") or "") or None,
        )
        if entries:
            query = entries[-1].get("text", "")
            turn_id = turn_id or entries[-1].get("id")
    shell_enabled = bool(
        is_jev_shell_check_enabled(source_config) and is_jev_configured(),
    )
    del owner
    context = build_jev_agent_context(
        state,
        request=request,
        query=query,
        turn_id=turn_id or _current_turn_id(request),
        shell_enabled=shell_enabled,
    )
    if source_config_unavailable:
        context["shell_check_unavailable"] = True
    return context


def strip_turn_jev_metadata(message: dict[str, Any]) -> dict[str, Any]:
    """Remove internal Jev badges before resuming an approved user input."""
    cleaned = dict(message)
    metadata = cleaned.get("metadata")
    if isinstance(metadata, dict):
        metadata = dict(metadata)
        for key in ("jev_status", "jev_approval_request_id"):
            metadata.pop(key, None)
        if metadata:
            cleaned["metadata"] = metadata
        else:
            cleaned.pop("metadata", None)
    return cleaned


def internal_follow_up_msg(message: str) -> Any:
    """Build a hidden continuation message that is stripped before saving."""
    from agentscope.message import Msg

    return Msg(
        name="system-follow-up",
        role="user",
        content=message,
        metadata={_INTERNAL_FOLLOW_UP_METADATA_KEY: True},
    )
