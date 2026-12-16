# -*- coding: utf-8 -*-
"""Scheduled cron auth refresh through the internal HTTP endpoint."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from importlib import import_module
from threading import Event

import httpx
import pytest
from fastapi import FastAPI

from swe.app import auth
from swe.app.crons import auth_refresh_api, auth_state
from swe.app.crons.auth_repository import CronAuthRepository
from swe.app.routers import _ROUTER_MODULES
from tests.unit.app.test_cron_auth_repository import FakeDatabase

_PATH = "/api/internal/cron/auth/refresh-tokens"


class SweepDatabase(FakeDatabase):
    def __init__(self):
        super().__init__()
        self.scan_started = asyncio.Event()
        self.resume_scan = asyncio.Event()

    @asynccontextmanager
    async def named_lock(self, name, timeout):
        assert timeout == 0
        yield

    async def fetch_all(self, query, params=None):
        self.scan_started.set()
        await self.resume_scan.wait()
        assert query.startswith("SELECT `storage_scope_id` FROM ")
        assert query.endswith("ORDER BY `storage_scope_id` LIMIT %s")
        rows = await super().fetch_all(query, params)
        # Simulate another request changing records after the page was read.
        if params == (3,):
            row = self.rows[b"b"]
            row["auth_token"] = "already-renewed"
            row["auth_token_expires_at"] = datetime.now(timezone.utc).replace(
                tzinfo=None,
            ) + timedelta(hours=2)
            del self.rows[b"c"]
        return [{"storage_scope_id": row["storage_scope_id"]} for row in rows]

    async def execute(self, query, params=None):
        if not query.startswith("UPDATE"):
            return await super().execute(query, params)
        self.record(query, params)
        assert query.endswith(
            "WHERE `storage_scope_id` = %s AND `created_at` = %s "
            "AND `updated_at` = %s",
        )
        token, expires, cookie, updated, key, created, previous = params
        row = self.rows.get(key)
        if not row or (row["created_at"], row["updated_at"]) != (
            created,
            previous,
        ):
            return 0
        row.update(
            auth_token=token,
            auth_token_expires_at=expires,
            cookie_header=cookie,
            last_error=None,
            updated_at=updated,
        )
        return 1


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(auth, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth, "has_registered_users", lambda: True)
    monkeypatch.delenv("SWE_CRON_AUTH_REFRESH_ALLOWED_IPS", raising=False)
    app = FastAPI()
    app.add_middleware(auth.AuthMiddleware)
    app.include_router(auth_refresh_api.router, prefix="/api")
    return app


@pytest.fixture
def sweep_logs(caplog):
    # SWE's configured logger does not propagate to pytest's root handler.
    logger = auth_refresh_api.logger
    caplog.set_level("INFO", logger=logger.name)
    logger.addHandler(caplog.handler)
    try:
        yield caplog
    finally:
        logger.removeHandler(caplog.handler)


@pytest.mark.asyncio
async def test_single_request_scans_keys_then_reads_latest_row(
    app,
    monkeypatch,
    sweep_logs,
):
    assert ("..crons.auth_refresh_api", "router") in _ROUTER_MODULES
    db = app.state.db_connection = SweepDatabase()
    repository = CronAuthRepository(db)
    monkeypatch.setattr(auth_refresh_api, "_PAGE_SIZE", 3)

    for key in ("e", "c", "A", "d", "b", "f", "g"):
        expires = (
            datetime.now(timezone.utc) - timedelta(hours=1)
            if key == "f"
            else None
        )
        await repository.upsert(
            key,
            auth_state.CronAuthState(
                user_info={"key": key} if key != "g" else {},
                user_info_expires_at=expires,
            ),
        )
    db.calls.clear()
    issued = []

    def issue(user_info):
        key = user_info["key"]
        issued.append(key)
        if key == "d":
            row = db.rows[b"d"]
            row["auth_token"] = "concurrent-writer"
            row["updated_at"] += timedelta(microseconds=1)
        if key == "e":
            raise ValueError("private issuer error")
        return "new-token"

    monkeypatch.setattr(auth_state, "get_auth_token", issue)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        try:
            response = await asyncio.wait_for(client.post(_PATH), timeout=2)
            assert response.status_code == 202
            assert response.json() == {"status": "accepted"}
            await asyncio.wait_for(db.scan_started.wait(), timeout=2)
            assert (await client.post(_PATH)).status_code == 409
            assert not issued
        finally:
            db.resume_scan.set()
            task = getattr(app.state, "cron_auth_refresh_task", None)
            if task is not None:
                await asyncio.wait_for(task, timeout=2)

    assert (
        "outcome=completed scanned=7 refreshed=2 skipped=3 conflicted=1 failed=1"
        in sweep_logs.text
    )
    assert "private issuer error" not in sweep_logs.text
    reads = [params for sql, params in db.calls if sql.startswith("SELECT")]
    assert reads == [
        (3,),
        (b"A",),
        (b"b",),
        (b"c",),
        (b"c", 3),
        (b"d",),
        (b"e",),
        (b"f",),
        (b"f", 3),
        (b"g",),
    ]
    assert issued == ["A", "b", "d", "e"]
    assert db.rows[b"A"]["auth_token"] == "new-token"
    assert db.rows[b"b"]["auth_token"] == "new-token"
    assert db.rows[b"A"]["auth_token_expires_at"].tzinfo is None
    assert db.rows[b"d"]["auth_token"] == "concurrent-writer"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("peer", "headers"),
    [
        ("10.0.0.7", {}),
        ("127.0.0.1", {"X-Forwarded-For": "127.0.0.1"}),
        ("127.0.0.1", {"Origin": "http://example.test"}),
    ],
)
async def test_request_rejects_non_scheduler_traffic(app, peer, headers):
    db = app.state.db_connection = SweepDatabase()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(peer, 12345)),
        base_url="http://test",
    ) as client:
        assert (await client.post(_PATH, headers=headers)).status_code == 403
    assert not db.calls


@pytest.mark.asyncio
async def test_remote_scheduler_can_trigger_without_headers(app, monkeypatch):
    monkeypatch.setenv("SWE_CRON_AUTH_REFRESH_ALLOWED_IPS", "10.0.0.7")
    db = app.state.db_connection = SweepDatabase()
    db.resume_scan.set()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("10.0.0.7", 12345)),
        base_url="http://test",
    ) as client:
        assert (await client.post(_PATH)).status_code == 202
    await asyncio.wait_for(app.state.cron_auth_refresh_task, timeout=2)


@pytest.mark.asyncio
async def test_shutdown_waits_for_active_issuer_before_closing_db(
    app,
    monkeypatch,
    sweep_logs,
):
    app_module = import_module("swe.app._app")
    issuer_started = asyncio.Event()
    issuer_finished = Event()
    release_issuer = Event()
    loop = asyncio.get_running_loop()

    class ShutdownDatabase(SweepDatabase):
        lock_released = False

        @asynccontextmanager
        async def named_lock(self, name, timeout):
            try:
                yield
            finally:
                assert issuer_finished.is_set()
                self.lock_released = True

    db = app.state.db_connection = ShutdownDatabase()
    db.resume_scan.set()
    await CronAuthRepository(db).upsert(
        "a",
        auth_state.CronAuthState(user_info={"key": "a"}),
    )

    def issue(user_info):
        loop.call_soon_threadsafe(issuer_started.set)
        assert release_issuer.wait(timeout=5)
        issuer_finished.set()
        return "new-token"

    async def close_resources(received_app, received_db):
        assert received_app is app
        assert received_db is db and db.lock_released

    monkeypatch.setattr(auth_state, "get_auth_token", issue)
    monkeypatch.setattr(
        app_module,
        "_shutdown_lifespan_resources_impl",
        close_resources,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        assert (await client.post(_PATH)).status_code == 202
    shutdown = None
    try:
        await asyncio.wait_for(issuer_started.wait(), timeout=2)
        shutdown = asyncio.create_task(
            app_module._shutdown_lifespan_resources(app, db),
        )
        await asyncio.sleep(0)  # Let shutdown request sweep cancellation.
        assert not shutdown.done()
        assert not db.lock_released
    finally:
        release_issuer.set()
        if shutdown is not None:
            await asyncio.wait_for(shutdown, timeout=2)
    assert db.lock_released
    assert db.rows[b"a"]["auth_token"] is None
    assert "outcome=cancelled" in sweep_logs.text
