# -*- coding: utf-8 -*-
"""Verify the route sets assembled by each service after Cron cutover."""

from fastapi import FastAPI


def _paths(*routers):
    app = FastAPI()
    for router in routers:
        app.include_router(router, prefix="/api")
    return app.openapi()["paths"]


def test_swe_keeps_shared_routes_without_old_task_management():
    from swe.app.routers import create_agent_scoped_router, router

    paths = _paths(router, create_agent_scoped_router())
    for removed in (
        "/api/cron/jobs",
        "/api/agents/{agentId}/cron/jobs",
        "/api/external/cron/jobs",
        "/api/internal/cron/callback",
        "/api/internal/cron/register-missing-jobs",
        "/api/internal/cron/refresh-external-jobs",
        "/api/internal/cron/managed/migration-snapshot",
        "/api/internal/cron/managed/migration-stop-legacy",
    ):
        assert removed not in paths
    for retained in (
        "/api/cron/workflow-bindings/{skill_id}",
        "/api/agents/{agentId}/cron/workflow-bindings/{skill_id}",
    ):
        assert {"get", "put"} <= paths[retained].keys()
    assert "/api/cron/skill-jobs/legacy" in paths


def test_scheduler_stops_old_callbacks_and_migration_but_keeps_managed_routes():
    from scheduler.app.routers import api_router

    paths = _paths(api_router)
    assert "/api/scheduler/cron/callback" not in paths
    assert "/api/scheduler/cron/execution" not in paths
    assert not any("/scheduler/cron/migrations" in path for path in paths)
    for retained in (
        "/api/scheduler/cron/jobs",
        "/api/scheduler/cron/ordinary/callback",
        "/api/scheduler/cron/batch/callback",
        "/api/scheduler/external/cron/jobs",
        "/api/scheduler/cron/failure-reruns",
    ):
        assert retained in paths


def test_monitor_keeps_compatibility_routes_without_old_execution_entrypoints():
    from monitor.app.routers import api_router

    paths = _paths(api_router)
    for removed in (
        "/api/monitor/cron/dispatch/batches",
        "/api/monitor/cron/dispatch/workers",
        "/api/warmup/swe-crons",
        "/api/monitor/subtasks/executions/rerun-failed",
    ):
        assert removed not in paths
    for retained in (
        "/api/monitor/sync/job",
        "/api/monitor/sync/notifications/claim",
        "/api/monitor/cron/overview",
        "/api/monitor/cron/task-type-report",
        "/api/monitor/cron/managed-dispatch/batches",
        "/api/monitor/external/cron/jobs/{job_id}/latest-execution/subtask-count",
    ):
        assert retained in paths
