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


def _caller(source="SRC", is_manager=True):
    return SimpleNamespace(source_id=source, is_manager=is_manager)


def test_report_pool_scope_request_validates_required_fields_by_scope():
    from pydantic import ValidationError

    from scheduler.app.models.report_pool import ReportPoolScopeRequest

    member = ReportPoolScopeRequest.model_validate(
        {
            "sourceId": "SRC",
            "scope": "member",
            "sapId": "SAP1",
            "traceId": "TR1",
            "jobId": "JOB1",
        },
    )
    assert (member.sap_id, member.trace_id, member.job_id) == (
        "SAP1",
        "TR1",
        "JOB1",
    )

    skill = ReportPoolScopeRequest.model_validate(
        {
            "sourceId": "SRC",
            "scope": "skill",
            "skillId": "SK1",
            "startTime": "2026-12-15T09:00:00+08:00",
            "endTime": "2026-12-15T10:00:00+08:00",
        },
    )
    assert skill.skill_id == "SK1"
    assert skill.start_time.tzinfo is not None

    job = ReportPoolScopeRequest.model_validate(
        {
            "sourceId": "SRC",
            "scope": "job",
            "mainJobId": "MAIN1",
            "startTime": "2026-12-15T09:00:00",
            "endTime": "2026-12-15T10:00:00",
        },
    )
    assert job.main_job_id == "MAIN1"

    for payload in (
        {
            "sourceId": "SRC",
            "scope": "member",
            "sapId": "SAP1",
            "traceId": "TR1",
        },
        {"sourceId": "SRC", "scope": "skill"},
        {"sourceId": "SRC", "scope": "job"},
        {"sourceId": "SRC", "scope": "other"},
    ):
        with pytest.raises(ValidationError):
            ReportPoolScopeRequest.model_validate(payload)


def test_task_skip_request_requires_report_task_id():
    from pydantic import ValidationError

    from scheduler.app.models.report_pool import ReportPoolTaskSkipRequest

    body = ReportPoolTaskSkipRequest.model_validate(
        {"sourceId": "SRC", "reportTaskId": 123},
    )
    assert (body.source_id, body.report_task_id) == ("SRC", 123)
    for payload in (
        {"sourceId": "SRC"},
        {"sourceId": "SRC", "reportTaskId": 0},
        {"reportTaskId": 123},
    ):
        with pytest.raises(ValidationError):
            ReportPoolTaskSkipRequest.model_validate(payload)


@pytest.mark.asyncio
async def test_rerun_endpoint_enforces_manager_source_and_maps_response(
    monkeypatch,
):
    from scheduler.app.models.report_pool import ReportPoolRerunRequest
    from scheduler.app.routers import report_pool

    service = AsyncMock(
        return_value={"queued": 1, "skipped": 0, "reasons": {}},
    )
    monkeypatch.setattr(report_pool, "rerun_single", service)
    body = ReportPoolRerunRequest.model_validate(
        {
            "sourceId": "SRC",
            "sapId": "SAP1",
            "traceId": "TR1",
            "jobId": "JOB1",
            "custUid": "C1",
            "skillId": "SK1",
        },
    )

    with pytest.raises(HTTPException) as exc:
        await report_pool.rerun_report_pool(
            body,
            _caller(is_manager=False),
            object(),
        )
    assert (exc.value.status_code, exc.value.detail) == (
        403,
        "cron_batch_manager_required",
    )

    with pytest.raises(HTTPException) as exc:
        await report_pool.rerun_report_pool(
            body,
            _caller(source="OTHER"),
            object(),
        )
    assert (exc.value.status_code, exc.value.detail) == (
        403,
        "report_pool_source_forbidden",
    )
    assert service.await_count == 0

    db = object()
    response = await report_pool.rerun_report_pool(body, _caller(), db)

    assert response.queued == 1
    service.assert_awaited_once()
    assert service.await_args.args[0] is db
    assert service.await_args.args[1] == {
        "source_id": "SRC",
        "sap_id": "SAP1",
        "trace_id": "TR1",
        "job_id": "JOB1",
        "custuid": "C1",
        "skill_id": "SK1",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("endpoint_name", "service_name", "service_result"),
    [
        (
            "rerun_report_pool_batch",
            "rerun_batch",
            {
                "queued": 2,
                "skipped": 1,
                "reasons": {"latest_not_completed": 1},
            },
        ),
        (
            "cancel_unfinished_report_pool",
            "cancel_unfinished",
            {
                "cancelled": 2,
                "skipped": 1,
                "reasons": {"in_flight_not_cancellable": 1},
            },
        ),
        (
            "retry_failed_report_pool_batch",
            "retry_failed_batch",
            {
                "queued": 1,
                "skipped": 1,
                "reasons": {"dispatch_outcome_confirmation_required": 1},
            },
        ),
    ],
)
async def test_scope_endpoints_enforce_manager_source_and_normalize_time(
    monkeypatch,
    endpoint_name,
    service_name,
    service_result,
):
    from scheduler.app.models.report_pool import ReportPoolScopeRequest
    from scheduler.app.routers import report_pool

    service = AsyncMock(return_value=service_result)
    monkeypatch.setattr(report_pool, service_name, service)
    endpoint = getattr(report_pool, endpoint_name)
    body = ReportPoolScopeRequest.model_validate(
        {
            "sourceId": "SRC",
            "scope": "skill",
            "skillId": "SK1",
            "startTime": "2026-12-14T16:00:00+00:00",
            "endTime": "2026-12-15T15:59:59+00:00",
        },
    )

    with pytest.raises(HTTPException) as exc:
        await endpoint(body, _caller(is_manager=False), object())
    assert (exc.value.status_code, exc.value.detail) == (
        403,
        "cron_batch_manager_required",
    )

    with pytest.raises(HTTPException) as exc:
        await endpoint(body, _caller(source="OTHER"), object())
    assert (exc.value.status_code, exc.value.detail) == (
        403,
        "report_pool_source_forbidden",
    )
    assert service.await_count == 0

    db = object()
    response = await endpoint(body, _caller(), db)

    assert response.model_dump() == service_result
    scope = service.await_args.args[1]
    assert service.await_args.args[0] is db
    assert scope.source_id == "SRC"
    assert scope.scope == "skill"
    assert scope.skill_id == "SK1"
    # UTC 时间统一转为北京时间 naive 后比较。
    assert scope.start_time == datetime(2026, 12, 15, 0, 0)
    assert scope.end_time == datetime(2026, 12, 15, 23, 59, 59)


def test_source_scope_only_retries_with_manager_channel_and_time_range(
    monkeypatch,
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from scheduler.app.routers import report_pool

    service = AsyncMock(
        return_value={"queued": 2, "skipped": 0, "reasons": {}},
    )
    monkeypatch.setattr(report_pool, "retry_failed_batch", service)
    app = FastAPI()
    app.include_router(report_pool.router)
    caller, db = _caller(), object()
    app.dependency_overrides[report_pool.caller_identity] = lambda: caller
    app.dependency_overrides[report_pool.get_db_connection] = lambda: db
    path = "/scheduler/cron/report-pool/retry-failed-batch"
    body = {
        "sourceId": "SRC",
        "scope": "source",
        "startTime": "2026-12-15T00:00:00+08:00",
        "endTime": "2026-12-15T23:59:59+08:00",
    }
    with TestClient(app) as client:
        assert (
            client.post(path, json={**body, "endTime": None}).status_code
            == 422
        )
        assert (
            client.post(path, json={**body, "sourceId": "OTHER"}).status_code
            == 403
        )
        assert service.await_count == 0
        response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["queued"] == 2
    scope = service.await_args.args[1]
    assert (scope.source_id, scope.scope) == ("SRC", "source")
    assert scope.start_time == datetime(2026, 12, 15)
    assert scope.end_time == datetime(2026, 12, 15, 23, 59, 59)


def test_source_scope_cancels_unfinished_with_manager_channel_and_time_range(
    monkeypatch,
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from scheduler.app.routers import report_pool

    result = {
        "cancelled": 2,
        "skipped": 1,
        "reasons": {"in_flight_not_cancellable": 1},
    }
    service = AsyncMock(return_value=result)
    monkeypatch.setattr(report_pool, "cancel_unfinished", service)
    app = FastAPI()
    app.include_router(report_pool.router)
    caller, db = _caller(is_manager=False), object()
    app.dependency_overrides[report_pool.caller_identity] = lambda: caller
    app.dependency_overrides[report_pool.get_db_connection] = lambda: db
    path = "/scheduler/cron/report-pool/cancel-unfinished"
    body = {
        "sourceId": "SRC",
        "scope": "source",
        "startTime": "2026-12-14T16:00:00Z",
        "endTime": "2026-12-15T15:59:59Z",
    }
    with TestClient(app) as client:
        assert client.post(path, json=body).status_code == 403
        caller = _caller()
        assert (
            client.post(path, json={**body, "endTime": None}).status_code
            == 422
        )
        assert (
            client.post(path, json={**body, "sourceId": "OTHER"}).status_code
            == 403
        )
        service.assert_not_awaited()
        response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    assert response.json() == result
    assert service.await_count == 1
    actual_db, scope = service.await_args.args
    assert actual_db is db
    assert (scope.source_id, scope.scope) == ("SRC", "source")
    assert scope.start_time == datetime(2026, 12, 15)
    assert scope.end_time == datetime(2026, 12, 15, 23, 59, 59)


@pytest.mark.asyncio
async def test_scope_endpoints_reject_invalid_time_range(monkeypatch):
    from scheduler.app.models.report_pool import ReportPoolScopeRequest
    from scheduler.app.routers import report_pool

    service = AsyncMock()
    monkeypatch.setattr(report_pool, "rerun_batch", service)
    monkeypatch.setattr(report_pool, "cancel_unfinished", service)
    monkeypatch.setattr(report_pool, "retry_failed_batch", service)
    body = ReportPoolScopeRequest.model_validate(
        {
            "sourceId": "SRC",
            "scope": "job",
            "mainJobId": "MAIN1",
            "startTime": "2026-12-15T10:00:00+08:00",
            "endTime": "2026-12-15T09:00:00+08:00",
        },
    )

    for endpoint in (
        report_pool.rerun_report_pool_batch,
        report_pool.cancel_unfinished_report_pool,
        report_pool.retry_failed_report_pool_batch,
    ):
        with pytest.raises(HTTPException) as exc:
            await endpoint(body, _caller(), object())
        assert (exc.value.status_code, exc.value.detail) == (
            400,
            "invalid_cron_time_range",
        )
    assert service.await_count == 0


@pytest.mark.asyncio
async def test_skip_task_endpoint_enforces_manager_source_and_returns_result(
    monkeypatch,
):
    from scheduler.app.models.report_pool import ReportPoolTaskSkipRequest
    from scheduler.app.routers import report_pool

    service = AsyncMock(return_value={"skipped": 1, "reasons": {}})
    monkeypatch.setattr(report_pool, "skip_task", service)
    body = ReportPoolTaskSkipRequest.model_validate(
        {"sourceId": "SRC", "reportTaskId": 123},
    )

    with pytest.raises(HTTPException) as exc:
        await report_pool.skip_report_pool_task(
            body,
            _caller(is_manager=False),
            object(),
        )
    assert (exc.value.status_code, exc.value.detail) == (
        403,
        "cron_batch_manager_required",
    )

    with pytest.raises(HTTPException) as exc:
        await report_pool.skip_report_pool_task(
            body,
            _caller(source="OTHER"),
            object(),
        )
    assert (exc.value.status_code, exc.value.detail) == (
        403,
        "report_pool_source_forbidden",
    )
    assert service.await_count == 0

    db = object()
    response = await report_pool.skip_report_pool_task(body, _caller(), db)
    assert response.skipped == 1
    service.assert_awaited_once_with(db, "SRC", 123)


@pytest.mark.asyncio
async def test_pause_service_persists_skill_and_global_flags():
    from contextlib import asynccontextmanager

    from scheduler.app.services.cron.report_pool.pause import (
        read_pause_status,
        set_pause,
    )

    with sqlite3.connect(":memory:") as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE swe_cron_dispatch_scope_leases "
            "(source_id,provider_id,model_id,lock_owner DEFAULT '', "
            "PRIMARY KEY (source_id,provider_id,model_id))",
        )
        conn.execute(
            "CREATE TABLE swe_cron_report_pool_skill_pauses "
            "(source_id TEXT, skill_id TEXT, paused_by TEXT, paused_at TEXT, "
            "PRIMARY KEY (source_id, skill_id))",
        )

        class Db:
            @asynccontextmanager
            async def transaction(self):
                yield self

            async def execute(self, query, params=None):
                query = query.replace(
                    "ON DUPLICATE KEY UPDATE lock_owner=lock_owner",
                    "ON CONFLICT DO UPDATE SET lock_owner=lock_owner",
                )
                return conn.execute(
                    query.replace("%s", "?"),
                    params or (),
                ).rowcount

            async def fetch_all(self, query, params=None):
                return [
                    dict(row)
                    for row in conn.execute(
                        query.replace("%s", "?"),
                        params or (),
                    ).fetchall()
                ]

        db = Db()
        assert (await read_pause_status(db, "SRC"))["paused"] is False
        paused = await set_pause(
            db,
            "SRC",
            paused=True,
            skill_id="SK1",
            actor_id="alice",
        )
        assert paused == {
            "source_id": "SRC",
            "all_paused": False,
            "skill_paused": True,
            "paused": True,
        }
        other = await read_pause_status(db, "SRC", skill_id="SK2")
        assert other["skill_paused"] is False
        assert other["paused"] is False

        global_paused = await set_pause(
            db,
            "SRC",
            paused=True,
            actor_id="alice",
        )
        assert global_paused["all_paused"] is True
        assert global_paused["paused"] is True
        covered = await read_pause_status(db, "SRC", skill_id="SK2")
        assert covered["skill_paused"] is False
        assert covered["paused"] is True

        resumed = await set_pause(db, "SRC", paused=False, skill_id="SK1")
        assert resumed["skill_paused"] is False
        assert resumed["paused"] is True
        cleared = await set_pause(db, "SRC", paused=False)
        assert cleared["all_paused"] is False
        assert cleared["paused"] is False


@pytest.mark.asyncio
async def test_pause_endpoint_enforces_manager_source_and_forwards_skill(
    monkeypatch,
):
    from scheduler.app.models.report_pool import ReportPoolPauseRequest
    from scheduler.app.routers import report_pool

    service = AsyncMock(
        return_value={
            "source_id": "SRC",
            "all_paused": False,
            "skill_paused": True,
            "paused": True,
        },
    )
    monkeypatch.setattr(report_pool, "set_pause", service)
    body = ReportPoolPauseRequest.model_validate(
        {"sourceId": "SRC", "skillId": "SK1", "paused": True},
    )

    with pytest.raises(HTTPException) as exc:
        await report_pool.pause_report_pool(
            body,
            _caller(is_manager=False),
            object(),
        )
    assert (exc.value.status_code, exc.value.detail) == (
        403,
        "cron_batch_manager_required",
    )
    with pytest.raises(HTTPException) as exc:
        await report_pool.pause_report_pool(
            body,
            _caller(source="OTHER"),
            object(),
        )
    assert (exc.value.status_code, exc.value.detail) == (
        403,
        "report_pool_source_forbidden",
    )
    assert service.await_count == 0

    db = object()
    response = await report_pool.pause_report_pool(body, _caller(), db)
    assert response["skill_paused"] is True
    service.assert_awaited_once_with(
        db,
        "SRC",
        paused=True,
        skill_id="SK1",
        actor_id="",
    )


@pytest.mark.asyncio
async def test_new_endpoints_map_storage_errors_to_503(monkeypatch):
    from scheduler.app.models.report_pool import (
        ReportPoolRerunRequest,
        ReportPoolScopeRequest,
        ReportPoolTaskSkipRequest,
    )
    from scheduler.app.routers import report_pool

    for name in (
        "rerun_single",
        "rerun_batch",
        "cancel_unfinished",
        "retry_failed_batch",
        "skip_task",
        "set_pause",
    ):
        monkeypatch.setattr(
            report_pool,
            name,
            AsyncMock(side_effect=RuntimeError("storage down")),
        )
    rerun_body = ReportPoolRerunRequest.model_validate(
        {
            "sourceId": "SRC",
            "sapId": "SAP1",
            "traceId": "TR1",
            "jobId": "JOB1",
            "custUid": "C1",
            "skillId": "SK1",
        },
    )
    scope_body = ReportPoolScopeRequest.model_validate(
        {
            "sourceId": "SRC",
            "scope": "member",
            "sapId": "SAP1",
            "traceId": "TR1",
            "jobId": "JOB1",
        },
    )
    skip_body = ReportPoolTaskSkipRequest.model_validate(
        {"sourceId": "SRC", "reportTaskId": 123},
    )

    checks = [
        (report_pool.rerun_report_pool, rerun_body),
        (report_pool.rerun_report_pool_batch, scope_body),
        (report_pool.skip_report_pool_task, skip_body),
        (report_pool.cancel_unfinished_report_pool, scope_body),
        (report_pool.retry_failed_report_pool_batch, scope_body),
    ]
    from scheduler.app.models.report_pool import ReportPoolPauseRequest

    checks.append(
        (
            report_pool.pause_report_pool,
            ReportPoolPauseRequest.model_validate(
                {"sourceId": "SRC", "paused": True},
            ),
        ),
    )
    for endpoint, body in checks:
        with pytest.raises(HTTPException) as exc:
            await endpoint(body, _caller(), object())
        assert (exc.value.status_code, exc.value.detail) == (
            503,
            "report_pool_storage_unavailable",
        )
