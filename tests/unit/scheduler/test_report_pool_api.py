# -*- coding: utf-8 -*-
from scheduler.app.models.report_pool import ReportPoolEnqueueRequest
from scheduler.app.models.report_pool import ReportPoolBatchRetryRequest
from scheduler.app.routers.report_pool import _unique_customers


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

import pytest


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
