# -*- coding: utf-8 -*-
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from scheduler.app.models.report_pool import ReportPoolEnqueueRequest
from scheduler.app.models.report_pool import ReportPoolBatchRetryRequest
from scheduler.app.routers.report_pool import _unique_customers


@pytest.mark.asyncio
async def test_skip_skill_only_updates_queued_rows_in_callers_channel():
    from scheduler.app.routers.report_pool import skip_queued_skill_tasks

    with sqlite3.connect(":memory:") as conn:
        conn.create_function("NOW", 0, lambda: "2026-12-14 22:00:00")
        conn.executescript("""
            CREATE TABLE swe_cron_report_pool_tasks (
                id INTEGER, source_id TEXT, skill_id TEXT, status TEXT,
                finished_at TEXT, updated_at TEXT
            );
            INSERT INTO swe_cron_report_pool_tasks VALUES
                (1,'src','skill','queued',NULL,NULL),
                (2,'src','skill','running',NULL,NULL),
                (3,'src','skill','failed',NULL,NULL),
                (4,'other','skill','queued',NULL,NULL),
                (5,'src','other','queued',NULL,NULL),
                (6,'src','skill','dispatching',NULL,NULL);
            ALTER TABLE swe_cron_report_pool_tasks ADD COLUMN enqueue_time TEXT;
            UPDATE swe_cron_report_pool_tasks SET enqueue_time='2026-12-14 21:30:00';
            INSERT INTO swe_cron_report_pool_tasks VALUES
                (7,'src','skill','queued',NULL,NULL,'2026-12-13 21:30:00');
        """)

        class Db:
            async def execute(self, sql, params):
                return conn.execute(sql.replace("%s", "?"), params).rowcount

        caller = SimpleNamespace(source_id="src", is_manager=False)
        with pytest.raises(HTTPException) as exc:
            await skip_queued_skill_tasks("skill", caller, Db())
        assert exc.value.status_code == 403
        caller.is_manager = True
        result = await skip_queued_skill_tasks(
            "skill",
            caller,
            Db(),
            datetime(2026, 12, 14, 13, tzinfo=timezone.utc),
            datetime(2026, 12, 14, 14, tzinfo=timezone.utc),
        )
        assert result == {"skipped": 1}
        rows = conn.execute(
            "SELECT status,finished_at FROM swe_cron_report_pool_tasks ORDER BY id",
        ).fetchall()
        assert rows == [
            ("skipped", "2026-12-14 22:00:00"),
            ("running", None),
            ("failed", None),
            ("queued", None),
            ("queued", None),
            ("dispatching", None),
            ("queued", None),
        ]


def make_request(customers):
    return ReportPoolEnqueueRequest.model_validate(
        {
            "requestId": "req-1",
            "sourceId": "source-1",
            "traceId": "trace-1",
            "factory_trace_id": "factory-trace-1",
            "jobId": "job-1",
            "skillId": "skill-1",
            "sapId": "sap-1",
            "bbk": "bbk-1",
            "custs": customers,
        },
    )


def test_enqueue_request_uses_external_body_identity_and_aliases():
    request = make_request([{"custUid": "C1", "custName": "张*"}])

    assert request.sap_id == "sap-1"
    assert request.source_id == "source-1"
    assert request.model_dump(by_alias=True)["custs"][0]["custUid"] == "C1"


def test_unique_customers_counts_duplicate_customer_ids():
    request = make_request(
        [{"custUid": "C1"}, {"custUid": "C1"}, {"custUid": "C2"}],
    )

    customers, duplicated = _unique_customers(request)

    assert [customer.cust_uid for customer in customers] == ["C1", "C2"]
    assert duplicated == 1


@pytest.mark.asyncio
async def test_enqueue_inserts_unique_customers_in_one_batch(monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from scheduler.app.routers import report_pool

    tx = AsyncMock()
    tx.fetch_all.return_value = [
        {
            "agent_id": "child-agent",
            "parent_job_id": "parent-job",
            "parent_tenant_id": "parent-sap",
            "parent_source_id": "source-1",
            "parent_agent_id": "parent-agent",
        },
    ]
    tx.fetch_one.side_effect = [None, {"batch_follow_level": 2}]
    tx.execute_with_lastrowid.return_value = 42

    @asynccontextmanager
    async def transaction(_db):
        yield tx

    monkeypatch.setattr(report_pool, "transaction", transaction)
    body = make_request(
        [{"custUid": "C1"}, {"custUid": "C1"}, {"custUid": "C2"}],
    )
    result = await report_pool.enqueue_report_pool(body, object())

    assert (result.accepted, result.duplicated) == (2, 1)
    assert tx.fetch_one.await_args.args[1] == (
        "parent-job",
        "parent-sap",
        "source-1",
        "parent-agent",
    )
    tx.execute_many.assert_awaited_once()
    sql, rows = tx.execute_many.await_args.args
    assert "INSERT INTO swe_cron_report_pool_tasks" in sql
    assert [row[7] for row in rows] == ["C1", "C2"]
    assert all(row[3] == "job-1" and row[10] == 2 for row in rows)
    assert all(row[0] == 42 and len(row) == sql.count("%s") for row in rows)


def test_batch_retry_accepts_batch_identity():
    request = ReportPoolBatchRetryRequest.model_validate(
        {"sourceId": "SRC", "sapId": "SAP1", "batchId": "B1"},
    )
    assert request.batch_id == "B1"


def test_batch_retry_accepts_single_job_identity_for_compatibility():
    request = ReportPoolBatchRetryRequest.model_validate(
        {
            "sourceId": "SRC",
            "sapId": "SAP1",
            "traceId": "TR1",
            "jobId": "JOB1",
        },
    )
    assert (request.trace_id, request.job_id) == ("TR1", "JOB1")


from contextlib import asynccontextmanager
from unittest.mock import AsyncMock


@pytest.mark.asyncio
async def test_batch_retry_uses_the_managed_receipt_and_member_identity(
    monkeypatch,
):
    from scheduler.app.routers import report_pool

    parent = {"batch_id": "B1"}
    member = {
        "source_id": "SRC",
        "sap_id": "CHILD",
        "trace_id": "TR1",
        "job_id": "JOB1",
        "custuid": "C1",
        "skill_id": "SK1",
    }

    class Db:
        async def fetch_one(self, sql, params):
            assert "FROM swe_cron_managed_trigger_receipts" in sql
            assert "status='accepted'" in sql
            assert params == ("B1", "SRC", "PARENT")
            return parent

        async def fetch_all(self, sql, params):
            assert "r.tenant_id COLLATE utf8mb4_bin=m.tenant_id" in sql
            assert params == ("B1", "SRC")
            return [member]

    @asynccontextmanager
    async def transaction(db):
        yield db

    retry = AsyncMock(return_value={"queued": 1, "skipped": 0})
    monkeypatch.setattr(report_pool, "transaction", transaction)
    monkeypatch.setattr(report_pool, "retry_report_pool_tasks", retry)
    body = ReportPoolBatchRetryRequest(
        sourceId="SRC",
        sapId="PARENT",
        batchId="B1",
    )
    db = Db()

    response = await report_pool.retry_report_pool_batch(body, db)

    assert response.queued == 1
    retry.assert_awaited_once_with(db, [member])
