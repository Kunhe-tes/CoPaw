# -*- coding: utf-8 -*-
"""Scheduled Run Boundary source system config binding tests."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import AsyncMock, patch

import pytest

from swe.app.crons.models import (
    CronJobRequest,
    CronJobSpec,
    DispatchSpec,
    DispatchTarget,
    JobRuntimeSpec,
    ScheduleSpec,
)
from swe.app.source_system_config.models import (
    EffectiveSourceSystemConfig,
    SourceSystemConfig,
)
from swe.app.workspace.tenant_pool import TenantWorkspacePool
from swe.app.multi_agent_manager import MultiAgentManager


def _build_effective_config(
    source_id: str = "portal",
) -> EffectiveSourceSystemConfig:
    raw_config = SourceSystemConfig.model_validate(
        {"feature_switches": {"scheduled_boundary": True}},
    )
    return EffectiveSourceSystemConfig(
        source_id=source_id,
        config=raw_config.merged_with_defaults(),
        raw_config=raw_config,
        version=1,
    )


def _build_tool_compact_disabled_config(
    source_id: str = "portal",
) -> EffectiveSourceSystemConfig:
    raw_config = SourceSystemConfig.model_validate(
        {"tool_result_compact": {"enabled": False}},
    )
    return EffectiveSourceSystemConfig(
        source_id=source_id,
        config=raw_config.merged_with_defaults(),
        raw_config=raw_config,
        version=1,
    )


def _build_agent_job(
    *,
    source_id: str | None = "portal",
    scope_id: str | None = None,
) -> CronJobSpec:
    return CronJobSpec(
        id="scheduled-job",
        name="scheduled job",
        enabled=True,
        tenant_id="tenant-a",
        source_id=source_id,
        scope_id=scope_id,
        schedule=ScheduleSpec(cron="* * * * *"),
        task_type="agent",
        request=CronJobRequest(
            input=[{"content": [{"type": "text", "text": "ping"}]}],
        ),
        dispatch=DispatchSpec(
            channel="console",
            target=DispatchTarget(user_id="user-a", session_id="session-a"),
            meta={},
        ),
        runtime=JobRuntimeSpec(timeout_seconds=60),
    )


class _RecordingSourceConfigService:
    def __init__(
        self,
        *,
        effective: EffectiveSourceSystemConfig | None = None,
        error: Exception | None = None,
    ) -> None:
        self.effective = effective or _build_effective_config()
        self.error = error
        self.calls: list[str] = []

    async def resolve_config(
        self,
        source_id: str,
        *,
        force_refresh: bool = False,
    ) -> EffectiveSourceSystemConfig:
        del force_refresh
        self.calls.append(source_id)
        if self.error is not None:
            raise self.error
        return self.effective


class _RecordingContinuousGovernanceService:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.archive_calls: list[dict[str, object]] = []
        self.delete_archive_calls: list[dict[str, object]] = []
        self.audit_calls: list[dict[str, object]] = []

    async def upsert_workspace_governance_record_with_health(
        self,
        **kwargs,
    ) -> None:
        self.calls.append(kwargs)

    async def upsert_archive_items(self, **kwargs) -> None:
        self.archive_calls.append(kwargs)

    async def delete_archive_items(self, **kwargs) -> None:
        self.delete_archive_calls.append(kwargs)

    async def upsert_cleanup_audit(self, record) -> None:
        self.audit_calls.append(record)


@pytest.mark.asyncio
async def test_multi_agent_manager_passes_source_config_service_to_workspace(
    tmp_path: Path,
) -> None:
    service = object()
    governance_service = object()
    manager = MultiAgentManager(
        source_system_config_service=service,
        continuous_governance_service=governance_service,
    )
    workspace_dir = tmp_path / "tenant-a" / "workspaces" / "default"

    with patch.object(
        MultiAgentManager,
        "_load_agent_config_for_tenant",
        return_value=SimpleNamespace(
            agents=SimpleNamespace(
                profiles={
                    "default": SimpleNamespace(
                        workspace_dir=str(workspace_dir),
                    ),
                },
            ),
        ),
    ):
        fake_workspace = Mock()
        fake_workspace.start = AsyncMock()
        fake_workspace.set_manager = Mock()
        with patch(
            "swe.app.multi_agent_manager.Workspace",
            return_value=fake_workspace,
        ) as workspace_cls:
            await manager.get_agent("default", tenant_id="tenant-a")

    workspace_cls.assert_called_once_with(
        agent_id="default",
        workspace_dir=str(workspace_dir),
        tenant_id="tenant-a",
        source_system_config_service=service,
        workflow_config_store=None,
        continuous_governance_service=governance_service,
    )


@pytest.mark.asyncio
async def test_tenant_workspace_pool_passes_source_config_service_to_workspace(
    tmp_path: Path,
) -> None:
    service = object()
    governance_service = object()
    pool = TenantWorkspacePool(
        tmp_path / "tenants",
        source_system_config_service=service,
        continuous_governance_service=governance_service,
    )
    fake_workspace = SimpleNamespace()

    with patch(
        "swe.app.workspace.tenant_pool.Workspace",
        return_value=fake_workspace,
    ) as workspace_cls:
        workspace = await pool.get_or_create("tenant-a", "default")

    assert workspace is fake_workspace
    workspace_cls.assert_called_once_with(
        agent_id="default",
        workspace_dir=str(
            tmp_path / "tenants" / "tenant-a" / "workspaces" / "default",
        ),
        tenant_id="tenant-a",
        source_system_config_service=service,
        workflow_config_store=None,
        continuous_governance_service=governance_service,
    )
