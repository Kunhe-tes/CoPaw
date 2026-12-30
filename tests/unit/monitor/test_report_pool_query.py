# -*- coding: utf-8 -*-
import sqlite3
from datetime import datetime, timezone

import pytest

POOL_SCHEMA = """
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
"""

TASK_DEFAULTS = {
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
    "job_level": 2,
    "enqueue_time": "2026-12-15 09:00:00",
    "status": "failed",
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
    "created_at": "2026-12-15 09:00:00",
    "updated_at": None,
}


def _adapt(value):
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, bool):
        return int(value)
    return value


class PoolDb:
    """执行真实 SQL 的 sqlite 测试库，覆盖报告查询用到的全部关联表。"""

    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(POOL_SCHEMA)
        self.queries = []

    async def fetch_all(self, sql, params=()):
        self.queries.append((sql, params))
        values = tuple(_adapt(value) for value in (params or ()))
        rows = self.conn.execute(sql.replace("%s", "?"), values).fetchall()
        return [dict(row) for row in rows]

    async def fetch_one(self, sql, params=()):
        rows = await self.fetch_all(sql, params)
        return rows[0] if rows else None

    def add_task(self, row_id, **overrides):
        row = {**TASK_DEFAULTS, **overrides, "id": row_id}
        columns = ",".join(row)
        placeholders = ",".join(["?"] * len(row))
        self.conn.execute(
            f"INSERT INTO swe_cron_report_pool_tasks ({columns}) VALUES "
            f"({placeholders})",
            tuple(row.values()),
        )
        return row_id

    def add_plan(
        self,
        trace_id,
        task_id,
        *,
        custuid="C1",
        skill_id="SK1",
        status="FAIL",
        error_type=None,
        error_reason=None,
        template_id=None,
        result_id=None,
    ):
        self.conn.execute(
            "INSERT INTO swe_cron_subtasks "
            "(trace_id,task_id,task_type,custuid,skill_id,status,error_type,"
            "error_reason,template_id,result_id) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                trace_id,
                task_id,
                "plan",
                custuid,
                skill_id,
                status,
                error_type,
                error_reason,
                template_id,
                result_id,
            ),
        )

    def add_skill(self, skill_id="SK1", source="SRC", name="财富周报"):
        self.conn.execute(
            "INSERT INTO swe_marketplace_skills "
            "(skill_id,source_id,cn_name,skill_name) VALUES (?,?,?,?)",
            (skill_id, source, name, name),
        )

    def add_chain(
        self,
        *,
        source="SRC",
        sap_id="SAP1",
        trace_id="TR1",
        job_id="CHILD1",
        execution_id="EX1",
        agent_id="AG1",
        batch_id="B1",
        receipt_id="R1",
        main_job_id="MAIN-JOB",
        created_at="2026-12-15 09:00:00",
        extra_member_batch=None,
        initial_execution_id=None,
        current_execution_id=None,
    ):
        self.conn.execute(
            "INSERT INTO swe_cron_execution_runs "
            "(execution_id,tenant_id,source_id,agent_id,job_id,trace_id,"
            "created_at) VALUES (?,?,?,?,?,?,?)",
            (
                execution_id,
                sap_id,
                source,
                agent_id,
                job_id,
                trace_id,
                created_at,
            ),
        )
        member_batch = extra_member_batch or batch_id
        self.conn.execute(
            "INSERT INTO swe_cron_managed_batch_members "
            "(batch_id,member_id,tenant_id,source_id,agent_id,job_id,"
            "initial_execution_id,current_execution_id,member_role,"
            "dispatch_order) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                member_batch,
                execution_id,
                sap_id,
                source,
                agent_id,
                job_id,
                initial_execution_id or execution_id,
                current_execution_id or execution_id,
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
                member_batch,
                sap_id,
                source,
                agent_id,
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


def item_by_cust(result):
    return {item["custuid"]: item for item in result["items"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("latest_status", ["success", "failed"])
async def test_report_query_aggregates_latest_and_history(latest_status):
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    db = PoolDb()
    db.add_skill("SK1", "SRC", "财富周报")
    db.add_task(
        1,
        enqueue_id=12,
        attempt=1,
        retry_kind="auto",
        status="failed",
        task_id="SUB-001",
        error_type="HTTP",
        error_reason="失败",
        started_at="2026-12-15 10:00:10",
        finished_at="2026-12-15 10:00:40",
        cust_name="张*",
    )
    db.add_task(
        2,
        enqueue_id=12,
        attempt=2,
        retry_kind="auto",
        status=latest_status,
        task_id="SUB-002",
        template_id="TPL1",
        result_id="R1",
        started_at="2026-12-15 10:01:00",
        finished_at="2026-12-15 10:02:00",
        cust_name="张*",
    )
    db.add_plan(
        "TR1",
        "SUB-001",
        status="FAIL",
        error_type="HTTP",
        error_reason="失败",
    )
    if latest_status == "success":
        db.add_plan(
            "TR1",
            "SUB-002",
            status="SUC",
            template_id=1,
            result_id="R1",
        )
    else:
        db.add_plan(
            "TR1",
            "SUB-002",
            status="FAIL",
            error_type="Prompt",
            error_reason="模型错误...",
        )

    result = await ReportPoolQueryService(db).reports(
        sap_id="SAP1",
        source_id="SRC",
        trace_id="TR1",
        job_id="JOB1",
    )
    assert result["total"] == 1
    assert result["page"] == 1
    assert result["page_size"] == 20
    item = result["items"][0]
    expected = {
        "report_task_id": 2,
        "enqueue_id": 12,
        "task_id": "SUB-002",
        "sap_id": "SAP1",
        "trace_id": "TR1",
        "job_id": "JOB1",
        "main_job_id": "JOB1",  # 无批次归属时回退为自身 job_id。
        "skill_name": "财富周报",
        "job_level": 2,
        "status": latest_status,
        "attempt": 2,
        "attempt_index": 2,
        "retry_count": 1,
        "rerun_count": 0,
    }
    assert {name: item[name] for name in expected} == expected
    assert item["retryable"] == (latest_status == "failed")
    assert item["rerunnable"] == (latest_status == "success")
    assert item["skippable"] is False
    assert item["enqueue_time"] == "2026-12-15 09:00:00"
    assert item["started_at"] == "2026-12-15 10:01:00"
    assert item["finished_at"] == "2026-12-15 10:02:00"
    assert len(item["history"]) == 2
    assert [h["attempt_index"] for h in item["history"]] == [1, 2]
    assert item["history"][0]["report_task_id"] == 1
    assert item["history"][0]["status"] == "failed"
    assert item["history"][0]["error_type"] == "HTTP"
    assert item["history"][0]["error_source"] == "subtask"
    assert item["history"][1]["status"] == latest_status
    assert item["history"][1]["task_id"] == "SUB-002"
    assert item["history"][1]["retry_kind"] == "auto"
    if latest_status == "success":
        assert item["report_url"].startswith("/console/reportView?")
        assert item["error_type"] is None
        assert item["error_source"] is None
        assert item["history"][1]["report_url"].startswith(
            "/console/reportView?",
        )
        assert result["failure_summary"] == {"total": 0, "types": []}
    else:
        assert item["report_url"] is None
        assert item["error_type"] == "Prompt"
        assert item["error_reason"] == "模型错误..."
        assert item["error_source"] == "subtask"
        assert item["history"][1]["error_type"] == "Prompt"
        assert result["failure_summary"] == {
            "total": 1,
            "types": [{"type": "Prompt", "label": "Prompt", "count": 1}],
        }


@pytest.mark.asyncio
async def test_retry_and_rerun_counts_use_full_lineage_and_attempt_index():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    db = PoolDb()
    db.add_task(
        1,
        enqueue_id=10,
        attempt=1,
        retry_kind="auto",
        status="failed",
        task_id="T1",
        trace_id="TR1",
        started_at="2026-12-15 10:00:00",
        finished_at="2026-12-15 10:00:10",
    )
    db.add_task(
        2,
        enqueue_id=10,
        attempt=2,
        retry_kind="auto",
        status="failed",
        task_id="T2",
        trace_id="TR1",
        started_at="2026-12-15 10:01:00",
        finished_at="2026-12-15 10:01:10",
    )
    db.add_task(
        3,
        enqueue_id=10,
        attempt=3,
        retry_kind="manual",
        status="success",
        task_id="T3",
        trace_id="TR1",
        started_at="2026-12-15 10:02:00",
        finished_at="2026-12-15 10:02:10",
    )
    db.add_task(
        4,
        enqueue_id=10,
        attempt=4,
        retry_kind="rerun",
        status="failed",
        task_id="T4",
        trace_id="TR1",
        started_at="2026-12-15 10:03:00",
        finished_at="2026-12-15 10:03:10",
    )
    db.add_task(
        5,
        enqueue_id=11,
        attempt=1,
        retry_kind="auto",
        status="failed",
        task_id="T5",
        trace_id="TR1",
        started_at="2026-12-15 10:04:00",
        finished_at="2026-12-15 10:04:10",
    )
    for task_id, error_type in (
        ("T1", "API"),
        ("T2", "Unknown"),
        ("T4", "Timeout"),
        ("T5", "Prompt"),
    ):
        db.add_plan("TR1", task_id, status="FAIL", error_type=error_type)
    db.add_plan("TR1", "T3", status="SUC")

    result = await ReportPoolQueryService(db).reports(
        sap_id="SAP1",
        source_id="SRC",
        trace_id="TR1",
        job_id="JOB1",
    )
    item = result["items"][0]
    assert item["report_task_id"] == 5
    # attempt 保留执行行原始值（新 enqueue 从 1 开始），attempt_index 是谱系内序号。
    assert item["attempt"] == 1
    assert item["attempt_index"] == 5
    # 自动重试(attempt>1) + 手动重试(attempt>1) = 2；rerun 与首行不计入 retry。
    assert item["retry_count"] == 2
    # rerun 行 1 + (distinct enqueue_id 2 - 1) = 2。
    assert item["rerun_count"] == 2
    history = item["history"]
    assert [h["attempt_index"] for h in history] == [1, 2, 3, 4, 5]
    assert [h["retry_kind"] for h in history] == [
        "auto",
        "auto",
        "manual",
        "rerun",
        "auto",
    ]
    assert [h["attempt"] for h in history] == [1, 2, 3, 4, 1]
    assert [h["report_task_id"] for h in history] == [1, 2, 3, 4, 5]
    # 历史多次失败只统计当前尝试匹配到的失败 plan 子任务。
    assert result["failure_summary"] == {
        "total": 1,
        "types": [{"type": "Prompt", "label": "Prompt", "count": 1}],
    }


@pytest.mark.asyncio
async def test_sorting_nulls_last_and_stable_secondary_key():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    db = PoolDb()
    db.add_task(
        11,
        custuid="C1",
        status="success",
        started_at="2026-12-15 10:00:01",
        finished_at="2026-12-15 10:00:02",
    )
    db.add_task(
        12,
        custuid="C2",
        status="queued",
        started_at=None,
        finished_at=None,
    )
    db.add_task(
        13,
        custuid="C3",
        status="success",
        started_at="2026-12-15 10:00:05",
        finished_at="2026-12-15 10:00:01",
    )
    db.add_task(
        14,
        custuid="C4",
        status="success",
        started_at="2026-12-15 10:00:04",
        finished_at="2026-12-15 10:00:01",
    )
    db.add_task(
        15,
        custuid="C5",
        status="success",
        started_at="2026-12-15 10:00:02",
        finished_at="2026-12-15 10:00:03",
    )
    service = ReportPoolQueryService(db)

    async def ids(**kwargs):
        result = await service.reports(
            sap_id="SAP1",
            source_id="SRC",
            trace_id="TR1",
            job_id="JOB1",
            **kwargs,
        )
        return [item["report_task_id"] for item in result["items"]]

    # 默认按 finished_at DESC；相同时间按 id DESC；空值始终最后。
    assert await ids() == [15, 11, 14, 13, 12]
    assert await ids(sort_by="finished_at", sort_order="asc") == [
        14,
        13,
        11,
        15,
        12,
    ]
    # started_at 双向排序，空值最后。
    assert await ids(sort_by="started_at", sort_order="desc") == [
        13,
        14,
        15,
        11,
        12,
    ]
    assert await ids(sort_by="started_at", sort_order="asc") == [
        11,
        15,
        14,
        13,
        12,
    ]


@pytest.mark.asyncio
async def test_pagination_total_and_status_filter_including_in_progress():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    db = PoolDb()
    db.add_task(21, custuid="C1", status="queued", finished_at=None)
    db.add_task(22, custuid="C2", status="dispatching", finished_at=None)
    db.add_task(23, custuid="C3", status="running", finished_at=None)
    db.add_task(
        24,
        custuid="C4",
        status="success",
        finished_at="2026-12-15 10:04:00",
    )
    db.add_task(
        25,
        custuid="C5",
        status="failed",
        task_id="T25",
        finished_at="2026-12-15 10:05:00",
    )
    db.add_plan("TR1", "T25", custuid="C5", status="FAIL", error_type="API")
    service = ReportPoolQueryService(db)

    async def query(**kwargs):
        return await service.reports(
            sap_id="SAP1",
            source_id="SRC",
            trace_id="TR1",
            job_id="JOB1",
            **kwargs,
        )

    in_progress = await query(status="in_progress")
    assert in_progress["total"] == 2
    assert {item["report_task_id"] for item in in_progress["items"]} == {
        22,
        23,
    }
    assert in_progress["failure_summary"] == {"total": 0, "types": []}
    # running/dispatching 也视为进行中。
    running = await query(status="running")
    assert {item["report_task_id"] for item in running["items"]} == {22, 23}
    queued = await query(status="queued")
    assert [item["report_task_id"] for item in queued["items"]] == [21]
    assert queued["items"][0]["skippable"] is True
    assert queued["items"][0]["rerunnable"] is False
    failed = await query(status="failed")
    assert [item["report_task_id"] for item in failed["items"]] == [25]
    assert failed["items"][0]["error_source"] == "subtask"
    assert failed["failure_summary"]["total"] == 1
    success = await query(status="success")
    assert [item["report_task_id"] for item in success["items"]] == [24]
    assert success["failure_summary"] == {"total": 0, "types": []}

    all_rows = await query()
    assert all_rows["total"] == 5
    assert [item["report_task_id"] for item in all_rows["items"]] == [
        25,
        24,
        23,
        22,
        21,
    ]
    assert all_rows["failure_summary"]["total"] == 1

    page1 = await query(page=1, page_size=2)
    assert page1["total"] == 5
    assert page1["page"] == 1
    assert page1["page_size"] == 2
    assert [item["report_task_id"] for item in page1["items"]] == [25, 24]
    page2 = await query(page=2, page_size=2)
    assert page2["total"] == 5
    assert [item["report_task_id"] for item in page2["items"]] == [23, 22]
    page3 = await query(page=3, page_size=2)
    assert page3["total"] == 5
    assert [item["report_task_id"] for item in page3["items"]] == [21]
    page4 = await query(page=4, page_size=2)
    assert page4["total"] == 5
    assert page4["items"] == []


@pytest.mark.asyncio
async def test_failure_fields_prefer_subtask_then_pool_with_error_source():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    db = PoolDb()
    # C1：子任务失败优先于执行行错误。
    db.add_task(
        31,
        custuid="C1",
        status="failed",
        task_id="SUB1",
        error_type="report_dispatch_failed",
        error_reason="pool boom",
    )
    db.add_plan(
        "TR1",
        "SUB1",
        custuid="C1",
        status="FAIL",
        error_type="Prompt",
        error_reason="模型错误",
    )
    # C2：派发异常，无子任务，取执行行错误。
    db.add_task(
        32,
        custuid="C2",
        status="failed",
        task_id=None,
        error_type="report_dispatch_outcome_unknown",
        error_reason="外部受理结果未知",
    )
    # C3：失败子任务未记录错误类型。
    db.add_task(33, custuid="C3", status="failed", task_id="SUB3")
    db.add_plan("TR1", "SUB3", custuid="C3", status="FAIL")
    # C4：子任务成功，取执行行错误。
    db.add_task(
        34,
        custuid="C4",
        status="failed",
        task_id="SUB4",
        error_type="HTTP",
        error_reason="行错误",
    )
    db.add_plan("TR1", "SUB4", custuid="C4", status="SUC")
    # C5：成功行无错误。
    db.add_task(35, custuid="C5", status="success", task_id="SUB5")
    db.add_plan("TR1", "SUB5", custuid="C5", status="SUC")
    # C6：派发中的过程标记不算错误。
    db.add_task(
        36,
        custuid="C6",
        status="dispatching",
        error_type="report_dispatch_started",
    )

    result = await ReportPoolQueryService(db).reports(
        sap_id="SAP1",
        source_id="SRC",
        trace_id="TR1",
        job_id="JOB1",
    )
    items = item_by_cust(result)
    assert (
        items["C1"]["error_type"],
        items["C1"]["error_reason"],
        items["C1"]["error_source"],
    ) == ("Prompt", "模型错误", "subtask")
    assert (
        items["C2"]["error_type"],
        items["C2"]["error_source"],
    ) == ("report_dispatch_outcome_unknown", "pool")
    assert (
        items["C3"]["error_type"],
        items["C3"]["error_reason"],
        items["C3"]["error_source"],
    ) == (None, None, None)
    assert (
        items["C4"]["error_type"],
        items["C4"]["error_reason"],
        items["C4"]["error_source"],
    ) == ("HTTP", "行错误", "pool")
    assert (
        items["C5"]["error_type"],
        items["C5"]["error_source"],
    ) == (None, None)
    assert (
        items["C6"]["error_type"],
        items["C6"]["error_reason"],
        items["C6"]["error_source"],
    ) == (None, None, None)

    assert result["failure_summary"] == {
        "total": 2,
        "types": [
            {"type": "Prompt", "label": "Prompt", "count": 1},
            {"type": None, "label": "未记录类型", "count": 1},
        ],
    }


@pytest.mark.asyncio
async def test_failure_summary_dedup_filters_and_ignores_pagination():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    db = PoolDb()
    db.add_skill("SK1", "SRC", "财富周报")
    # 谱系 A：旧失败 + 当前失败；旧尝试不计入。
    db.add_task(
        41,
        custuid="C1",
        trace_id="TR1",
        job_id="JOB1",
        skill_id="SK1",
        enqueue_id=1,
        attempt=1,
        status="failed",
        task_id="SUB_OLD",
        finished_at="2026-12-15 10:00:00",
    )
    db.add_task(
        42,
        custuid="C1",
        trace_id="TR1",
        job_id="JOB1",
        skill_id="SK1",
        enqueue_id=1,
        attempt=2,
        status="failed",
        task_id="SUB_A",
        finished_at="2026-12-15 10:01:00",
    )
    db.add_plan(
        "TR1",
        "SUB_OLD",
        custuid="C1",
        skill_id="SK1",
        status="FAIL",
        error_type="Unknown",
    )
    db.add_plan(
        "TR1",
        "SUB_A",
        custuid="C1",
        skill_id="SK1",
        status="FAIL",
        error_type="API",
    )
    # 谱系 B：与 A 共享同一子任务身份 (TR1, SUB_A)，去重只计一次。
    db.add_task(
        43,
        custuid="C1",
        trace_id="TR1",
        job_id="JOB2",
        skill_id="SK1",
        status="failed",
        task_id="SUB_A",
        finished_at="2026-12-15 10:02:00",
    )
    # 谱系 C：另一失败子任务。
    db.add_task(
        44,
        custuid="C2",
        trace_id="TR1",
        job_id="JOB1",
        skill_id="SK1",
        status="failed",
        task_id="SUB_C",
        finished_at="2026-12-15 10:03:00",
    )
    db.add_plan(
        "TR1",
        "SUB_C",
        custuid="C2",
        skill_id="SK1",
        status="FAIL",
        error_type="API",
    )
    # 谱系 E：重试成功，旧失败不计入。
    db.add_task(
        45,
        custuid="C3",
        trace_id="TR2",
        job_id="JOB1",
        skill_id="SK1",
        enqueue_id=2,
        attempt=1,
        status="failed",
        task_id="SUB_E",
        finished_at="2026-12-15 10:04:00",
    )
    db.add_task(
        46,
        custuid="C3",
        trace_id="TR2",
        job_id="JOB1",
        skill_id="SK1",
        enqueue_id=2,
        attempt=2,
        status="success",
        task_id="SUB_E2",
        finished_at="2026-12-15 10:05:00",
    )
    db.add_plan(
        "TR2",
        "SUB_E",
        custuid="C3",
        skill_id="SK1",
        status="FAIL",
        error_type="API",
    )
    db.add_plan(
        "TR2",
        "SUB_E2",
        custuid="C3",
        skill_id="SK1",
        status="SUC",
    )
    service = ReportPoolQueryService(db)

    async def query(**kwargs):
        return await service.skill_reports(
            source_id="SRC",
            skill_id="SK1",
            **kwargs,
        )

    all_rows = await query()
    assert all_rows["total"] == 4
    assert all_rows["failure_summary"] == {
        "total": 2,
        "types": [{"type": "API", "label": "API", "count": 2}],
    }
    by_cust = item_by_cust(all_rows)
    assert by_cust["C1"]["rerun_count"] == 0
    job1_c1 = next(
        item
        for item in all_rows["items"]
        if item["custuid"] == "C1" and item["job_id"] == "JOB1"
    )
    assert [h["error_type"] for h in job1_c1["history"]] == ["Unknown", "API"]
    assert job1_c1["history"][0]["error_source"] == "subtask"

    # 列表筛选改变作用域，汇总随之变化。
    c1 = await query(cust_uid="C1")
    assert c1["total"] == 2
    assert c1["failure_summary"] == {
        "total": 1,
        "types": [{"type": "API", "label": "API", "count": 1}],
    }
    c2 = await query(cust_uid="C2")
    assert c2["total"] == 1
    assert c2["failure_summary"]["total"] == 1
    failed = await query(status="failed")
    assert failed["total"] == 3
    assert failed["failure_summary"]["total"] == 2
    success = await query(status="success")
    assert success["total"] == 1
    assert success["failure_summary"] == {"total": 0, "types": []}

    # 分页与排序不影响失败汇总。
    db.queries.clear()
    empty_page = await query(page=5, page_size=1)
    assert empty_page["items"] == []
    assert empty_page["total"] == all_rows["total"]
    assert empty_page["failure_summary"] == all_rows["failure_summary"]
    assert len(db.queries) == 1
    assert db.queries[0][0].count("MAX(t.id)") == 1

    for page, order in ((1, "desc"), (2, "asc")):
        paged = await query(
            page=page,
            page_size=1,
            sort_by="started_at",
            sort_order=order,
        )
        assert paged["total"] == 4
        assert len(paged["items"]) == 1
        assert paged["failure_summary"] == {
            "total": 2,
            "types": [{"type": "API", "label": "API", "count": 2}],
        }


def seed_main_job_resolution():
    db = PoolDb()
    db.add_skill("SK1", "SRC", "财富周报")
    # C1：批次回执链路优先。
    db.add_task(
        101,
        custuid="C1",
        sap_id="SAP1",
        trace_id="TR1",
        job_id="CHILD1",
        skill_id="SK1",
    )
    db.add_chain(
        source="SRC",
        sap_id="SAP1",
        trace_id="TR1",
        job_id="CHILD1",
        execution_id="EX1",
        batch_id="B1",
        receipt_id="R1",
        main_job_id="MAIN-JOB",
        created_at="2026-12-15 09:00:00",
    )
    # 其他来源同身份、更晚的回执不得被合并进来。
    db.add_chain(
        source="OTHER",
        sap_id="SAP1",
        trace_id="TR1",
        job_id="CHILD1",
        execution_id="EX-OTHER",
        batch_id="B-OTHER",
        receipt_id="R-OTHER",
        main_job_id="OTHER-MAIN",
        created_at="2026-12-15 10:00:00",
    )
    # C2：jobs_v2 兜底取 parent_job_id。
    db.add_task(
        102,
        custuid="C2",
        trace_id="TR2",
        job_id="SELF2",
        skill_id="SK1",
    )
    db.add_job_v2("SELF2", parent_job_id="PARENT-JOB")
    # C3：归属不再参与兜底，parent_job_id 仍可作为主任务。
    db.add_task(
        103,
        custuid="C3",
        trace_id="TR3",
        job_id="SELF3",
        skill_id="SK1",
    )
    db.add_job_v2(
        "SELF3",
        parent_job_id="LEGACY-PARENT",
        management_owner="legacy",
    )
    # C4：已删除任务不参与兜底。
    db.add_task(
        104,
        custuid="C4",
        trace_id="TR4",
        job_id="SELF4",
        skill_id="SK1",
    )
    db.add_job_v2(
        "SELF4",
        parent_job_id="DELETED-PARENT",
        deleted_at="2026-12-01 00:00:00",
    )
    # C5：(job_id, tenant_id, source_id) 不唯一时不采用 parent。
    db.add_task(
        105,
        custuid="C5",
        trace_id="TR5",
        job_id="DUP5",
        skill_id="SK1",
    )
    db.add_job_v2("DUP5", agent_id="A1", parent_job_id="DUP-PARENT")
    db.add_job_v2("DUP5", agent_id="A2", parent_job_id="DUP-PARENT")
    # C6：parent_job_id 为空回退自身。
    db.add_task(
        106,
        custuid="C6",
        trace_id="TR6",
        job_id="EMPTY6",
        skill_id="SK1",
    )
    db.add_job_v2("EMPTY6", parent_job_id="")
    # C7：同 trace/job 不同租户不得合并到 SAP1 的链路。
    db.add_task(
        107,
        custuid="C7",
        sap_id="SAP2",
        trace_id="TR1",
        job_id="CHILD1",
        skill_id="SK1",
    )
    # C8：无任何归属信息的历史任务，回退自身 job_id。
    db.add_task(
        108,
        custuid="C8",
        trace_id="TR8",
        job_id="NO-MAP",
        skill_id="SK1",
    )
    # C9：成员 current_execution_id 指向当前执行。
    db.add_task(
        109,
        custuid="C9",
        trace_id="TR9",
        job_id="CHILD-CUR",
        skill_id="SK1",
    )
    db.add_chain(
        trace_id="TR9",
        job_id="CHILD-CUR",
        execution_id="EX-CUR",
        batch_id="B-CUR",
        receipt_id="R-CUR",
        main_job_id="MAIN-CUR",
        initial_execution_id="EX-OLD",
        current_execution_id="EX-CUR",
    )
    # C10：成员 initial_execution_id 命中（current 已指向新执行）。
    db.add_task(
        110,
        custuid="C10",
        trace_id="TR10",
        job_id="CHILD-INIT",
        skill_id="SK1",
    )
    db.add_chain(
        trace_id="TR10",
        job_id="CHILD-INIT",
        execution_id="EX-INIT",
        batch_id="B-INIT",
        receipt_id="R-INIT",
        main_job_id="MAIN-INIT",
        initial_execution_id="EX-INIT",
        current_execution_id="EX-NEW",
    )
    # C11：多条回执时按 created_at DESC, receipt_id DESC 取最新。
    db.add_task(
        111,
        custuid="C11",
        trace_id="TR11",
        job_id="CHILD-MULTI",
        skill_id="SK1",
    )
    db.add_chain(
        trace_id="TR11",
        job_id="CHILD-MULTI",
        execution_id="EX-MULTI",
        batch_id="B-MULTI",
        receipt_id="R-OLD",
        main_job_id="MAIN-OLD",
        created_at="2026-12-15 08:00:00",
    )
    db.conn.execute(
        "INSERT INTO swe_cron_managed_trigger_receipts "
        "(receipt_id,batch_id,tenant_id,source_id,agent_id,job_id,"
        "created_at) VALUES (?,?,?,?,?,?,?)",
        (
            "R-NEW",
            "B-MULTI",
            "SAP1",
            "SRC",
            "AG1",
            "MAIN-NEW",
            "2026-12-15 09:00:00",
        ),
    )
    # C12：批次链路优先于 jobs_v2 兜底。
    db.add_task(
        112,
        custuid="C12",
        trace_id="TR12",
        job_id="CHILD-PRIORITY",
        skill_id="SK1",
    )
    db.add_chain(
        trace_id="TR12",
        job_id="CHILD-PRIORITY",
        execution_id="EX-PRIORITY",
        batch_id="B-PRIORITY",
        receipt_id="R-PRIORITY",
        main_job_id="MAIN-PRIORITY",
    )
    db.add_job_v2("CHILD-PRIORITY", parent_job_id="V2-FALLBACK")
    return db


@pytest.mark.asyncio
async def test_main_job_resolution_prefers_chain_and_falls_back():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    db = seed_main_job_resolution()

    result = await ReportPoolQueryService(db).skill_reports(
        source_id="SRC",
        skill_id="SK1",
    )
    items = item_by_cust(result)
    assert items["C1"]["main_job_id"] == "MAIN-JOB"
    assert items["C2"]["main_job_id"] == "PARENT-JOB"
    assert items["C3"]["main_job_id"] == "LEGACY-PARENT"
    assert items["C4"]["main_job_id"] == "SELF4"
    assert items["C5"]["main_job_id"] == "DUP5"
    assert items["C6"]["main_job_id"] == "EMPTY6"
    assert items["C7"]["main_job_id"] == "CHILD1"
    assert items["C8"]["main_job_id"] == "NO-MAP"
    assert items["C9"]["main_job_id"] == "MAIN-CUR"
    assert items["C10"]["main_job_id"] == "MAIN-INIT"
    assert items["C11"]["main_job_id"] == "MAIN-NEW"
    assert items["C12"]["main_job_id"] == "MAIN-PRIORITY"

    service = ReportPoolQueryService(db)
    member = await service.reports(
        sap_id="SAP1",
        source_id="SRC",
        trace_id="TR1",
        job_id="CHILD1",
    )
    assert len(member["items"]) == 1
    assert member["items"][0]["custuid"] == "C1"
    assert member["items"][0]["main_job_id"] == "MAIN-JOB"
    member_other_sap = await service.reports(
        sap_id="SAP2",
        source_id="SRC",
        trace_id="TR1",
        job_id="CHILD1",
    )
    assert [item["main_job_id"] for item in member_other_sap["items"]] == [
        "CHILD1",
    ]


def seed_job_report_scope():
    db = PoolDb()
    db.add_skill("SK1", "SRC", "财富周报")
    db.add_chain(
        sap_id="SAP1",
        trace_id="TR-A",
        job_id="JOB-A",
        execution_id="EX-A",
        batch_id="B-A",
        receipt_id="R-A",
        main_job_id="MAIN-JOB",
    )
    db.add_chain(
        sap_id="SAP1",
        trace_id="TR-B",
        job_id="JOB-B",
        execution_id="EX-B",
        batch_id="B-B",
        receipt_id="R-B",
        main_job_id="MAIN-JOB",
    )
    db.add_chain(
        sap_id="SAP1",
        trace_id="TR-O",
        job_id="JOB-O",
        execution_id="EX-O",
        batch_id="B-O",
        receipt_id="R-O",
        main_job_id="OTHER-MAIN",
    )
    # MAIN-JOB 下的报告。
    db.add_task(
        51,
        custuid="C1",
        trace_id="TR-A",
        job_id="JOB-A",
        enqueue_time="2026-12-15 10:00:00",
        status="failed",
        task_id="SUB51",
        started_at="2026-12-15 10:01:00",
        finished_at="2026-12-15 10:05:00",
    )
    db.add_plan(
        "TR-A",
        "SUB51",
        custuid="C1",
        status="FAIL",
        error_type="API",
        error_reason="超时",
    )
    db.add_task(
        52,
        custuid="C2",
        trace_id="TR-A",
        job_id="JOB-A",
        enqueue_time="2026-12-15 10:10:00",
        status="success",
        task_id="SUB52",
        started_at="2026-12-15 10:11:00",
        finished_at="2026-12-15 10:15:00",
    )
    db.add_plan("TR-A", "SUB52", custuid="C2", status="SUC")
    db.add_task(
        53,
        custuid="C3",
        trace_id="TR-A",
        job_id="JOB-A",
        enqueue_time="2026-12-15 10:20:00",
        status="queued",
    )
    # 范围外的失败报告；无范围查询时才出现。
    db.add_task(
        54,
        custuid="C4",
        trace_id="TR-B",
        job_id="JOB-B",
        enqueue_time="2026-12-14 09:00:00",
        status="failed",
        task_id="SUB54",
        finished_at="2026-12-14 09:05:00",
    )
    db.add_plan(
        "TR-B",
        "SUB54",
        custuid="C4",
        status="FAIL",
        error_type="Prompt",
    )
    # 其他主任务。
    db.add_task(
        55,
        custuid="C5",
        trace_id="TR-O",
        job_id="JOB-O",
        enqueue_time="2026-12-15 10:00:00",
        status="failed",
        task_id="SUB55",
        finished_at="2026-12-15 10:06:00",
    )
    db.add_plan(
        "TR-O",
        "SUB55",
        custuid="C5",
        status="FAIL",
        error_type="API",
    )
    # jobs_v2 兜底归属到 PARENT-SELF。
    db.add_task(
        56,
        custuid="C6",
        trace_id="TR-F",
        job_id="SELF-JOB",
        enqueue_time="2026-12-15 10:00:00",
        status="queued",
    )
    db.add_job_v2("SELF-JOB", parent_job_id="PARENT-SELF")
    return db


@pytest.mark.asyncio
async def test_job_reports_scope_time_range_and_filters():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    db = seed_job_report_scope()
    service = ReportPoolQueryService(db)
    start = datetime(2026, 12, 15, 0, 0)
    end = datetime(2026, 12, 15, 23, 59, 59)

    async def job_query(**kwargs):
        return await service.job_reports(
            source_id="SRC",
            main_job_id="MAIN-JOB",
            start_time=start,
            end_time=end,
            **kwargs,
        )

    scoped = await job_query()
    assert scoped["total"] == 3
    assert {item["custuid"] for item in scoped["items"]} == {"C1", "C2", "C3"}
    assert all(item["main_job_id"] == "MAIN-JOB" for item in scoped["items"])
    assert all(item["sap_id"] == "SAP1" for item in scoped["items"])
    assert scoped["failure_summary"] == {
        "total": 1,
        "types": [{"type": "API", "label": "API", "count": 1}],
    }
    db.queries.clear()
    paged = await job_query(page=2, page_size=1)
    assert paged["total"] == scoped["total"]
    assert paged["items"] == scoped["items"][1:2]
    assert paged["failure_summary"] == scoped["failure_summary"]
    assert sum(sql.count("MAX(t.id)") for sql, _ in db.queries) == 1
    page_sql, params = next(
        (sql, params)
        for sql, params in db.queries
        if "LIMIT %s OFFSET %s" in sql
    )
    assert params[-3:] == ("MAIN-JOB", 1, 1)
    assert "ORDER BY t.finished_at IS NULL" in page_sql

    unscoped = await service.job_reports(
        source_id="SRC",
        main_job_id="MAIN-JOB",
    )
    assert unscoped["total"] == 4
    assert unscoped["failure_summary"] == {
        "total": 2,
        "types": [
            {"type": "API", "label": "API", "count": 1},
            {"type": "Prompt", "label": "Prompt", "count": 1},
        ],
    }

    failed = await job_query(status="failed")
    assert [item["custuid"] for item in failed["items"]] == ["C1"]
    assert failed["failure_summary"]["total"] == 1
    by_cust = await job_query(cust_uid="C2")
    assert [item["status"] for item in by_cust["items"]] == ["success"]
    assert by_cust["failure_summary"] == {"total": 0, "types": []}
    paged = await job_query(page=1, page_size=1)
    assert paged["total"] == 3
    assert len(paged["items"]) == 1
    assert paged["page_size"] == 1

    # 入队时间范围含端点；时区时间按 UTC+8 转北京时间比较。
    boundary = await service.job_reports(
        source_id="SRC",
        main_job_id="MAIN-JOB",
        start_time=datetime(2026, 12, 15, 10, 0, 0),
        end_time=datetime(2026, 12, 15, 10, 0, 0),
    )
    assert [item["custuid"] for item in boundary["items"]] == ["C1"]
    utc_boundary = await service.job_reports(
        source_id="SRC",
        main_job_id="MAIN-JOB",
        start_time=datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc),
        end_time=datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc),
    )
    assert [item["custuid"] for item in utc_boundary["items"]] == ["C1"]

    fallback = await service.job_reports(
        source_id="SRC",
        main_job_id="PARENT-SELF",
        start_time=start,
        end_time=end,
    )
    assert [item["custuid"] for item in fallback["items"]] == ["C6"]
    other = await service.job_reports(
        source_id="SRC",
        main_job_id="OTHER-MAIN",
        start_time=start,
        end_time=end,
    )
    assert [item["custuid"] for item in other["items"]] == ["C5"]


@pytest.mark.asyncio
async def test_skill_reports_time_range_inclusive_and_filters():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    db = PoolDb()
    db.add_skill("SK1", "SRC", "财富周报")
    db.add_task(
        201,
        custuid="C1",
        skill_id="SK1",
        enqueue_time="2026-12-15 10:00:00",
        status="queued",
    )
    db.add_task(
        202,
        custuid="C2",
        skill_id="SK1",
        enqueue_time="2026-12-15 10:05:00",
        status="success",
        finished_at="2026-12-15 10:06:00",
    )
    db.add_task(
        203,
        custuid="C3",
        skill_id="SK1",
        enqueue_time="2026-12-15 10:10:00",
        status="failed",
        task_id="SUB203",
        finished_at="2026-12-15 10:11:00",
    )
    db.add_plan(
        "TR1",
        "SUB203",
        custuid="C3",
        skill_id="SK1",
        status="FAIL",
        error_type="API",
    )
    db.add_task(
        204,
        custuid="C4",
        skill_id="SK2",
        enqueue_time="2026-12-15 10:00:00",
        status="failed",
    )
    db.add_task(
        205,
        custuid="C5",
        source_id="OTHER",
        skill_id="SK1",
        enqueue_time="2026-12-15 10:00:00",
        status="queued",
    )
    service = ReportPoolQueryService(db)

    async def skill_query(**kwargs):
        return await service.skill_reports(
            source_id="SRC",
            skill_id="SK1",
            **kwargs,
        )

    day = await skill_query(
        start_time=datetime(2026, 12, 15, 0, 0, 0),
        end_time=datetime(2026, 12, 15, 23, 59, 59),
    )
    assert day["total"] == 3
    assert {item["custuid"] for item in day["items"]} == {"C1", "C2", "C3"}
    assert day["failure_summary"]["total"] == 1

    boundary = await skill_query(
        start_time=datetime(2026, 12, 15, 10, 0, 0),
        end_time=datetime(2026, 12, 15, 10, 0, 0),
    )
    assert [item["custuid"] for item in boundary["items"]] == ["C1"]
    utc_boundary = await skill_query(
        start_time=datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc),
        end_time=datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc),
    )
    assert [item["custuid"] for item in utc_boundary["items"]] == ["C1"]

    failed = await skill_query(
        start_time=datetime(2026, 12, 15, 0, 0, 0),
        end_time=datetime(2026, 12, 15, 23, 59, 59),
        status="failed",
    )
    assert [item["custuid"] for item in failed["items"]] == ["C3"]
    by_cust = await skill_query(cust_uid="C2")
    assert [item["custuid"] for item in by_cust["items"]] == ["C2"]


@pytest.mark.asyncio
async def test_report_history_returns_all_attempts_and_single_attempt():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    db = PoolDb()
    db.add_task(
        61,
        enqueue_id=21,
        attempt=1,
        retry_kind="auto",
        status="failed",
        task_id="S1",
        started_at="2026-12-15 10:00:10",
        finished_at="2026-12-15 10:00:40",
        error_type="HTTP",
    )
    db.add_task(
        62,
        enqueue_id=21,
        attempt=2,
        retry_kind="manual",
        status="failed",
        task_id="S2",
        started_at="2026-12-15 10:01:00",
        finished_at="2026-12-15 10:01:40",
    )
    db.add_task(
        63,
        enqueue_id=21,
        attempt=3,
        retry_kind="rerun",
        status="success",
        task_id="S3",
        template_id="TPL3",
        result_id="R3",
        started_at="2026-12-15 10:02:00",
        finished_at="2026-12-15 10:02:30",
    )
    db.add_plan(
        "TR1",
        "S1",
        status="FAIL",
        error_type="HTTP",
        error_reason="网络",
    )
    db.add_plan(
        "TR1",
        "S2",
        status="FAIL",
        error_type="Prompt",
        error_reason="模型",
    )
    db.add_plan("TR1", "S3", status="SUC")
    service = ReportPoolQueryService(db)
    filters = {
        "source_id": "SRC",
        "sap_id": "SAP1",
        "trace_id": "TR1",
        "job_id": "JOB1",
        "cust_uid": "C1",
        "skill_id": "SK1",
    }

    result = await service.report_history(**filters)
    items = result["items"]
    assert [item["attempt_index"] for item in items] == [1, 2, 3]
    assert [item["report_task_id"] for item in items] == [61, 62, 63]
    assert [item["enqueue_id"] for item in items] == [21, 21, 21]
    assert [item["task_id"] for item in items] == ["S1", "S2", "S3"]
    assert [item["retry_kind"] for item in items] == [
        "auto",
        "manual",
        "rerun",
    ]
    assert items[0]["error_type"] == "HTTP"
    assert items[0]["error_reason"] == "网络"
    assert items[0]["error_source"] == "subtask"
    assert items[0]["report_url"] is None
    assert items[1]["error_type"] == "Prompt"
    assert items[1]["error_source"] == "subtask"
    assert items[2]["error_type"] is None
    assert items[2]["error_source"] is None
    assert items[2]["report_url"].startswith("/console/reportView?")

    only_second = await service.report_history(
        **filters,
        attempt_index=2,
    )
    assert [item["report_task_id"] for item in only_second["items"]] == [62]
    assert only_second["items"][0]["attempt_index"] == 2
    missing = await service.report_history(**filters, attempt_index=9)
    assert missing == {"items": []}


@pytest.mark.asyncio
async def test_report_routes_paths_aliases_and_validation():
    from httpx import ASGITransport, AsyncClient
    from fastapi import FastAPI

    from monitor.app.database.connection import get_db_connection
    from monitor.app.routers.report_pool_query import router

    db = PoolDb()
    db.add_skill("SK1", "SRC", "财富周报")
    db.add_chain(
        sap_id="SAP1",
        trace_id="TR1",
        job_id="JOB1",
        execution_id="EX1",
        batch_id="B1",
        receipt_id="R1",
        main_job_id="MAIN-JOB",
    )
    db.add_task(
        71,
        enqueue_id=8,
        custuid="C1",
        trace_id="TR1",
        job_id="JOB1",
        enqueue_time="2026-12-15 10:00:00",
        status="queued",
        started_at="2026-12-15 10:01:00",
    )
    db.add_task(
        72,
        enqueue_id=8,
        custuid="C2",
        trace_id="TR1",
        job_id="JOB1",
        enqueue_time="2026-12-15 10:00:00",
        status="success",
        started_at="2026-12-15 10:02:00",
        finished_at="2026-12-15 10:03:00",
    )
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[get_db_connection] = lambda: db
    headers = {
        "X-Source-Id": "SRC",
        "X-User-Id": "u1",
        "X-User-Role": "manager",
    }
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            "/api/monitor/report-pool/reports",
            params={
                "sapId": "SAP1",
                "traceId": "TR1",
                "jobId": "JOB1",
                "status": "queued",
                "sortBy": "started_at",
                "sortOrder": "asc",
                "page": 1,
                "pageSize": 1,
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["total"] == 1
        assert data["page"] == 1
        assert data["page_size"] == 1
        assert data["failure_summary"] == {"total": 0, "types": []}
        assert data["items"][0]["report_task_id"] == 71
        assert data["items"][0]["main_job_id"] == "MAIN-JOB"
        assert data["items"][0]["sap_id"] == "SAP1"
        assert data["items"][0]["attempt_index"] == 1
        assert data["items"][0]["rerun_count"] == 0
        assert [h["attempt_index"] for h in data["items"][0]["history"]] == [1]

        skill_response = await client.get(
            "/api/monitor/report-pool/skill-reports",
            params={
                "skillId": "SK1",
                "startTime": "2026-12-15T00:00:00+08:00",
                "endTime": "2026-12-15T23:59:59+08:00",
                "pageSize": 1,
            },
            headers=headers,
        )
        assert skill_response.status_code == 200, skill_response.text
        assert skill_response.json()["total"] == 2

        job_response = await client.get(
            "/api/monitor/report-pool/job-reports",
            params={
                "mainJobId": "MAIN-JOB",
                "startTime": "2026-12-15T00:00:00+08:00",
                "endTime": "2026-12-15T23:59:59+08:00",
            },
            headers=headers,
        )
        assert job_response.status_code == 200, job_response.text
        assert job_response.json()["total"] == 2

        history_response = await client.get(
            "/api/monitor/report-pool/reports/history",
            params={
                "sapId": "SAP1",
                "traceId": "TR1",
                "jobId": "JOB1",
                "custUid": "C1",
                "skillId": "SK1",
                "attemptIndex": 1,
            },
            headers=headers,
        )
        assert history_response.status_code == 200, history_response.text
        history_items = history_response.json()["items"]
        assert [item["report_task_id"] for item in history_items] == [71]
        assert history_items[0]["attempt_index"] == 1

        invalid_range = await client.get(
            "/api/monitor/report-pool/skill-reports",
            params={
                "skillId": "SK1",
                "startTime": "2026-12-16T00:00:00+08:00",
                "endTime": "2026-12-15T00:00:00+08:00",
            },
            headers=headers,
        )
        assert invalid_range.status_code == 400
        assert invalid_range.json()["detail"] == "invalid_cron_time_range"

        missing_identity = await client.get(
            "/api/monitor/report-pool/reports",
            params={"sapId": "SAP1", "traceId": "TR1", "jobId": "JOB1"},
        )
        assert missing_identity.status_code == 400
        assert missing_identity.json()["detail"] == "invalid_cron_identity"


class StatusDb:
    async def fetch_all(self, query, params):
        assert "source_id=%s" in query
        return [
            {
                "sap_id": "SAP1",
                "trace_id": "TR1",
                "job_id": "JOB1",
                "custuid": "C1",
                "skill_id": "SK1",
                "status": "success",
                "id": 3,
            },
            {
                "sap_id": "SAP1",
                "trace_id": "TR1",
                "job_id": "JOB1",
                "custuid": "C2",
                "skill_id": "SK1",
                "status": "failed",
                "id": 2,
            },
            {
                "sap_id": "SAP1",
                "trace_id": "TR1",
                "job_id": "JOB1",
                "custuid": "C2",
                "skill_id": "SK1",
                "status": "success",
                "id": 1,
            },
        ]


@pytest.mark.asyncio
async def test_member_statuses_aggregate_latest_per_customer_and_skill():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    result = await ReportPoolQueryService(StatusDb()).member_statuses(
        source_id="SRC",
        targets=[
            {"sap_id": "SAP1", "trace_id": "TR1", "job_id": "JOB1"},
            {"sap_id": "SAP2", "trace_id": "TR2", "job_id": "JOB2"},
        ],
    )
    assert [item["status"] for item in result["items"]] == [
        "failed",
        "no_report",
    ]
