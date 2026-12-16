# -*- coding: utf-8 -*-
import sqlite3
from datetime import datetime, timezone

import pytest


class FakeDb:
    def __init__(self):
        self.fetch_one_calls = []
        self.fetch_all_calls = []

    async def fetch_one(self, query, params):
        self.fetch_one_calls.append((query, params))
        if "COUNT(*)" in query:
            return {"total": 1}
        if "worker_capacity" in query:
            return {
                "id": 1,
                "provider_id": "report_pool",
                "model_id": "default",
                "effective_workers": 2,
                "max_workers": 4,
                "success_count": 3,
                "failure_count": 1,
            }
        if "worker_policy" in query:
            return {
                "source_id": "SRC",
                "provider_id": "report_pool",
                "model_id": "default",
                "default_strategy_id": "standard",
                "strategy_id": "standard",
                "strategy_schedule": [],
                "enabled": 1,
                "strategy_enabled": 1,
                "min_workers": 1,
                "baseline_workers": 2,
                "max_workers": 4,
            }
        raise AssertionError(query)

    async def fetch_all(self, query, params):
        self.fetch_all_calls.append((query, params))
        if "MAX(id) AS id" in query:
            assert params == (
                "SRC",
                datetime(2026, 12, 14, 21),
                datetime(2026, 12, 14, 22),
            )
            with sqlite3.connect(":memory:") as conn:
                conn.row_factory = sqlite3.Row
                conn.executescript("""
                    CREATE TABLE swe_cron_report_pool_tasks (
                        id INTEGER PRIMARY KEY, source_id TEXT, enqueue_id INTEGER,
                        custuid TEXT, skill_id TEXT, status TEXT
                    );
                    INSERT INTO swe_cron_report_pool_tasks VALUES
                        (1,'SRC',1,'C1','SK1','failed'),
                        (2,'SRC',1,'C1','SK1','success'),
                        (3,'SRC',1,'C2','SK1','failed'),
                        (4,'SRC',1,'C2','SK1','queued'),
                        (5,'SRC',2,'C1','SK1','success'),
                        (6,'OTHER',3,'C1','SK1','failed');
                    ALTER TABLE swe_cron_report_pool_tasks ADD COLUMN enqueue_time TEXT;
                    UPDATE swe_cron_report_pool_tasks SET enqueue_time='2026-12-14 21:30:00';
                    UPDATE swe_cron_report_pool_tasks SET enqueue_time='2026-12-13 21:30:00' WHERE id=5;
                """)
                return [
                    dict(row)
                    for row in conn.execute(
                        query.replace("%s", "?"),
                        (
                            params[0],
                            params[1].isoformat(" "),
                            params[2].isoformat(" "),
                        ),
                    )
                ]
        if "swe_cron_report_pool_skill_pauses" in query:
            return []
        if "swe_marketplace_skills" in query:
            assert params == ("SRC", "SK1")
            return [{"skill_id": "SK1", "skill_name": "经营方案"}]
        if "dispatch_worker_capacity" in query:
            return []
        if "report_pool_tasks" in query:
            return [{"id": 7, "status": "running", "skill_id": "SK1"}]
        raise AssertionError(query)


@pytest.mark.asyncio
async def test_report_pool_worker_read_returns_occupants_capacity_and_policy():
    from monitor.app.services.cron.report_pool_workers import (
        ReportPoolWorkerQuery,
    )

    db = FakeDb()
    result = await ReportPoolWorkerQuery(db).read(
        "SRC",
        page=1,
        page_size=20,
        skill_id="SK1",
        start=datetime(2026, 12, 14, 13, tzinfo=timezone.utc),
        end=datetime(2026, 12, 14, 14, tzinfo=timezone.utc),
    )
    assert result["total"] == 1
    assert result["occupants"][0]["id"] == 7
    assert result["current_capacity"]["provider_id"] == "report_pool"
    assert result["policy"]["strategy"]["baseline_workers"] == 2
    assert result["skills"] == ["SK1"]
    assert result["skill_names"] == {"SK1": "经营方案"}
    assert result["skill_stats"] == [
        {
            "skill_id": "SK1",
            "queued": 1,
            "in_progress": 0,
            "skipped": 0,
            "success": 1,
            "failed": 0,
            "paused": False,
        },
    ]
    occupant_query = next(
        query
        for query, _ in db.fetch_all_calls
        if "report_pool_tasks" in query
    )
    assert "status IN ('dispatching','running')" in occupant_query
    assert "status IN ('dispatching','running')" in db.fetch_one_calls[0][0]
    assert result["skill_stats"][0]["queued"] == 1
    assert "skill_id=%s" in occupant_query


PANEL_SCHEMA = """
CREATE TABLE swe_cron_report_pool_tasks (
    id INTEGER PRIMARY KEY,
    enqueue_id INTEGER NOT NULL DEFAULT 1,
    source_id TEXT NOT NULL DEFAULT 'SRC',
    trace_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    skill_id TEXT NOT NULL DEFAULT 'SK1',
    sap_id TEXT NOT NULL DEFAULT 'SAP1',
    bbk TEXT DEFAULT '110',
    custuid TEXT NOT NULL,
    cust_name TEXT,
    factory_trace_id TEXT DEFAULT 'FTR',
    job_level INTEGER DEFAULT 0,
    enqueue_time TEXT,
    status TEXT,
    retry_kind TEXT DEFAULT 'auto',
    attempt INTEGER DEFAULT 1,
    task_id TEXT,
    dispatch_token TEXT,
    template_id TEXT,
    template_result_id TEXT,
    result_id TEXT,
    index_synced INTEGER DEFAULT 0,
    worker_feedback_used INTEGER DEFAULT 0,
    not_before_at TEXT,
    started_at TEXT,
    finished_at TEXT,
    error_type TEXT,
    error_reason TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE swe_cron_subtasks (
    id INTEGER PRIMARY KEY,
    trace_id TEXT,
    task_id TEXT,
    filename TEXT,
    task_type TEXT,
    custuid TEXT,
    bbk_org_id TEXT,
    cust_nm TEXT,
    template_id INTEGER,
    result_id TEXT,
    status TEXT,
    error_type TEXT,
    error_reason TEXT,
    skill_id TEXT
);
CREATE TABLE swe_marketplace_skills (
    skill_id TEXT,
    source_id TEXT,
    cn_name TEXT,
    skill_name TEXT
);
CREATE TABLE swe_cron_execution_runs (
    execution_id TEXT PRIMARY KEY,
    tenant_id TEXT,
    source_id TEXT,
    agent_id TEXT,
    job_id TEXT,
    trace_id TEXT,
    created_at TEXT
);
CREATE TABLE swe_cron_managed_batch_members (
    batch_id TEXT,
    member_id TEXT,
    tenant_id TEXT,
    source_id TEXT,
    agent_id TEXT,
    job_id TEXT,
    initial_execution_id TEXT,
    current_execution_id TEXT,
    member_role TEXT,
    dispatch_order INTEGER,
    PRIMARY KEY (batch_id, member_id)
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
    tenant_id TEXT,
    source_id TEXT,
    agent_id TEXT,
    job_id TEXT,
    management_owner TEXT,
    deleted_at TEXT,
    parent_job_id TEXT,
    PRIMARY KEY (tenant_id, source_id, agent_id, job_id)
);
CREATE TABLE swe_cron_report_pool_skill_pauses (
    source_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    paused_by TEXT,
    paused_at TEXT,
    PRIMARY KEY (source_id, skill_id)
);
CREATE TABLE swe_cron_dispatch_worker_capacity (
    id INTEGER PRIMARY KEY,
    worker_id TEXT,
    source_id TEXT,
    provider_id TEXT,
    model_id TEXT,
    strategy_id TEXT,
    previous_workers INTEGER,
    baseline_workers INTEGER,
    min_workers INTEGER,
    max_workers INTEGER,
    effective_workers INTEGER,
    pending_count INTEGER,
    claimed_count INTEGER,
    running_count INTEGER,
    success_count INTEGER,
    failure_count INTEGER,
    subtask_success_count INTEGER,
    subtask_failure_count INTEGER,
    error_rate REAL,
    matched_rule TEXT,
    avg_latency_ms REAL,
    decision_reason TEXT,
    created_at TEXT
);
"""

PANEL_TASK_DEFAULTS = {
    "enqueue_id": 1,
    "source_id": "SRC",
    "trace_id": "TR1",
    "job_id": "JOB1",
    "skill_id": "SK1",
    "sap_id": "SAP1",
    "bbk": "110",
    "custuid": "C1",
    "cust_name": "张*",
    "factory_trace_id": "FTR",
    "job_level": 0,
    "enqueue_time": "2026-12-15 10:00:00",
    "status": "queued",
    "retry_kind": "auto",
    "attempt": 1,
    "task_id": None,
    "template_id": None,
    "template_result_id": None,
    "result_id": None,
    "index_synced": 0,
    "worker_feedback_used": 0,
    "not_before_at": None,
    "started_at": None,
    "finished_at": None,
    "error_type": None,
    "error_reason": None,
    "created_at": "2026-12-15 10:00:00",
    "updated_at": None,
}


def _panel_adapt(value):
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, bool):
        return int(value)
    return value


class PanelDb:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(PANEL_SCHEMA)
        self.queries = []

    async def fetch_all(self, sql, params=()):
        self.queries.append((sql, params))
        values = tuple(_panel_adapt(value) for value in (params or ()))
        rows = self.conn.execute(sql.replace("%s", "?"), values).fetchall()
        return [dict(row) for row in rows]

    async def fetch_one(self, sql, params=()):
        rows = await self.fetch_all(sql, params)
        return rows[0] if rows else None

    def add_task(self, row_id, **overrides):
        row = {**PANEL_TASK_DEFAULTS, **overrides, "id": row_id}
        columns = ",".join(row)
        placeholders = ",".join(["?"] * len(row))
        self.conn.execute(
            f"INSERT INTO swe_cron_report_pool_tasks ({columns}) VALUES "
            f"({placeholders})",
            tuple(row.values()),
        )

    def add_plan(
        self,
        trace_id,
        task_id,
        *,
        custuid,
        skill_id,
        status,
        error_type=None,
        error_reason=None,
    ):
        self.conn.execute(
            "INSERT INTO swe_cron_subtasks "
            "(trace_id,task_id,task_type,custuid,skill_id,status,error_type,"
            "error_reason) VALUES (?,?,?,?,?,?,?,?)",
            (
                trace_id,
                task_id,
                "plan",
                custuid,
                skill_id,
                status,
                error_type,
                error_reason,
            ),
        )

    def add_skill(self, skill_id, source="SRC", name=None):
        self.conn.execute(
            "INSERT INTO swe_marketplace_skills "
            "(skill_id,source_id,cn_name,skill_name) VALUES (?,?,?,?)",
            (skill_id, source, name or skill_id, name or skill_id),
        )

    def add_chain(
        self,
        *,
        source="SRC",
        sap_id="SAP1",
        trace_id,
        job_id,
        execution_id,
        batch_id,
        receipt_id,
        main_job_id,
        created_at="2026-12-15 09:00:00",
    ):
        self.conn.execute(
            "INSERT INTO swe_cron_execution_runs "
            "(execution_id,tenant_id,source_id,agent_id,job_id,trace_id,"
            "created_at) VALUES (?,?,?,?,?,?,?)",
            (
                execution_id,
                sap_id,
                source,
                "AG1",
                job_id,
                trace_id,
                created_at,
            ),
        )
        self.conn.execute(
            "INSERT INTO swe_cron_managed_batch_members "
            "(batch_id,member_id,tenant_id,source_id,agent_id,job_id,"
            "initial_execution_id,current_execution_id,member_role,"
            "dispatch_order) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                batch_id,
                execution_id,
                sap_id,
                source,
                "AG1",
                job_id,
                execution_id,
                execution_id,
                "child",
                1,
            ),
        )
        self.conn.execute(
            "INSERT INTO swe_cron_managed_trigger_receipts "
            "(receipt_id,batch_id,tenant_id,source_id,agent_id,job_id,"
            "created_at) VALUES (?,?,?,?,?,?,?)",
            (
                receipt_id,
                batch_id,
                sap_id,
                source,
                "AG1",
                main_job_id,
                created_at,
            ),
        )

    def add_job_v2(
        self,
        job_id,
        *,
        tenant_id="SAP1",
        source="SRC",
        agent_id="A1",
        parent_job_id=None,
        management_owner="scheduler",
        deleted_at=None,
    ):
        self.conn.execute(
            "INSERT INTO swe_cron_jobs_v2 "
            "(tenant_id,source_id,agent_id,job_id,management_owner,deleted_at,"
            "parent_job_id) VALUES (?,?,?,?,?,?,?)",
            (
                tenant_id,
                source,
                agent_id,
                job_id,
                management_owner,
                deleted_at,
                parent_job_id,
            ),
        )

    def add_capacity(
        self,
        row_id,
        *,
        source_id="SRC",
        provider_id="report_pool",
        model_id="default",
        created_at,
        previous_workers=1,
        effective_workers=2,
        decision_reason="保持",
        matched_rule=None,
    ):
        self.conn.execute(
            "INSERT INTO swe_cron_dispatch_worker_capacity "
            "(id,worker_id,source_id,provider_id,model_id,strategy_id,"
            "previous_workers,baseline_workers,min_workers,max_workers,"
            "effective_workers,pending_count,claimed_count,running_count,"
            "success_count,failure_count,subtask_success_count,"
            "subtask_failure_count,error_rate,matched_rule,avg_latency_ms,"
            "decision_reason,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                row_id,
                "w1",
                source_id,
                provider_id,
                model_id,
                "standard",
                previous_workers,
                2,
                1,
                4,
                effective_workers,
                1,
                1,
                1,
                2,
                0,
                1,
                0,
                0.0,
                matched_rule,
                100.0,
                decision_reason,
                created_at,
            ),
        )


def seed_panel_db():
    db = PanelDb()
    db.add_skill("SK1", "SRC", "财富周报")
    db.add_skill("SK2", "SRC", "经营方案")
    # C1：批次链路归属到 MAIN-A。
    db.add_task(
        1,
        custuid="C1",
        trace_id="TR1",
        job_id="JOB-CHILD1",
        skill_id="SK1",
        status="success",
        task_id="TASK1",
        started_at="2026-12-15 10:00:10",
        finished_at="2026-12-15 10:00:50",
    )
    db.add_chain(
        trace_id="TR1",
        job_id="JOB-CHILD1",
        execution_id="EX1",
        batch_id="B1",
        receipt_id="R1",
        main_job_id="MAIN-A",
    )
    # C2：jobs_v2 兜底归属到 MAIN-A。
    db.add_task(
        2,
        custuid="C2",
        trace_id="TR2",
        job_id="JOB2",
        skill_id="SK1",
        enqueue_time="2026-12-15 10:05:00",
        status="queued",
    )
    db.add_job_v2("JOB2", parent_job_id="MAIN-A")
    # C3：同谱系先失败后排派中；attempt_index=2。
    db.add_task(
        10,
        custuid="C3",
        trace_id="TR3",
        job_id="JOB3",
        skill_id="SK1",
        enqueue_time="2026-12-15 10:10:00",
        attempt=1,
        status="failed",
        task_id="T3-OLD",
        started_at="2026-12-15 10:10:10",
        finished_at="2026-12-15 10:10:20",
    )
    db.add_task(
        11,
        custuid="C3",
        trace_id="TR3",
        job_id="JOB3",
        skill_id="SK1",
        enqueue_time="2026-12-15 10:10:00",
        attempt=2,
        status="dispatching",
        job_level=5,
        started_at="2026-12-15 10:11:00",
    )
    db.add_job_v2("JOB3", parent_job_id="MAIN-B")
    # C4：运行中，归属 MAIN-B。
    db.add_task(
        4,
        custuid="C4",
        trace_id="TR4",
        job_id="JOB4",
        skill_id="SK1",
        status="running",
        job_level=3,
        task_id="TASK-RUN",
        started_at="2026-12-15 10:02:00",
    )
    db.add_job_v2("JOB4", parent_job_id="MAIN-B")
    # C5：技能 SK2 的派发中，归属 MAIN-B。
    db.add_task(
        5,
        custuid="C5",
        trace_id="TR5",
        job_id="JOB3",
        skill_id="SK2",
        status="dispatching",
        job_level=1,
        started_at="2026-12-15 10:01:00",
    )
    # C6：失败，归属 MAIN-A。
    db.add_task(
        6,
        custuid="C6",
        trace_id="TR6",
        job_id="JOB2",
        skill_id="SK2",
        status="failed",
        task_id="T7",
        finished_at="2026-12-15 10:04:00",
    )
    db.add_plan(
        "TR6",
        "T7",
        custuid="C6",
        skill_id="SK2",
        status="FAIL",
        error_type="Prompt",
    )
    # C7：已跳过，归属 MAIN-A。
    db.add_task(
        7,
        custuid="C7",
        trace_id="TR7",
        job_id="JOB2",
        skill_id="SK2",
        status="skipped",
    )
    # C8：范围内时间之外的排队行。
    db.add_task(
        8,
        custuid="C8",
        trace_id="TR8",
        job_id="JOB2",
        skill_id="SK1",
        enqueue_time="2026-12-14 09:00:00",
        status="queued",
    )
    # C9：同 job_id 不同租户，不合并到 MAIN-A，归入自身 JOB1。
    db.add_task(
        9,
        custuid="C9",
        sap_id="SAP2",
        trace_id="TR9",
        job_id="JOB1",
        skill_id="SK1",
        status="queued",
    )
    # 其他来源不参与当前渠道统计。
    db.add_task(
        100,
        custuid="C10",
        source_id="OTHER",
        skill_id="SK1",
        status="queued",
    )
    # 容量记录。
    db.add_capacity(
        1,
        created_at="2026-12-14 08:00:00",
        previous_workers=1,
        effective_workers=2,
        decision_reason="扩容",
        matched_rule='{"rule":"a"}',
    )
    db.add_capacity(
        2,
        created_at="2026-12-15 08:00:00",
        previous_workers=2,
        effective_workers=3,
        decision_reason="升",
        matched_rule='{"rule":"b"}',
    )
    db.add_capacity(
        3,
        created_at="2026-12-15 09:00:00",
        previous_workers=3,
        effective_workers=3,
        decision_reason="保持",
        matched_rule="not-json",
    )
    db.add_capacity(4, source_id="OTHER", created_at="2026-12-15 09:30:00")
    db.add_capacity(
        5,
        provider_id="other_model",
        created_at="2026-12-15 09:45:00",
    )
    db.add_capacity(
        6,
        model_id="custom",
        created_at="2026-12-15 09:50:00",
    )
    return db


DAY_START = datetime(2026, 12, 15, 0, 0, 0)
DAY_END = datetime(2026, 12, 15, 23, 59, 59)


@pytest.mark.asyncio
async def test_skill_stats_groups_latest_by_skill_with_time_range():
    from monitor.app.services.cron.report_pool_workers import (
        ReportPoolWorkerQuery,
    )

    db = seed_panel_db()
    service = ReportPoolWorkerQuery(db)
    result = await service.skill_stats("SRC", start=DAY_START, end=DAY_END)
    assert result["source_id"] == "SRC"
    assert result["skills"] == ["SK1", "SK2"]
    assert result["skill_names"] == {"SK1": "财富周报", "SK2": "经营方案"}
    assert result["skill_stats"] == [
        {
            "skill_id": "SK1",
            "queued": 2,
            "in_progress": 2,
            "success": 1,
            "failed": 0,
            "skipped": 0,
            "paused": False,
        },
        {
            "skill_id": "SK2",
            "queued": 0,
            "in_progress": 1,
            "success": 0,
            "failed": 1,
            "skipped": 1,
            "paused": False,
        },
    ]
    assert all(
        isinstance(row[field], int)
        for row in result["skill_stats"]
        for field in ("queued", "in_progress", "success", "failed", "skipped")
    )

    unscoped = await service.skill_stats("SRC")
    by_skill = {row["skill_id"]: row for row in unscoped["skill_stats"]}
    assert by_skill["SK1"]["queued"] == 3
    assert by_skill["SK1"]["in_progress"] == 2
    assert by_skill["SK1"]["success"] == 1
    assert by_skill["SK2"] == result["skill_stats"][1]

    boundary = await service.skill_stats(
        "SRC",
        start=datetime(2026, 12, 15, 10, 0, 0),
        end=datetime(2026, 12, 15, 10, 0, 0),
    )
    boundary_stats = {row["skill_id"]: row for row in boundary["skill_stats"]}
    assert boundary_stats["SK1"] == {
        "skill_id": "SK1",
        "queued": 1,
        "in_progress": 1,
        "success": 1,
        "failed": 0,
        "skipped": 0,
        "paused": False,
    }
    assert boundary_stats["SK2"] == {
        "skill_id": "SK2",
        "queued": 0,
        "in_progress": 1,
        "success": 0,
        "failed": 1,
        "skipped": 1,
        "paused": False,
    }
    # UTC 02:00 等价北京时间 10:00。
    utc_boundary = await service.skill_stats(
        "SRC",
        start=datetime(2026, 12, 15, 2, 0, 0, tzinfo=timezone.utc),
        end=datetime(2026, 12, 15, 2, 0, 0, tzinfo=timezone.utc),
    )
    assert {
        row["skill_id"]: row for row in utc_boundary["skill_stats"]
    } == boundary_stats


@pytest.mark.asyncio
async def test_job_stats_groups_resolved_main_jobs_and_orders():
    from monitor.app.services.cron.report_pool_workers import (
        ReportPoolWorkerQuery,
    )

    db = seed_panel_db()
    service = ReportPoolWorkerQuery(db)
    result = await service.job_stats("SRC", start=DAY_START, end=DAY_END)
    assert result["source_id"] == "SRC"
    assert [row["main_job_id"] for row in result["job_stats"]] == [
        "JOB1",
        "MAIN-A",
        "MAIN-B",
    ]
    by_job = {row["main_job_id"]: row for row in result["job_stats"]}
    assert by_job["MAIN-A"] == {
        "main_job_id": "MAIN-A",
        "queued": 1,
        "in_progress": 0,
        "success": 1,
        "failed": 1,
        "skipped": 1,
    }
    assert by_job["MAIN-B"] == {
        "main_job_id": "MAIN-B",
        "queued": 0,
        "in_progress": 3,
        "success": 0,
        "failed": 0,
        "skipped": 0,
    }
    assert by_job["JOB1"] == {
        "main_job_id": "JOB1",
        "queued": 1,
        "in_progress": 0,
        "success": 0,
        "failed": 0,
        "skipped": 0,
    }

    unscoped = await service.job_stats("SRC")
    by_job = {row["main_job_id"]: row for row in unscoped["job_stats"]}
    assert [row["main_job_id"] for row in unscoped["job_stats"]] == [
        "MAIN-A",
        "JOB1",
        "MAIN-B",
    ]
    assert by_job["MAIN-A"]["queued"] == 2


@pytest.mark.asyncio
async def test_occupants_returns_inflight_with_task_and_attempt_index():
    from monitor.app.services.cron.report_pool_workers import (
        ReportPoolWorkerQuery,
    )

    db = seed_panel_db()
    service = ReportPoolWorkerQuery(db)
    result = await service.occupants("SRC", page=1, page_size=20)
    assert result["source_id"] == "SRC"
    assert result["total"] == 3
    assert result["page"] == 1
    assert result["page_size"] == 20
    assert result["skills"] == ["SK1", "SK2"]
    assert result["skill_names"] == {"SK1": "财富周报", "SK2": "经营方案"}
    assert [row["id"] for row in result["occupants"]] == [4, 11, 5]
    running, dispatching_c3, dispatching_c5 = result["occupants"]
    assert running["task_id"] == "TASK-RUN"
    assert running["job_level"] == 3
    assert running["attempt_index"] == 1
    assert running["status"] == "running"
    assert running["sap_id"] == "SAP1"
    assert running["source_id"] == "SRC"
    assert running["job_id"] == "JOB4"
    assert running["trace_id"] == "TR4"
    assert running["skill_id"] == "SK1"
    assert running["custuid"] == "C4"
    assert running["cust_name"] == "张*"
    assert running["retry_kind"] == "auto"
    assert running["attempt"] == 1
    assert running["enqueue_time"] == "2026-12-15 10:00:00"
    assert running["started_at"] == "2026-12-15 10:02:00"
    assert dispatching_c3["task_id"] is None
    assert dispatching_c3["job_level"] == 5
    assert dispatching_c3["attempt_index"] == 2
    assert dispatching_c3["attempt"] == 2
    assert dispatching_c3["status"] == "dispatching"
    assert dispatching_c5["attempt_index"] == 1

    filtered = await service.occupants(
        "SRC",
        skill_id="SK2",
        page=1,
        page_size=20,
    )
    assert filtered["total"] == 1
    assert [row["id"] for row in filtered["occupants"]] == [5]
    # 技能筛选不缩小技能选项列表。
    assert filtered["skills"] == ["SK1", "SK2"]

    page1 = await service.occupants("SRC", page=1, page_size=2)
    assert page1["total"] == 3
    assert [row["id"] for row in page1["occupants"]] == [4, 11]
    page2 = await service.occupants("SRC", page=2, page_size=2)
    assert page2["total"] == 3
    assert [row["id"] for row in page2["occupants"]] == [5]
    page3 = await service.occupants("SRC", page=3, page_size=2)
    assert page3["total"] == 3
    assert page3["occupants"] == []


@pytest.mark.asyncio
async def test_occupants_retry_count_excludes_reruns_and_later_attempts():
    from monitor.app.services.cron.report_pool_workers import (
        ReportPoolWorkerQuery,
    )

    db = PanelDb()
    db.add_task(1, status="success", attempt=1, retry_kind="auto")
    db.add_task(2, status="running", attempt=2, retry_kind="rerun")
    db.add_task(3, status="running", attempt=3, retry_kind="manual")
    db.add_task(
        4,
        status="running",
        attempt=1,
        retry_kind="auto",
        enqueue_id=2,
    )
    result = await ReportPoolWorkerQuery(db).occupants("SRC")
    counts = {
        row["id"]: (row["attempt_index"], row["retry_count"])
        for row in result["occupants"]
    }
    assert counts == {2: (2, 0), 3: (3, 1), 4: (4, 1)}


@pytest.mark.asyncio
async def test_capacity_filters_events_by_created_at_and_keeps_latest_snapshot():
    from monitor.app.services.cron.report_pool_workers import (
        ReportPoolWorkerQuery,
    )

    db = seed_panel_db()
    service = ReportPoolWorkerQuery(db)
    result = await service.capacity(
        "SRC",
        start=DAY_START,
        end=DAY_END,
        page=1,
        page_size=20,
    )
    assert result["source_id"] == "SRC"
    assert [row["id"] for row in result["capacity_events"]] == [3, 2]
    assert result["capacity_events_total"] == 2
    assert result["capacity_page"] == 1
    assert result["capacity_page_size"] == 20
    current = result["current_capacity"]
    assert current["id"] == 3
    assert current["effective_workers"] == 3
    assert current["decision_reason"] == "保持"
    assert current["matched_rule"] is None
    assert result["capacity_events"][0]["matched_rule"] is None
    assert result["capacity_events"][1]["matched_rule"] == {"rule": "b"}

    page1 = await service.capacity(
        "SRC",
        start=DAY_START,
        end=DAY_END,
        page=1,
        page_size=1,
    )
    assert [row["id"] for row in page1["capacity_events"]] == [3]
    assert page1["capacity_events_total"] == 2
    assert page1["capacity_page_size"] == 1
    page2 = await service.capacity(
        "SRC",
        start=DAY_START,
        end=DAY_END,
        page=2,
        page_size=1,
    )
    assert [row["id"] for row in page2["capacity_events"]] == [2]
    page3 = await service.capacity(
        "SRC",
        start=DAY_START,
        end=DAY_END,
        page=3,
        page_size=1,
    )
    assert page3["capacity_events"] == []
    assert page3["capacity_events_total"] == 2

    boundary = await service.capacity(
        "SRC",
        start=datetime(2026, 12, 15, 8, 0, 0),
        end=datetime(2026, 12, 15, 8, 0, 0),
    )
    assert [row["id"] for row in boundary["capacity_events"]] == [2]
    utc_boundary = await service.capacity(
        "SRC",
        start=datetime(2026, 12, 15, 0, 0, 0, tzinfo=timezone.utc),
        end=datetime(2026, 12, 15, 0, 0, 0, tzinfo=timezone.utc),
    )
    assert [row["id"] for row in utc_boundary["capacity_events"]] == [2]

    # 时间范围不影响最新快照。
    earlier = await service.capacity(
        "SRC",
        start=datetime(2026, 12, 14, 8, 0, 0),
        end=datetime(2026, 12, 14, 8, 0, 0),
    )
    assert [row["id"] for row in earlier["capacity_events"]] == [1]
    assert earlier["current_capacity"]["id"] == 3


@pytest.mark.asyncio
async def test_job_reports_total_matches_job_stats_sum():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )
    from monitor.app.services.cron.report_pool_workers import (
        ReportPoolWorkerQuery,
    )

    db = seed_panel_db()
    stats = await ReportPoolWorkerQuery(db).job_stats(
        "SRC",
        start=DAY_START,
        end=DAY_END,
    )
    main_a = next(
        row for row in stats["job_stats"] if row["main_job_id"] == "MAIN-A"
    )
    reports = await ReportPoolQueryService(db).job_reports(
        source_id="SRC",
        main_job_id="MAIN-A",
        start_time=DAY_START,
        end_time=DAY_END,
    )
    assert reports["total"] == (
        main_a["queued"]
        + main_a["in_progress"]
        + main_a["success"]
        + main_a["failed"]
        + main_a["skipped"]
    )
    assert reports["total"] == 4
    assert reports["failure_summary"] == {
        "total": 1,
        "types": [{"type": "Prompt", "label": "Prompt", "count": 1}],
    }


@pytest.mark.asyncio
async def test_report_pool_pause_status_distinguishes_all_and_skill_flags():
    from monitor.app.services.cron.report_pool_workers import (
        ReportPoolWorkerQuery,
    )

    db = PanelDb()
    service = ReportPoolWorkerQuery(db)
    assert await service.pause_status("SRC") == {
        "source_id": "SRC",
        "all_paused": False,
        "skill_paused": None,
        "paused": False,
    }
    db.conn.execute(
        "INSERT INTO swe_cron_report_pool_skill_pauses "
        "(source_id,skill_id,paused_by,paused_at) VALUES ('SRC','SK1','u1','now')",
    )
    assert await service.pause_status("SRC", skill_id="SK1") == {
        "source_id": "SRC",
        "all_paused": False,
        "skill_paused": True,
        "paused": True,
    }
    other = await service.pause_status("SRC", skill_id="SK2")
    assert other["skill_paused"] is False
    assert other["paused"] is False

    db.conn.execute(
        "INSERT INTO swe_cron_report_pool_skill_pauses "
        "(source_id,skill_id,paused_by,paused_at) VALUES ('SRC','*','u1','now')",
    )
    covered = await service.pause_status("SRC", skill_id="SK2")
    assert covered["all_paused"] is True
    assert covered["skill_paused"] is False
    assert covered["paused"] is True
    assert (await service.pause_status("SRC"))["paused"] is True
    assert (await service.pause_status("OTHER"))["paused"] is False


@pytest.mark.asyncio
async def test_skill_stats_marks_paused_skills_and_global_pause():
    from monitor.app.services.cron.report_pool_workers import (
        ReportPoolWorkerQuery,
    )

    db = PanelDb()
    db.add_task(
        1,
        custuid="C1",
        trace_id="TR1",
        job_id="JOB1",
        skill_id="SK1",
        status="queued",
    )
    db.add_task(
        2,
        custuid="C2",
        trace_id="TR2",
        job_id="JOB2",
        skill_id="SK2",
        status="queued",
    )
    db.conn.execute(
        "INSERT INTO swe_cron_report_pool_skill_pauses "
        "(source_id,skill_id,paused_by,paused_at) VALUES ('SRC','SK1','u1','now')",
    )
    service = ReportPoolWorkerQuery(db)
    stats = {
        row["skill_id"]: row
        for row in (await service.skill_stats("SRC"))["skill_stats"]
    }
    assert stats["SK1"]["paused"] is True
    assert stats["SK2"]["paused"] is False

    db.conn.execute(
        "INSERT INTO swe_cron_report_pool_skill_pauses "
        "(source_id,skill_id,paused_by,paused_at) VALUES ('SRC','*','u1','now')",
    )
    global_stats = (await service.skill_stats("SRC"))["skill_stats"]
    assert all(row["paused"] is True for row in global_stats)


@pytest.mark.asyncio
async def test_report_pool_panel_routes_and_validation():
    from types import SimpleNamespace

    from httpx import ASGITransport, AsyncClient
    from fastapi import FastAPI

    from monitor.app.routers import managed_cron_board as board_api

    db = seed_panel_db()
    app = FastAPI()
    app.include_router(board_api.router, prefix="/api")
    app.dependency_overrides[board_api.board_service] = (
        lambda: SimpleNamespace(
            db=db,
        )
    )
    headers = {
        "X-Source-Id": "SRC",
        "X-User-Id": "u1",
        "X-User-Role": "manager",
    }
    base = "/api/monitor/cron/managed-dispatch/report-pool"
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        skill_stats = await client.get(
            f"{base}/skill-stats",
            params={
                "start_time": "2026-12-15T00:00:00+08:00",
                "end_time": "2026-12-15T23:59:59+08:00",
            },
            headers=headers,
        )
        assert skill_stats.status_code == 200, skill_stats.text
        skill_body = skill_stats.json()
        assert skill_body["source_id"] == "SRC"
        assert skill_body["skills"] == ["SK1", "SK2"]
        assert {row["skill_id"] for row in skill_body["skill_stats"]} == {
            "SK1",
            "SK2",
        }

        pause_status = await client.get(
            f"{base}/pause-status",
            headers=headers,
        )
        assert pause_status.status_code == 200, pause_status.text
        assert pause_status.json() == {
            "source_id": "SRC",
            "all_paused": False,
            "skill_paused": None,
            "paused": False,
        }

        job_stats = await client.get(
            f"{base}/job-stats",
            params={
                "start_time": "2026-12-15T00:00:00+08:00",
                "end_time": "2026-12-15T23:59:59+08:00",
            },
            headers=headers,
        )
        assert job_stats.status_code == 200, job_stats.text
        assert [
            row["main_job_id"] for row in job_stats.json()["job_stats"]
        ] == ["JOB1", "MAIN-A", "MAIN-B"]

        occupants = await client.get(
            f"{base}/occupants",
            params={"skillId": "SK1", "page": 1, "page_size": 2},
            headers=headers,
        )
        assert occupants.status_code == 200, occupants.text
        occupants_body = occupants.json()
        assert occupants_body["total"] == 2
        assert occupants_body["page_size"] == 2
        assert {row["id"] for row in occupants_body["occupants"]} == {4, 11}
        assert occupants_body["skills"] == ["SK1", "SK2"]

        capacity = await client.get(
            f"{base}/capacity",
            params={
                "start_time": "2026-12-15T00:00:00+08:00",
                "end_time": "2026-12-15T23:59:59+08:00",
                "page": 1,
                "page_size": 1,
            },
            headers=headers,
        )
        assert capacity.status_code == 200, capacity.text
        capacity_body = capacity.json()
        assert capacity_body["capacity_events_total"] == 2
        assert capacity_body["capacity_page"] == 1
        assert capacity_body["capacity_page_size"] == 1
        assert [row["id"] for row in capacity_body["capacity_events"]] == [3]
        assert capacity_body["current_capacity"]["id"] == 3

        invalid_range = await client.get(
            f"{base}/skill-stats",
            params={
                "start_time": "2026-12-16T00:00:00+08:00",
                "end_time": "2026-12-15T00:00:00+08:00",
            },
            headers=headers,
        )
        assert invalid_range.status_code == 400
        assert invalid_range.json()["detail"] == "invalid_cron_time_range"

        missing_identity = await client.get(f"{base}/skill-stats")
        assert missing_identity.status_code == 400
        assert missing_identity.json()["detail"] == "invalid_cron_identity"
