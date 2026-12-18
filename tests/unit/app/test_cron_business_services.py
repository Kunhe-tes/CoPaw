# -*- coding: utf-8 -*-
"""运行服务不借用旧管理器，也不把调度管理重新搬回 SWE。"""

from datetime import datetime, timezone
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from swe.config.context import encode_scope_id


class RuntimeWorkspace:
    def __init__(self, path):
        self.workspace_dir = path
        self.agent_id = "research"
        self.tenant_id = encode_scope_id("alice", "bank")
        self.runner = SimpleNamespace(workspace_dir=path)
        self.channel_manager = SimpleNamespace(send_text=AsyncMock())
        self._source_system_config_service = None
        self._continuous_governance_service = None

    @property
    def cron_manager(self):
        raise AssertionError("business execution must not access CronManager")


@pytest.mark.asyncio
async def test_independent_notification_preserves_channel_identity_and_link(
    tmp_path,
    monkeypatch,
):
    from swe.app.crons.notification_sender import CronNotificationSender
    from tests.unit.app.test_managed_cron_notifications import _spec

    workspace = RuntimeWorkspace(tmp_path)
    sender = CronNotificationSender.from_workspace(workspace)
    monkeypatch.setattr(
        sender,
        "_get_zhaohu_push_config",
        lambda: SimpleNamespace(
            session_end_push_link_prefix="https://example.test/chat",
            session_end_push_link_id_type="session_id",
        ),
    )
    await sender.send_task_success_notification("job-1", job=_spec())
    payload = workspace.channel_manager.send_text.await_args.kwargs
    assert payload["channel"] == "zhaohu"
    assert payload["user_id"] == "alice"
    assert payload["session_id"] == "cron-task:job-1"
    assert (
        payload["meta"]["link_url"]
        == "https://example.test/chat?sessionId=cron-task:job-1"
    )
    assert "执行时的名称" in payload["text"]
    assert not (tmp_path / "jobs.json").exists()


@pytest.mark.asyncio
async def test_system_actions_run_heartbeat_without_old_manager(
    tmp_path,
    monkeypatch,
):
    from swe.app.crons.system_actions import SystemBusinessActions
    from swe.app.crons import heartbeat

    workspace = RuntimeWorkspace(tmp_path)
    execute = AsyncMock()
    monkeypatch.setattr(heartbeat, "run_heartbeat_once", execute)
    manager = SimpleNamespace(get_agent=AsyncMock(return_value=workspace))
    action = await SystemBusinessActions(
        SimpleNamespace(state=SimpleNamespace(multi_agent_manager=manager)),
    ).prepare(
        {
            "scope_kind": "agent",
            "task_type": "heartbeat",
            "tenant_id": "alice",
            "source_id": "bank",
            "agent_id": "research",
        },
    )
    await action()
    payload = execute.await_args.kwargs
    assert payload["runner"] is workspace.runner
    assert payload["agent_id"] == "research"
    assert payload["managed_execution"] is True
    assert payload["tenant_id"] == encode_scope_id("alice", "bank")
    assert not (tmp_path / "jobs.json").exists()


@pytest.mark.asyncio
async def test_dream_runs_real_business_without_legacy_manager(tmp_path):
    from swe.app.crons.system_actions import SystemBusinessActions

    workspace = RuntimeWorkspace(tmp_path)
    dream = AsyncMock()
    workspace.runner.memory_manager = SimpleNamespace(dream_memory=dream)
    action = await SystemBusinessActions(
        SimpleNamespace(
            state=SimpleNamespace(
                multi_agent_manager=SimpleNamespace(
                    get_agent=AsyncMock(return_value=workspace),
                ),
            ),
        ),
    ).prepare(
        {
            "scope_kind": "agent",
            "task_type": "dream",
            "tenant_id": "alice",
            "source_id": "bank",
            "agent_id": "research",
        },
    )
    await action()
    dream.assert_awaited_once_with(
        tenant_id=encode_scope_id("alice", "bank"),
        trigger="cron",
    )
    assert not (tmp_path / "jobs.json").exists()


def test_shared_pruning_preserves_unrelated_session_data():
    from swe.app.crons.session_cleanup import _prune_task_session_state

    state = {
        "custom": {"value": 1},
        "task_messages": [
            {"timestamp": "2026-01-01T00:00:00Z", "content": "old"},
        ],
    }
    snapshot = _prune_task_session_state(
        state,
        datetime(2026, 10, 1, tzinfo=timezone.utc),
    )
    assert snapshot.state["custom"] == {"value": 1}
    assert snapshot.state["task_messages"] == []
    assert len(state["task_messages"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["heartbeat", "dream"])
async def test_configuration_save_submits_refresh_without_old_manager(
    tmp_path,
    monkeypatch,
    kind,
):
    from swe.app.crons import system_bridge
    from swe.app.routers import config, agent
    from swe.config import AgentsRunningConfig
    from swe.app import agent_context
    import importlib

    workspace = RuntimeWorkspace(tmp_path)
    saved = []

    async def submit(*args):
        assert saved == [True]
        assert args == ("alice", "bank", "research", kind)
        return {"submission_status": "accepted"}

    monkeypatch.setattr(system_bridge, "submit_agent_refresh", submit)
    context_owner = agent_context if kind == "heartbeat" else agent
    save_owner = (
        importlib.import_module("swe.config.config")
        if kind == "heartbeat"
        else agent
    )

    @asynccontextmanager
    async def update_scope(_request):
        yield workspace, SimpleNamespace()

    monkeypatch.setattr(
        context_owner,
        "agent_config_update_scope",
        update_scope,
    )
    monkeypatch.setattr(
        save_owner,
        "save_agent_config",
        lambda *a, **k: saved.append(True),
    )
    if kind == "heartbeat":
        result = await config.put_heartbeat(
            SimpleNamespace(),
            config.HeartbeatBody(),
        )
        sync = result["scheduler_sync"]
    else:
        monkeypatch.setattr(
            agent,
            "schedule_agent_reload",
            lambda *a, **k: None,
        )
        result = await agent.put_agents_running_config(
            AgentsRunningConfig(),
            SimpleNamespace(),
        )
        sync = result.scheduler_sync
    assert sync["submission_status"] == "accepted"


@pytest.mark.asyncio
async def test_workspace_refresh_hook_is_independent_and_best_effort(
    tmp_path,
    monkeypatch,
):
    from swe.app.workspace.service_factories import refresh_system_cron
    from swe.app.crons import system_bridge

    workspace = RuntimeWorkspace(tmp_path)
    submit = AsyncMock(return_value={"submission_status": "accepted"})
    monkeypatch.setattr(system_bridge, "submit_workspace_refresh", submit)
    await refresh_system_cron(workspace, None)
    submit.assert_awaited_once_with(workspace, None)
    submit.side_effect = RuntimeError("platform unavailable")
    await refresh_system_cron(workspace, None)
