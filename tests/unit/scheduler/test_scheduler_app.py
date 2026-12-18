# -*- coding: utf-8 -*-
"""Scheduler service app tests."""

import inspect
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI


def test_scheduler_app_is_separate_service() -> None:
    from scheduler.app._app import app

    assert app.title == "Cron Scheduler"


@pytest.mark.asyncio
async def test_production_service_has_retired_legacy_dispatch(monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from scheduler.app.routers.cron import router
    from scheduler.app.services.cron import scheduling_service

    monkeypatch.setattr(scheduling_service, "_scheduling_service", None)
    app = FastAPI()
    app.include_router(router)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post("/scheduler/cron/callback", json={})
    assert response.status_code == 410
    service = scheduling_service.get_cron_scheduling_service()
    assert await service.dispatch_ready_once() == 0

    legacy_dispatch = AsyncMock(side_effect=AssertionError("old dispatch"))
    capacity_loop = AsyncMock()
    monkeypatch.setattr(service, "_run_dispatch_loop", legacy_dispatch)
    monkeypatch.setattr(service, "_run_capacity_loop", capacity_loop)
    await service.run_loop(stop_event=AsyncMock())
    legacy_dispatch.assert_not_awaited()
    capacity_loop.assert_awaited_once()


@pytest.mark.asyncio
async def test_production_capacity_reads_only_managed_feedback(monkeypatch):
    from datetime import datetime, timedelta, timezone

    from scheduler.app.services.cron import scheduling_service

    monkeypatch.setattr(scheduling_service, "_scheduling_service", None)
    service = scheduling_service.get_cron_scheduling_service()
    scope = dict(source_id="source", provider_id="provider", model_id="model")
    current = {"claimed_count": 1, "running_count": 7}
    managed = MagicMock(
        scopes=AsyncMock(return_value=[scope]),
        summarize=AsyncMock(return_value=current),
    )
    legacy = MagicMock(
        list_dispatch_scopes=AsyncMock(
            side_effect=AssertionError("old agenda"),
        ),
        summarize_recent_completion_feedback=AsyncMock(
            side_effect=AssertionError("old occupancy"),
        ),
    )
    monkeypatch.setattr(service, "_dispatch_store", legacy)
    service.bind_managed_feedback(managed)
    now = datetime.now(timezone.utc)
    selected = await service._capacity_scopes(now)
    assert [item.model_dump() for item in selected] == [scope]
    assert (
        await service._capacity_feedback(
            now - timedelta(seconds=5),
            now,
            selected[0],
        )
        == current
    )


def test_scheduler_package_does_not_reference_other_service_app() -> None:
    scheduler_root = (
        Path(__file__).parents[3] / "scheduler" / "src" / "scheduler"
    )
    offenders = []
    for path in scheduler_root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "".join(["mon", "itor", ".app"]) in text:
            offenders.append(path.relative_to(scheduler_root).as_posix())

    assert offenders == []


@pytest.mark.asyncio
async def test_scheduler_lifespan_does_not_start_loop_when_db_init_fails(
    monkeypatch,
) -> None:
    from scheduler.app import _app as scheduler_app

    fastapi_app = FastAPI()
    init_db = AsyncMock(side_effect=RuntimeError("db offline"))
    close_db = AsyncMock()
    service_factory = MagicMock()

    monkeypatch.setattr(scheduler_app, "DB_HOST", "localhost")
    monkeypatch.setattr(scheduler_app, "init_db_connection", init_db)
    monkeypatch.setattr(scheduler_app, "close_db_connection", close_db)
    monkeypatch.setattr(
        scheduler_app,
        "get_cron_scheduling_service",
        service_factory,
    )

    async with scheduler_app.lifespan(fastapi_app):
        assert not hasattr(fastapi_app.state, "scheduler_task")

    init_db.assert_awaited_once()
    service_factory.assert_not_called()
    close_db.assert_awaited_once()


@pytest.mark.asyncio
async def test_scheduler_lifespan_uses_scheduler_database_config(
    monkeypatch,
) -> None:
    from scheduler.app import _app as scheduler_app

    fastapi_app = FastAPI()
    db_config = object()
    init_db = AsyncMock()
    init_tables = AsyncMock()
    close_db = AsyncMock()

    monkeypatch.setattr(scheduler_app, "DB_HOST", "scheduler-db")
    monkeypatch.setattr(scheduler_app, "DB_INIT_TABLES", True, raising=False)
    monkeypatch.setattr(
        scheduler_app,
        "get_scheduler_database_config",
        lambda: db_config,
    )
    monkeypatch.setattr(scheduler_app, "init_db_connection", init_db)
    monkeypatch.setattr(
        scheduler_app,
        "init_database_tables",
        init_tables,
        raising=False,
    )
    monkeypatch.setattr(scheduler_app, "close_db_connection", close_db)
    monkeypatch.setattr(scheduler_app, "prepare_managed_runtime", AsyncMock())

    async with scheduler_app.lifespan(fastapi_app):
        assert not hasattr(fastapi_app.state, "scheduler_task")

    init_db.assert_awaited_once_with(db_config)
    init_tables.assert_not_awaited()
    close_db.assert_awaited_once()
