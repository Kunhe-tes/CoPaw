# -*- coding: utf-8 -*-
"""Observability Span metadata for Jev decisions."""

from __future__ import annotations

import re
from typing import Any

from ...observability.instrumentation import Observability, SpanHandle
from ...security.jev import JevAssessment, JevStage

_TOKEN = re.compile(r"^[A-Za-z0-9_.:@/-]{1,256}$")
_ACTIONS = frozenset({"allow", "block", "approval"})


def _tool_metadata(
    tool_name: str | None,
    tool_call_id: str | None,
) -> dict[str, str] | None:
    if not tool_name or not tool_call_id:
        return None
    if not _TOKEN.fullmatch(tool_name) or not _TOKEN.fullmatch(tool_call_id):
        return None
    return {
        "tool_key": tool_name,
        "tool_call_id": tool_call_id,
        "executor_kind": "agent_tool",
    }


def start_jev_span(
    stage: JevStage,
    *,
    tool_name: str | None = None,
    tool_call_id: str | None = None,
) -> SpanHandle | None:
    """Start the Guard Span for one Jev assessment."""
    try:
        attributes: dict[str, Any] = {"jev_stage": stage.value}
        tool = _tool_metadata(tool_name, tool_call_id)
        if tool is not None:
            attributes["tool"] = tool
        return Observability().span(
            "Guard",
            f"jev.{stage.value}",
            name="jev",
            **attributes,
        )
    except Exception:
        return None


def _format_scores(scores: dict[str, float]) -> str:
    return ",".join(
        f"{risk}:{float(score):.4f}" for risk, score in scores.items()
    )


def end_jev_span(
    span: SpanHandle | None,
    assessment: JevAssessment,
) -> None:
    """End the Guard Span with the normalized Jev disposition."""
    if span is None or assessment is None:
        return
    try:
        action = assessment.action.value
        decision = action if action in _ACTIONS else "allow"
        failed = bool(assessment.failed)
        skipped = bool(assessment.skipped)
        if failed:
            status = "failed"
            reason_code = "jev_failed"
        elif skipped:
            status = "succeeded"
            reason_code = "jev_allow"
        elif action == "block":
            status = "rejected"
            reason_code = "jev_block"
        elif action == "approval":
            status = "waiting_approval"
            reason_code = "jev_approval"
        else:
            status = "succeeded"
            reason_code = "jev_allow"
        span.end(
            status=status,
            technical_status="ERROR" if failed else "OK",
            has_error=failed,
            error_type="jev_request_failed" if failed else None,
            phase="jev_guard",
            reason_code=reason_code,
            decision=decision,
            jev_action=decision,
            jev_failed=failed,
            jev_skipped=skipped,
            jev_reason_codes=",".join(assessment.reason_codes),
            jev_invalid_risks=",".join(assessment.invalid_risks),
            jev_scores=_format_scores(assessment.scores),
        )
    except Exception:
        pass
