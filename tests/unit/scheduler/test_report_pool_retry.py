# -*- coding: utf-8 -*-
import sqlite3
from contextlib import asynccontextmanager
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
        if "AS total" in query:
            return {"total": 1}
        if "MAX(attempt)" in query:
            return {"max_attempt": 2}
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


AUTO_SCHEMA = """
CREATE TABLE swe_cron_report_pool_tasks (
    id INTEGER PRIMARY KEY,
    enqueue_id INTEGER NOT NULL,
    sap_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    custuid TEXT NOT NULL,
    bbk TEXT,
    cust_name TEXT,
    factory_trace_id TEXT,
    job_level INTEGER,
    enqueue_time TEXT,
    status TEXT,
    retry_kind TEXT,
    attempt INTEGER,
    finished_at TEXT,
    error_type TEXT,
    task_id TEXT,
    not_before_at TEXT
);
CREATE TABLE swe_cron_subtasks (
    trace_id TEXT, task_id TEXT, task_type TEXT, custuid TEXT,
    skill_id TEXT, status TEXT, error_type TEXT
);
"""


class AutoRetrySqliteDb:
    """自动重试扫描的 sqlite 适配：替换 MySQL 的 DATE_SUB 与 FOR UPDATE。"""

    def __init__(self, connection):
        self.connection = connection
        self.connection.row_factory = sqlite3.Row

    @staticmethod
    def _params(params):
        return tuple(
            (
                value.strftime("%Y-%m-%d %H:%M:%S")
                if isinstance(value, datetime)
                else value
            )
            for value in (params or ())
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    @asynccontextmanager
    async def transaction(self):
        try:
            yield self
        except BaseException:
            self.connection.rollback()
            raise
        self.connection.commit()

    async def fetch_all(self, query, params=None):
        if "DATE_SUB(%s, INTERVAL 5 MINUTE)" in query:
            query = query.replace("DATE_SUB(%s, INTERVAL 5 MINUTE)", "%s")
            unknown, now, limit = params
            params = (unknown, now - timedelta(minutes=5), limit)
        sql = query.replace(" FOR UPDATE", "").replace("%s", "?")
        cursor = self.connection.execute(sql, self._params(params))
        return [dict(row) for row in cursor.fetchall()]

    async def fetch_one(self, query, params=None):
        rows = await self.fetch_all(query, params)
        return rows[0] if rows else None

    async def execute(self, query, params=None):
        sql = query.replace(" FOR UPDATE", "").replace("%s", "?")
        return self.connection.execute(sql, self._params(params)).rowcount


def add_auto_failed(
    connection,
    *,
    row_id,
    enqueue_id=1,
    attempt=1,
    retry_kind="auto",
    trace_id="TR1",
    custuid="C1",
    skill_id="SK1",
    error_type=None,
):
    finished = (datetime.now() - timedelta(minutes=10)).strftime(
        "%Y-%m-%d %H:%M:%S",
    )
    task_id = f"T{row_id}"
    connection.execute(
        "INSERT INTO swe_cron_report_pool_tasks "
        "(id,enqueue_id,sap_id,source_id,trace_id,job_id,skill_id,custuid,bbk,"
        "cust_name,factory_trace_id,job_level,enqueue_time,status,retry_kind,"
        "attempt,finished_at,error_type,task_id,not_before_at) "
        "VALUES (?,?,'SAP1','SRC',?,'JOB1',?,?,'110','C*','FACTORY',2,"
        "'2026-12-15 08:00:00','failed',?,?,?,?,?,NULL)",
        (
            row_id,
            enqueue_id,
            trace_id,
            skill_id,
            custuid,
            retry_kind,
            attempt,
            finished,
            error_type,
            task_id,
        ),
    )
    if error_type is None:
        connection.execute(
            "INSERT INTO swe_cron_subtasks "
            "(trace_id,task_id,task_type,custuid,skill_id,status,error_type) "
            "VALUES (?,?,'plan',?,?,'FAIL','Prompt')",
            (trace_id, task_id, custuid, skill_id),
        )


def fail_latest_attempt(
    connection,
    *,
    trace_id="TR1",
    custuid="C1",
    skill_id="SK1",
    error_type=None,
):
    latest = connection.execute(
        "SELECT id FROM swe_cron_report_pool_tasks "
        "WHERE trace_id=? AND custuid=? AND skill_id=? "
        "ORDER BY id DESC LIMIT 1",
        (trace_id, custuid, skill_id),
    ).fetchone()
    finished = (datetime.now() - timedelta(minutes=10)).strftime(
        "%Y-%m-%d %H:%M:%S",
    )
    task_id = f"T{latest['id']}"
    connection.execute(
        "UPDATE swe_cron_report_pool_tasks SET status='failed', task_id=?, "
        "finished_at=?, error_type=? WHERE id=?",
        (task_id, finished, error_type, latest["id"]),
    )
    if error_type is None:
        connection.execute(
            "INSERT INTO swe_cron_subtasks "
            "(trace_id,task_id,task_type,custuid,skill_id,status,error_type) "
            "VALUES (?,?,'plan',?,?,'FAIL','Prompt')",
            (trace_id, task_id, custuid, skill_id),
        )


def auto_rows(connection):
    return [
        dict(row)
        for row in connection.execute(
            "SELECT * FROM swe_cron_report_pool_tasks ORDER BY id",
        ).fetchall()
    ]


@pytest.mark.asyncio
async def test_auto_retry_round_caps_at_two_auto_retries():
    from scheduler.app.services.cron.report_pool.retry import (
        enqueue_due_auto_retries,
    )

    with sqlite3.connect(":memory:") as connection:
        connection.executescript(AUTO_SCHEMA)
        add_auto_failed(connection, row_id=1, attempt=1)
        db = AutoRetrySqliteDb(connection)

        assert await enqueue_due_auto_retries(db) == 1
        fail_latest_attempt(connection)
        assert await enqueue_due_auto_retries(db) == 1
        fail_latest_attempt(connection)
        # 本轮 auto/rerun 行已有 3 行（含首行），不再自动重试。
        assert await enqueue_due_auto_retries(db) == 0

        rows = auto_rows(connection)
        assert [
            (row["attempt"], row["retry_kind"], row["status"]) for row in rows
        ] == [
            (1, "auto", "failed"),
            (2, "auto", "failed"),
            (3, "auto", "failed"),
        ]


@pytest.mark.asyncio
async def test_manual_retry_does_not_consume_auto_retry_quota():
    from scheduler.app.services.cron.report_pool.retry import (
        enqueue_due_auto_retries,
    )

    with sqlite3.connect(":memory:") as connection:
        connection.executescript(AUTO_SCHEMA)
        add_auto_failed(connection, row_id=1, attempt=1, retry_kind="auto")
        add_auto_failed(connection, row_id=2, attempt=2, retry_kind="auto")
        add_auto_failed(connection, row_id=3, attempt=3, retry_kind="manual")
        db = AutoRetrySqliteDb(connection)

        # 自动/重跑行 2 行 < 3；手动 row 不占自动重试额度。
        assert await enqueue_due_auto_retries(db) == 1
        rows = auto_rows(connection)
        assert len(rows) == 4
        retried = rows[-1]
        assert retried["attempt"] == 4
        assert retried["retry_kind"] == "auto"
        assert retried["enqueue_id"] == 1

        fail_latest_attempt(connection)
        # 此时本轮 auto/rerun 行 3 行，达到上限。
        assert await enqueue_due_auto_retries(db) == 0


@pytest.mark.asyncio
async def test_rerun_opens_new_auto_retry_round():
    from scheduler.app.services.cron.report_pool.retry import (
        enqueue_due_auto_retries,
    )

    with sqlite3.connect(":memory:") as connection:
        connection.executescript(AUTO_SCHEMA)
        add_auto_failed(connection, row_id=1, attempt=1)
        add_auto_failed(connection, row_id=2, attempt=2)
        add_auto_failed(connection, row_id=3, attempt=3)
        add_auto_failed(connection, row_id=4, attempt=4, retry_kind="rerun")
        db = AutoRetrySqliteDb(connection)

        assert await enqueue_due_auto_retries(db) == 1
        assert auto_rows(connection)[-1]["attempt"] == 5
        assert auto_rows(connection)[-1]["retry_kind"] == "auto"

        fail_latest_attempt(connection)
        assert await enqueue_due_auto_retries(db) == 1
        assert auto_rows(connection)[-1]["attempt"] == 6

        fail_latest_attempt(connection)
        assert await enqueue_due_auto_retries(db) == 0
        assert len(auto_rows(connection)) == 6


@pytest.mark.asyncio
async def test_new_enqueue_opens_new_round_and_attempt_uses_lineage_max():
    from scheduler.app.services.cron.report_pool.retry import (
        enqueue_due_auto_retries,
    )

    with sqlite3.connect(":memory:") as connection:
        connection.executescript(AUTO_SCHEMA)
        add_auto_failed(connection, row_id=1, enqueue_id=1, attempt=1)
        add_auto_failed(connection, row_id=2, enqueue_id=1, attempt=2)
        add_auto_failed(connection, row_id=3, enqueue_id=1, attempt=3)
        add_auto_failed(connection, row_id=4, enqueue_id=2, attempt=1)
        db = AutoRetrySqliteDb(connection)

        assert await enqueue_due_auto_retries(db) == 1
        rows = auto_rows(connection)
        assert len(rows) == 5
        retried = rows[-1]
        # 新 enqueue 开启新轮次；attempt 取谱系最大 attempt+1，enqueue_id 取最新行。
        assert retried["enqueue_id"] == 2
        assert retried["attempt"] == 4
        assert retried["retry_kind"] == "auto"
        assert retried["status"] == "queued"
        assert retried["factory_trace_id"] == "FACTORY"
        assert retried["bbk"] == "110"
        assert retried["cust_name"] == "C*"
        assert retried["enqueue_time"] == "2026-12-15 08:00:00"
        assert retried["not_before_at"] is not None
