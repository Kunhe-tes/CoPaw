# -*- coding: utf-8 -*-
"""Scheduled cron auth refresh through the internal HTTP endpoint."""

import asyncio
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


@pytest.mark.asyncio
async def test_issue_rate_limiter_keeps_minimum_spacing(monkeypatch):
    clock = iter([100.0, 100.0, 100.2, 100.5])
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(auth_refresh_api, "monotonic", lambda: next(clock))
    monkeypatch.setattr(auth_refresh_api.asyncio, "sleep", fake_sleep)
    limiter = auth_refresh_api._IssueRateLimiter(2)

    await limiter.wait()
    await limiter.wait()

    assert sleeps == pytest.approx([0.3])


class SweepDatabase(FakeDatabase):
    def __init__(self):
        super().__init__()
        self.scan_started = asyncio.Event()
        self.resume_scan = asyncio.Event()

    async def fetch_all(self, query, params=None):
        self.scan_started.set()
        await self.resume_scan.wait()
        assert query.startswith("SELECT `storage_scope_id` FROM ")
        assert query.endswith("ORDER BY `storage_scope_id` LIMIT %s")
        self.record(query, params)
        expires_before = params[0]
        if len(params) == 2:
            after, limit = None, params[1]
        else:
            after, limit = params[1], params[2]
        keys = sorted(
            key
            for key, row in self.rows.items()
            if (after is None or key > after)
            and (
                row["auth_token"]
                and row["auth_token_expires_at"] is not None
                and row["auth_token_expires_at"] <= expires_before
            )
        )
        rows = [{"storage_scope_id": key} for key in keys[:limit]]
        # Simulate another request changing records after the page was read.
        if after is None and b"b" in self.rows and b"c" in self.rows:
            row = self.rows[b"b"]
            row["auth_token"] = "already-renewed"
            row["auth_token_expires_at"] = datetime.now(timezone.utc).replace(
                tzinfo=None,
            ) + timedelta(hours=2)
            del self.rows[b"c"]
        return rows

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
# pylint: disable=too-many-statements
async def test_single_request_scans_keys_then_reads_latest_row(
    app,
    monkeypatch,
    sweep_logs,
):
    assert ("..crons.auth_refresh_api", "router") in _ROUTER_MODULES
    db = app.state.db_connection = SweepDatabase()
    repository = CronAuthRepository(db)
    monkeypatch.setattr(auth_refresh_api, "_PAGE_SIZE", 3)

    for key in ("e", "c", "A", "d", "b", "f", "g", "h", "i"):
        expires = (
            datetime.now(timezone.utc) - timedelta(hours=1)
            if key == "f"
            else None
        )
        state = auth_state.CronAuthState(
            user_info={"key": key} if key not in {"g"} else {},
            user_info_expires_at=expires,
        )
        if key not in {"h", "i"}:
            state.auth_token = "old-token"
            state.auth_token_expires_at = datetime.now(
                timezone.utc,
            ) + timedelta(minutes=30)
        if key == "h":
            state.auth_token = "still-valid"
            state.auth_token_expires_at = datetime.now(
                timezone.utc,
            ) + timedelta(days=1)
        await repository.upsert(key, state)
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
            payload = {"expires_within_minutes": 180, "qps": 10}
            response = await asyncio.wait_for(
                client.post(_PATH, json=payload),
                timeout=2,
            )
            assert response.status_code == 202
            assert response.json() == {"status": "accepted"}
            await asyncio.wait_for(db.scan_started.wait(), timeout=2)
            assert not issued
        finally:
            db.resume_scan.set()
            tasks = tuple(getattr(app.state, "cron_auth_refresh_tasks", ()))
            if tasks:
                await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True),
                    timeout=2,
                )

    assert (
        "outcome=completed scanned=7 refreshed=2 skipped=3 conflicted=1 failed=1"
        in sweep_logs.text
    )
    assert "Cron auth cache hit scope_id=A cache=user_info" in sweep_logs.text
    assert (
        "Cron auth cache miss scope_id=g reason=user_info_missing"
        in sweep_logs.text
    )
    assert (
        "Cron auth cache miss scope_id=f reason=user_info_expired"
        in sweep_logs.text
    )
    assert "private issuer error" not in sweep_logs.text
    reads = [params for sql, params in db.calls if sql.startswith("SELECT")]
    assert len(reads) == 10
    assert [params for params in reads if len(params) == 1] == [
        (b"A",),
        (b"b",),
        (b"c",),
        (b"d",),
        (b"e",),
        (b"f",),
        (b"g",),
    ]
    page_queries = [
        (sql, params)
        for sql, params in db.calls
        if sql.startswith("SELECT `storage_scope_id` FROM ")
    ]
    assert len(page_queries) == 3
    assert all(
        "`auth_token` IS NOT NULL AND `auth_token` <> '' "
        "AND `auth_token_expires_at` IS NOT NULL "
        "AND `auth_token_expires_at` <= %s" in sql
        for sql, _ in page_queries
    )
    assert [params[-1] for _, params in page_queries] == [3, 3, 3]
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
        ("203.0.113.25", {"X-Forwarded-For": "127.0.0.1"}),
        ("203.0.113.25", {"Origin": "http://example.test"}),
        (
            "203.0.113.25",
            {
                "Forwarded": "for=127.0.0.1",
                "X-Forwarded-Host": "localhost",
                "X-Forwarded-Proto": "https",
            },
        ),
    ],
)
async def test_request_accepts_any_source_and_forwarding_headers(
    app,
    peer,
    headers,
):
    db = app.state.db_connection = SweepDatabase()
    db.resume_scan.set()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(peer, 12345)),
        base_url="http://test",
    ) as client:
        assert (
            await client.post(
                _PATH,
                headers=headers,
                json={"expires_within_minutes": 60, "qps": 1},
            )
        ).status_code == 202
    tasks = tuple(app.state.cron_auth_refresh_tasks)
    await asyncio.wait_for(asyncio.gather(*tasks), timeout=2)


@pytest.mark.asyncio
async def test_remote_scheduler_can_trigger_without_headers(app):
    db = app.state.db_connection = SweepDatabase()
    db.resume_scan.set()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("10.0.0.7", 12345)),
        base_url="http://test",
    ) as client:
        assert (
            await client.post(
                _PATH,
                json={"expires_within_minutes": 60, "qps": 1},
            )
        ).status_code == 202
    tasks = tuple(app.state.cron_auth_refresh_tasks)
    await asyncio.wait_for(asyncio.gather(*tasks), timeout=2)


@pytest.mark.asyncio
async def test_overlapping_requests_start_independent_sweeps(app):
    db = app.state.db_connection = SweepDatabase()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        payload = {"expires_within_minutes": 60, "qps": 10}
        first = await asyncio.wait_for(client.post(_PATH, json=payload), 2)
        second = await asyncio.wait_for(client.post(_PATH, json=payload), 2)
        assert first.status_code == second.status_code == 202
        assert len(app.state.cron_auth_refresh_tasks) == 2
        await asyncio.wait_for(db.scan_started.wait(), timeout=2)
        db.resume_scan.set()
        await asyncio.wait_for(
            asyncio.gather(*tuple(app.state.cron_auth_refresh_tasks)),
            timeout=2,
        )


@pytest.mark.asyncio
async def test_request_validates_expiry_window_and_qps(app):
    app.state.db_connection = SweepDatabase()
    app.state.db_connection.resume_scan.set()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        for payload in (
            {},
            {"expires_within_minutes": -1, "qps": 1},
            {"expires_within_minutes": 60, "qps": 0},
            {"expires_within_minutes": 60, "qps": 0.01},
            {"expires_within_minutes": 60, "qps": 10.1},
        ):
            assert (await client.post(_PATH, json=payload)).status_code == 422
        assert not hasattr(app.state, "cron_auth_refresh_tasks")


@pytest.mark.asyncio
async def test_shutdown_waits_for_active_issuer_before_closing_db(
    app,
    monkeypatch,
):
    app_module = import_module("swe.app._app")
    issuer_started = asyncio.Event()
    issuer_finished = Event()
    release_issuer = Event()
    loop = asyncio.get_running_loop()
    log_messages = []
    original_info = auth_refresh_api.logger.info

    def capture_info(message, *args, **kwargs):
        log_messages.append(message % args if args else message)
        original_info(message, *args, **kwargs)

    db = app.state.db_connection = SweepDatabase()
    db.resume_scan.set()
    state = auth_state.CronAuthState(user_info={"key": "a"})
    state.auth_token = "old-token"
    state.auth_token_expires_at = datetime.now(timezone.utc) + timedelta(
        minutes=30,
    )
    await CronAuthRepository(db).upsert(
        "a",
        state,
    )

    def issue(user_info):
        loop.call_soon_threadsafe(issuer_started.set)
        assert release_issuer.wait(timeout=5)
        issuer_finished.set()
        return "new-token"

    async def close_resources(received_app, received_db):
        assert received_app is app
        assert received_db is db and issuer_finished.is_set()

    monkeypatch.setattr(auth_state, "get_auth_token", issue)
    monkeypatch.setattr(auth_refresh_api.logger, "info", capture_info)
    monkeypatch.setattr(
        app_module,
        "_shutdown_lifespan_resources_impl",
        close_resources,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        assert (
            await client.post(
                _PATH,
                json={"expires_within_minutes": 60, "qps": 1},
            )
        ).status_code == 202
    shutdown = None
    try:
        await asyncio.wait_for(issuer_started.wait(), timeout=2)
        shutdown = asyncio.create_task(
            app_module._shutdown_lifespan_resources(app, db),
        )
        await asyncio.sleep(0)  # Let shutdown request sweep cancellation.
        assert not shutdown.done()
    finally:
        release_issuer.set()
        if shutdown is not None:
            await asyncio.wait_for(shutdown, timeout=2)
    assert db.rows[b"a"]["auth_token"] == "old-token"
    assert any("outcome=cancelled" in message for message in log_messages)
