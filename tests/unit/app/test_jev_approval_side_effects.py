# -*- coding: utf-8 -*-
"""Side effects of console approval resolution for Jev approval kinds."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from swe.app.approvals.service import ApprovalService
from swe.app.runner.runner import AgentRunner
from swe.config.context import tenant_context
from swe.security.tool_guard.approval import ApprovalDecision
from swe.security.tool_guard.models import ToolGuardResult


def _fresh_service(monkeypatch):
    service = ApprovalService()
    monkeypatch.setattr(
        "swe.app.approvals.service._approval_service",
        service,
    )
    return service


def _runner(monkeypatch):
    runner = AgentRunner()
    monkeypatch.setattr(
        runner,
        "_notify_console_approval_result",
        AsyncMock(),
    )
    monkeypatch.setattr(
        runner,
        "_discard_pending_expert_main_approval",
        AsyncMock(),
    )
    return runner


def _request(*, msgid="turn-1", chat_id="chat-1"):
    return SimpleNamespace(
        session_id="session-1",
        user_id="user-1",
        channel="console",
        execution_origin=None,
        source_id="source-a",
        channel_meta={
            "source_id": "source-a",
            "chat_id": chat_id,
            "msgid": msgid,
            "turn_id": f"turn-id-{msgid}",
        },
    )


async def _create_pending(service, approval_kind, **extra):
    extra_fields = {
        "approval_kind": approval_kind,
        "chat_id": "chat-1",
        "msgid": "turn-1",
        "user_input": "run risky command",
        "current_turn_id": "turn-1",
    }
    if approval_kind == "jev_shell":
        extra_fields["tool_call"] = {
            "id": "call-1",
            "name": "execute_shell_command",
            "input": {"command": "echo hi"},
        }
    else:
        extra_fields["user_message"] = {
            "id": "turn-1",
            "name": "user",
            "role": "user",
            "content": "run risky command",
        }
    extra_fields.update(extra)
    return await service.create_pending(
        session_id="session-1",
        user_id="user-1",
        channel="console",
        tool_name="execute_shell_command",
        result=ToolGuardResult(
            tool_name="execute_shell_command",
            params={},
        ),
        extra=extra_fields,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("approval_kind", ["jev_user_input", "jev_shell"])
async def test_jev_approval_notifies_console_on_approve(
    monkeypatch,
    approval_kind,
):
    service = _fresh_service(monkeypatch)
    runner = _runner(monkeypatch)
    request = _request(msgid="turn-approve")
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await _create_pending(service, approval_kind)
        response, consumed, payload = await runner._resolve_pending_approval(
            "session-1",
            f"/approve {pending.request_id}",
            request=request,
        )
        assert consumed is True
        assert response is None
        assert payload is not None
        assert (await service.get_request(pending.request_id)).status == (
            "approved"
        )
        runner._notify_console_approval_result.assert_awaited_once_with(
            pending,
            ApprovalDecision.APPROVED,
            request,
        )
        runner._discard_pending_expert_main_approval.assert_not_awaited()

        # Duplicate approve after resolution must not notify again.
        duplicate = await runner._resolve_pending_approval(
            "session-1",
            f"/approve {pending.request_id}",
            request=request,
        )
        assert duplicate[1] is True
        assert duplicate[2] is None
        assert runner._notify_console_approval_result.await_count == 1
        assert runner._discard_pending_expert_main_approval.await_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("approval_kind", ["jev_user_input", "jev_shell"])
async def test_jev_approval_deny_discards_and_notifies_console(
    monkeypatch,
    approval_kind,
):
    service = _fresh_service(monkeypatch)
    runner = _runner(monkeypatch)
    request = _request(msgid="turn-deny")
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await _create_pending(service, approval_kind)
        response, consumed, payload = await runner._resolve_pending_approval(
            "session-1",
            f"/deny {pending.request_id}",
            request=request,
        )
        assert consumed is True
        if approval_kind == "jev_user_input":
            assert response is not None
            assert payload is None
        else:
            assert response is None
            assert payload is not None
        assert (await service.get_request(pending.request_id)).status == (
            "denied"
        )
        runner._discard_pending_expert_main_approval.assert_awaited_once_with(
            pending,
            request,
        )
        runner._notify_console_approval_result.assert_awaited_once_with(
            pending,
            ApprovalDecision.DENIED,
            request,
        )


@pytest.mark.asyncio
async def test_jev_deny_discards_expert_main_identity_approval(monkeypatch):
    service = _fresh_service(monkeypatch)
    runner = _runner(monkeypatch)
    request = _request(msgid="turn-deny")
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await _create_pending(
            service,
            "jev_user_input",
            execution_identity={"kind": "expert_main"},
        )
        response, consumed, payload = await runner._resolve_pending_approval(
            "session-1",
            f"/deny {pending.request_id}",
            request=request,
        )
        assert consumed is True
        assert response is not None
        assert payload is None
        runner._discard_pending_expert_main_approval.assert_awaited_once_with(
            pending,
            request,
        )
        runner._notify_console_approval_result.assert_awaited_once_with(
            pending,
            ApprovalDecision.DENIED,
            request,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("approval_kind", ["jev_user_input", "jev_shell"])
async def test_jev_timeout_notifies_console(monkeypatch, approval_kind):
    import time

    service = _fresh_service(monkeypatch)
    runner = _runner(monkeypatch)
    request = _request(msgid="turn-timeout")
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await _create_pending(service, approval_kind)
        pending.created_at = time.time() - 100000
        response, consumed, payload = await runner._resolve_pending_approval(
            "session-1",
            f"/approve {pending.request_id}",
            request=request,
        )
        assert consumed is True
        assert payload is None
        assert response is not None
        assert (await service.get_request(pending.request_id)).status == (
            "timeout"
        )
        runner._notify_console_approval_result.assert_awaited_once_with(
            pending,
            ApprovalDecision.TIMEOUT,
            request,
        )
