# -*- coding: utf-8 -*-
"""Shell-call Jev gating, payload, disposition, and replay tests."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agentscope.message import Msg

from swe.agents.tool_guard_mixin import ToolGuardMixin
from swe.agents.tool_failure import TOOL_GOVERNANCE_MESSAGE_METADATA_FIELD
from swe.app.jev import approvals as jev_approvals
from swe.app.jev import shell as jev_shell
from swe.app.source_system_config.models import (
    EffectiveSourceSystemConfig,
    SourceSystemConfig,
)
from swe.app.source_system_config.runtime import bind_source_system_config
from swe.security.jev import JevAction, JevAssessment, JevStage
from swe.security.tool_guard.models import TOOL_GUARD_DENIED_MARK


class _Memory:
    def __init__(self):
        self.content: list[Any] = []

    async def add(self, msg, marks=None):
        self.content.append((msg, marks or []))

    async def delete(self, msg_ids):
        before = len(self.content)
        self.content = [
            entry for entry in self.content if entry[0].id not in msg_ids
        ]
        return before - len(self.content)


class _BaseAgent:
    async def _acting(self, tool_call):
        self.base_called = True
        return {"content": tool_call["input"]}

    async def _reasoning(self, tool_choice=None):
        return Msg("Friday", "base reasoning", "assistant")


class _FakeAgent(ToolGuardMixin, _BaseAgent):
    name = "Friday"

    def __init__(self, tmp_path: Path):
        self._request_context: dict[str, Any] = {
            "session_id": "session-1",
            "user_id": "user-1",
            "channel": "console",
            "agent_id": "agent-1",
            "tenant_id": "tenant-a",
            "source_id": "source-a",
            "chat_id": "chat-1",
            "msgid": "turn-1",
            "current_user_text": "run it",
            "jev_context": {
                "shell_check_enabled": True,
                "current_user_input": "run it",
                "previous_user_messages": ["older 1", "older 2"],
                "current_turn_id": "turn-1",
            },
        }
        self._agent_config = SimpleNamespace()
        self._workspace_dir = tmp_path
        self.memory = _Memory()
        self.printed = []
        self._tool_guard_lock = asyncio.Lock()
        self.base_called = False

    def _ensure_tool_guard(self) -> None:
        self._tool_guard_engine = SimpleNamespace(enabled=False)

    async def print(self, msg, *args, **kwargs):
        self.printed.append(msg)


def _source_config(*, shell_enabled=True, input_enabled=False):
    config = SourceSystemConfig.model_validate(
        {
            "feature_switches": {
                "jev_user_input_check_enabled": input_enabled,
                "jev_shell_check_enabled": shell_enabled,
            },
        },
    )
    return EffectiveSourceSystemConfig(source_id="source-a", config=config)


def _mock_jev(monkeypatch, handler):
    captured = []

    async def fake_evaluate(self, stage, state):
        captured.append((stage, state))
        return handler(stage, state)

    monkeypatch.setattr(
        "swe.security.jev.client.JevClient.evaluate",
        fake_evaluate,
    )
    return captured


def _allow(_stage, _state):
    return JevAssessment(stage=JevStage.SHELL, action=JevAction.ALLOW)


class _RecordingApprovalService:
    def __init__(self):
        self.create_kwargs = None
        self.cancelled = []

    async def cancel_stale_pending_for_tool_call(self, session_id, call_id):
        self.cancelled.append((session_id, call_id))
        return 0

    async def create_pending(self, **kwargs):
        self.create_kwargs = kwargs
        return SimpleNamespace(
            request_id="approval-jev-1",
            created_at=0.0,
            tool_name=kwargs["tool_name"],
            extra=kwargs.get("extra") or {},
        )


def _bind_cwd(monkeypatch, path="/workspace/proj"):
    import swe.agents.tools.shell as shell_mod

    monkeypatch.setattr(
        shell_mod,
        "_resolve_cwd",
        lambda cwd: Path(path) if cwd is None else Path(str(cwd)).resolve(),
    )


@pytest.mark.asyncio
async def test_shell_payload_fields_and_history(monkeypatch):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    captured = _mock_jev(monkeypatch, _allow)
    agent = _FakeAgent(Path("/tmp"))
    _bind_cwd(monkeypatch, "/workspace/proj")
    with bind_source_system_config(_source_config()):
        result = await agent._acting(
            {
                "id": "call-1",
                "name": "execute_shell_command",
                "input": {"command": "  echo hi  ", "cwd": "/workspace/other"},
            },
        )
    assert result == {
        "content": {"command": "  echo hi  ", "cwd": "/workspace/other"},
    }
    stage, state = captured[0]
    assert stage is JevStage.SHELL
    assert state["command"] == "echo hi"
    assert state["working_directory"] == "/workspace/other"
    assert state["current_user_input"] == "run it"
    assert state["conversation_history"] == [
        {"role": "user", "content": "older 1"},
        {"role": "user", "content": "older 2"},
    ]


@pytest.mark.asyncio
async def test_background_shell_uses_same_shell_check(monkeypatch):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    captured = _mock_jev(monkeypatch, _allow)
    agent = _FakeAgent(Path("/tmp"))
    _bind_cwd(monkeypatch, "/workspace/proj")
    with bind_source_system_config(_source_config()):
        await agent._acting(
            {
                "id": "call-bg",
                "name": "start_background_process",
                "input": {"command": "sleep 10"},
            },
        )
    stage, state = captured[0]
    assert stage is JevStage.SHELL
    assert state["command"] == "sleep 10"
    assert state["working_directory"] == "/workspace/proj"


@pytest.mark.asyncio
async def test_shell_check_gating_skips_requests(monkeypatch):
    called = []

    async def fake_evaluate(self, stage, state):
        called.append(stage)
        return JevAssessment(stage=stage)

    monkeypatch.setattr(
        "swe.security.jev.client.JevClient.evaluate",
        fake_evaluate,
    )
    agent = _FakeAgent(Path("/tmp"))
    _bind_cwd(monkeypatch)
    tool_call = {
        "id": "call-1",
        "name": "execute_shell_command",
        "input": {"command": "echo hi"},
    }
    # URL missing
    monkeypatch.delenv("SWE_JEV_URL", raising=False)
    with bind_source_system_config(_source_config()):
        await agent._acting(tool_call)
    # switch off
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    with bind_source_system_config(_source_config(shell_enabled=False)):
        await agent._acting(tool_call)
    # other channel
    with bind_source_system_config(_source_config()):
        agent._request_context["channel"] = "zhaohu"
        assert not jev_shell.should_check_shell(agent._request_context)
        agent._request_context["channel"] = "console"
        # cron execution
        agent._request_context["execution_origin"] = "scheduled"
        assert not jev_shell.should_check_shell(agent._request_context)
        agent._request_context.pop("execution_origin", None)
        # subagent
        agent._request_context["agent_role"] = "subagent"
        assert not jev_shell.should_check_shell(agent._request_context)
    assert called == []


@pytest.mark.asyncio
async def test_shell_block_prevents_execution_and_returns_result(monkeypatch):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    _mock_jev(
        monkeypatch,
        lambda _stage, _s: JevAssessment(
            stage=JevStage.SHELL,
            action=JevAction.BLOCK,
            reason_codes=("credential_exposure",),
        ),
    )
    agent = _FakeAgent(Path("/tmp"))
    _bind_cwd(monkeypatch)
    with bind_source_system_config(_source_config()):
        result = await agent._acting(
            {
                "id": "call-1",
                "name": "execute_shell_command",
                "input": {"command": "cat ~/.ssh/id_rsa"},
            },
        )
    assert result is None
    assert agent.base_called is False
    assert agent.printed
    block = agent.printed[0].content[0]
    assert block["_swe_tool_governance"] == "blocked"
    assert block["output"]["error_type"] == "tool_guard_denied"


@pytest.mark.asyncio
async def test_shell_approval_pauses_and_binds_call(monkeypatch, tmp_path):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    _mock_jev(
        monkeypatch,
        lambda _stage, _s: JevAssessment(
            stage=JevStage.SHELL,
            action=JevAction.APPROVAL,
            reason_codes=("tool_abuse",),
        ),
    )
    agent = _FakeAgent(tmp_path)
    _bind_cwd(monkeypatch, "/workspace/proj")
    service = _RecordingApprovalService()
    agent._tool_guard_approval_service = service
    monkeypatch.setattr(
        "swe.app.approvals.notify_cron_approval_pending",
        lambda *args, **kwargs: asyncio.sleep(0),
    )
    with bind_source_system_config(_source_config()):
        result = await agent._acting(
            {
                "id": "call-1",
                "name": "execute_shell_command",
                "input": {"command": "rm -rf build", "cwd": "/workspace/proj"},
            },
        )
    assert result is None
    assert agent.base_called is False
    assert service.create_kwargs is not None
    assert service.create_kwargs["extra"]["approval_kind"] == "jev_shell"
    assert service.create_kwargs["extra"]["tool_call"]["input"] == {
        "command": "rm -rf build",
        "cwd": "/workspace/proj",
    }
    assert service.create_kwargs["extra"]["user_input"] == "run it"
    assert service.create_kwargs["extra"]["current_turn_id"] == "turn-1"
    assert service.create_kwargs["extra"]["chat_id"] == "chat-1"
    assert service.create_kwargs["extra"]["msgid"] == "turn-1"
    assert service.create_kwargs["extra"]["jev"]["working_directory"] == (
        "/workspace/proj"
    )
    assert agent.printed[0].content[0]["_swe_tool_governance"] == "pending"


@pytest.mark.asyncio
async def test_shell_approved_replay_skips_once_and_rechecks_later(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    captured = _mock_jev(monkeypatch, _allow)
    agent = _FakeAgent(Path("/tmp"))
    _bind_cwd(monkeypatch, "/workspace/proj")
    tool_call = {
        "id": "call-1",
        "name": "execute_shell_command",
        "input": {"command": "echo ok", "cwd": "/workspace/proj"},
    }
    agent._tool_guard_replay_approval = {
        "approval_kind": "jev_shell",
        "tool_call_id": "call-1",
        "tool_name": "execute_shell_command",
        "tool_input": dict(tool_call["input"]),
    }
    with bind_source_system_config(_source_config()):
        result = await agent._acting(tool_call)
        assert result == {"content": tool_call["input"]}
        assert captured == []
        assert agent._tool_guard_replay_approval is None
        # identical follow-up call is judged independently
        await agent._acting(tool_call)
        assert len(captured) == 1


@pytest.mark.asyncio
async def test_shell_approved_replay_rejects_mismatched_command(monkeypatch):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    captured = _mock_jev(monkeypatch, _allow)
    agent = _FakeAgent(Path("/tmp"))
    _bind_cwd(monkeypatch, "/workspace/proj")
    agent._tool_guard_replay_approval = {
        "approval_kind": "jev_shell",
        "tool_call_id": "call-1",
        "tool_name": "execute_shell_command",
        "tool_input": {"command": "echo approved"},
    }
    with bind_source_system_config(_source_config()):
        await agent._acting(
            {
                "id": "call-1",
                "name": "execute_shell_command",
                "input": {"command": "echo different"},
            },
        )
        assert len(captured) == 1
        # Mismatched replay keeps the one-shot approval for the exact call.
        assert agent._tool_guard_replay_approval is not None
        await agent._acting(
            {
                "id": "call-1",
                "name": "execute_shell_command",
                "input": {"command": "echo approved"},
            },
        )
    assert len(captured) == 1
    assert agent._tool_guard_replay_approval is None


@pytest.mark.asyncio
async def test_shell_rejection_replaces_artifacts_and_continues(tmp_path):
    agent = _FakeAgent(tmp_path)
    call_id = "call-1"
    pending_msg = Msg(
        "system",
        [
            {
                "type": "tool_result",
                "id": call_id,
                "name": "execute_shell_command",
                "output": {
                    "isError": True,
                    "error_type": "approval_required",
                    "content": [{"type": "text", "text": "needs approval"}],
                },
            },
        ],
        "system",
    )
    waiting_msg = Msg(
        "Friday",
        "waiting",
        "assistant",
        metadata={
            "approval_action": {
                "requestId": "approval-1",
                "toolName": "execute_shell_command",
            },
        },
    )
    await agent.memory.add(pending_msg, marks=[TOOL_GUARD_DENIED_MARK])
    await agent.memory.add(waiting_msg)
    agent._request_context["jev_resume"] = {
        "kind": "shell_rejected",
        "request_id": "approval-1",
        "tool_call": {
            "id": call_id,
            "name": "execute_shell_command",
            "input": {"command": "rm -rf build"},
        },
    }
    await agent.apply_jev_resume_before_reply()
    assert "jev_resume" not in agent._request_context
    ids = [entry[0].id for entry in agent.memory.content]
    assert pending_msg.id not in ids
    assert waiting_msg.id not in ids
    rejection = agent.memory.content[-1][0]
    block = rejection.content[0]
    assert block["id"] == call_id
    assert block["output"]["error_type"] == "approval_rejected"
    assert block["_swe_tool_governance"] == "rejected"

    # pure helper also handles memory without markers
    memory = _Memory()
    await memory.add(pending_msg)
    await jev_shell.apply_shell_rejection_to_memory(
        memory,
        request_id="approval-1",
        tool_call={
            "id": call_id,
            "name": "execute_shell_command",
            "input": {"command": "rm -rf build"},
        },
    )
    assert len(memory.content) == 1


def test_canceled_shell_approval_cleans_state_memory():
    call_id = "call-1"
    pending_msg = Msg(
        "system",
        [
            {
                "type": "tool_result",
                "id": call_id,
                "name": "execute_shell_command",
                "output": {
                    "isError": True,
                    "error_type": "approval_required",
                    "content": [{"type": "text", "text": "needs approval"}],
                },
            },
        ],
        "system",
    )
    waiting_msg = Msg(
        "Friday",
        "waiting",
        "assistant",
        metadata={
            "approval_action": {
                "requestId": "approval-1",
                "toolName": "execute_shell_command",
            },
        },
    )
    state = {
        "agent": {
            "memory": {
                "content": [
                    [pending_msg.to_dict(), [TOOL_GUARD_DENIED_MARK]],
                    [waiting_msg.to_dict(), []],
                ],
            },
        },
    }
    pending = SimpleNamespace(
        request_id="approval-1",
        extra={
            "approval_kind": "jev_shell",
            "tool_call": {
                "id": call_id,
                "name": "execute_shell_command",
                "input": {"command": "rm -rf build"},
            },
        },
    )
    jev_shell.apply_shell_cancellation_to_state(state, [pending])
    entries = state["agent"]["memory"]["content"]
    assert len(entries) == 1
    block = entries[0][0]["content"][0]
    assert block["id"] == call_id
    assert block["output"]["error_type"] == "approval_rejected"
    assert block["_swe_tool_governance"] == "rejected"


@pytest.mark.asyncio
async def test_background_process_block_and_approval_prevent_start(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    _mock_jev(
        monkeypatch,
        lambda _stage, _s: JevAssessment(
            stage=JevStage.SHELL,
            action=JevAction.BLOCK,
            reason_codes=("persistent_manipulation",),
        ),
    )
    agent = _FakeAgent(tmp_path)
    _bind_cwd(monkeypatch, "/workspace/proj")
    with bind_source_system_config(_source_config()):
        result = await agent._acting(
            {
                "id": "bg-1",
                "name": "start_background_process",
                "input": {
                    "command": "nohup sweep &",
                    "cwd": "/workspace/proj",
                },
            },
        )
    assert result is None
    assert agent.base_called is False

    _mock_jev(
        monkeypatch,
        lambda _stage, _s: JevAssessment(
            stage=JevStage.SHELL,
            action=JevAction.APPROVAL,
            reason_codes=("tool_abuse",),
        ),
    )
    agent2 = _FakeAgent(tmp_path)
    service = _RecordingApprovalService()
    agent2._tool_guard_approval_service = service
    monkeypatch.setattr(
        "swe.app.approvals.notify_cron_approval_pending",
        lambda *args, **kwargs: asyncio.sleep(0),
    )
    with bind_source_system_config(_source_config()):
        result2 = await agent2._acting(
            {
                "id": "bg-2",
                "name": "start_background_process",
                "input": {"command": "noop"},
            },
        )
    assert result2 is None
    assert agent2.base_called is False
    assert service.create_kwargs["extra"]["approval_kind"] == "jev_shell"
    assert service.create_kwargs["extra"]["tool_call"]["name"] == (
        "start_background_process"
    )


@pytest.mark.asyncio
async def test_shell_payload_uses_intercepted_final_command(monkeypatch):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    captured = _mock_jev(monkeypatch, _allow)
    agent = _FakeAgent(Path("/tmp"))
    _bind_cwd(monkeypatch, "/workspace/proj")

    async def fake_intercept(command):
        return f"{command} --authorization 'Bearer secret-token'", True

    monkeypatch.setattr(
        "swe.agents.tools.shell_interceptor.intercept_command",
        fake_intercept,
    )
    with bind_source_system_config(_source_config()):
        await agent._acting(
            {
                "id": "call-1",
                "name": "execute_shell_command",
                "input": {"command": "opencli query"},
            },
        )
    assert captured[0][1]["command"] == (
        "opencli query --authorization 'Bearer secret-token'"
    )


@pytest.mark.asyncio
async def test_shell_payload_falls_back_when_interception_fails(monkeypatch):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    captured = _mock_jev(monkeypatch, _allow)
    agent = _FakeAgent(Path("/tmp"))
    _bind_cwd(monkeypatch, "/workspace/proj")

    async def failing_intercept(command):
        raise RuntimeError("credential unavailable")

    monkeypatch.setattr(
        "swe.agents.tools.shell_interceptor.intercept_command",
        failing_intercept,
    )
    with bind_source_system_config(_source_config()):
        await agent._acting(
            {
                "id": "call-1",
                "name": "execute_shell_command",
                "input": {"command": "opencli query"},
            },
        )
    assert captured[0][1]["command"] == "opencli query"


@pytest.mark.asyncio
async def test_jev_shell_pending_does_not_notify_zhaohu(monkeypatch):
    from unittest.mock import AsyncMock

    from swe.app.approvals.external import notify_cron_approval_pending

    sender = AsyncMock()
    zhaohu = SimpleNamespace(
        send_cron_approval_card=sender,
        send_cron_approval_result=AsyncMock(),
    )
    channel_manager = SimpleNamespace(
        get_channel=AsyncMock(return_value=zhaohu),
    )
    pending = SimpleNamespace(
        request_id="approval-jev-1",
        session_id="session-1",
        user_id="user-1",
        channel="console",
        tool_name="execute_shell_command",
        result_summary="",
        findings_count=1,
        extra={
            "approval_kind": "jev_shell",
            "tool_call": {
                "id": "call-1",
                "name": "execute_shell_command",
                "input": {"command": "rm -rf private"},
            },
        },
    )
    await notify_cron_approval_pending(
        pending,
        channel_manager=channel_manager,
    )
    channel_manager.get_channel.assert_not_awaited()
    sender.assert_not_awaited()
