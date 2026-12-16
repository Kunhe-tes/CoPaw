# -*- coding: utf-8 -*-
import pytest


class FakeTx:
    def __init__(self, latest, inflight=None):
        self.latest = latest
        self.inflight = inflight
        self.inserts = []

    async def fetch_one(self, query, params=None):
        if "ORDER BY id DESC" in query:
            return self.latest
        if "status IN" in query:
            return self.inflight
        if "MAX(attempt)" in query:
            return {"max_attempt": self.latest.get("attempt")}
        raise AssertionError(query)

    async def execute(self, query, params):
        self.inserts.append((query, params))
        return 1


def target():
    return {
        "source_id": "RMASSIST",
        "sap_id": "SAP1",
        "trace_id": "TRACE1",
        "job_id": "JOB1",
        "custuid": "C1",
        "skill_id": "SK1",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error_type", "confirmation"),
    [(None, None), ("HTTP", None), ("report_dispatch_outcome_unknown", 2)],
)
async def test_manual_retry_queues_after_failure(error_type, confirmation):
    from scheduler.app.services.cron.report_pool.retry import (
        retry_report_pool_tasks,
    )

    tx = FakeTx(
        {
            "id": 2,
            "status": "failed",
            "error_type": error_type,
            "attempt": 3,
            "enqueue_id": 1,
            "source_id": "RMASSIST",
            "sap_id": "SAP1",
            "trace_id": "TRACE1",
            "job_id": "JOB1",
            "skill_id": "SK1",
            "bbk": "110",
            "custuid": "C1",
            "cust_name": "C*",
            "factory_trace_id": "TRACE",
            "job_level": 1,
            "enqueue_time": None,
        },
    )
    result = await retry_report_pool_tasks(
        tx,
        [target()],
        confirmed_report_task_id=confirmation,
    )
    assert result == {"queued": 1, "skipped": 0, "reasons": {}}
    assert tx.inserts[0][1][-2:] == (4, tx.inserts[0][1][-1])


@pytest.mark.asyncio
async def test_manual_retry_skips_inflight_and_non_failed():
    from scheduler.app.services.cron.report_pool.retry import (
        retry_report_pool_tasks,
    )

    inflight = FakeTx({"id": 2, "status": "failed", "attempt": 1}, {"id": 8})
    result = await retry_report_pool_tasks(inflight, [target()])
    assert result["reasons"] == {"attempt_in_progress": 1}

    current = FakeTx({"status": "success", "attempt": 1})
    result = await retry_report_pool_tasks(current, [target()])
    assert result["reasons"] == {"latest_not_failed": 1}

    delayed = FakeTx({"status": "queued", "retry_kind": "auto", "attempt": 2})
    result = await retry_report_pool_tasks(delayed, [target()])
    assert result["reasons"] == {"latest_not_failed": 1}
    assert delayed.inserts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("confirmation", [None, 6])
async def test_manual_retry_requires_confirmation_for_unknown_handoff(
    confirmation,
):
    from scheduler.app.services.cron.report_pool.retry import (
        retry_report_pool_tasks,
    )

    tx = FakeTx(
        {
            "id": 7,
            "status": "failed",
            "error_type": "report_dispatch_outcome_unknown",
        },
    )
    result = await retry_report_pool_tasks(
        tx,
        [target()],
        confirmed_report_task_id=confirmation,
    )
    assert result["reasons"] == {"dispatch_outcome_confirmation_required": 1}
    assert tx.inserts == []
