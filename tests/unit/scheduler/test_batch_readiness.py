# -*- coding: utf-8 -*-
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI


@pytest.mark.asyncio
async def test_unready_managed_runtime_does_not_start_capacity_loop(
    monkeypatch,
):
    from scheduler.app import _app as app

    service = SimpleNamespace(run_loop=AsyncMock())
    monkeypatch.setattr(app, "DB_HOST", "test")
    monkeypatch.setattr(
        app,
        "init_db_connection",
        AsyncMock(return_value=object()),
    )
    monkeypatch.setattr(app, "close_db_connection", AsyncMock())
    monkeypatch.setattr(app, "get_cron_scheduling_service", lambda: service)
    monkeypatch.setattr(app, "prepare_managed_runtime", AsyncMock())
    async with app.lifespan(FastAPI()):
        await asyncio.sleep(0)
        service.run_loop.assert_not_awaited()
