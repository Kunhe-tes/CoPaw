# -*- coding: utf-8 -*-
import sqlite3
from contextlib import asynccontextmanager

import pytest

from monitor.app.services.subtask.query_service import QueryService


class SettlementDb:
    """Run settlement SQL in SQLite with MySQL time and lock syntax adapted."""

    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self

    @asynccontextmanager
    async def cursor(self):
        yield self

    async def begin(self):
        self.conn.execute("BEGIN")

    async def commit(self):
        self.conn.commit()

    async def rollback(self):
        self.conn.rollback()

    async def execute(self, sql, params):
        self.result = self.conn.execute(
            sql.replace("%s", "?")
            .replace(" FOR UPDATE", "")
            .replace("NOW()", "'2026-12-16 10:00:00'")
            .replace(
                "DATE_ADD(finished_at, INTERVAL 5 MINUTE)",
                "datetime(finished_at, '+5 minutes')",
            ),
            params,
        )
        self.rowcount = self.result.rowcount
        return self.rowcount

    async def fetchone(self):
        return self.result.fetchone()

    async def fetchall(self):
        return self.result.fetchall()


@pytest.fixture
def conn():
    with sqlite3.connect(":memory:", isolation_level=None) as db:
        db.executescript("""
            CREATE TABLE swe_cron_report_pool_tasks (
                id INTEGER PRIMARY KEY, enqueue_id, source_id, trace_id, job_id,
                skill_id, sap_id, bbk, custuid, cust_name, factory_trace_id,
                job_level, enqueue_time, status, retry_kind, attempt,
                not_before_at, finished_at, error_type, error_reason, updated_at,
                task_id, UNIQUE (enqueue_id, custuid, attempt)
            );
            CREATE TABLE swe_cron_subtasks (
                trace_id, task_id, task_type, custuid, skill_id, status, error_type
            );
        """)
        yield db


def add_attempt(conn, status, kind, attempt, enqueue_id=1):
    report_id = conn.execute(
        "INSERT INTO swe_cron_report_pool_tasks "
        "(enqueue_id,source_id,trace_id,job_id,skill_id,sap_id,bbk,custuid,"
        "factory_trace_id,job_level,enqueue_time,status,retry_kind,attempt) "
        "VALUES (?,'SRC','TRACE','JOB','SK','SAP','110','C','FACTORY',3,"
        "'2026-12-15 08:00:00',?,?,?)",
        (enqueue_id, status, kind, attempt),
    ).lastrowid
    if status == "running":
        conn.execute(
            "UPDATE swe_cron_report_pool_tasks SET task_id=? WHERE id=?",
            (f"TASK{report_id}", report_id),
        )
        conn.execute(
            "INSERT INTO swe_cron_subtasks VALUES ('TRACE',?,'plan','C',NULL,"
            "'PART_SUC','PromptError')",
            (f"TASK{report_id}",),
        )
    return report_id


async def fail(conn, report_id, error_type="PromptError"):
    service = QueryService(db=SettlementDb(conn))
    return await service._settle_report_row(
        report_id,
        "failed",
        {"error_type": error_type},
    )


def queued(conn):
    return conn.execute(
        "SELECT enqueue_id,attempt,retry_kind,not_before_at,factory_trace_id,"
        "job_level,enqueue_time FROM swe_cron_report_pool_tasks WHERE status='queued'",
    ).fetchall()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("history", "enqueue_id", "expected"),
    [
        ([], 1, True),
        ([(1, "auto")], 1, True),
        ([(1, "auto"), (1, "auto")], 1, False),
        ([(1, "auto"), (1, "auto"), (1, "manual")], 1, False),
        ([(1, "auto"), (1, "manual")], 1, True),
        ([(1, "auto"), (1, "auto"), (1, "auto"), (1, "rerun")], 1, True),
        ([(1, "auto"), (1, "auto"), (1, "auto")], 2, True),
    ],
)
async def test_prompt_failure_queues_one_delayed_retry_within_round_quota(
    conn,
    history,
    enqueue_id,
    expected,
):
    for attempt, (previous_enqueue, kind) in enumerate(history, start=1):
        add_attempt(conn, "failed", kind, attempt, previous_enqueue)
    report_id = add_attempt(
        conn,
        "running",
        "auto",
        len(history) + 1,
        enqueue_id,
    )

    assert await fail(conn, report_id) == 1
    assert await fail(conn, report_id) == 0
    if expected:
        assert queued(conn) == [
            (
                enqueue_id,
                len(history) + 2,
                "auto",
                "2026-12-16 10:05:00",
                "FACTORY",
                3,
                "2026-12-15 08:00:00",
            ),
        ]
    else:
        assert queued(conn) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "condition",
    ["other_error", "other_skill", "newer_attempt", "unknown"],
)
async def test_ineligible_failure_is_settled_without_retry(conn, condition):
    report_id = add_attempt(conn, "running", "auto", 1)
    error = "PromptError"
    if condition == "other_error":
        error = "FactoryError"
        conn.execute("UPDATE swe_cron_subtasks SET error_type=?", (error,))
    if condition == "other_skill":
        conn.execute("UPDATE swe_cron_subtasks SET skill_id='OTHER'")
    if condition == "newer_attempt":
        add_attempt(conn, "running", "manual", 2)
    if condition == "unknown":
        error = "report_dispatch_outcome_unknown"

    assert await fail(conn, report_id, error) == 1
    assert queued(conn) == []


@pytest.mark.asyncio
async def test_insert_failure_rolls_back_the_settlement_and_can_be_retried(
    conn,
):
    report_id = add_attempt(conn, "running", "auto", 1)
    conn.executescript("""
        CREATE TRIGGER fail_insert BEFORE INSERT ON swe_cron_report_pool_tasks
        BEGIN SELECT RAISE(ABORT, 'insert failed'); END;
    """)

    with pytest.raises(sqlite3.IntegrityError, match="insert failed"):
        await fail(conn, report_id)
    assert conn.execute(
        "SELECT status FROM swe_cron_report_pool_tasks",
    ).fetchone() == ("running",)
    conn.execute("DROP TRIGGER fail_insert")
    assert await fail(conn, report_id) == 1
    assert len(queued(conn)) == 1
