# -*- coding: utf-8 -*-
"""Jev query-preflight fail-closed and approval-continuation regression tests."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from agentscope.message import Msg

from swe.agents.hook_runtime.models import (
    HookConfig,
    HookDecision,
    HookSessionOverlay,
    MergedHookResult,
)
from swe.app.approvals.service import ApprovalService
from swe.app.jev import user_input as jev_user_input
from swe.app.runner.runner import AgentRunner
from swe.app.source_system_config.models import (
    EffectiveSourceSystemConfig,
    SourceSystemConfig,
)
from swe.app.source_system_config.runtime import (
    bind_source_system_config,
    reset_current_source_system_config,
    set_current_source_system_config,
)
from swe.app.source_system_config.service import (
    SourceSystemConfigDataInvalid,
    SourceSystemConfigUnavailable,
)
from swe.config.context import tenant_context
from swe.security.jev import JevAction, JevAssessment, JevStage
from swe.security.tool_guard.models import (
    TOOL_GUARD_DENIED_MARK,
    ToolGuardResult,
)


class _SessionExecution:
    def __init__(self, state):
        self.state = state
        self.commits = 0

    async def commit_state(self, state):
        self.commits += 1
        self.state = state
        return state


def _source_config(*, input_enabled=True, shell_enabled=False):
    config = SourceSystemConfig.model_validate(
        {
            "feature_switches": {
                "jev_user_input_check_enabled": input_enabled,
                "jev_shell_check_enabled": shell_enabled,
            },
        },
    )
    return EffectiveSourceSystemConfig(
        source_id="source-a",
        config=config,
    )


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


def app_turn(turn_id, text, *, role="user", chat_id="chat-1", metadata=None):
    return {
        "status": "completed",
        "chat_id": chat_id,
        "message": {
            "id": turn_id,
            "name": "user",
            "role": role,
            "content": text,
            "metadata": metadata or {},
        },
        "created_at": "2026-12-16T00:00:00Z",
    }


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


def _fresh_service(monkeypatch):
    service = ApprovalService()
    monkeypatch.setattr(
        "swe.app.approvals.service._approval_service",
        service,
    )
    return service


def _mock_jev(monkeypatch, handler):
    async def fake_evaluate(self, stage, state):
        return handler(stage, state)

    monkeypatch.setattr(
        "swe.security.jev.client.JevClient.evaluate",
        fake_evaluate,
    )


class _FailingConfigService:
    def __init__(self, exc):
        self.exc = exc
        self.calls = []

    async def resolve_config(self, source_id):
        self.calls.append(source_id)
        raise self.exc


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc_cls",
    [SourceSystemConfigUnavailable, SourceSystemConfigDataInvalid],
)
async def test_resolve_source_config_logs_and_reraises(
    monkeypatch,
    exc_cls,
):
    failing = _FailingConfigService(exc_cls("boom"))
    owner = SimpleNamespace(
        _workspace=SimpleNamespace(
            _source_system_config_service=failing,
        ),
    )
    errors = Mock()
    monkeypatch.setattr(jev_user_input.logger, "error", errors)
    token = set_current_source_system_config(None)
    try:
        with pytest.raises(exc_cls):
            await jev_user_input.resolve_source_config(owner, _request())
    finally:
        reset_current_source_system_config(token)
    assert failing.calls == ["source-a"]
    errors.assert_called_once()
    args, kwargs = errors.call_args
    assert "source-a" in args
    assert kwargs.get("exc_info") is True


@pytest.mark.asyncio
async def test_resolve_source_config_requires_service_when_jev_configured(
    monkeypatch,
):
    owner = SimpleNamespace(_workspace=SimpleNamespace())
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    token = set_current_source_system_config(None)
    try:
        with pytest.raises(SourceSystemConfigUnavailable):
            await jev_user_input.resolve_source_config(owner, _request())
    finally:
        reset_current_source_system_config(token)

    monkeypatch.delenv("SWE_JEV_URL", raising=False)
    token = set_current_source_system_config(None)
    try:
        result = await jev_user_input.resolve_source_config(owner, _request())
    finally:
        reset_current_source_system_config(token)
    assert result is None


@pytest.mark.asyncio
async def test_resolve_source_config_fails_closed_without_workspace(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    token = set_current_source_system_config(None)
    try:
        with pytest.raises(SourceSystemConfigUnavailable) as exc_info:
            await jev_user_input.resolve_source_config(
                SimpleNamespace(_workspace=None),
                _request(),
            )
    finally:
        reset_current_source_system_config(token)
    assert "workspace" in str(exc_info.value).lower()

    monkeypatch.delenv("SWE_JEV_URL", raising=False)
    token = set_current_source_system_config(None)
    try:
        result = await jev_user_input.resolve_source_config(
            SimpleNamespace(_workspace=None),
            _request(),
        )
    finally:
        reset_current_source_system_config(token)
    assert result is None


@pytest.mark.asyncio
async def test_resolve_source_config_fails_closed_without_source_id(
    monkeypatch,
):
    request = _request()
    request.source_id = None
    request.channel_meta = {
        key: value
        for key, value in request.channel_meta.items()
        if key != "source_id"
    }
    recording = _FailingConfigService(
        AssertionError("resolve_config must not be called without source id"),
    )
    owner = SimpleNamespace(
        _workspace=SimpleNamespace(
            _source_system_config_service=recording,
        ),
    )
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    token = set_current_source_system_config(None)
    try:
        with pytest.raises(SourceSystemConfigUnavailable) as exc_info:
            await jev_user_input.resolve_source_config(
                owner,
                request,
            )
    finally:
        reset_current_source_system_config(token)
    assert "source id unavailable" in str(exc_info.value).lower()
    assert recording.calls == []

    monkeypatch.delenv("SWE_JEV_URL", raising=False)
    token = set_current_source_system_config(None)
    try:
        result = await jev_user_input.resolve_source_config(
            owner,
            request,
        )
    finally:
        reset_current_source_system_config(token)
    assert result is None
    assert recording.calls == []


@pytest.mark.asyncio
async def test_preflight_fails_closed_when_workspace_missing(monkeypatch):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    _fresh_service(monkeypatch)
    runner = _runner(monkeypatch)
    monkeypatch.setattr(runner, "_workspace", None)
    execution = _SessionExecution(
        {"turn_states": {"turn-1": app_turn("turn-1", "run it")}},
    )
    token = set_current_source_system_config(None)
    try:
        preflight = await runner._prepare_query_preflight(
            session_id="session-1",
            user_id="user-1",
            query="run it",
            request=_request(),
            session_execution=execution,
        )
    finally:
        reset_current_source_system_config(token)
    assert preflight.response is not None
    assert preflight.response.metadata == {"jev_config_unavailable": True}
    assert preflight.cleanup_denied_memory is False


@pytest.mark.asyncio
async def test_preflight_fails_closed_when_source_config_unavailable(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = _fresh_service(monkeypatch)
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await service.create_pending(
            session_id="session-1",
            user_id="user-1",
            channel="console",
            tool_name="execute_shell_command",
            result=ToolGuardResult(
                tool_name="execute_shell_command",
                params={},
            ),
            extra={
                "approval_kind": "jev_shell",
                "tool_call": {
                    "id": "call-1",
                    "name": "execute_shell_command",
                    "input": {"command": "echo hi"},
                },
                "chat_id": "chat-1",
                "msgid": "turn-1",
                "user_input": "run it",
                "current_turn_id": "turn-1",
            },
        )

    async def fail_evaluate(self, stage, state):
        raise AssertionError(
            "Jev must not be called when source config resolution fails",
        )

    monkeypatch.setattr(
        "swe.security.jev.client.JevClient.evaluate",
        fail_evaluate,
    )
    runner = _runner(monkeypatch)
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    execution = _SessionExecution(
        {"turn_states": {"turn-1": app_turn("turn-1", "run it")}},
    )
    token = set_current_source_system_config(None)
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        try:
            preflight = await runner._prepare_query_preflight(
                session_id="session-1",
                user_id="user-1",
                query="run it",
                request=_request(msgid="turn-2"),
                session_execution=execution,
            )
        finally:
            reset_current_source_system_config(token)

    assert failing.calls == ["source-a"]
    assert preflight.response is not None
    assert preflight.response.metadata == {"jev_config_unavailable": True}
    text = preflight.response.get_text_content()
    assert "无法读取当前 Source 的安全配置" in text
    assert "未执行" in text
    assert preflight.cleanup_denied_memory is False
    assert preflight.resume_msgs is None
    assert preflight.approved_tool_call is None
    assert preflight.approval_consumed is False
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        record = await service.get_request(pending.request_id)
    assert record is not None
    assert record.status == "superseded"


@pytest.mark.asyncio
@pytest.mark.parametrize("approval_kind", ["jev_user_input", "jev_shell"])
async def test_config_failure_new_turn_supersedes_pending_approval(
    monkeypatch,
    approval_kind,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = _fresh_service(monkeypatch)
    extra = {
        "approval_kind": approval_kind,
        "chat_id": "chat-1",
        "msgid": "turn-1",
        "user_input": "risky input",
        "current_turn_id": "turn-1",
    }
    if approval_kind == "jev_shell":
        extra["tool_call"] = {
            "id": "call-1",
            "name": "execute_shell_command",
            "input": {"command": "echo hi"},
        }
    else:
        extra["user_message"] = {
            "id": "turn-1",
            "name": "user",
            "role": "user",
            "content": "risky input",
        }
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await service.create_pending(
            session_id="session-1",
            user_id="user-1",
            channel="console",
            tool_name="execute_shell_command",
            result=ToolGuardResult(
                tool_name="execute_shell_command",
                params={},
            ),
            extra=extra,
        )
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    runner = _runner(monkeypatch)
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    state = {"turn_states": {"turn-1": app_turn("turn-1", "risky input")}}
    execution = _SessionExecution(state)
    token = set_current_source_system_config(None)
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        try:
            preflight = await runner._prepare_query_preflight(
                session_id="session-1",
                user_id="user-1",
                query="run it",
                request=_request(msgid="turn-2"),
                session_execution=execution,
            )
        finally:
            reset_current_source_system_config(token)

    assert preflight.response is not None
    assert preflight.response.metadata == {"jev_config_unavailable": True}
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        record = await service.get_request(pending.request_id)
    assert record is not None
    assert record.status == "superseded"
    assert execution.commits == 1
    if approval_kind == "jev_user_input":
        assert (
            execution.state["turn_states"]["turn-1"]["message"]["metadata"][
                "jev_status"
            ]
            == "cancelled"
        )


def _shell_tool_use(call_id, command):
    return {
        "type": "tool_use",
        "id": call_id,
        "name": "execute_shell_command",
        "input": {"command": command},
    }


def _shell_pending_artifact(call_id):
    return Msg(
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


def _shell_waiting_card(request_id):
    return Msg(
        "Friday",
        "waiting",
        "assistant",
        metadata={
            "approval_action": {
                "requestId": request_id,
                "toolName": "execute_shell_command",
            },
        },
    )


def _tool_result_blocks(entry):
    payload = entry[0]
    content = payload.get("content")
    if not isinstance(content, list):
        return []
    return [
        block
        for block in content
        if isinstance(block, dict) and block.get("type") == "tool_result"
    ]


def _find_memory_artifact(entries, call_id, error_type):
    for entry in entries:
        for block in _tool_result_blocks(entry):
            if block.get("id") != call_id:
                continue
            output = block.get("output")
            if (
                isinstance(output, dict)
                and output.get("error_type") == error_type
            ):
                return entry
    return None


def _find_memory_card(entries, request_id):
    for entry in entries:
        metadata = entry[0].get("metadata")
        if not isinstance(metadata, dict):
            continue
        action = metadata.get("approval_action")
        if isinstance(action, dict) and action.get("requestId") == request_id:
            return entry
    return None


@pytest.mark.asyncio
async def test_config_failure_shell_cancellation_cleans_memory_and_commits(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = _fresh_service(monkeypatch)
    tool_call = {
        "id": "call-1",
        "name": "execute_shell_command",
        "input": {"command": "rm -rf build"},
    }
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await service.create_pending(
            session_id="session-1",
            user_id="user-1",
            channel="console",
            tool_name="execute_shell_command",
            result=ToolGuardResult(
                tool_name="execute_shell_command",
                params={},
            ),
            extra={
                "approval_kind": "jev_shell",
                "tool_call": tool_call,
                "chat_id": "chat-1",
                "msgid": "turn-1",
                "user_input": "run the build",
                "current_turn_id": "turn-1",
            },
        )

    shared_source = Msg(
        "Friday",
        [
            _shell_tool_use("call-1", "rm -rf build"),
            _shell_tool_use("call-2", "rm -rf other"),
        ],
        "assistant",
    )
    current_artifact = _shell_pending_artifact("call-1")
    current_card = _shell_waiting_card(pending.request_id)
    sibling_artifact = _shell_pending_artifact("call-2")
    sibling_card = _shell_waiting_card("approval-sibling")
    state = {
        "turn_states": {"turn-1": app_turn("turn-1", "run the build")},
        "agent": {
            "memory": {
                "content": [
                    [shared_source.to_dict(), [TOOL_GUARD_DENIED_MARK]],
                    [current_artifact.to_dict(), [TOOL_GUARD_DENIED_MARK]],
                    [current_card.to_dict(), []],
                    [sibling_artifact.to_dict(), [TOOL_GUARD_DENIED_MARK]],
                    [sibling_card.to_dict(), []],
                ],
            },
        },
    }
    execution = _SessionExecution(state)
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    runner = _runner(monkeypatch)
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    token = set_current_source_system_config(None)
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        try:
            preflight = await runner._prepare_query_preflight(
                session_id="session-1",
                user_id="user-1",
                query="run it",
                request=_request(msgid="turn-2"),
                session_execution=execution,
            )
        finally:
            reset_current_source_system_config(token)

    assert preflight.response is not None
    assert preflight.response.metadata == {"jev_config_unavailable": True}
    assert execution.commits == 1
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        record = await service.get_request(pending.request_id)
    assert record is not None
    assert record.status == "superseded"

    entries = execution.state["agent"]["memory"]["content"]
    assert (
        _find_memory_artifact(entries, "call-1", "approval_required") is None
    )
    assert _find_memory_card(entries, pending.request_id) is None
    rejection_entry = _find_memory_artifact(
        entries,
        "call-1",
        "approval_rejected",
    )
    assert rejection_entry is not None
    assert rejection_entry[1] == []
    rejection_block = next(
        block
        for block in _tool_result_blocks(rejection_entry)
        if block.get("id") == "call-1"
    )
    rejection_output = rejection_block["output"]
    assert rejection_output["error_type"] == "approval_rejected"
    assert "Shell 调用审批已取消" in (rejection_output["content"][0]["text"])
    assert rejection_block.get("_swe_tool_governance") == "rejected"

    sibling_entry = _find_memory_artifact(
        entries,
        "call-2",
        "approval_required",
    )
    assert sibling_entry is not None
    assert TOOL_GUARD_DENIED_MARK in sibling_entry[1]
    sibling_card_entry = _find_memory_card(entries, "approval-sibling")
    assert sibling_card_entry is not None

    shared_entry = next(
        entry
        for entry in entries
        if entry[0].get("role") == "assistant"
        and any(
            isinstance(block, dict)
            and block.get("type") == "tool_use"
            and block.get("id") == "call-1"
            for block in (entry[0].get("content") or [])
        )
    )
    assert TOOL_GUARD_DENIED_MARK in shared_entry[1]


@pytest.mark.asyncio
async def test_deny_command_with_config_failure_still_denies_jev_approval(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = _fresh_service(monkeypatch)
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await service.create_pending(
            session_id="session-1",
            user_id="user-1",
            channel="console",
            tool_name="用户输入检查",
            result=ToolGuardResult(tool_name="用户输入检查", params={}),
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
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    runner = _runner(monkeypatch)
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    state = {"turn_states": {"turn-1": app_turn("turn-1", "risky input")}}
    execution = _SessionExecution(state)
    token = set_current_source_system_config(None)
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        try:
            preflight = await runner._prepare_query_preflight(
                session_id="session-1",
                user_id="user-1",
                query=f"/deny {pending.request_id}",
                request=_request(msgid="turn-deny"),
                session_execution=execution,
            )
        finally:
            reset_current_source_system_config(token)

    assert preflight.response is not None
    assert (
        preflight.response.metadata.get("jev_config_unavailable") is not True
    )
    assert preflight.response.metadata.get("jev_user_input_status") == (
        "denied_approval"
    )
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        record = await service.get_request(pending.request_id)
    assert record is not None
    assert record.status == "denied"


@pytest.mark.asyncio
async def test_slash_command_with_config_failure_is_not_blocked(monkeypatch):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    _fresh_service(monkeypatch)
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    runner = _runner(monkeypatch)
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    execution = _SessionExecution(
        {"turn_states": {"turn-1": app_turn("turn-1", "run it")}},
    )
    token = set_current_source_system_config(None)
    try:
        preflight = await runner._prepare_query_preflight(
            session_id="session-1",
            user_id="user-1",
            query="/history",
            request=_request(msgid="turn-history"),
            session_execution=execution,
        )
    finally:
        reset_current_source_system_config(token)

    assert preflight.response is None
    assert failing.calls == ["source-a"]


@pytest.mark.asyncio
async def test_tool_guard_deny_with_config_failure_still_denies(monkeypatch):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = _fresh_service(monkeypatch)
    runner = _runner(monkeypatch)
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
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await service.create_pending(
            session_id="session-1",
            user_id="user-1",
            channel="console",
            tool_name="execute_shell_command",
            result=ToolGuardResult(
                tool_name="execute_shell_command",
                params={},
            ),
            extra={
                "chat_id": "chat-1",
                "msgid": "turn-1",
                "tool_call": {
                    "id": "call-1",
                    "name": "execute_shell_command",
                    "input": {"command": "ls"},
                },
            },
        )
    execution = _SessionExecution(
        {"turn_states": {"turn-1": app_turn("turn-1", "run it")}},
    )
    token = set_current_source_system_config(None)
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        try:
            preflight = await runner._prepare_query_preflight(
                session_id="session-1",
                user_id="user-1",
                query=f"/deny {pending.request_id}",
                request=_request(msgid="turn-deny"),
                session_execution=execution,
            )
        finally:
            reset_current_source_system_config(token)

    assert preflight.response is not None
    assert (
        preflight.response.metadata.get("jev_config_unavailable") is not True
    )
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        record = await service.get_request(pending.request_id)
    assert record is not None
    assert record.status == "denied"


@pytest.mark.asyncio
async def test_approval_continuation_skips_prompt_hook_block(monkeypatch):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = _fresh_service(monkeypatch)
    _mock_jev(
        monkeypatch,
        lambda _stage, _s: JevAssessment(
            stage=JevStage.USER_INPUT,
            action=JevAction.APPROVAL,
            reason_codes=("tool_abuse",),
        ),
    )
    state = {"turn_states": {"turn-1": app_turn("turn-1", "risky input")}}
    execution = _SessionExecution(state)
    runner = _runner(monkeypatch)
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        with bind_source_system_config(_source_config()):
            outcome, response = await jev_user_input.run_user_input_check(
                owner=runner,
                request=_request(),
                query="risky input",
                session_execution=execution,
                source_config=_source_config(),
            )
        assert outcome == "approval"
        request_id = response.metadata["approval_action"]["requestId"]

        hook_emitter = AsyncMock(
            return_value=MergedHookResult(
                decision=HookDecision.BLOCK,
                reason="blocked",
            ),
        )
        monkeypatch.setattr(
            runner,
            "_query_preflight_hooks_enabled",
            lambda *args, **kwargs: True,
        )
        monkeypatch.setattr(
            runner,
            "_emit_query_user_prompt_submit_hook",
            hook_emitter,
        )

        with bind_source_system_config(_source_config()):
            preflight = await runner._prepare_query_preflight(
                session_id="session-1",
                user_id="user-1",
                query=f"/approve {request_id}",
                request=_request(msgid="turn-approve"),
                session_execution=execution,
            )
        assert preflight.response is None
        assert preflight.resume_msgs is not None
        assert preflight.resume_msgs[0].id == "turn-1"
        assert preflight.resume_query == "risky input"
        assert preflight.jev_context is not None
        assert preflight.approval_consumed is True
        assert preflight.agent_config is not None
        assert preflight.tenant_hooks is not None
        assert preflight.hook_overlay is not None
        assert hook_emitter.await_count == 0
        assert (await service.get_request(request_id)).status == "approved"
        assert (
            execution.state["turn_states"]["turn-1"]["message"]["metadata"][
                "jev_status"
            ]
            == "approved"
        )

        # Normal commands are still blockable by the prompt hook.
        blocked = await runner._prepare_query_preflight(
            session_id="session-1",
            user_id="user-1",
            query="/history",
            request=_request(msgid="turn-history"),
            session_execution=execution,
        )
        assert blocked.response is not None
        assert hook_emitter.await_count == 1


@pytest.mark.asyncio
async def test_shell_approval_continuation_skips_prompt_hook_block(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = _fresh_service(monkeypatch)
    tool_call = {
        "id": "call-1",
        "name": "execute_shell_command",
        "input": {"command": "rm -rf build"},
    }
    runner = _runner(monkeypatch)
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await service.create_pending(
            session_id="session-1",
            user_id="user-1",
            channel="console",
            tool_name="execute_shell_command",
            result=ToolGuardResult(
                tool_name="execute_shell_command",
                params={},
            ),
            extra={
                "approval_kind": "jev_shell",
                "tool_call": tool_call,
                "chat_id": "chat-1",
                "msgid": "turn-1",
                "user_input": "run the build",
                "current_turn_id": "turn-1",
            },
        )
        state = {
            "turn_states": {
                "turn-1": app_turn("turn-1", "run the build"),
            },
        }
        execution = _SessionExecution(state)
        hook_emitter = AsyncMock(
            return_value=MergedHookResult(
                decision=HookDecision.BLOCK,
                reason="blocked",
            ),
        )
        monkeypatch.setattr(
            runner,
            "_query_preflight_hooks_enabled",
            lambda *args, **kwargs: True,
        )
        monkeypatch.setattr(
            runner,
            "_emit_query_user_prompt_submit_hook",
            hook_emitter,
        )
        with bind_source_system_config(_source_config()):
            preflight = await runner._prepare_query_preflight(
                session_id="session-1",
                user_id="user-1",
                query=f"/approve {pending.request_id}",
                request=_request(msgid="turn-approve"),
                session_execution=execution,
            )
        assert preflight.response is None
        assert preflight.approved_tool_call is not None
        assert (
            preflight.approved_tool_call["_approval_replay"]["approval_kind"]
            == "jev_shell"
        )
        assert preflight.approval_consumed is True
        assert hook_emitter.await_count == 0
        assert (await service.get_request(pending.request_id)).status == (
            "approved"
        )


@pytest.mark.parametrize(
    ("channel", "meta", "expected"),
    [
        ("console", {"source_id": "source-a"}, True),
        ("zhaohu", {"source_id": "source-a"}, False),
        (
            "zhaohu",
            {"source_id": "source-a", "_console_chat": True},
            True,
        ),
    ],
)
def test_console_jev_gate_uses_server_marker_or_console_channel(
    monkeypatch,
    channel,
    meta,
    expected,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    request = SimpleNamespace(
        channel=channel,
        execution_origin=None,
        channel_meta=meta,
    )
    assert (
        jev_user_input.should_check_user_input(
            request,
            "hello",
            source_config=_source_config(),
        )
        is expected
    )
    assert jev_user_input.is_console_request(request) is expected


def test_console_payload_marks_server_owned_console_entry():
    from swe.app.routers.console import _extract_session_and_payload

    payload = _extract_session_and_payload(
        {
            "channel": "zhaohu",
            "user_id": "user-1",
            "session_id": "session-1",
            "input": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": "hello"}],
                },
            ],
        },
    )
    assert payload["meta"]["_console_chat"] is True
    assert payload["channel_id"] == "zhaohu"


def test_shell_jev_gate_accepts_console_marker_for_spoofed_channel(
    monkeypatch,
):
    from swe.app.jev import shell as jev_shell

    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")

    base = {
        "agent_role": "main",
        "jev_context": {"shell_check_enabled": True},
    }
    assert not jev_shell.should_check_shell(
        {**base, "channel": "zhaohu"},
    )
    assert jev_shell.should_check_shell(
        {**base, "channel": "zhaohu", "_console_chat": True},
    )


def test_runner_request_context_carries_console_marker():
    runner = AgentRunner()
    request = SimpleNamespace(
        channel_meta={"source_id": "source-a", "_console_chat": True},
        channel="zhaohu",
        execution_origin=None,
        user_name=None,
        bbk_id=None,
        trace_id=None,
    )
    context = runner._build_query_request_context(
        request=request,
        request_details={"channel": "zhaohu"},
        hook_overlay=HookSessionOverlay(),
    )
    assert context["_console_chat"] is True
    assert context["channel"] == "zhaohu"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"channel": "zhaohu", "channel_meta": {"source_id": "source-a"}},
        {"execution_origin": "scheduled"},
        {"chat_id": "chat-1"},
    ],
)
async def test_non_jev_gate_does_not_fail_closed_on_config_error(
    monkeypatch,
    request_kwargs,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    _fresh_service(monkeypatch)
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    runner = _runner(monkeypatch)
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    execution = _SessionExecution(
        {"turn_states": {"turn-1": app_turn("turn-1", "run it")}},
    )
    base_request = {
        "session_id": "session-1",
        "user_id": "user-1",
        "channel": "console",
        "execution_origin": None,
        "source_id": "source-a",
        "channel_meta": {"source_id": "source-a", "chat_id": "chat-1"},
    }
    base_request.update(request_kwargs)
    if "chat_id" in request_kwargs:
        query = "/approve missing-request"
        base_request.pop("chat_id")
        base_request["channel_meta"] = {
            "source_id": "source-a",
            "chat_id": "chat-1",
        }
    else:
        query = "run it"
    request = SimpleNamespace(**base_request)
    token = set_current_source_system_config(None)
    try:
        preflight = await runner._prepare_query_preflight(
            session_id="session-1",
            user_id="user-1",
            query=query,
            request=request,
            session_execution=execution,
        )
    finally:
        reset_current_source_system_config(token)
    assert preflight.response is None


@pytest.mark.asyncio
async def test_preflight_skips_source_config_when_jev_url_unset(monkeypatch):
    monkeypatch.delenv("SWE_JEV_URL", raising=False)
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    runner = _runner(monkeypatch)
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    execution = _SessionExecution(
        {"turn_states": {"turn-1": app_turn("turn-1", "run it")}},
    )
    token = set_current_source_system_config(None)
    try:
        preflight = await runner._prepare_query_preflight(
            session_id="session-1",
            user_id="user-1",
            query="run it",
            request=_request(),
            session_execution=execution,
        )
    finally:
        reset_current_source_system_config(token)
    assert preflight.response is None
    assert failing.calls == []


def test_wplus_background_console_channel_is_not_console_chat_entry():
    request = SimpleNamespace(
        channel="console",
        execution_origin=None,
        channel_meta={
            "source_id": "source-a",
            "wplus_sop_session_id": "sop-1",
            "wplus_sop_run_id": "run-1",
            "wplus_sop_command": "start",
        },
    )
    assert jev_user_input.is_console_request(request) is False
    assert (
        jev_user_input.should_resolve_source_config_strictly(
            request,
            "internal command",
        )
        is False
    )


@pytest.mark.asyncio
async def test_preflight_config_failure_blocks_approval_like_text_without_pending(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    _fresh_service(monkeypatch)
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    runner = _runner(monkeypatch)
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    execution = _SessionExecution(
        {"turn_states": {"turn-1": app_turn("turn-1", "deny everything")}},
    )
    token = set_current_source_system_config(None)
    try:
        preflight = await runner._prepare_query_preflight(
            session_id="session-1",
            user_id="user-1",
            query="deny everything",
            request=_request(),
            session_execution=execution,
        )
    finally:
        reset_current_source_system_config(token)
    assert preflight.response is not None
    assert preflight.response.metadata == {"jev_config_unavailable": True}


@pytest.mark.asyncio
async def test_preflight_config_failure_does_not_block_blank_query(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    _fresh_service(monkeypatch)
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    runner = _runner(monkeypatch)
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    execution = _SessionExecution(
        {"turn_states": {"turn-1": app_turn("turn-1", "")}},
    )
    token = set_current_source_system_config(None)
    try:
        preflight = await runner._prepare_query_preflight(
            session_id="session-1",
            user_id="user-1",
            query="",
            request=_request(),
            session_execution=execution,
        )
    finally:
        reset_current_source_system_config(token)
    assert preflight.response is None


@pytest.mark.asyncio
async def test_preflight_config_failure_does_not_block_pending_approval_command(
    monkeypatch,
):
    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    service = _fresh_service(monkeypatch)
    failing = _FailingConfigService(
        SourceSystemConfigUnavailable("store offline"),
    )
    runner = _runner(monkeypatch)
    monkeypatch.setattr(
        runner,
        "_workspace",
        SimpleNamespace(_source_system_config_service=failing),
    )
    with tenant_context(tenant_id="tenant-a", source_id="source-a"):
        pending = await service.create_pending(
            session_id="session-1",
            user_id="user-1",
            channel="console",
            tool_name="用户输入检查",
            result=ToolGuardResult(tool_name="用户输入检查", params={}),
            extra={
                "approval_kind": "jev_user_input",
                "chat_id": "chat-1",
                "msgid": "turn-1",
                "user_message": {
                    "id": "turn-1",
                    "name": "user",
                    "role": "user",
                    "content": "run risky",
                },
                "user_input": "run risky",
            },
        )
        execution = _SessionExecution(
            {"turn_states": {"turn-1": app_turn("turn-1", "run risky")}},
        )
        token = set_current_source_system_config(None)
        try:
            preflight = await runner._prepare_query_preflight(
                session_id="session-1",
                user_id="user-1",
                query=f"/approve {pending.request_id}",
                request=_request(msgid="turn-approve"),
                session_execution=execution,
            )
        finally:
            reset_current_source_system_config(token)
    assert preflight.response is None
    assert preflight.resume_query == "run risky"
    assert preflight.approval_consumed is True
    assert preflight.jev_context is not None
    assert preflight.jev_context.get("shell_check_unavailable") is True


def test_shell_gate_fails_closed_when_source_config_unavailable(monkeypatch):
    from swe.app.jev import shell as jev_shell

    monkeypatch.setenv("SWE_JEV_URL", "http://jev.test/evaluate")
    token = set_current_source_system_config(None)
    try:
        assert (
            jev_shell.should_check_shell(
                {
                    "channel": "console",
                    "_console_chat": True,
                    "agent_role": "main",
                    "jev_context": {
                        "shell_check_enabled": False,
                        "shell_check_unavailable": True,
                    },
                },
            )
            is True
        )
    finally:
        reset_current_source_system_config(token)
