# -*- coding: utf-8 -*-
from types import SimpleNamespace

import pytest

from swe.observability import runner_lifecycle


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


def _request(chat_id="chat-a", **overrides):
    values = {
        "session_id": "session-a",
        "user_id": "user-a",
        "channel_meta": {"chat_id": chat_id},
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _execution_with_jev(request_id, status="pending_approval", **turn_fields):
    turn = {"jev": {"status": status, "request_id": request_id}}
    turn.update(turn_fields)
    return SimpleNamespace(
        state={"turn_states": {"turn-1": turn}},
    )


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
    request = _request(chat_id="chat-a", chat_id_direct="ignored")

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
