# -*- coding: utf-8 -*-
"""Tests for indexing non-report-pool plan results from business callbacks."""

import asyncio
import sqlite3
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

from fastapi import BackgroundTasks

from monitor.app.models.subtask import BusinessStatusUpdateRequest
from monitor.app.routers.subtask import update_status_by_business_id
from monitor.app.services.subtask.query_service import QueryService


def _plan_subtask(**overrides):
    row = {
        "subtask_id": 31,
        "trace_id": "trace-plan",
        "task_id": "task-plan",
        "filename": "plan.html",
        "task_type": "plan",
        "skill_id": "skill-a",
        "custuid": "cust-1",
        "cust_nm": "Customer",
        "bbk_org_id": "772",
        "template_id": 11,
        "result_id": "doc-plan",
        "status": "SUC",
    }
    row.update(overrides)
    return row


def _plan_execution(**overrides):
    row = {
        "execution_id": 42,
        "job_id": "job-1",
        "trace_id": "trace-plan",
        "actual_time": datetime(2026, 12, 20, 9, 0),
        "created_at": datetime(2026, 12, 20, 8, 0),
        "tenant_id": "tenant-1",
        "bbk_id": "771",
        "source_id": "source-1",
        "skill_ids": "skill-a,skill-b",
    }
    row.update(overrides)
    return row


def _callback_db(updated_count, subtasks, executions):
    db = AsyncMock()
    db.execute.return_value = updated_count
    db.fetch_all.side_effect = [[], subtasks, executions]
    return db


def test_business_callback_indexes_non_report_pool_plan():
    db = _callback_db(1, [_plan_subtask()], [_plan_execution()])
    background = BackgroundTasks()
    request = BusinessStatusUpdateRequest(
        business_id="biz-plan",
        status="SUC",
    )
    result = asyncio.run(
        update_status_by_business_id(
            request,
            background,
            QueryService(db),
        ),
    )

    assert result.updated_count == 1
    assert not background.tasks
    fetch_calls = db.fetch_all.await_args_list
    assert len(fetch_calls) == 3
    assert "swe_cron_report_pool_tasks" in fetch_calls[0].args[0]
    plan_query = fetch_calls[1].args[0]
    assert "s.task_type = 'plan'" in plan_query
    assert "s.has_main_task = 1" in plan_query
    assert "NOT EXISTS" in plan_query
    assert "swe_cron_report_pool_tasks" in plan_query
    assert "swe_cron_executions" in fetch_calls[2].args[0]

    await_calls = db.execute_many.await_args_list
    assert len(await_calls) == 3
    stale_sql, stale_params_list = await_calls[0].args
    assert "custuid = %s" in stale_sql
    assert "result_type = %s" in stale_sql
    assert stale_params_list[0][1:7] == (
        "source-1",
        "tenant-1",
        "771",
        "772",
        "skill-a",
        "plan",
    )
    assert stale_params_list[0][7] == "cust-1"
    assert stale_params_list[0][8] == 42
    assert await_calls[1].args[1] == []

    upsert_sql, upsert_params_list = await_calls[2].args
    assert "INSERT INTO swe_cron_result_index" in upsert_sql
    params = upsert_params_list[0]
    assert params[0:8] == (
        "source-1",
        "tenant-1",
        "771",
        "772",
        "cust-1",
        "C******r",
        "skill-a",
        "job-1",
    )
    assert params[8] == 42
    assert params[9] == "trace-plan"
    assert params[10] == 31
    assert params[11] == "task-plan"
    assert params[12] == "plan"
    assert params[13] == 11
    assert params[14] == "doc-plan"
    assert params[15] == "plan.html"
    assert params[16] == "SUC"
    assert params[17] == datetime(2026, 12, 20, 9, 0)
    assert params[19] == datetime(2026, 12, 20, 9, 0) + timedelta(days=7)


def test_repeated_business_callback_still_indexes_when_update_count_is_zero():
    db = _callback_db(0, [_plan_subtask()], [_plan_execution()])
    result = asyncio.run(
        update_status_by_business_id(
            BusinessStatusUpdateRequest(
                business_id="biz-plan",
                status="SUC",
            ),
            BackgroundTasks(),
            QueryService(db),
        ),
    )

    assert result.updated_count == 0
    upsert_calls = [
        call
        for call in db.execute_many.await_args_list
        if "INSERT INTO swe_cron_result_index" in call.args[0]
    ]
    assert len(upsert_calls) == 1


class _SqliteSubtaskDb:
    def __init__(self, connection):
        self.connection = connection

    def _run(self, sql, params):
        args = [
            value.isoformat(sep=" ")
            if isinstance(value, datetime)
            else value
            for value in params
        ]
        return self.connection.execute(sql.replace("%s", "?"), args)

    async def fetch_all(self, sql, params=()):
        rows = [
            dict(row)
            for row in self._run(sql, params).fetchall()
        ]
        for row in rows:
            for field in ("actual_time", "created_at"):
                value = row.get(field)
                if isinstance(value, str):
                    row[field] = datetime.fromisoformat(value)
        return rows


def test_non_report_plan_callback_filters_candidates():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    try:
        connection.executescript("""
            CREATE TABLE swe_cron_subtasks (
                id INTEGER PRIMARY KEY, business_id, has_main_task, trace_id,
                task_id, task_type, status, custuid, skill_id, filename,
                cust_nm, bbk_org_id, template_id, result_id
            );
            CREATE TABLE swe_cron_report_pool_tasks (
                id INTEGER PRIMARY KEY, trace_id, task_id, custuid, skill_id,
                status
            );
            CREATE TABLE swe_cron_executions (
                id INTEGER PRIMARY KEY, job_id, trace_id, actual_time,
                created_at
            );
            CREATE TABLE swe_cron_jobs (
                id, tenant_id, bbk_id, source_id, skill_ids
            );
            INSERT INTO swe_cron_jobs VALUES
                ('job-1', 'tenant-1', '771', 'source-1', 'skill-a,skill-b');
            INSERT INTO swe_cron_executions VALUES
                (42, 'job-1', 'trace-plan', '2026-12-20 09:00:00',
                 '2026-12-20 08:00:00');
            INSERT INTO swe_cron_subtasks VALUES
                (31, 'biz-plan', 1, 'trace-plan', 'task-plan', 'plan', 'SUC',
                 'cust-1', 'skill-a', 'plan.html', 'Customer', '772', 11,
                 'doc-plan'),
                (32, 'biz-plan', 1, 'trace-pool', 'task-pool', 'plan', 'SUC',
                 'cust-2', 'skill-a', 'pool.html', 'Customer', '772', 11,
                 'doc-pool'),
                (33, 'biz-plan', 1, 'trace-fail', 'task-fail', 'plan', 'FAIL',
                 'cust-1', 'skill-a', 'fail.html', 'Customer', '772', 11,
                 'doc-fail'),
                (34, 'biz-plan', 1, 'trace-list', 'task-list', 'list', 'SUC',
                 'cust-1', 'skill-a', 'list.html', 'Customer', '772', 11,
                 'doc-list'),
                (35, 'biz-plan', 0, 'trace-alone', 'task-alone', 'plan',
                 'SUC', 'cust-1', 'skill-a', 'alone.html', 'Customer', '772',
                 11, 'doc-alone'),
                (36, 'biz-plan', 1, 'trace-no-template', 'task-no-template',
                 'plan', 'SUC', 'cust-1', 'skill-a', 'none.html', 'Customer',
                 '772', NULL, 'doc-none'),
                (37, 'other-biz', 1, 'trace-other', 'task-other', 'plan',
                 'SUC', 'cust-1', 'skill-a', 'other.html', 'Customer', '772',
                 11, 'doc-other');
            INSERT INTO swe_cron_report_pool_tasks VALUES
                (1, 'trace-pool', 'task-pool', 'cust-2', 'skill-a', 'success');
        """)

        service = QueryService(_SqliteSubtaskDb(connection))
        service._write_result_index_rows = AsyncMock()
        indexed = asyncio.run(
            service.apply_non_report_plan_callback("biz-plan"),
        )

        assert indexed == 1
        rows = service._write_result_index_rows.await_args.args[0]
        assert [row["task_id"] for row in rows] == ["task-plan"]
        assert rows[0]["result_type"] == "plan"
        assert rows[0]["subtask_id"] == 31
        assert rows[0]["execution_id"] == 42
    finally:
        connection.close()
