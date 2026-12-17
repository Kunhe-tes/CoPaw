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


class _RecordingZhaohuChannel:
    def __init__(self) -> None:
        self.result_calls: list[dict] = []

    async def send_cron_approval_result(self, **kwargs):
        self.result_calls.append(kwargs)
        return (0, "noop")


class _ChannelManager:
    def __init__(self, zhaohu: _RecordingZhaohuChannel) -> None:
        self.zhaohu = zhaohu

    async def get_channel(self, name: str):
        if name == "zhaohu":
            return self.zhaohu
        return None


class _RecordingExpertRegistry:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    async def discard_approval(
        self,
        approval_id: str,
        *,
        keep_token: str | None = None,
    ) -> None:
        self.calls.append((approval_id, keep_token))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("approval_kind", "command", "expected_status"),
    [
        ("jev_user_input", "/approve", "approved"),
        ("jev_user_input", "/deny", "denied"),
        ("jev_shell", "/approve", "approved"),
        ("jev_shell", "/deny", "denied"),
    ],
)
async def test_jev_approval_decision_reaches_zhaohu_result_sender(
    monkeypatch,
    approval_kind,
    command,
    expected_status,
):
    service = _fresh_service(monkeypatch)
    runner = AgentRunner()
    zhaohu = _RecordingZhaohuChannel()
    runner.set_workspace(
        SimpleNamespace(channel_manager=_ChannelManager(zhaohu)),
    )
    request = _request(
        msgid=f"turn-{approval_kind}-{expected_status}",
    )
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await _create_pending(service, approval_kind)
        _, consumed, _ = await runner._resolve_pending_approval(
            "session-1",
            f"{command} {pending.request_id}",
            request=request,
        )
        assert consumed is True
        assert (await service.get_request(pending.request_id)).status == (
            expected_status
        )
    assert len(zhaohu.result_calls) == 1
    call = zhaohu.result_calls[0]
    assert call["request_id"] == pending.request_id
    assert call["session_id"] == "session-1"
    assert call["user_id"] == "user-1"
    assert call["tool_name"] == "execute_shell_command"
    assert call["decision"] == expected_status
    assert call["source_channel"] == "console"


@pytest.mark.asyncio
async def test_discard_pending_expert_main_approval_passes_keep_token(
    monkeypatch,
):
    service = _fresh_service(monkeypatch)
    runner = AgentRunner()
    registry = _RecordingExpertRegistry()
    monkeypatch.setattr(runner, "_expert_main_registry", lambda: registry)
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        expert_pending = await _create_pending(
            service,
            "jev_user_input",
            execution_identity={"kind": "expert_main"},
        )
        non_expert_pending = await _create_pending(
            service,
            "jev_user_input",
            execution_identity={"kind": "expert_subagent"},
        )
        plain_pending = await _create_pending(service, "jev_user_input")

        request = _request(msgid="turn-token")
        request.channel_meta["_expert_main_execution_token"] = "keep-token"
        await runner._discard_pending_expert_main_approval(
            expert_pending,
            request,
        )
        assert registry.calls == [
            (expert_pending.request_id, "keep-token"),
        ]

        await runner._discard_pending_expert_main_approval(
            expert_pending,
            _request(msgid="turn-no-token"),
        )
        assert registry.calls[-1] == (expert_pending.request_id, None)

        await runner._discard_pending_expert_main_approval(
            non_expert_pending,
            request,
        )
        await runner._discard_pending_expert_main_approval(
            plain_pending,
            request,
        )
        assert len(registry.calls) == 2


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
