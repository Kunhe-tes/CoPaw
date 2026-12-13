# -*- coding: utf-8 -*-
import sqlite3

import pytest


class FakeDb:
    def __init__(self, report_task, plans, execution):
        self.report_task = report_task
        self.plans = plans
        self.execution = execution

    async def fetch_one(self, query, params=None):
        if "swe_cron_report_pool_tasks" in query:
            return self.report_task
        if "swe_cron_executions" in query:
            with sqlite3.connect(":memory:") as connection:
                connection.row_factory = sqlite3.Row
                connection.executescript(
                    "CREATE TABLE swe_cron_executions "
                    "(id,job_id,tenant_id,trace_id,actual_time,created_at);"
                    "CREATE TABLE swe_cron_jobs (id,tenant_id,bbk_id,source_id);",
                )
                e = self.execution
                connection.execute(
                    "INSERT INTO swe_cron_executions VALUES (?,?,?,?,?,?)",
                    tuple(
                        e[field]
                        for field in (
                            "execution_id",
                            "job_id",
                            "tenant_id",
                            "trace_id",
                            "actual_time",
                            "created_at",
                        )
                    ),
                )
                connection.execute(
                    "INSERT INTO swe_cron_jobs VALUES (?,?,?,?)",
                    tuple(
                        e[field]
                        for field in (
                            "job_id",
                            "tenant_id",
                            "bbk_id",
                            "source_id",
                        )
                    ),
                )
                row = connection.execute(
                    query.replace("%s", "?"),
                    params,
                ).fetchone()
                return dict(row) if row else None
        raise AssertionError(query)

    async def fetch_all(self, query, params=None):
        assert "swe_cron_subtasks" in query
        return self.plans


@pytest.mark.asyncio
async def test_report_pool_plan_index_uses_report_task_identity(monkeypatch):
    from monitor.app.services.subtask.query_service import QueryService

    db = FakeDb(
        {
            "id": 42,
            "trace_id": "TR1",
            "task_id": "PT1",
            "source_id": "RMASSIST",
            "sap_id": "SAP1",
            "job_id": "JOB1",
            "skill_id": "SK1",
            "bbk": "110",
            "custuid": "C1",
            "cust_name": "张*",
        },
        [
            {
                "subtask_id": 7,
                "trace_id": "TR1",
                "task_id": "PT1",
                "task_type": "plan",
                "skill_id": "SK1",
                "custuid": "C1",
                "cust_nm": "张*",
                "bbk_org_id": "110",
                "template_id": 1,
                "result_id": "R1",
                "filename": "report.html",
                "status": "SUC",
            },
        ],
        {
            "execution_id": 9,
            "job_id": "JOB1",
            "tenant_id": "SAP1",
            "bbk_id": "110",
            "source_id": "RMASSIST",
            "trace_id": "TR1",
            "actual_time": None,
            "created_at": None,
        },
    )
    service = QueryService(db=db)
    indexed = {}

    async def write(row):
        indexed.update(row)

    monkeypatch.setattr(service, "_write_result_index_row", write)
    assert await service.index_report_pool_plan(
        report_task_id=42,
        trace_id="TR1",
        task_id="PT1",
        sap_id="SAP1",
        source_id="RMASSIST",
    )
    assert indexed["result_type"] == "plan"
    assert indexed["tenant_id"] == "SAP1"
    assert indexed["result_id"] == "R1"


@pytest.mark.asyncio
async def test_report_pool_plan_index_rejects_identity_mismatch():
    from monitor.app.services.subtask.query_service import QueryService

    db = FakeDb(
        {
            "id": 42,
            "trace_id": "TR1",
            "task_id": "PT1",
            "source_id": "RMASSIST",
            "sap_id": "SAP1",
        },
        [],
        None,
    )
    with pytest.raises(ValueError, match="identity_mismatch"):
        await QueryService(db=db).index_report_pool_plan(
            report_task_id=42,
            trace_id="TR1",
            task_id="PT1",
            sap_id="OTHER",
            source_id="RMASSIST",
        )
