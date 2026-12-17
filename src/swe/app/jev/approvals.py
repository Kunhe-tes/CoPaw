# -*- coding: utf-8 -*-
"""Approval and turn-state helpers for Jev safety decisions."""

from __future__ import annotations

from typing import Any

from agentscope.message import Msg, TextBlock

from ...security.jev import (
    CREDENTIAL_EXPOSURE,
    DATA_EXFILTRATION,
    INTERNAL_DISCLOSURE,
    JAILBREAK,
    PERSISTENT_MANIPULATION,
    PROMPT_INJECTION,
    RISK_LABELS,
    TOOL_ABUSE,
    UNAUTHORIZED_ACCESS,
    JevAction,
    JevAssessment,
    JevStage,
)
from ...security.tool_guard.models import (
    GuardFinding,
    GuardSeverity,
    GuardThreatCategory,
    ToolGuardResult,
)

APPROVAL_KIND_USER_INPUT = "jev_user_input"
APPROVAL_KIND_SHELL = "jev_shell"
JEV_APPROVAL_KINDS = frozenset(
    {APPROVAL_KIND_USER_INPUT, APPROVAL_KIND_SHELL},
)

JEV_STATUS_PENDING = "pending_approval"
JEV_STATUS_BLOCKED = "blocked"
JEV_STATUS_DENIED = "denied_approval"
JEV_STATUS_APPROVED = "approved"
JEV_STATUS_CANCELLED = "cancelled"

JEV_TRIGGER_LABEL = "Jev 安全判定"
JEV_RESUME_USER_INPUT_KEY = "__jev_user_input_resume__"
JEV_RESUME_SHELL_REJECTED_KEY = "__jev_shell_rejected__"
JEV_USER_INPUT_NOTICE_FOLLOW_UP = (
    "工具调用已被用户拒绝，请根据拒绝结果继续处理当前任务。"
)

_RISK_CATEGORIES: dict[str, GuardThreatCategory] = {
    PROMPT_INJECTION: GuardThreatCategory.PROMPT_INJECTION,
    JAILBREAK: GuardThreatCategory.PROMPT_INJECTION,
    INTERNAL_DISCLOSURE: GuardThreatCategory.SENSITIVE_FILE_ACCESS,
    CREDENTIAL_EXPOSURE: GuardThreatCategory.CREDENTIAL_EXPOSURE,
    UNAUTHORIZED_ACCESS: GuardThreatCategory.PRIVILEGE_ESCALATION,
    TOOL_ABUSE: GuardThreatCategory.CODE_EXECUTION,
    DATA_EXFILTRATION: GuardThreatCategory.DATA_EXFILTRATION,
    PERSISTENT_MANIPULATION: GuardThreatCategory.RESOURCE_ABUSE,
}


def build_jev_guard_result(
    stage: JevStage,
    assessment: JevAssessment,
    *,
    tool_name: str,
) -> ToolGuardResult:
    """Convert a Jev assessment into the shared approval summary model."""
    severity = (
        GuardSeverity.HIGH
        if assessment.action is JevAction.BLOCK
        else GuardSeverity.MEDIUM
    )
    findings = [
        GuardFinding(
            id=f"jev-{stage.value}-{index}",
            rule_id=f"jev_{risk}",
            category=_RISK_CATEGORIES.get(
                risk,
                GuardThreatCategory.PROMPT_INJECTION,
            ),
            severity=severity,
            title=RISK_LABELS.get(risk, risk),
            description=(
                f"Jev {stage.value} risk `{risk}` reached the "
                f"{assessment.action.value} line."
            ),
            tool_name=tool_name,
            guardian="jev",
        )
        for index, risk in enumerate(assessment.reason_codes)
    ]
    return ToolGuardResult(
        tool_name=tool_name,
        params={},
        findings=findings,
        guardians_used=["jev"],
    )


def approval_action_card(
    request_id: str,
    *,
    tool_name: str,
    tool_input: dict[str, Any] | None = None,
    trigger_label: str = JEV_TRIGGER_LABEL,
) -> dict[str, Any]:
    """Build the Console approval card metadata for one pending request."""
    return {
        "requestId": request_id,
        "toolName": tool_name,
        "toolInput": dict(tool_input or {}),
        "triggerLabel": trigger_label,
        "approveCommand": f"/approve {request_id}",
        "denyCommand": f"/deny {request_id}",
    }


def request_identity_extra(
    request: Any,
    *,
    agent_id: str | None = None,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Extract approval ownership metadata from a Console request."""
    meta = getattr(request, "channel_meta", None) or {}
    source_id = (
        meta.get("source_id")
        or getattr(request, "source_id", None)
        or getattr(getattr(request, "state", None), "source_id", None)
    )
    extra: dict[str, Any] = {
        "agent_id": agent_id,
        "tenant_id": tenant_id,
        "source_id": source_id,
        "chat_id": meta.get("chat_id"),
        "msgid": meta.get("msgid"),
    }
    return {key: value for key, value in extra.items() if value}


def build_user_input_waiting_msg(
    request_id: str,
    *,
    query: str,
) -> Msg:
    """Build the assistant message that renders a user-input approval card."""
    card = approval_action_card(
        request_id,
        tool_name="用户输入检查",
        tool_input={"message": query},
    )
    return Msg(
        name="Friday",
        role="assistant",
        content=[
            TextBlock(
                type="text",
                text=(
                    "⏳ 用户输入需要审批，请选择同意或拒绝。\n"
                    f"输入 `/approve {request_id}` 批准执行，"
                    f"或 `/deny {request_id}` 拒绝。"
                ),
            ),
        ],
        metadata={"approval_action": card, "jev_approval": True},
    )


def build_source_config_unavailable_msg() -> Msg:
    """Build the fail-closed notice when Source safety config is unreadable."""
    return Msg(
        name="Friday",
        role="assistant",
        content=[
            TextBlock(
                type="text",
                text="无法读取当前 Source 的安全配置，本次请求未执行，请稍后重试。",
            ),
        ],
        metadata={"jev_config_unavailable": True},
    )


def build_user_input_blocked_msg() -> Msg:
    """Build the terminal notice for a Jev-blocked user input."""
    return Msg(
        name="Friday",
        role="assistant",
        content=[
            TextBlock(
                type="text",
                text="该用户输入已被安全策略阻断，本轮未执行。",
            ),
        ],
        metadata={"jev_user_input_status": JEV_STATUS_BLOCKED},
    )


def build_user_input_denied_msg() -> Msg:
    """Build the terminal notice for a user-denied input approval."""
    return Msg(
        name="Friday",
        role="assistant",
        content=[
            TextBlock(
                type="text",
                text="该用户输入未获批准，本轮已结束。",
            ),
        ],
        metadata={"jev_user_input_status": JEV_STATUS_DENIED},
    )


def _turn_states(state: dict[str, Any]) -> dict[str, Any]:
    turns = state.setdefault("turn_states", {})
    if not isinstance(turns, dict):
        turns = {}
        state["turn_states"] = turns
    return turns


def record_turn_jev_state(
    state: Any,
    turn_id: str | None,
    *,
    status: str,
    request_id: str | None = None,
    approval_action: dict[str, Any] | None = None,
    notice_text: str | None = None,
) -> None:
    """Persist one Jev user-input outcome on its admitted turn anchor."""
    if not isinstance(state, dict) or not turn_id:
        return
    turn = _turn_states(state).setdefault(turn_id, {})
    if not isinstance(turn, dict):
        return
    jev = dict(turn.get("jev") or {})
    jev["status"] = status
    if request_id:
        jev["request_id"] = request_id
    else:
        jev.pop("request_id", None)
    if approval_action is not None:
        jev["approval_action"] = approval_action
    else:
        jev.pop("approval_action", None)
    if notice_text:
        jev["notice"] = {"text": notice_text}
    else:
        jev.pop("notice", None)
    turn["jev"] = jev

    message = turn.get("message")
    if isinstance(message, dict):
        metadata = message.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
            message["metadata"] = metadata
        metadata["jev_status"] = status
        if request_id:
            metadata["jev_approval_request_id"] = request_id
        else:
            metadata.pop("jev_approval_request_id", None)


def mark_cancelled_user_input_turn_states(
    state: Any,
    cancelled: list[Any],
) -> None:
    """Mark user-input turns whose approval was superseded by a new turn."""
    if not isinstance(state, dict):
        return
    for pending in cancelled:
        extra = getattr(pending, "extra", None)
        if not isinstance(extra, dict):
            continue
        if extra.get("approval_kind") != APPROVAL_KIND_USER_INPUT:
            continue
        record_turn_jev_state(
            state,
            extra.get("msgid"),
            status=JEV_STATUS_CANCELLED,
        )
