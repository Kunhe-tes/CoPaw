# -*- coding: utf-8 -*-
import sqlite3
from datetime import datetime, timedelta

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


class AutoRetryTx:
    def __init__(self, row):
        self.row = row
        self.inserted = []

    async def fetch_one(self, query, params):
        if "FOR UPDATE" in query:
            return self.row
        if "id>%s" in query:
            return None
        if "COUNT(*) AS total" in query:
            return {"total": 2}
        if "MAX(attempt)" in query:
            return {"latest_attempt": 2}
        raise AssertionError(query)

    async def execute(self, query, params):
        self.inserted.append((query, params))
        return 1


class AutoRetryDb(AutoRetryTx):
    def __init__(self, row):
        super().__init__(row)
        self.row = row

    async def fetch_all(self, *_args):
        return [self.row]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def acquire(self):
        return self

    async def begin(self):
        pass

    async def commit(self):
        pass

    async def rollback(self):
        pass

    def transaction(self):
        return self


@pytest.mark.asyncio
async def test_auto_retry_creates_next_queued_attempt_after_backoff():
    from scheduler.app.services.cron.report_pool.retry import (
        enqueue_due_auto_retries,
    )

    row = {
        "id": 3,
        "status": "failed",
        "enqueue_id": 1,
        "sap_id": "SAP1",
        "source_id": "SRC",
        "trace_id": "TR1",
        "job_id": "JOB1",
        "skill_id": "SK1",
        "custuid": "C1",
        "bbk": "110",
        "cust_name": None,
        "factory_trace_id": "TRACE",
        "job_level": 0,
        "enqueue_time": None,
    }
    db = AutoRetryDb(row)
    assert await enqueue_due_auto_retries(db) == 1
    assert db.inserted[0][1][-2] == 3
    assert "'queued','auto'" in db.inserted[0][0]


@pytest.mark.asyncio
async def test_auto_retry_scan_skips_exhausted_and_uncertain_rows_before_limit():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        OUTCOME_UNKNOWN,
    )
    from scheduler.app.services.cron.report_pool.retry import (
        enqueue_due_auto_retries,
    )

    with sqlite3.connect(":memory:") as connection:
        connection.row_factory = sqlite3.Row
        connection.execute(
            "CREATE TABLE swe_cron_report_pool_tasks "
            "(id,enqueue_id,sap_id,source_id,trace_id,job_id,skill_id,"
            "custuid,bbk,cust_name,job_level,enqueue_time,status,retry_kind,"
            "finished_at,error_type,attempt)",
        )
        finished = datetime.now() - timedelta(minutes=10)
        connection.executemany(
            "INSERT INTO swe_cron_report_pool_tasks VALUES "
            "(?,?,'SAP1','SRC',?,'JOB1','SK1','C1','110',NULL,0,NULL,"
            "'failed','auto',?,?,?)",
            [
                (1, 1, "exhausted", finished, None, 1),
                (2, 1, "exhausted", finished, None, 2),
                (3, 1, "exhausted", finished, None, 3),
                (4, 2, "uncertain", finished, OUTCOME_UNKNOWN, 1),
                (0, 4, "non-prompt", finished, None, 1),
                (5, 3, "eligible", finished, None, 1),
            ],
        )
        connection.executescript("""
            CREATE TABLE swe_cron_subtasks (trace_id, task_id, task_type, custuid, skill_id, status, error_type);
            ALTER TABLE swe_cron_report_pool_tasks ADD COLUMN task_id;
            ALTER TABLE swe_cron_report_pool_tasks ADD COLUMN factory_trace_id;
            UPDATE swe_cron_report_pool_tasks SET task_id=id, factory_trace_id='TRACE';
            INSERT INTO swe_cron_subtasks
            SELECT trace_id, task_id, 'plan', custuid, skill_id, 'FAIL', 'Prompt'
            FROM swe_cron_report_pool_tasks;
            UPDATE swe_cron_subtasks SET error_type='HTTP' WHERE trace_id='non-prompt';
        """)
        eligible = dict(
            connection.execute(
                "SELECT * FROM swe_cron_report_pool_tasks WHERE id=5",
            ).fetchone(),
        )

        class Db(AutoRetryDb):
            async def fetch_all(self, query, params):
                sql = query.replace("DATE_SUB(%s, INTERVAL 5 MINUTE)", "%s")
                unknown, now, limit = params
                rows = connection.execute(
                    sql.replace("%s", "?"),
                    (unknown, now - timedelta(minutes=5), limit),
                ).fetchall()
                assert [row["id"] for row in rows] == [5]
                return rows

        assert await enqueue_due_auto_retries(Db(eligible), limit=1) == 1
