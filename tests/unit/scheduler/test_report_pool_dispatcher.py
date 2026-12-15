# -*- coding: utf-8 -*-
import asyncio
import sqlite3
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest


class FakeTx:
    def __init__(self, row):
        self.row, self.updates = row, []

    async def fetch_one(self, *_args):
        return self.row

    async def execute(self, query, params):
        self.updates.append((query, params))
        return 1


class FakeDb:
    def __init__(self, row):
        self.tx = FakeTx(row)
        self.rows = []

    async def fetch_one(self, *args):
        return await self.tx.fetch_one(*args)

    async def execute(self, *args):
        return await self.tx.execute(*args)

    async def fetch_all(self, *_args):
        return self.rows

    def acquire(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        pass

    async def begin(self):
        pass

    async def commit(self):
        pass

    async def rollback(self):
        pass

    def transaction(self):
        return self


class Client:
    async def dispatch(self, **_kwargs):
        from scheduler.app.services.cron.report_pool.external_client import (
            ReportPoolDispatchResult,
        )

        return ReportPoolDispatchResult(task_id="T1", cust_uid="C1")


class CapacityGate:
    def __init__(self, available=1):
        self.available_count = available
        self.rows = []

    async def prepare(self, row):
        self.rows.append(("prepare", row))
        return object()

    async def lock(self, _tx, _permit):
        return True

    async def available(self, _tx, _permit, _row):
        return self.available_count


@pytest.mark.asyncio
async def test_dispatch_claims_and_marks_running():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ReportPoolDispatcher,
        ReportPoolScope,
    )

    db = FakeDb(
        {
            "id": 1,
            "custuid": "C1",
            "skill_id": "S1",
            "sap_id": "SAP",
            "trace_id": "TR",
            "factory_trace_id": "FACTORY",
        },
    )
    gate = CapacityGate()
    result = await ReportPoolDispatcher(db, Client(), gate).dispatch_one(
        ReportPoolScope("SAP", "SRC"),
    )
    assert result["status"] == "running"
    assert any("status='running'" in query for query, _ in db.tx.updates)
    assert gate.rows[0][1]["provider_id"] == "report_pool"


@pytest.mark.asyncio
async def test_dispatch_does_not_claim_when_capacity_is_full():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ReportPoolDispatcher,
        ReportPoolScope,
    )

    db = FakeDb(
        {
            "id": 1,
            "custuid": "C1",
            "skill_id": "S1",
            "sap_id": "SAP",
            "trace_id": "TR",
        },
    )
    result = await ReportPoolDispatcher(
        db,
        Client(),
        CapacityGate(0),
    ).dispatch_one(ReportPoolScope("SAP", "SRC"))
    assert result is None
    assert db.tx.updates == []


@pytest.mark.asyncio
async def test_worker_dispatches_multiple_claims_for_one_manager_concurrently(
    monkeypatch,
):
    from scheduler.app.services.cron.report_pool.worker import ReportPoolWorker

    monkeypatch.setenv(
        "SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL",
        "http://report.example",
    )
    db = FakeDb(None)
    db.rows = [{"sap_id": "SAP", "source_id": "SRC"}]
    worker = ReportPoolWorker(db)
    claim = AsyncMock(side_effect=[{"id": 1}, {"id": 2}, None])
    monkeypatch.setattr(worker.dispatcher, "claim_one", claim)
    both_started = asyncio.Event()
    release = asyncio.Event()
    started = []

    async def dispatch(row):
        started.append(row["id"])
        if len(started) == 2:
            both_started.set()
        await release.wait()

    monkeypatch.setattr(worker.dispatcher, "dispatch_claimed", dispatch)
    deliveries = set()
    try:
        assert await worker._submit_due(asyncio.Event(), deliveries) == 2
        await asyncio.wait_for(both_started.wait(), timeout=1)
        assert set(started) == {1, 2}
        assert claim.await_count == 3
    finally:
        release.set()
        await asyncio.gather(*deliveries)


@pytest.mark.asyncio
async def test_worker_waits_only_after_a_scan_without_claims(monkeypatch):
    from scheduler.app.services.cron.report_pool import worker as report_worker

    monkeypatch.setenv(
        "SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL",
        "http://report.example",
    )
    worker = report_worker.ReportPoolWorker(FakeDb(None))
    submit = AsyncMock(side_effect=[1, 0])
    maintain = AsyncMock()
    monkeypatch.setattr(worker, "_submit_due", submit)
    monkeypatch.setattr(worker, "_maintain_queue", maintain)
    monkeypatch.setattr(report_worker, "monotonic", lambda: 1)
    stop = asyncio.Event()

    async def wait_for(waiter, timeout):
        assert submit.await_count == 2
        assert timeout == 2
        stop.set()
        await waiter

    monkeypatch.setattr(report_worker.asyncio, "wait_for", wait_for)
    await worker._scan_until_stopped(stop, set())
    maintain.assert_awaited_once()


@pytest.mark.asyncio
async def test_recovers_old_claims_without_replaying_started_requests():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        OUTCOME_UNKNOWN,
        ReportPoolDispatcher,
    )

    with sqlite3.connect(":memory:") as connection:
        connection.execute(
            "CREATE TABLE swe_cron_report_pool_tasks "
            "(id,status,dispatch_token,error_type,error_reason,"
            "started_at,updated_at,finished_at,created_at)",
        )
        old = datetime.now() - timedelta(minutes=6)
        connection.executemany(
            "INSERT INTO swe_cron_report_pool_tasks "
            "(id,status,dispatch_token,error_type,updated_at) VALUES (?,'dispatching',?,?,?)",
            [
                (1, "unsent", None, old),
                (2, "sending", "report_dispatch_started", old),
                (3, None, None, old),
                (4, "fresh", None, datetime.now()),
            ],
        )

        class Db:
            async def execute(self, query, params):
                return connection.execute(
                    query.replace("%s", "?"),
                    params,
                ).rowcount

        await ReportPoolDispatcher(
            Db(),
            Client(),
            CapacityGate(),
        ).recover_stale_claims()

        assert connection.execute(
            "SELECT status,error_type,dispatch_token FROM swe_cron_report_pool_tasks ORDER BY id",
        ).fetchall() == [
            ("queued", None, None),
            ("failed", OUTCOME_UNKNOWN, None),
            ("failed", OUTCOME_UNKNOWN, None),
            ("dispatching", None, "fresh"),
        ]


@pytest.mark.asyncio
async def test_read_timeout_is_recorded_as_unknown_outcome():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        OUTCOME_UNKNOWN,
        ReportPoolDispatcher,
        ReportPoolScope,
    )

    class ClientWithTimeout:
        async def dispatch(self, **_kwargs):
            raise httpx.ReadTimeout("response not received")

    db = FakeDb(
        {
            "id": 1,
            "custuid": "C1",
            "skill_id": "S1",
            "sap_id": "SAP",
            "trace_id": "TR",
            "factory_trace_id": "FACTORY",
        },
    )
    result = await ReportPoolDispatcher(
        db,
        ClientWithTimeout(),
        CapacityGate(),
    ).dispatch_one(
        ReportPoolScope("SAP", "SRC"),
    )

    assert result["status"] == "failed"
    assert db.tx.updates[-1][1][1] == OUTCOME_UNKNOWN
