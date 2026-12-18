# -*- coding: utf-8 -*-
"""Query preflight orchestration independent of ``AgentRunner``."""

from __future__ import annotations

import logging
from typing import Any

from agentscope.message import Msg
from agentscope_runtime.engine.schemas.agent_schemas import AgentRequest

from ...agents.hook_runtime.models import HookDecision
from ...runtime_workers import run_runtime_state_work
from .query_contracts import _QueryPreflight, QueryPreflightOwner

logger = logging.getLogger(__name__)


async def _apply_jev_response_state(
    response: Msg | None,
    session_execution: Any,
) -> None:
    if response is None or session_execution is None:
        return
    metadata = getattr(response, "metadata", None)
    if not isinstance(metadata, dict):
        return
    status = metadata.get("jev_user_input_status")
    turn_id = metadata.get("jev_turn_id")
    shell_expired = metadata.get("jev_shell_expired") is True
    if not shell_expired and (
        status not in {"denied_approval"} or not isinstance(turn_id, str)
    ):
        return
    try:
        state = session_execution.state
    except Exception:
        return
    if not isinstance(state, dict):
        return
    changed = False
    if shell_expired:
        from ..jev.shell import apply_shell_rejection_to_state

        tool_call = metadata.get("jev_shell_tool_call")
        apply_shell_rejection_to_state(
            state,
            request_id=str(metadata.get("jev_shell_request_id") or ""),
            tool_call=tool_call if isinstance(tool_call, dict) else {},
            detail="Shell 调用审批已超时，本次调用未执行。",
        )
        changed = True
    else:
        from ..jev.approvals import record_turn_jev_state

        notice_text = metadata.get("jev_notice_text")
        record_turn_jev_state(
            state,
            turn_id,
            status=str(status),
            notice_text=(
                notice_text
                if isinstance(notice_text, str) and notice_text
                else "该用户输入未获批准，本轮已结束。"
            ),
        )
        changed = True
    if changed:
        await session_execution.commit_state(state)


def _jev_resume_from_record(approved_tool_call: Any) -> dict[str, Any] | None:
    if not isinstance(approved_tool_call, dict):
        return None
    from ..jev import approvals as jev_approvals

    user_resume = approved_tool_call.get(
        jev_approvals.JEV_RESUME_USER_INPUT_KEY,
    )
    if isinstance(user_resume, dict):
        return {"kind": "user_input", **user_resume}
    shell_reject = approved_tool_call.get(
        jev_approvals.JEV_RESUME_SHELL_REJECTED_KEY,
    )
    if isinstance(shell_reject, dict):
        return {"kind": "shell_rejected", **shell_reject}
    return None


def _resume_override(resume: dict[str, Any]) -> tuple[Any, Any, Any, Any]:
    """Return ``(resume_msgs, resume_query, turn_id, jev_resume)``."""
    from agentscope.message import Msg as AgentMsg

    from ..jev import approvals as jev_approvals
    from ..jev.user_input import (
        internal_follow_up_msg,
        strip_turn_jev_metadata,
    )

    if resume["kind"] == "user_input":
        message = resume.get("message")
        if not isinstance(message, dict):
            message = {
                "id": resume.get("msgid") or "",
                "name": "user",
                "role": "user",
                "content": resume.get("query") or "",
            }
        try:
            resumed = AgentMsg.from_dict(strip_turn_jev_metadata(message))
        except Exception:
            resumed = AgentMsg(
                name="user",
                role="user",
                content=resume.get("query") or "",
            )
        return [resumed], resume.get("query") or "", resume.get("msgid"), None

    tool_call = resume.get("tool_call")
    jev_resume = {
        "kind": "shell_rejected",
        "request_id": resume.get("request_id") or "",
        "tool_call": tool_call if isinstance(tool_call, dict) else {},
    }
    return (
        [
            internal_follow_up_msg(
                jev_approvals.JEV_USER_INPUT_NOTICE_FOLLOW_UP,
            ),
        ],
        resume.get("user_input") or "",
        resume.get("current_turn_id") or resume.get("msgid"),
        jev_resume,
    )


async def _mark_user_input_resumed(
    session_execution: Any,
    turn_id: str | None,
) -> None:
    if session_execution is None:
        return
    from ..jev.approvals import (
        JEV_STATUS_APPROVED,
        record_turn_jev_state,
    )

    state = session_execution.state
    record_turn_jev_state(
        state,
        turn_id,
        status=JEV_STATUS_APPROVED,
    )
    await session_execution.commit_state(state)


def _parse_approved_record(
    approved_tool_call: Any,
    query: str | None,
) -> dict[str, Any]:
    state: dict[str, Any] = {
        "approved_tool_call": approved_tool_call,
        "resume_msgs": None,
        "resume_query": None,
        "resume_turn_id": None,
        "jev_resume": None,
        "skip_jev_user_input": approved_tool_call is not None,
        "jev_query_override": None,
    }
    replay = (
        approved_tool_call.get("_approval_replay")
        if isinstance(approved_tool_call, dict)
        else None
    )
    if isinstance(replay, dict) and replay.get("approval_kind") == "jev_shell":
        state["jev_query_override"] = replay.get("user_input") or query
        state["resume_turn_id"] = replay.get("current_turn_id") or None
    resume = _jev_resume_from_record(approved_tool_call)
    if resume is None:
        return state
    state["approved_tool_call"] = None
    state["skip_jev_user_input"] = True
    (
        state["resume_msgs"],
        state["resume_query"],
        state["resume_turn_id"],
        state["jev_resume"],
    ) = _resume_override(resume)
    state["resume_kind"] = resume["kind"]
    return state


async def _resolve_approval_phase(
    owner: QueryPreflightOwner,
    *,
    session_id: str,
    query: str | None,
    request: AgentRequest,
    session_execution: Any,
) -> tuple[_QueryPreflight | None, dict[str, Any]]:
    from ..jev import user_input as jev_user_input

    await jev_user_input.cancel_stale_jev_approvals(
        request,
        query,
        session_execution=session_execution,
    )
    (
        approval_response,
        approval_consumed,
        approved_tool_call,
    ) = await owner._resolve_pending_approval(
        session_id,
        query,
        request=request,
    )
    if approval_response is not None:
        await _apply_jev_response_state(
            approval_response,
            session_execution,
        )
        response_meta = approval_response.metadata or {}
        cleanup_denied = not response_meta.get(
            "approval_already_resolved",
            False,
        )
        if response_meta.get("jev_user_input_status") or response_meta.get(
            "jev_shell_expired",
        ):
            cleanup_denied = False
        return (
            _QueryPreflight(
                response=approval_response,
                cleanup_denied_memory=cleanup_denied,
                approval_consumed=approval_consumed,
                approved_tool_call=approved_tool_call,
            ),
            {},
        )
    state = _parse_approved_record(approved_tool_call, query)
    if state.get("resume_kind") == "user_input":
        await _mark_user_input_resumed(
            session_execution,
            state["resume_turn_id"],
        )
    return None, {
        "approval_consumed": approval_consumed,
        **state,
    }


async def _load_hook_overlay(
    owner: QueryPreflightOwner,
    *,
    session_id: str,
    user_id: str,
    request: AgentRequest,
    session_execution: Any,
) -> Any:
    hook_overlay = await owner._load_query_preflight_overlay(
        session_id=session_id,
        user_id=user_id,
        session_execution=session_execution,
    )
    expert_lease = getattr(
        owner,
        "_get_expert_main_execution",
        lambda _: None,
    )(request)
    if expert_lease is not None:
        from .expert_main_runtime import restrict_expert_hook_overlay

        hook_overlay = restrict_expert_hook_overlay(hook_overlay)
    return hook_overlay


async def _run_prompt_hook(
    owner: QueryPreflightOwner,
    *,
    query: str | None,
    request: AgentRequest,
    session_execution: Any,
    agent_config: Any,
    tenant_hooks: Any,
    hook_overlay: Any,
) -> tuple[Msg | None, str]:
    if not query or not owner._query_preflight_hooks_enabled(
        tenant_hooks,
        agent_config,
        hook_overlay,
    ):
        return None, ""
    prompt_hook_args = {
        "request": request,
        "tenant_hooks": tenant_hooks,
        "agent_config": agent_config,
        "overlay": hook_overlay,
        "prompt": query,
    }
    if session_execution is not None:
        prompt_hook_args["session_execution"] = session_execution
    prompt_hook_result = await owner._emit_query_user_prompt_submit_hook(
        **prompt_hook_args,
    )
    if prompt_hook_result.decision in {
        HookDecision.BLOCK,
        HookDecision.DENY,
        HookDecision.STOP,
    }:
        return (
            owner._query_preflight_hook_block_message(
                prompt_hook_result,
            ),
            "",
        )
    if prompt_hook_result.session_title:
        request.channel_meta = {
            **(getattr(request, "channel_meta", None) or {}),
            "session_title": prompt_hook_result.session_title,
        }
    return None, owner._query_preflight_additional_context(
        prompt_hook_result,
    )


async def _evaluate_jev(
    owner: QueryPreflightOwner,
    *,
    request: AgentRequest,
    effective_query: str | None,
    session_execution: Any,
    state: dict[str, Any],
    source_config: Any | None = None,
    source_config_unavailable: bool = False,
) -> tuple[str, Any]:
    from ..jev import user_input as jev_user_input

    if not state.get("skip_jev_user_input") and effective_query:
        outcome, payload = await jev_user_input.run_user_input_check(
            owner=owner,
            request=request,
            query=effective_query,
            session_execution=session_execution,
            source_config=source_config,
        )
        if outcome in {"blocked", "approval"}:
            return outcome, payload
        return "continue", payload
    jev_context = jev_user_input.build_jev_agent_context_for_preflight(
        owner=owner,
        request=request,
        query=effective_query,
        session_execution=session_execution,
        source_config=source_config,
        source_config_unavailable=source_config_unavailable,
        turn_id=state.get("resume_turn_id"),
    )
    return "continue", jev_context


def _effective_jev_query(
    *,
    query: str | None,
    state: dict[str, Any],
) -> str | None:
    if state.get("jev_query_override") is not None:
        return state["jev_query_override"]
    if state.get("resume_query") is not None:
        return state["resume_query"]
    return query


async def prepare_query_preflight(
    owner: QueryPreflightOwner,
    *,
    session_id: str,
    user_id: str,
    query: str | None,
    request: AgentRequest,
    session_execution: object | None = None,
) -> _QueryPreflight:
    """Resolve approval and user-prompt hook state before a query starts."""
    from ..jev import user_input as jev_user_input
    from ...security.jev import is_jev_configured

    source_config = None
    source_config_unavailable = False
    if is_jev_configured():
        strict_config = jev_user_input.should_resolve_source_config_strictly(
            request,
            query,
        )
        if (
            strict_config
            and query
            and jev_user_input.is_approval_or_denial_query(query)
        ):
            try:
                strict_config = (
                    not await jev_user_input.query_consumes_pending_approval(
                        request,
                        query,
                    )
                )
            except Exception:
                logger.warning(
                    "Unable to inspect pending approval for Jev gate; "
                    "keeping strict config resolution",
                    exc_info=True,
                )
        try:
            source_config = await jev_user_input.resolve_source_config(
                owner,
                request,
            )
        except Exception:
            if strict_config:
                logger.exception(
                    "Failed to resolve Source safety config during query "
                    "preflight; blocking the request",
                )
                try:
                    await jev_user_input.cancel_stale_jev_approvals(
                        request,
                        query,
                        session_execution=session_execution,
                    )
                except Exception:
                    logger.exception(
                        "Failed to cancel stale Jev approvals after Source "
                        "safety config resolution failure",
                    )
                from ..jev.approvals import (
                    build_source_config_unavailable_msg,
                )

                return _QueryPreflight(
                    response=build_source_config_unavailable_msg(),
                    cleanup_denied_memory=False,
                )
            source_config_unavailable = True
            logger.warning(
                "Source safety config unavailable outside Jev gate; "
                "continuing without Jev context",
                exc_info=True,
            )

    early, approval_state = await _resolve_approval_phase(
        owner,
        session_id=session_id,
        query=query,
        request=request,
        session_execution=session_execution,
    )
    if early is not None:
        return early

    agent_config, tenant_hooks = await run_runtime_state_work(
        owner._load_query_preflight_config,
    )
    hook_overlay = await _load_hook_overlay(
        owner,
        session_id=session_id,
        user_id=user_id,
        request=request,
        session_execution=session_execution,
    )
    if approval_state.get("approval_consumed"):
        hook_response, hook_additional_context = None, ""
    else:
        hook_response, hook_additional_context = await _run_prompt_hook(
            owner,
            query=query,
            request=request,
            session_execution=session_execution,
            agent_config=agent_config,
            tenant_hooks=tenant_hooks,
            hook_overlay=hook_overlay,
        )
    if hook_response is not None:
        return _QueryPreflight(
            response=hook_response,
            approval_consumed=approval_state["approval_consumed"],
            approved_tool_call=approval_state["approved_tool_call"],
        )

    effective_query = _effective_jev_query(
        query=query,
        state=approval_state,
    )
    outcome, jev_payload = await _evaluate_jev(
        owner,
        request=request,
        effective_query=effective_query,
        session_execution=session_execution,
        state=approval_state,
        source_config=source_config,
        source_config_unavailable=source_config_unavailable,
    )
    if outcome in {"blocked", "approval"}:
        return _QueryPreflight(
            response=jev_payload,
            approval_consumed=approval_state["approval_consumed"],
            approved_tool_call=approval_state["approved_tool_call"],
        )

    return _QueryPreflight(
        approval_consumed=approval_state["approval_consumed"],
        approved_tool_call=approval_state["approved_tool_call"],
        resume_msgs=approval_state["resume_msgs"],
        resume_query=approval_state["resume_query"],
        jev_context=jev_payload,
        jev_resume=approval_state["jev_resume"],
        agent_config=agent_config,
        tenant_hooks=tenant_hooks,
        hook_overlay=hook_overlay,
        hook_additional_context=hook_additional_context,
    )
