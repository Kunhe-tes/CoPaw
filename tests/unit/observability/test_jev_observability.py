# -*- coding: utf-8 -*-
"""Jev Guard Span instrumentation and API exposure tests."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

from swe.app.jev import shell as jev_shell
from swe.app.jev import user_input as jev_user_input
from swe.app.source_system_config.models import (
    EffectiveSourceSystemConfig,
    SourceSystemConfig,
)
from swe.app.source_system_config.runtime import bind_source_system_config
from swe.observability.config import EmitterConfig
from swe.observability.context import bind_context
from swe.observability.diagnostics import POLICY_FLAG, diagnostic_flags
from swe.observability.emitter import JsonlEmitter
from swe.observability.models import ObservabilityContext, Scope
from swe.observability.store import _span_for_api
from swe.security.jev import (
    JevAction,
    JevAssessment,
    JevStage,
    allow_assessment,
)


class _SessionExecution:
    def __init__(self, state):
        self.state = state

    async def commit_state(self, state):
        self.state = state
        return state


def _state():
    return {
        "turn_states": {
            "turn-1": {
                "status": "admitted",
                "chat_id": "chat-1",
                "message": {
                    "id": "turn-1",
                    "name": "user",
                    "role": "user",
                    "content": "private user input",
                },
            },
        },
    }


def _request():
    return SimpleNamespace(
        session_id="session-1",
        user_id="user-1",
        channel="console",
        execution_origin=None,
        source_id="source-a",
        channel_meta={
            "source_id": "source-a",
            "chat_id": "chat-1",
            "msgid": "turn-1",
        },
    )


def _config(shell_enabled=False):
    config = SourceSystemConfig.model_validate(
        {
            "feature_switches": {
                "jev_user_input_check_enabled": True,
                "jev_shell_check_enabled": shell_enabled,
            },
        },
    )
    return EffectiveSourceSystemConfig(source_id="source-a", config=config)


def _emitter(monkeypatch):
    from swe.observability import instrumentation

    stream = io.StringIO()
    emitter = JsonlEmitter(EmitterConfig(), stream=stream)
    monkeypatch.setattr(instrumentation, "default_emitter", lambda: emitter)
    context = ObservabilityContext.new_run(
        capture_enabled=True,
        scope=Scope("swe", "source-a", "tenant-a", "agent-a"),
    ).new_attempt()
    return emitter, stream, context


def _events(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines()]


@pytest.mark.asyncio
async def test_user_input_jev_span_records_decision_without_body(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    emitter, stream, context = _emitter(monkeypatch)

    async def fake_evaluate(self, stage, state):
        return JevAssessment(
            stage=JevStage.USER_INPUT,
            action=JevAction.BLOCK,
            scores={"prompt_injection": 0.9},
            reason_codes=("prompt_injection",),
            invalid_risks=("jailbreak",),
        )

    monkeypatch.setattr(
        "swe.security.jev.client.JevClient.evaluate",
        fake_evaluate,
    )
    with bind_context(context), bind_source_system_config(_config()):
        outcome, _response = await jev_user_input.run_user_input_check(
            owner=SimpleNamespace(agent_id="agent-a", tenant_id=None),
            request=_request(),
            query="private user input",
            session_execution=_SessionExecution(_state()),
            source_config=_config(),
        )
    emitter.close()
    events = _events(stream)
    assert outcome == "blocked"
    started = next(
        event for event in events if event["event_name"] == "span.started"
    )
    ended = next(
        event for event in events if event["event_name"] == "span.ended"
    )
    assert started["span_type"] == "Guard"
    assert started["operation"] == "jev.user_input"
    assert started["name"] == "jev"
    assert started["jev_stage"] == "user_input"
    assert ended["status"] == "rejected"
    assert ended["technical_status"] == "OK"
    assert ended["has_error"] is False
    assert ended["reason_code"] == "jev_block"
    assert ended["decision"] == "block"
    assert ended["jev_action"] == "block"
    assert ended["jev_reason_codes"] == "prompt_injection"
    assert ended["jev_invalid_risks"] == "jailbreak"
    assert ended["jev_scores"] == "prompt_injection:0.9000"
    assert "private user input" not in stream.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("assessment", "status", "reason_code", "decision"),
    [
        (
            JevAssessment(
                stage=JevStage.SHELL,
                action=JevAction.APPROVAL,
                reason_codes=("tool_abuse",),
            ),
            "waiting_approval",
            "jev_approval",
            "approval",
        ),
        (
            allow_assessment(JevStage.SHELL, failed=True),
            "failed",
            "jev_failed",
            "allow",
        ),
        (
            JevAssessment(stage=JevStage.SHELL, action=JevAction.ALLOW),
            "succeeded",
            "jev_allow",
            "allow",
        ),
    ],
)
async def test_shell_jev_span_records_action_and_tool_identity(
    monkeypatch,
    assessment,
    status,
    reason_code,
    decision,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    emitter, stream, context = _emitter(monkeypatch)

    async def fake_evaluate(self, stage, state):
        return assessment

    monkeypatch.setattr(
        "swe.security.jev.client.JevClient.evaluate",
        fake_evaluate,
    )
    request_context = {
        "channel": "console",
        "agent_role": "main",
        "jev_context": {
            "shell_check_enabled": True,
            "current_user_input": "run private command",
            "previous_user_messages": [],
            "current_turn_id": "turn-1",
        },
    }
    with (
        bind_context(context),
        bind_source_system_config(
            _config(shell_enabled=True),
        ),
    ):
        result = await jev_shell.evaluate_shell(
            request_context,
            memory_content=[],
            tool_input={"command": "echo private-command"},
            tool_name="execute_shell_command",
            tool_call_id="call-1",
        )
    emitter.close()
    events = _events(stream)
    assert result is not None
    assert result[2] is assessment
    ended = next(
        event for event in events if event["event_name"] == "span.ended"
    )
    assert ended["operation"] == "jev.shell"
    assert ended["status"] == status
    assert ended["reason_code"] == reason_code
    assert ended["decision"] == decision
    assert ended["tool"] == {
        "tool_key": "execute_shell_command",
        "tool_call_id": "call-1",
        "executor_kind": "agent_tool",
    }
    assert ended["has_error"] is bool(assessment.failed)
    assert "private-command" not in stream.getvalue()
    assert "private user input" not in stream.getvalue()


def test_span_api_exposes_whitelisted_jev_summary():
    span = _span_for_api(
        {
            "span_type": "Guard",
            "operation": "jev.user_input",
            "metadata_text": json.dumps(
                {
                    "jev_stage": "user_input",
                    "jev_action": "block",
                    "jev_failed": False,
                    "jev_skipped": False,
                    "jev_reason_codes": "prompt_injection,credential_exposure",
                    "jev_invalid_risks": "jailbreak",
                    "jev_scores": (
                        "prompt_injection:0.9000,credential_exposure:0.7500"
                    ),
                    "private_input": "must not leak",
                },
            ),
        },
    )
    assert span["jev"] == {
        "stage": "user_input",
        "action": "block",
        "reason_codes": ["prompt_injection", "credential_exposure"],
        "invalid_risks": ["jailbreak"],
        "scores": {
            "prompt_injection": 0.9,
            "credential_exposure": 0.75,
        },
    }
    assert "private_input" not in span
    assert "metadata_text" not in span


def test_jev_block_and_approval_count_as_policy_outcomes():
    assert (
        diagnostic_flags(
            [
                {
                    "span_type": "Guard",
                    "status": "rejected",
                    "reason_code": "jev_block",
                },
            ],
        )
        & POLICY_FLAG
    )
    assert (
        diagnostic_flags(
            [
                {
                    "span_type": "Guard",
                    "status": "waiting_approval",
                    "reason_code": "jev_approval",
                },
            ],
        )
        & POLICY_FLAG
    )


@pytest.mark.asyncio
async def test_user_input_approval_records_requested_event(monkeypatch):
    from swe.app.approvals.service import ApprovalService
    from swe.config.context import tenant_context

    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = ApprovalService()
    monkeypatch.setattr(
        "swe.app.approvals.service._approval_service",
        service,
    )
    emitter, stream, context = _emitter(monkeypatch)

    async def fake_evaluate(self, stage, state):
        return JevAssessment(
            stage=JevStage.USER_INPUT,
            action=JevAction.APPROVAL,
            reason_codes=("tool_abuse",),
        )

    monkeypatch.setattr(
        "swe.security.jev.client.JevClient.evaluate",
        fake_evaluate,
    )
    with (
        tenant_context(tenant_id="tenant-a", source_id="source-a"),
        bind_context(context),
        bind_source_system_config(_config()),
    ):
        outcome, response = await jev_user_input.run_user_input_check(
            owner=SimpleNamespace(agent_id="agent-a", tenant_id="tenant-a"),
            request=_request(),
            query="private user input",
            session_execution=_SessionExecution(_state()),
            source_config=_config(),
        )
    emitter.close()
    assert outcome == "approval"
    request_id = response.metadata["approval_action"]["requestId"]
    events = _events(stream)
    requested = next(
        event
        for event in events
        if event["event_name"] == "approval.requested"
    )
    assert requested["approval_request_id"] == request_id
    assert requested["entity_id"] == request_id
    assert requested["obs_run_id"] == context.obs_run_id
    ended = next(
        event for event in events if event["event_name"] == "span.ended"
    )
    assert ended["status"] == "waiting_approval"
    assert "private user input" not in stream.getvalue()
