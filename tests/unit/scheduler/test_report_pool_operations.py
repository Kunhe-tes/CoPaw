# -*- coding: utf-8 -*-
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest

from scheduler.app.services.cron.report_pool import operations
from scheduler.app.services.cron.report_pool.main_job import (
    resolve_main_job_id,
    resolve_main_job_ids,
)
from scheduler.app.services.cron.report_pool.operations import (
    ReportPoolScope,
    beijing_naive,
    cancel_unfinished,
    rerun_batch,
    rerun_single,
    retry_failed_batch,
    skip_task,
)
from scheduler.app.services.cron.report_pool.retry import (
    retry_report_pool_tasks,
)

NOW_TEXT = "2026-12-15 10:00:00"

SCHEMA = """
CREATE TABLE swe_cron_report_pool_tasks (
    id INTEGER PRIMARY KEY,
    enqueue_id INTEGER NOT NULL,
    source_id TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    sap_id TEXT NOT NULL,
    bbk TEXT,
    custuid TEXT NOT NULL,
    cust_name TEXT,
    factory_trace_id TEXT,
    job_level INTEGER,
    enqueue_time TEXT,
    status TEXT,
    retry_kind TEXT,
    attempt INTEGER,
    task_id TEXT,
    dispatch_token TEXT,
    not_before_at TEXT,
    started_at TEXT,
    finished_at TEXT,
    error_type TEXT,
    error_reason TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE swe_cron_execution_runs (
    execution_id TEXT PRIMARY KEY,
    tenant_id TEXT,
    source_id TEXT,
    agent_id TEXT,
    job_id TEXT,
    trace_id TEXT
);
CREATE TABLE swe_cron_managed_batch_members (
    member_id TEXT PRIMARY KEY,
    batch_id TEXT,
    tenant_id TEXT,
    source_id TEXT,
    agent_id TEXT,
    job_id TEXT,
    initial_execution_id TEXT,
    current_execution_id TEXT
);
CREATE TABLE swe_cron_managed_trigger_receipts (
    receipt_id TEXT PRIMARY KEY,
    batch_id TEXT,
    tenant_id TEXT,
    source_id TEXT,
    agent_id TEXT,
    job_id TEXT,
    created_at TEXT
);
CREATE TABLE swe_cron_jobs_v2 (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    tenant_id TEXT,
    source_id TEXT,
    management_owner TEXT,
    deleted_at TEXT,
    parent_job_id TEXT
);
"""

REPORT_FIELDS = (
    "id",
    "enqueue_id",
    "source_id",
    "trace_id",
    "job_id",
    "skill_id",
    "sap_id",
    "bbk",
    "custuid",
    "cust_name",
    "factory_trace_id",
    "job_level",
    "enqueue_time",
    "status",
    "retry_kind",
    "attempt",
    "task_id",
    "dispatch_token",
    "not_before_at",
    "started_at",
    "finished_at",
    "error_type",
    "error_reason",
    "created_at",
    "updated_at",
)


class SqliteTx:
    def __init__(self, connection):
        self.connection = connection

    @staticmethod
    def _params(params):
        converted = []
        for value in params or ():
            if isinstance(value, datetime):
                converted.append(value.strftime("%Y-%m-%d %H:%M:%S"))
            else:
                converted.append(value)
        return tuple(converted)

    async def fetch_all(self, query, params=None):
        sql = query.replace(" FOR UPDATE", "").replace("%s", "?")
        cursor = self.connection.execute(sql, self._params(params))
        return [dict(row) for row in cursor.fetchall()]

    async def fetch_one(self, query, params=None):
        rows = await self.fetch_all(query, params)
        return rows[0] if rows else None

    async def execute(self, query, params=None):
        sql = query.replace(" FOR UPDATE", "").replace("%s", "?")
        cursor = self.connection.execute(sql, self._params(params))
        return cursor.rowcount


class SqliteDb(SqliteTx):
    def __init__(self, connection, now=NOW_TEXT):
        super().__init__(connection)
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function("NOW", 0, lambda: now)
        self.commits = 0
        self.rollbacks = 0

    @asynccontextmanager
    async def transaction(self):
        try:
            yield self
        except BaseException:
            self.rollbacks += 1
            raise
        self.connection.commit()
        self.commits += 1

    async def fetch_all(self, query, params=None):
        return await SqliteTx.fetch_all(self, query, params)

    async def fetch_one(self, query, params=None):
        return await SqliteTx.fetch_one(self, query, params)

    async def execute(self, query, params=None):
        return await SqliteTx.execute(self, query, params)


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    connection.executescript(SCHEMA)
    try:
        yield connection
    finally:
        connection.close()


def add_report(connection, **overrides):
    row = {
        "id": None,
        "enqueue_id": 1,
        "source_id": "SRC",
        "trace_id": "TR1",
        "job_id": "JOB1",
        "skill_id": "SK1",
        "sap_id": "SAP1",
        "bbk": "110",
        "custuid": "C1",
        "cust_name": "C*",
        "factory_trace_id": "FACTORY1",
        "job_level": 3,
        "enqueue_time": "2026-12-15 09:00:00",
        "status": "queued",
        "retry_kind": "auto",
        "attempt": 1,
        "task_id": None,
        "dispatch_token": None,
        "not_before_at": None,
        "started_at": None,
        "finished_at": None,
        "error_type": None,
        "error_reason": None,
        "created_at": "2026-12-15 09:00:00",
        "updated_at": None,
    }
    row.update(overrides)
    connection.execute(
        "INSERT INTO swe_cron_report_pool_tasks ("
        + ",".join(REPORT_FIELDS)
        + ") VALUES ("
        + ",".join(["?"] * len(REPORT_FIELDS))
        + ")",
        tuple(row[field] for field in REPORT_FIELDS),
    )
    if row["id"] is None:
        return connection.execute(
            "SELECT last_insert_rowid() AS id",
        ).fetchone()[0]
    return row["id"]


def report_rows(connection, **where):
    clauses = " AND ".join(f"{key}=?" for key in where) or "1=1"
    return [
        dict(row)
        for row in connection.execute(
            f"SELECT * FROM swe_cron_report_pool_tasks WHERE {clauses} ORDER BY id",
            tuple(where.values()),
        ).fetchall()
    ]


def link_to_main_job(
    connection,
    *,
    sap_id,
    trace_id,
    job_id,
    agent_id,
    batch_id,
    main_job_id,
    source_id="SRC",
    execution_id=None,
    use_current=False,
    receipt_id=None,
    created_at="2026-12-15 09:00:00",
):
    execution_id = execution_id or f"EX-{job_id}"
    connection.execute(
        "INSERT INTO swe_cron_execution_runs "
        "(execution_id,tenant_id,source_id,agent_id,job_id,trace_id) "
        "VALUES (?,?,?,?,?,?)",
        (execution_id, sap_id, source_id, agent_id, job_id, trace_id),
    )
    connection.execute(
        "INSERT INTO swe_cron_managed_batch_members "
        "(member_id,batch_id,tenant_id,source_id,agent_id,job_id,"
        "initial_execution_id,current_execution_id) VALUES (?,?,?,?,?,?,?,?)",
        (
            f"M-{batch_id}-{job_id}",
            batch_id,
            sap_id,
            source_id,
            agent_id,
            job_id,
            None if use_current else execution_id,
            execution_id if use_current else None,
        ),
    )
    connection.execute(
        "INSERT INTO swe_cron_managed_trigger_receipts "
        "(receipt_id,batch_id,tenant_id,source_id,agent_id,job_id,created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (
            receipt_id or f"R-{batch_id}",
            batch_id,
            sap_id,
            source_id,
            agent_id,
            main_job_id,
            created_at,
        ),
    )


def add_job_definition(
    connection,
    *,
    job_id,
    parent_job_id,
    tenant_id="SAP1",
    source_id="SRC",
    management_owner="scheduler",
    deleted_at=None,
):
    connection.execute(
        "INSERT INTO swe_cron_jobs_v2 "
        "(job_id,tenant_id,source_id,management_owner,deleted_at,parent_job_id) "
        "VALUES (?,?,?,?,?,?)",
        (
            job_id,
            tenant_id,
            source_id,
            management_owner,
            deleted_at,
            parent_job_id,
        ),
    )


def identity(trace_id="TR1", job_id="JOB1", custuid="C1", skill_id="SK1"):
    return {
        "source_id": "SRC",
        "sap_id": "SAP1",
        "trace_id": trace_id,
        "job_id": job_id,
        "custuid": custuid,
        "skill_id": skill_id,
    }


def member_scope(trace_id="TR1", job_id="JOB1"):
    return ReportPoolScope(
        source_id="SRC",
        scope="member",
        sap_id="SAP1",
        trace_id=trace_id,
        job_id=job_id,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "status"),
    [("retry", "failed"), ("rerun", "success")],
)
async def test_single_action_rejects_a_superseded_attempt(
    conn,
    action,
    status,
):
    db = SqliteDb(conn)
    selected = add_report(conn, status=status)
    add_report(
        conn,
        status=status,
        enqueue_id=2,
        enqueue_time="2026-12-16 09:00:00",
    )
    target = {**identity(), "expected_report_task_id": selected}
    if action == "retry":
        result = await retry_report_pool_tasks(db, [target])
    else:
        result = await rerun_single(db, target)
    assert result == {
        "queued": 0,
        "skipped": 1,
        "reasons": {"report_attempt_changed": 1},
    }
    assert len(report_rows(conn)) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "status", "count_field"),
    [
        (rerun_batch, "success", "queued"),
        (retry_failed_batch, "failed", "queued"),
        (cancel_unfinished, "queued", "cancelled"),
    ],
)
async def test_batch_reports_committed_work_when_a_later_write_fails(
    conn,
    monkeypatch,
    action,
    status,
    count_field,
):
    db = SqliteDb(conn)
    for customer in ("C1", "C2", "C3"):
        add_report(conn, custuid=customer, status=status)
    conn.commit()
    execute = db.execute
    writes = 0

    async def fail_second_write(query, params=None):
        nonlocal writes
        writes += 1
        if writes == 2:
            raise RuntimeError("storage unavailable")
        return await execute(query, params)

    monkeypatch.setattr(db, "execute", fail_second_write)
    result = await action(db, member_scope())
    assert result == {
        count_field: 1,
        "skipped": 2,
        "reasons": {"storage_error": 2},
    }
    assert db.commits == 1
    assert db.rollbacks == 1
    assert writes == 2


# ---------------------------------------------------------------------------
# 主任务归属解析（decisions 0.7，与 Monitor 同口径）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_main_job_resolution_prefers_confirmed_receipt_chain(conn):
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR1",
        job_id="JOB1",
        agent_id="AG1",
        batch_id="B1",
        main_job_id="MAIN1",
    )
    # jobs_v2 兜底存在不同父任务时，已确认批次归属优先。
    add_job_definition(conn, job_id="JOB1", parent_job_id="FALLBACK")
    db = SqliteDb(conn)

    assert await resolve_main_job_id(db, identity()) == "MAIN1"


@pytest.mark.asyncio
async def test_main_job_resolution_matches_current_execution_id(conn):
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR1",
        job_id="JOB1",
        agent_id="AG1",
        batch_id="B1",
        main_job_id="MAIN-CURRENT",
        use_current=True,
    )
    db = SqliteDb(conn)

    assert await resolve_main_job_id(db, identity()) == "MAIN-CURRENT"


@pytest.mark.asyncio
async def test_main_job_resolution_uses_latest_receipt_deterministically(conn):
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR1",
        job_id="JOB1",
        agent_id="AG1",
        batch_id="B1",
        main_job_id="MAIN-OLD",
        receipt_id="R1",
        execution_id="EX-B1",
        created_at="2026-12-15 08:00:00",
    )
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR1",
        job_id="JOB1",
        agent_id="AG1",
        batch_id="B2",
        main_job_id="MAIN-NEW",
        execution_id="EX-B2",
        receipt_id="R2",
        created_at="2026-12-15 09:00:00",
    )
    db = SqliteDb(conn)

    assert await resolve_main_job_id(db, identity()) == "MAIN-NEW"


@pytest.mark.asyncio
async def test_main_job_resolution_falls_back_to_unique_scheduler_parent(conn):
    add_job_definition(conn, job_id="JOB1", parent_job_id="PARENT1")
    db = SqliteDb(conn)

    assert await resolve_main_job_id(db, identity()) == "PARENT1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("definitions", "expected"),
    [
        (
            [
                {"management_owner": "scheduler", "parent_job_id": "PARENT-A"},
                {"management_owner": "scheduler", "parent_job_id": "PARENT-B"},
            ],
            "JOB1",
        ),
        (
            [
                {
                    "management_owner": "legacy",
                    "parent_job_id": "PARENT-LEGACY",
                },
            ],
            "JOB1",
        ),
        (
            [
                {
                    "management_owner": "scheduler",
                    "parent_job_id": "PARENT-DELETED",
                    "deleted_at": "2026-12-01 00:00:00",
                },
            ],
            "JOB1",
        ),
        (
            [
                {
                    "management_owner": "scheduler",
                    "parent_job_id": "",
                },
            ],
            "JOB1",
        ),
        ([], "JOB1"),
    ],
)
async def test_main_job_resolution_fallback_requires_unique_managed_parent(
    conn,
    definitions,
    expected,
):
    for definition in definitions:
        add_job_definition(conn, job_id="JOB1", **definition)
    db = SqliteDb(conn)

    assert await resolve_main_job_id(db, identity()) == expected


@pytest.mark.asyncio
async def test_main_job_resolution_does_not_merge_same_ids_across_identity(
    conn,
):
    # 同 trace/job 但不同 source/tenant 的批次关系不得合并。
    link_to_main_job(
        conn,
        sap_id="SAP2",
        trace_id="TR1",
        job_id="JOB1",
        agent_id="AG1",
        batch_id="B-OTHER",
        main_job_id="MAIN-OTHER-TENANT",
        execution_id="EX-OTHER-TENANT",
    )
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR1",
        job_id="JOB1",
        agent_id="AG1",
        batch_id="B-OTHER-SRC",
        main_job_id="MAIN-OTHER-SOURCE",
        source_id="OTHER",
        execution_id="EX-OTHER-SOURCE",
    )
    add_job_definition(
        conn,
        job_id="JOB1",
        parent_job_id="PARENT-OTHER-TENANT",
        tenant_id="SAP2",
    )
    add_job_definition(
        conn,
        job_id="JOB1",
        parent_job_id="PARENT-OTHER-SOURCE",
        source_id="OTHER",
    )
    db = SqliteDb(conn)

    assert await resolve_main_job_id(db, identity()) == "JOB1"


@pytest.mark.asyncio
async def test_main_job_resolution_batches_with_identity_cache(conn):
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR1",
        job_id="JOB1",
        agent_id="AG1",
        batch_id="B1",
        main_job_id="MAIN1",
    )
    add_job_definition(conn, job_id="JOB2", parent_job_id="MAIN2")
    db = SqliteDb(conn)

    resolved = await resolve_main_job_ids(
        db,
        [
            identity(),
            identity(),  # 同一身份只解析一次（命中缓存）
            identity(trace_id="TR2", job_id="JOB2", custuid="C2"),
        ],
    )

    assert resolved[("SRC", "SAP1", "TR1", "JOB1")] == "MAIN1"
    assert resolved[("SRC", "SAP1", "TR2", "JOB2")] == "MAIN2"


# ---------------------------------------------------------------------------
# 单条重跑
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_single_rerun_appends_attempt_and_inherits_enqueue_fields(conn):
    # 谱系内旧 enqueue 的 attempt 更大：attempt 取谱系最大值 + 1。
    add_report(conn, id=1, enqueue_id=1, attempt=1, status="failed")
    add_report(conn, id=2, enqueue_id=1, attempt=2, status="failed")
    add_report(conn, id=3, enqueue_id=1, attempt=3, status="failed")
    add_report(
        conn,
        id=4,
        enqueue_id=2,
        attempt=1,
        status="success",
        enqueue_time="2026-12-15 09:30:00",
        job_level=5,
        factory_trace_id="FACTORY-NEW",
        bbk="220",
        cust_name="张*",
    )
    db = SqliteDb(conn)

    result = await rerun_single(db, identity())

    assert result == {"queued": 1, "skipped": 0, "reasons": {}}
    rows = report_rows(conn, custuid="C1", skill_id="SK1")
    assert len(rows) == 5
    rerun = rows[-1]
    assert rerun["enqueue_id"] == 2
    assert rerun["attempt"] == 4
    assert rerun["retry_kind"] == "rerun"
    assert rerun["status"] == "queued"
    assert rerun["enqueue_time"] == "2026-12-15 09:30:00"
    assert rerun["job_level"] == 5
    assert rerun["factory_trace_id"] == "FACTORY-NEW"
    assert rerun["bbk"] == "220"
    assert rerun["cust_name"] == "张*"
    assert rerun["not_before_at"] is not None
    assert rerun["started_at"] is None
    assert rerun["finished_at"] is None


@pytest.mark.asyncio
async def test_single_rerun_validates_missing_status_and_in_flight(conn):
    db = SqliteDb(conn)

    missing = await rerun_single(db, identity())
    assert missing == {
        "queued": 0,
        "skipped": 1,
        "reasons": {"report_not_found": 1},
    }

    add_report(conn, id=1, trace_id="TR-FAILED", status="failed")
    failed = await rerun_single(db, identity(trace_id="TR-FAILED"))
    assert failed == {
        "queued": 0,
        "skipped": 1,
        "reasons": {"latest_not_completed": 1},
    }

    add_report(conn, id=2, trace_id="TR-QUEUED", status="queued")
    queued = await rerun_single(db, identity(trace_id="TR-QUEUED"))
    assert queued == {
        "queued": 0,
        "skipped": 1,
        "reasons": {"attempt_in_progress": 1},
    }

    add_report(conn, id=3, trace_id="TR-DISPATCH", status="dispatching")
    dispatching = await rerun_single(db, identity(trace_id="TR-DISPATCH"))
    assert dispatching["reasons"] == {"attempt_in_progress": 1}

    add_report(conn, id=4, trace_id="TR-RUNNING", status="running")
    running = await rerun_single(db, identity(trace_id="TR-RUNNING"))
    assert running["reasons"] == {"attempt_in_progress": 1}

    # 最新行已成功但仍有在途行时，不允许重跑。
    add_report(conn, id=5, trace_id="TR-MIXED", attempt=1, status="running")
    add_report(conn, id=6, trace_id="TR-MIXED", attempt=2, status="success")
    mixed = await rerun_single(db, identity(trace_id="TR-MIXED"))
    assert mixed == {
        "queued": 0,
        "skipped": 1,
        "reasons": {"attempt_in_progress": 1},
    }
    assert len(report_rows(conn, trace_id="TR-MIXED")) == 2


# ---------------------------------------------------------------------------
# 批量重跑
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rerun_batch_member_scope_skips_non_completed_latest(conn):
    # 已完成：两次尝试，最新为 success；重跑 attempt 取谱系最大 + 1。
    add_report(
        conn,
        id=1,
        custuid="C1",
        skill_id="SK1",
        attempt=1,
        status="failed",
    )
    add_report(
        conn,
        id=2,
        custuid="C1",
        skill_id="SK1",
        attempt=2,
        status="success",
    )
    # 最新失败 -> skipped latest_not_completed。
    add_report(
        conn,
        id=3,
        custuid="C2",
        skill_id="SK1",
        attempt=1,
        status="failed",
    )
    # 最新排队 -> skipped latest_not_completed。
    add_report(
        conn,
        id=4,
        custuid="C1",
        skill_id="SK2",
        attempt=1,
        status="queued",
    )
    # 其他成员的同技能成功报告不受影响。
    add_report(
        conn,
        id=5,
        trace_id="TR2",
        job_id="JOB2",
        enqueue_id=9,
        custuid="C1",
        skill_id="SK1",
        status="success",
    )
    db = SqliteDb(conn)

    result = await rerun_batch(db, member_scope())

    assert result == {
        "queued": 1,
        "skipped": 2,
        "reasons": {"latest_not_completed": 2},
    }
    c1_sk1 = report_rows(conn, custuid="C1", skill_id="SK1", trace_id="TR1")
    assert [
        (row["attempt"], row["retry_kind"], row["status"]) for row in c1_sk1
    ] == [
        (1, "auto", "failed"),
        (2, "auto", "success"),
        (3, "rerun", "queued"),
    ]
    assert len(report_rows(conn, custuid="C2")) == 1
    assert len(report_rows(conn, custuid="C1", skill_id="SK2")) == 1
    assert len(report_rows(conn, trace_id="TR2")) == 1


@pytest.mark.asyncio
async def test_rerun_batch_skill_scope_filters_range_then_takes_latest(conn):
    # 范围内最新 success -> 重跑。
    add_report(
        conn,
        id=1,
        custuid="C1",
        skill_id="SK1",
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    # 范围外 success -> 不处理。
    add_report(
        conn,
        id=2,
        custuid="C2",
        skill_id="SK1",
        enqueue_time="2026-12-14 09:00:00",
        status="success",
    )
    # 范围内谱系最新 failed -> skipped。
    add_report(
        conn,
        id=3,
        custuid="C3",
        skill_id="SK1",
        attempt=1,
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    add_report(
        conn,
        id=4,
        custuid="C3",
        skill_id="SK1",
        attempt=2,
        enqueue_time="2026-12-15 09:00:00",
        status="failed",
    )
    # 其他技能 -> 不处理。
    add_report(
        conn,
        id=5,
        custuid="C4",
        skill_id="SK2",
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    # 谱系内旧行在范围内 success，新 enqueue 在范围外：范围先过滤再取谱系最新。
    add_report(
        conn,
        id=6,
        enqueue_id=1,
        custuid="C5",
        skill_id="SK1",
        attempt=1,
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    add_report(
        conn,
        id=7,
        enqueue_id=2,
        custuid="C5",
        skill_id="SK1",
        attempt=2,
        enqueue_time="2026-12-14 09:00:00",
        status="failed",
    )
    db = SqliteDb(conn)
    scope = ReportPoolScope(
        source_id="SRC",
        scope="skill",
        skill_id="SK1",
        start_time=datetime(2026, 12, 15, 0, 0),
        end_time=datetime(2026, 12, 15, 23, 59, 59),
    )

    result = await rerun_batch(db, scope)

    assert result == {
        "queued": 2,
        "skipped": 1,
        "reasons": {"latest_not_completed": 1},
    }
    assert len(report_rows(conn, custuid="C1", skill_id="SK1")) == 2
    assert len(report_rows(conn, custuid="C2", skill_id="SK1")) == 1
    assert len(report_rows(conn, custuid="C3", skill_id="SK1")) == 2
    assert len(report_rows(conn, custuid="C4", skill_id="SK2")) == 1
    # C5 的新重跑行回写至范围内旧 enqueue，attempt 取谱系最大(2)+1。
    c5_rows = report_rows(conn, custuid="C5", skill_id="SK1")
    assert len(c5_rows) == 3
    assert c5_rows[-1]["enqueue_id"] == 1
    assert c5_rows[-1]["attempt"] == 3
    assert c5_rows[-1]["retry_kind"] == "rerun"
    assert c5_rows[-1]["enqueue_time"] == "2026-12-15 09:00:00"


@pytest.mark.asyncio
async def test_rerun_batch_job_scope_resolves_main_job(conn):
    # 链路归属：JOB-A -> MAIN1。
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR-A",
        job_id="JOB-A",
        agent_id="AG-A",
        batch_id="B-A",
        main_job_id="MAIN1",
    )
    add_report(
        conn,
        id=1,
        trace_id="TR-A",
        job_id="JOB-A",
        custuid="C1",
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    # jobs_v2 兜底：JOB-B -> MAIN1。
    add_job_definition(conn, job_id="JOB-B", parent_job_id="MAIN1")
    add_report(
        conn,
        id=2,
        source_id="SRC",
        trace_id="TR-B",
        job_id="JOB-B",
        custuid="C2",
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    # 其他主任务 MAIN2。
    add_job_definition(conn, job_id="JOB-C", parent_job_id="MAIN2")
    add_report(
        conn,
        id=3,
        trace_id="TR-C",
        job_id="JOB-C",
        custuid="C3",
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    # 归属缺失：回退自身 job_id=JOB-D。
    add_report(
        conn,
        id=4,
        trace_id="TR-D",
        job_id="JOB-D",
        custuid="C4",
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    # MAIN1 但超出时间范围：不处理。
    add_report(
        conn,
        id=5,
        trace_id="TR-A",
        job_id="JOB-A",
        custuid="C5",
        enqueue_time="2026-12-14 09:00:00",
        status="success",
    )
    db = SqliteDb(conn)
    scope = ReportPoolScope(
        source_id="SRC",
        scope="job",
        main_job_id="MAIN1",
        start_time=datetime(2026, 12, 15, 0, 0),
        end_time=datetime(2026, 12, 15, 23, 59, 59),
    )

    result = await rerun_batch(db, scope)

    assert result == {"queued": 2, "skipped": 0, "reasons": {}}
    assert len(report_rows(conn, job_id="JOB-A", custuid="C1")) == 2
    assert len(report_rows(conn, job_id="JOB-B", custuid="C2")) == 2
    assert len(report_rows(conn, job_id="JOB-C", custuid="C3")) == 1
    assert len(report_rows(conn, job_id="JOB-D", custuid="C4")) == 1
    assert len(report_rows(conn, job_id="JOB-A", custuid="C5")) == 1
    # 归属缺失时回退自身 job_id，可按自身 job 作为主任务筛选。
    fallback_scope = ReportPoolScope(
        source_id="SRC",
        scope="job",
        main_job_id="JOB-D",
        start_time=datetime(2026, 12, 15, 0, 0),
        end_time=datetime(2026, 12, 15, 23, 59, 59),
    )
    assert await rerun_batch(db, fallback_scope) == {
        "queued": 1,
        "skipped": 0,
        "reasons": {},
    }
    assert len(report_rows(conn, job_id="JOB-D", custuid="C4")) == 2


@pytest.mark.asyncio
async def test_rerun_batch_normalizes_aware_time_range_to_beijing(conn):
    add_report(
        conn,
        id=1,
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    db = SqliteDb(conn)
    scope = ReportPoolScope(
        source_id="SRC",
        scope="skill",
        skill_id="SK1",
        # UTC 2026-12-14 16:00:00 == 北京时间 2026-12-15 00:00:00
        start_time=datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc),
        # UTC 2026-12-15 15:59:59 == 北京时间 2026-12-15 23:59:59
        end_time=datetime(2026, 12, 15, 15, 59, 59, tzinfo=timezone.utc),
    )

    assert await rerun_batch(db, scope) == {
        "queued": 1,
        "skipped": 0,
        "reasons": {},
    }
    assert beijing_naive(
        datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc),
    ) == datetime(2026, 12, 15, 0, 0)


# ---------------------------------------------------------------------------
# 单条跳过
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_skip_task_checks_source_and_current_status(conn):
    add_report(conn, id=1, source_id="SRC", status="queued")
    add_report(conn, id=2, source_id="SRC", status="running")
    add_report(conn, id=3, source_id="OTHER", status="queued")
    add_report(conn, id=4, source_id="SRC", status="failed")
    db = SqliteDb(conn)

    assert await skip_task(db, "SRC", 2) == {
        "skipped": 0,
        "reasons": {"not_queued": 1},
    }
    assert await skip_task(db, "SRC", 4) == {
        "skipped": 0,
        "reasons": {"not_queued": 1},
    }
    # 其他 source 的行按不存在处理，不能跨渠道跳过。
    assert await skip_task(db, "SRC", 3) == {
        "skipped": 0,
        "reasons": {"not_found": 1},
    }
    assert await skip_task(db, "SRC", 999) == {
        "skipped": 0,
        "reasons": {"not_found": 1},
    }
    assert await skip_task(db, "SRC", 1) == {"skipped": 1, "reasons": {}}
    skipped_row = report_rows(conn, id=1)[0]
    assert skipped_row["status"] == "skipped"
    assert skipped_row["finished_at"] == NOW_TEXT
    assert skipped_row["updated_at"] == NOW_TEXT
    # 已非 queued 再次跳过返回 not_queued。
    assert await skip_task(db, "SRC", 1) == {
        "skipped": 0,
        "reasons": {"not_queued": 1},
    }
    assert report_rows(conn, id=3)[0]["status"] == "queued"


# ---------------------------------------------------------------------------
# 取消未完成
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_unfinished_member_scope_skips_only_queued(conn):
    add_report(conn, id=1, custuid="C1", status="queued")
    add_report(conn, id=2, custuid="C2", status="dispatching")
    add_report(conn, id=3, custuid="C3", status="running")
    add_report(conn, id=4, custuid="C4", status="success")
    add_report(conn, id=5, custuid="C5", status="failed")
    add_report(
        conn,
        id=6,
        custuid="C6",
        trace_id="TR2",
        job_id="JOB2",
        status="queued",
    )
    db = SqliteDb(conn)

    result = await cancel_unfinished(db, member_scope())

    assert result == {
        "cancelled": 1,
        "skipped": 2,
        "reasons": {"in_flight_not_cancellable": 2},
    }
    assert report_rows(conn, id=1)[0]["status"] == "skipped"
    assert report_rows(conn, id=1)[0]["finished_at"] == NOW_TEXT
    assert report_rows(conn, id=1)[0]["updated_at"] == NOW_TEXT
    # 在途与终态/其他成员原样保留。
    assert report_rows(conn, id=2)[0]["status"] == "dispatching"
    assert report_rows(conn, id=2)[0]["finished_at"] is None
    assert report_rows(conn, id=3)[0]["status"] == "running"
    assert report_rows(conn, id=3)[0]["finished_at"] is None
    assert report_rows(conn, id=4)[0]["status"] == "success"
    assert report_rows(conn, id=5)[0]["status"] == "failed"
    assert report_rows(conn, id=6)[0]["status"] == "queued"


@pytest.mark.asyncio
@pytest.mark.parametrize("scope_name", ["skill", "source"])
async def test_cancel_unfinished_scope_respects_time_range(conn, scope_name):
    add_report(
        conn,
        id=1,
        custuid="C1",
        skill_id="SK1",
        enqueue_time="2026-12-15 09:00:00",
        status="queued",
    )
    add_report(
        conn,
        id=2,
        custuid="C2",
        skill_id="SK1",
        enqueue_time="2026-12-14 09:00:00",
        status="queued",
    )
    add_report(
        conn,
        id=3,
        custuid="C3",
        skill_id="SK2",
        enqueue_time="2026-12-15 09:00:00",
        status="queued",
    )
    add_report(
        conn,
        id=4,
        custuid="C4",
        skill_id="SK1",
        enqueue_time="2026-12-15 09:00:00",
        status="running",
    )
    add_report(
        conn,
        id=5,
        custuid="C5",
        source_id="OTHER",
        skill_id="SK1",
        enqueue_time="2026-12-15 09:00:00",
        status="queued",
    )
    db = SqliteDb(conn)
    scope = ReportPoolScope(
        source_id="SRC",
        scope=scope_name,
        skill_id="SK1" if scope_name == "skill" else None,
        start_time=datetime(2026, 12, 15, 0, 0),
        end_time=datetime(2026, 12, 15, 23, 59, 59),
    )

    result = await cancel_unfinished(db, scope)

    assert result == {
        "cancelled": 1 if scope_name == "skill" else 2,
        "skipped": 1,
        "reasons": {"in_flight_not_cancellable": 1},
    }
    assert report_rows(conn, id=1)[0]["status"] == "skipped"
    assert report_rows(conn, id=2)[0]["status"] == "queued"
    other_skill_status = "queued" if scope_name == "skill" else "skipped"
    assert report_rows(conn, id=3)[0]["status"] == other_skill_status
    assert report_rows(conn, id=4)[0]["status"] == "running"
    assert report_rows(conn, id=5)[0]["status"] == "queued"


@pytest.mark.asyncio
async def test_cancel_unfinished_job_scope_resolves_main_job(conn):
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR-A",
        job_id="JOB-A",
        agent_id="AG-A",
        batch_id="B-A",
        main_job_id="MAIN1",
    )
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR-B",
        job_id="JOB-B",
        agent_id="AG-B",
        batch_id="B-B",
        main_job_id="MAIN2",
    )
    add_report(
        conn,
        id=1,
        trace_id="TR-A",
        job_id="JOB-A",
        custuid="C1",
        enqueue_time="2026-12-15 09:00:00",
        status="queued",
    )
    add_report(
        conn,
        id=2,
        trace_id="TR-A",
        job_id="JOB-A",
        custuid="C2",
        enqueue_time="2026-12-15 09:00:00",
        status="dispatching",
    )
    add_report(
        conn,
        id=3,
        trace_id="TR-B",
        job_id="JOB-B",
        custuid="C3",
        enqueue_time="2026-12-15 09:00:00",
        status="queued",
    )
    db = SqliteDb(conn)
    scope = ReportPoolScope(
        source_id="SRC",
        scope="job",
        main_job_id="MAIN1",
        start_time=datetime(2026, 12, 15, 0, 0),
        end_time=datetime(2026, 12, 15, 23, 59, 59),
    )

    result = await cancel_unfinished(db, scope)

    assert result == {
        "cancelled": 1,
        "skipped": 1,
        "reasons": {"in_flight_not_cancellable": 1},
    }
    assert report_rows(conn, id=1)[0]["status"] == "skipped"
    assert report_rows(conn, id=2)[0]["status"] == "dispatching"
    assert report_rows(conn, id=3)[0]["status"] == "queued"


# ---------------------------------------------------------------------------
# 批量重试失败
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_retry_failed_batch_handles_unknown_and_in_flight(conn):
    # 普通失败：排队手动重试，attempt=谱系最大+1。
    add_report(
        conn,
        id=1,
        custuid="C1",
        attempt=1,
        status="failed",
        error_type=None,
    )
    add_report(
        conn,
        id=2,
        enqueue_id=2,
        custuid="C1",
        attempt=2,
        status="failed",
        error_type="HTTP",
    )
    # 受理结果未知：不自动重放，计 dispatch_outcome_confirmation_required。
    add_report(
        conn,
        id=3,
        custuid="C2",
        status="failed",
        error_type="report_dispatch_outcome_unknown",
    )
    # 谱系内存在在途行：计 attempt_in_progress。
    add_report(
        conn,
        id=4,
        custuid="C3",
        attempt=1,
        status="dispatching",
    )
    add_report(
        conn,
        id=5,
        custuid="C3",
        attempt=2,
        status="failed",
        error_type="HTTP",
    )
    # 已成功：不在枚举范围，不计 skipped。
    add_report(conn, id=6, custuid="C4", status="success")
    # 其他成员：不处理。
    add_report(
        conn,
        id=7,
        trace_id="TR2",
        job_id="JOB2",
        custuid="C1",
        status="failed",
        error_type="HTTP",
    )
    db = SqliteDb(conn)

    result = await retry_failed_batch(db, member_scope())

    assert result == {
        "queued": 1,
        "skipped": 2,
        "reasons": {
            "dispatch_outcome_confirmation_required": 1,
            "attempt_in_progress": 1,
        },
    }
    c1_rows = report_rows(conn, custuid="C1", trace_id="TR1")
    assert len(c1_rows) == 3
    manual = c1_rows[-1]
    assert manual["attempt"] == 3
    assert manual["retry_kind"] == "manual"
    assert manual["status"] == "queued"
    assert manual["enqueue_id"] == 2
    assert manual["enqueue_time"] == c1_rows[-2]["enqueue_time"]
    assert manual["not_before_at"] is not None
    # 未知受理、在途、已成功与其他成员不追加行。
    assert len(report_rows(conn, custuid="C2")) == 1
    assert len(report_rows(conn, custuid="C3")) == 2
    assert len(report_rows(conn, custuid="C4")) == 1
    assert len(report_rows(conn, trace_id="TR2")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("scope_name", ["skill", "source"])
async def test_retry_failed_batch_filters_time_and_latest(conn, scope_name):
    # 范围内最新失败 -> 重试。
    add_report(
        conn,
        id=1,
        custuid="C1",
        skill_id="SK1",
        enqueue_time="2026-12-15 09:00:00",
        status="failed",
        error_type="HTTP",
    )
    # 范围外失败 -> 不处理。
    add_report(
        conn,
        id=2,
        custuid="C2",
        skill_id="SK1",
        enqueue_time="2026-12-14 09:00:00",
        status="failed",
        error_type="HTTP",
    )
    # 范围内旧成功、最新失败 -> 重试。
    add_report(
        conn,
        id=3,
        custuid="C3",
        skill_id="SK1",
        attempt=1,
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    add_report(
        conn,
        id=4,
        custuid="C3",
        skill_id="SK1",
        attempt=2,
        enqueue_time="2026-12-15 09:00:00",
        status="failed",
        error_type="HTTP",
    )
    # 最新成功 -> 不处理。
    add_report(
        conn,
        id=5,
        custuid="C4",
        skill_id="SK1",
        enqueue_time="2026-12-15 09:00:00",
        status="success",
    )
    # 其他技能 -> 不处理。
    add_report(
        conn,
        id=6,
        custuid="C5",
        skill_id="SK2",
        enqueue_time="2026-12-15 09:00:00",
        status="failed",
        error_type="HTTP",
    )
    db = SqliteDb(conn)
    add_report(
        conn,
        id=7,
        source_id="OTHER",
        custuid="C6",
        enqueue_time="2026-12-15 09:00:00",
        status="failed",
        error_type="HTTP",
    )
    scope = ReportPoolScope(
        source_id="SRC",
        scope=scope_name,
        skill_id="SK1" if scope_name == "skill" else None,
        start_time=datetime(2026, 12, 15, 0, 0),
        end_time=datetime(2026, 12, 15, 23, 59, 59),
    )

    result = await retry_failed_batch(db, scope)

    assert result == {
        "queued": 2 if scope_name == "skill" else 3,
        "skipped": 0,
        "reasons": {},
    }
    assert len(report_rows(conn, custuid="C1")) == 2
    assert len(report_rows(conn, custuid="C2")) == 1
    c3 = report_rows(conn, custuid="C3")
    assert len(c3) == 3
    assert c3[-1]["attempt"] == 3
    assert c3[-1]["retry_kind"] == "manual"
    assert len(report_rows(conn, custuid="C4")) == 1
    expected_skill2_attempts = 1 if scope_name == "skill" else 2
    assert len(report_rows(conn, custuid="C5")) == expected_skill2_attempts
    assert len(report_rows(conn, custuid="C6")) == 1


@pytest.mark.asyncio
async def test_retry_failed_batch_reports_latest_not_failed_for_stale_candidate(
    conn,
    monkeypatch,
):
    # 枚举后、锁内发现最新行已成功：返回 latest_not_failed，不重复入队。
    add_report(conn, id=1, custuid="C1", status="success")
    db = SqliteDb(conn)

    async def stale_candidates(*_args, **_kwargs):
        return [identity()]

    monkeypatch.setattr(
        operations,
        "_latest_reports_in_scope",
        stale_candidates,
    )

    result = await retry_failed_batch(db, member_scope())

    assert result == {
        "queued": 0,
        "skipped": 1,
        "reasons": {"latest_not_failed": 1},
    }
    assert len(report_rows(conn, custuid="C1")) == 1


@pytest.mark.asyncio
async def test_retry_failed_batch_job_scope_resolves_main_job(conn):
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR-A",
        job_id="JOB-A",
        agent_id="AG-A",
        batch_id="B-A",
        main_job_id="MAIN1",
    )
    link_to_main_job(
        conn,
        sap_id="SAP1",
        trace_id="TR-B",
        job_id="JOB-B",
        agent_id="AG-B",
        batch_id="B-B",
        main_job_id="MAIN2",
    )
    add_report(
        conn,
        id=1,
        trace_id="TR-A",
        job_id="JOB-A",
        custuid="C1",
        enqueue_time="2026-12-15 09:00:00",
        status="failed",
        error_type="HTTP",
    )
    add_report(
        conn,
        id=2,
        trace_id="TR-B",
        job_id="JOB-B",
        custuid="C2",
        enqueue_time="2026-12-15 09:00:00",
        status="failed",
        error_type="HTTP",
    )
    db = SqliteDb(conn)
    scope = ReportPoolScope(
        source_id="SRC",
        scope="job",
        main_job_id="MAIN1",
        start_time=datetime(2026, 12, 15, 0, 0),
        end_time=datetime(2026, 12, 15, 23, 59, 59),
    )

    result = await retry_failed_batch(db, scope)

    assert result == {"queued": 1, "skipped": 0, "reasons": {}}
    assert len(report_rows(conn, custuid="C1")) == 2
    assert len(report_rows(conn, custuid="C2")) == 1


# ---------------------------------------------------------------------------
# /retry、/retry-batch 兼容口径：attempt=谱系最大+1、目标去重
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_manual_retry_uses_lineage_max_attempt_and_deduplicates_targets(
    conn,
):
    # 旧 enqueue 已尝试到 3；新 enqueue 仅 attempt=1，最新行失败。
    add_report(conn, id=1, enqueue_id=1, attempt=1, status="failed")
    add_report(conn, id=2, enqueue_id=1, attempt=2, status="failed")
    add_report(conn, id=3, enqueue_id=1, attempt=3, status="failed")
    add_report(
        conn,
        id=4,
        enqueue_id=2,
        attempt=1,
        status="failed",
        enqueue_time="2026-12-15 09:30:00",
    )
    db = SqliteDb(conn)
    target = identity()

    async with db.transaction() as tx:
        result = await retry_report_pool_tasks(tx, [target, target])

    assert result == {"queued": 1, "skipped": 0, "reasons": {}}
    rows = report_rows(conn, custuid="C1", skill_id="SK1")
    assert len(rows) == 5
    latest = rows[-1]
    assert latest["enqueue_id"] == 2
    assert latest["attempt"] == 4
    assert latest["retry_kind"] == "manual"
    assert latest["enqueue_time"] == "2026-12-15 09:30:00"


@pytest.mark.asyncio
async def test_retry_batch_scope_failure_is_counted_once(conn):
    add_report(conn, id=1, status="success")
    db = SqliteDb(conn)
    target = identity()

    async with db.transaction() as tx:
        result = await retry_report_pool_tasks(tx, [target, target])

    assert result == {
        "queued": 0,
        "skipped": 1,
        "reasons": {"latest_not_failed": 1},
    }
