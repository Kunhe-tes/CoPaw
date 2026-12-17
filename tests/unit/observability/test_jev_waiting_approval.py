# -*- coding: utf-8 -*-
from types import SimpleNamespace

import pytest

from swe.agents.hook_runtime.models import HookConfig, HookSessionOverlay
from swe.app.approvals.service import ApprovalService
from swe.app.jev import user_input as jev_user_input
from swe.app.runner.runner import AgentRunner
from swe.app.source_system_config.models import (
    EffectiveSourceSystemConfig,
    SourceSystemConfig,
)
from swe.app.source_system_config.runtime import bind_source_system_config
from swe.config.context import tenant_context
from swe.observability import runner_lifecycle
from swe.security.jev import JevAction, JevAssessment, JevStage


def _install(monkeypatch, handler):
    monkeypatch.setattr(
        runner_lifecycle,
        "get_current_scope_id",
        lambda: "scope-a",
    )
    monkeypatch.setattr(
        "swe.app.approvals.get_approval_service",
        lambda: SimpleNamespace(get_request=handler),
    )


def _request(
    chat_id="chat-a",
    *,
    session_id="session-a",
    user_id="user-a",
    msgid="turn-1",
    **overrides,
):
    meta = {
        "source_id": "source-a",
        "chat_id": chat_id,
        "msgid": msgid,
        "turn_id": f"turn-id-{msgid}",
    }
    values = {
        "session_id": session_id,
        "user_id": user_id,
        "channel": "console",
        "execution_origin": None,
        "source_id": "source-a",
        "channel_meta": meta,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _execution_with_jev(request_id, status="pending_approval", **turn_fields):
    turn = {"jev": {"status": status, "request_id": request_id}}
    turn.update(turn_fields)
    return SimpleNamespace(
        state={"turn_states": {"turn-1": turn}},
    )


class _SessionExecution:
    def __init__(self, state):
        self.state = state
        self.commits = 0

    async def commit_state(self, state):
        self.commits += 1
        self.state = state
        return state


def _app_turn(turn_id, text, *, chat_id="chat-a"):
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


def _source_config(*, input_enabled=True, shell_enabled=False):
    config = SourceSystemConfig.model_validate(
        {
            "feature_switches": {
                "jev_user_input_check_enabled": input_enabled,
                "jev_shell_check_enabled": shell_enabled,
            },
        },
    )
    return EffectiveSourceSystemConfig(source_id="source-a", config=config)


def _fresh_service(monkeypatch):
    service = ApprovalService()
    monkeypatch.setattr(
        "swe.app.approvals.service._approval_service",
        service,
    )
    return service


def _mock_jev_approval(monkeypatch):
    async def fake_evaluate(self, stage, state):
        return JevAssessment(
            stage=stage,
            action=JevAction.APPROVAL,
            reason_codes=("tool_abuse",),
        )

    monkeypatch.setattr(
        "swe.security.jev.client.JevClient.evaluate",
        fake_evaluate,
    )


def _runner(monkeypatch):
    runner = AgentRunner()
    monkeypatch.setattr(
        runner,
        "_load_query_preflight_config",
        lambda: (SimpleNamespace(), HookConfig()),
    )

    async def _overlay(**_kwargs):
        return HookSessionOverlay()

    monkeypatch.setattr(runner, "_load_query_preflight_overlay", _overlay)
    return runner


@pytest.mark.asyncio
async def test_query_waiting_for_approval_reads_jev_turn_state(monkeypatch):
    async def handler(_request_id):
        status = handler.status
        return SimpleNamespace(
            status=status,
            session_id="session-a",
            user_id="user-a",
            extra={"chat_id": "chat-a"},
        )

    handler.status = "pending"
    _install(monkeypatch, handler)
    execution = _execution_with_jev("jev-approval-1")

    assert (
        await runner_lifecycle.query_waiting_for_approval(
            SimpleNamespace(agent_id="agent-a"),
            _request(),
            execution,
        )
        is True
    )

    handler.status = "superseded"
    assert (
        await runner_lifecycle.query_waiting_for_approval(
            SimpleNamespace(agent_id="agent-a"),
            _request(),
            execution,
        )
        is False
    )


@pytest.mark.asyncio
async def test_query_waiting_for_approval_ignores_other_chat_jev_state(
    monkeypatch,
):
    calls = []

    async def handler(request_id):
        calls.append(request_id)
        return SimpleNamespace(status="pending")

    _install(monkeypatch, handler)
    execution = _execution_with_jev(
        "jev-approval-other",
        chat_id="chat-other",
    )
    request = _request(chat_id="chat-a")

    assert (
        await runner_lifecycle.query_waiting_for_approval(
            SimpleNamespace(agent_id="agent-a"),
            request,
            execution,
        )
        is False
    )
    assert calls == []

    # channel_meta.chat_id 优先于请求上的直接 chat_id 字段。
    matching = _execution_with_jev("jev-approval-match", chat_id="chat-a")
    assert (
        await runner_lifecycle.query_waiting_for_approval(
            SimpleNamespace(agent_id="agent-a"),
            SimpleNamespace(
                session_id="session-a",
                user_id="user-a",
                chat_id="chat-other",
                channel_meta={"chat_id": "chat-a"},
            ),
            matching,
        )
        is True
    )
    assert calls == ["jev-approval-match"]


@pytest.mark.asyncio
async def test_query_waiting_for_approval_checks_runtime_and_jev_candidates(
    monkeypatch,
):
    statuses = {
        "guard-approval-1": "superseded",
        "jev-approval-1": "pending",
    }

    async def handler(request_id):
        return SimpleNamespace(
            status=statuses[request_id],
            session_id="session-a",
        )

    _install(monkeypatch, handler)
    execution = _execution_with_jev("jev-approval-1")
    execution.runtime = SimpleNamespace(
        agent=SimpleNamespace(
            _tool_guard_pending_info={"request_id": "guard-approval-1"},
        ),
    )
    owner = SimpleNamespace(agent_id="agent-a")

    assert (
        await runner_lifecycle.query_waiting_for_approval(
            owner,
            _request(),
            execution,
        )
        is True
    )

    statuses["guard-approval-1"] = "pending"
    statuses["jev-approval-1"] = "superseded"
    assert (
        await runner_lifecycle.query_waiting_for_approval(
            owner,
            _request(),
            execution,
        )
        is True
    )

    statuses["guard-approval-1"] = "superseded"
    assert (
        await runner_lifecycle.query_waiting_for_approval(
            owner,
            _request(),
            execution,
        )
        is False
    )


@pytest.mark.asyncio
async def test_query_waiting_for_approval_rejects_non_matching_records(
    monkeypatch,
):
    owner = SimpleNamespace(agent_id="agent-a")
    request = _request()
    execution = _execution_with_jev("jev-approval-1")

    async def wrong_session(_request_id):
        return SimpleNamespace(
            status="pending",
            session_id="session-other",
            extra={"chat_id": "chat-a"},
        )

    _install(monkeypatch, wrong_session)
    assert (
        await runner_lifecycle.query_waiting_for_approval(
            owner,
            request,
            execution,
        )
        is False
    )

    async def wrong_chat(_request_id):
        return SimpleNamespace(
            status="pending",
            session_id="session-a",
            extra={"chat_id": "chat-other"},
        )

    _install(monkeypatch, wrong_chat)
    assert (
        await runner_lifecycle.query_waiting_for_approval(
            owner,
            request,
            execution,
        )
        is False
    )

    async def missing(_request_id):
        return None

    _install(monkeypatch, missing)
    assert (
        await runner_lifecycle.query_waiting_for_approval(
            owner,
            request,
            execution,
        )
        is False
    )


@pytest.mark.asyncio
async def test_query_waiting_for_approval_is_conservative_without_scope(
    monkeypatch,
):
    calls = []

    async def handler(request_id):
        calls.append(request_id)
        return SimpleNamespace(status="pending")

    monkeypatch.setattr(
        runner_lifecycle,
        "get_current_scope_id",
        lambda: None,
    )
    monkeypatch.setattr(
        "swe.app.approvals.get_approval_service",
        lambda: SimpleNamespace(get_request=handler),
    )
    execution = _execution_with_jev("jev-approval-1")

    assert (
        await runner_lifecycle.query_waiting_for_approval(
            SimpleNamespace(agent_id="agent-a"),
            _request(),
            execution,
        )
        is True
    )
    assert calls == []


@pytest.mark.asyncio
async def test_query_waiting_for_approval_is_conservative_on_lookup_error(
    monkeypatch,
):
    async def handler(_request_id):
        raise RuntimeError("approval store unavailable")

    _install(monkeypatch, handler)

    assert (
        await runner_lifecycle.query_waiting_for_approval(
            SimpleNamespace(agent_id="agent-a"),
            _request(),
            _execution_with_jev("jev-approval-1"),
        )
        is True
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("command", "expected_status"),
    [("/approve", "approved"), ("/deny", "denied")],
)
async def test_query_waiting_for_approval_tracks_real_user_input_lifecycle(
    monkeypatch,
    command,
    expected_status,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = _fresh_service(monkeypatch)
    _mock_jev_approval(monkeypatch)
    runner = _runner(monkeypatch)
    config = _source_config()
    state = {"turn_states": {"turn-1": _app_turn("turn-1", "risky input")}}
    execution = _SessionExecution(state)
    request = _request(msgid="turn-1")

    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        with bind_source_system_config(config):
            outcome, response = await jev_user_input.run_user_input_check(
                owner=runner,
                request=request,
                query="risky input",
                session_execution=execution,
                source_config=config,
            )
        assert outcome == "approval"
        request_id = response.metadata["approval_action"]["requestId"]
        assert (
            state["turn_states"]["turn-1"]["jev"]["status"]
            == "pending_approval"
        )
        assert (
            await runner_lifecycle.query_waiting_for_approval(
                runner,
                request,
                execution,
            )
            is True
        )
        assert (
            await service.get_request(request_id, user_id="user-a")
        ).status == "pending"

        with bind_source_system_config(config):
            preflight = await runner._prepare_query_preflight(
                session_id="session-a",
                user_id="user-a",
                query=f"{command} {request_id}",
                request=_request(msgid="turn-2"),
                session_execution=execution,
            )
        assert preflight.approval_consumed is True
        assert (
            await service.get_request(request_id, user_id="user-a")
        ).status == expected_status
        if command == "/approve":
            assert preflight.response is None
            assert preflight.resume_query == "risky input"
            assert preflight.resume_msgs is not None
            assert len(preflight.resume_msgs) == 1
            resumed = preflight.resume_msgs[0]
            assert resumed.id == "turn-1"
            assert resumed.get_text_content() == "risky input"
            resumed_metadata = getattr(resumed, "metadata", None) or {}
            assert "jev_status" not in resumed_metadata
            assert "jev_approval_request_id" not in resumed_metadata
            assert (
                state["turn_states"]["turn-1"]["jev"]["status"] == "approved"
            )
        else:
            assert preflight.response is not None
            assert (
                preflight.response.metadata["jev_user_input_status"]
                == "denied_approval"
            )
            assert (
                state["turn_states"]["turn-1"]["jev"]["status"]
                == "denied_approval"
            )
        assert (
            await runner_lifecycle.query_waiting_for_approval(
                runner,
                request,
                execution,
            )
            is False
        )


@pytest.mark.asyncio
async def test_query_waiting_for_approval_clears_after_new_turn_supersedes(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = _fresh_service(monkeypatch)
    _mock_jev_approval(monkeypatch)
    runner = _runner(monkeypatch)
    config = _source_config()
    state = {"turn_states": {"turn-1": _app_turn("turn-1", "old pending")}}
    execution = _SessionExecution(state)
    request = _request(msgid="turn-1")

    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        with bind_source_system_config(config):
            outcome, response = await jev_user_input.run_user_input_check(
                owner=runner,
                request=request,
                query="old pending",
                session_execution=execution,
                source_config=config,
            )
        assert outcome == "approval"
        request_id = response.metadata["approval_action"]["requestId"]
        assert (
            await runner_lifecycle.query_waiting_for_approval(
                runner,
                request,
                execution,
            )
            is True
        )

        state["turn_states"]["turn-2"] = _app_turn("turn-2", "new turn")
        cancelled = await jev_user_input.cancel_stale_jev_approvals(
            _request(msgid="turn-2"),
            "new turn",
            session_execution=execution,
        )
        assert [item.request_id for item in cancelled] == [request_id]
        assert (await service.get_request(request_id)).status == "superseded"
        assert state["turn_states"]["turn-1"]["jev"]["status"] == "cancelled"
        assert (
            await runner_lifecycle.query_waiting_for_approval(
                runner,
                request,
                execution,
            )
            is False
        )

        # Even if a stale state still marks the turn pending, the approval
        # service's superseded status must end the wait.
        stale_execution = SimpleNamespace(
            state={
                "turn_states": {
                    "turn-1": {
                        "chat_id": "chat-a",
                        "jev": {
                            "status": "pending_approval",
                            "request_id": request_id,
                        },
                    },
                },
            },
        )
        assert (
            await runner_lifecycle.query_waiting_for_approval(
                runner,
                request,
                stale_execution,
            )
            is False
        )
