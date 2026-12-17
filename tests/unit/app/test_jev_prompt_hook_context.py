# -*- coding: utf-8 -*-
"""Preflight prompt-hook context behavior around Jev approvals."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from swe.agents.hook_runtime.models import (
    AdditionalContext,
    HookConfig,
    HookDecision,
    HookSessionOverlay,
    MergedHookResult,
)
from swe.app.approvals.service import ApprovalService
from swe.app.runner.runner import AgentRunner
from swe.config.context import tenant_context
from swe.security.tool_guard.models import ToolGuardResult


class _SessionExecution:
    def __init__(self, state):
        self.state = state
        self.commits = 0

    async def commit_state(self, state):
        self.commits += 1
        self.state = state
        return state


def _request(*, msgid="turn-1", chat_id="chat-1", channel="console"):
    return SimpleNamespace(
        session_id="session-1",
        user_id="user-1",
        channel=channel,
        execution_origin=None,
        source_id="source-a",
        channel_meta={
            "source_id": "source-a",
            "chat_id": chat_id,
            "msgid": msgid,
            "turn_id": f"turn-id-{msgid}",
        },
    )


def _app_turn(turn_id, text, *, chat_id="chat-1"):
    return {
        "status": "completed",
        "chat_id": chat_id,
        "message": {
            "id": turn_id,
            "name": "user",
            "role": "user",
            "content": text,
            "metadata": {},
        },
        "created_at": "2026-12-16T00:00:00Z",
    }


def _fresh_service(monkeypatch):
    service = ApprovalService()
    monkeypatch.setattr(
        "swe.app.approvals.service._approval_service",
        service,
    )
    return service


def _runner(monkeypatch, hook_result):
    runner = AgentRunner()
    monkeypatch.setattr(
        runner,
        "_load_query_preflight_config",
        lambda: (SimpleNamespace(), HookConfig()),
    )

    async def _overlay(**_kwargs):
        return HookSessionOverlay()

    monkeypatch.setattr(runner, "_load_query_preflight_overlay", _overlay)
    monkeypatch.setattr(
        runner,
        "_query_preflight_hooks_enabled",
        lambda *args, **kwargs: True,
    )
    emitter = AsyncMock(return_value=hook_result)
    monkeypatch.setattr(
        runner,
        "_emit_query_user_prompt_submit_hook",
        emitter,
    )
    return runner, emitter


@pytest.mark.asyncio
async def test_preflight_applies_non_blocking_prompt_hook_context(monkeypatch):
    monkeypatch.delenv("SWE_JEV_URL", raising=False)
    _fresh_service(monkeypatch)
    result = MergedHookResult(
        decision=HookDecision.NONE,
        session_title="Hooked title",
        additional_context=[
            AdditionalContext(
                handler_id="prompt",
                context="prompt context",
            ),
        ],
    )
    runner, emitter = _runner(monkeypatch, result)
    execution = _SessionExecution(
        {"turn_states": {"turn-1": _app_turn("turn-1", "hello")}},
    )
    request = _request()

    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        preflight = await runner._prepare_query_preflight(
            session_id="session-1",
            user_id="user-1",
            query="/history",
            request=request,
            session_execution=execution,
        )

    assert preflight.response is None
    assert preflight.hook_additional_context == "[prompt] prompt context"
    assert request.channel_meta["session_title"] == "Hooked title"
    emitter.assert_awaited_once()
    assert emitter.await_args.kwargs["prompt"] == "/history"


@pytest.mark.asyncio
async def test_approval_continuation_skips_prompt_hook_context(monkeypatch):
    monkeypatch.delenv("SWE_JEV_URL", raising=False)
    service = _fresh_service(monkeypatch)
    result = MergedHookResult(
        decision=HookDecision.NONE,
        session_title="Should not apply",
        additional_context=[
            AdditionalContext(
                handler_id="prompt",
                context="should not apply",
            ),
        ],
    )
    runner, emitter = _runner(monkeypatch, result)
    execution = _SessionExecution(
        {"turn_states": {"turn-1": _app_turn("turn-1", "risky input")}},
    )
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await service.create_pending(
            session_id="session-1",
            user_id="user-1",
            channel="console",
            tool_name="用户输入检查",
            result=ToolGuardResult(
                tool_name="用户输入检查",
                params={},
            ),
            extra={
                "approval_kind": "jev_user_input",
                "chat_id": "chat-1",
                "msgid": "turn-1",
                "user_input": "risky input",
                "current_turn_id": "turn-1",
                "user_message": {
                    "id": "turn-1",
                    "name": "user",
                    "role": "user",
                    "content": "risky input",
                },
            },
        )
        approve_request = _request(msgid="turn-approve")
        preflight = await runner._prepare_query_preflight(
            session_id="session-1",
            user_id="user-1",
            query=f"/approve {pending.request_id}",
            request=approve_request,
            session_execution=execution,
        )

    assert preflight.response is None
    assert preflight.resume_msgs is not None
    assert preflight.resume_query == "risky input"
    assert preflight.approval_consumed is True
    assert preflight.hook_additional_context == ""
    assert "session_title" not in approve_request.channel_meta
    assert emitter.await_count == 0
