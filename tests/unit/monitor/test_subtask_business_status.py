# -*- coding: utf-8 -*-
"""Business callbacks preserve terminal states and defer indexing."""

import asyncio
import sqlite3
from datetime import datetime
from unittest.mock import AsyncMock

from monitor.app.services.subtask.query_service import QueryService


def test_business_callback_updates_only_pending_main_subtasks():
    db = AsyncMock()
    db.execute.return_value = 2
    updated = asyncio.run(
        QueryService(db).update_business_status(
            "biz",
            "SUC",
            "factory-trace",
        ),
    )
    assert updated == 2
    update_sql, params = db.execute.call_args.args
    assert "business_id = %s AND has_main_task = 1" in update_sql
    assert "(status IS NULL OR status = '')" in update_sql
    assert params[0:2] == ("SUC", "factory-trace")
    db.fetch_count.assert_not_awaited()


def test_polling_update_is_conditional_on_pending_state():
    db = AsyncMock()
    db.execute.return_value = 0
    asyncio.run(
        QueryService(db).update_subtask_status(
            "task",
            "trace",
            "FAIL",
            "",
        ),
    )
    sql = db.execute.call_args.args[0]
    assert "AND (status IS NULL OR status = '')" in sql


def test_callback_settles_only_matching_plans_and_replays_saved_terminal():
    from fastapi import BackgroundTasks
    from monitor.app.models.subtask import BusinessStatusUpdateRequest
    from monitor.app.routers.subtask import update_status_by_business_id

    with sqlite3.connect(":memory:") as conn:
        conn.row_factory = sqlite3.Row
        conn.create_function("NOW", 0, lambda: "2026-12-14 12:00:00")
        conn.executescript("""
            CREATE TABLE swe_cron_subtasks (
                id INTEGER PRIMARY KEY, business_id, has_main_task, trace_id,
                task_id, task_type, status, factory_trace_id, updated_at,
                custuid, skill_id, error_type, error_reason, filename,
                cust_nm, bbk_org_id, template_id, result_id
            );
            CREATE TABLE swe_cron_report_pool_tasks (
                id INTEGER PRIMARY KEY, trace_id, task_id, custuid, skill_id,
                status, sap_id, source_id, error_type, error_reason,
                finished_at, updated_at, index_synced DEFAULT 0
            );
            INSERT INTO swe_cron_subtasks
                (business_id,has_main_task,trace_id,task_id,task_type,status,custuid,skill_id)
            VALUES ('biz',1,'tr','a','plan',NULL,'a','sk'),
                   ('biz',1,'tr','b','plan','FAIL','b','sk'),
                   ('biz',1,'tr','c','list',NULL,'c','sk'),
                   ('biz',0,'tr','d','plan',NULL,'d','sk'),
                   ('other',1,'tr','e','plan',NULL,'e','sk'),
                   ('biz',1,'tr','f','plan',NULL,'f','sk');
            INSERT INTO swe_cron_report_pool_tasks
                (trace_id,task_id,custuid,skill_id,status,sap_id,source_id)
            SELECT trace_id,task_id,custuid,skill_id,'running','sap','src'
            FROM swe_cron_subtasks;
            UPDATE swe_cron_report_pool_tasks SET task_id=NULL,status='dispatching' WHERE id=6;
        """)

        class Db:
            def run(self, sql, params):
                args = [
                    v.isoformat() if isinstance(v, datetime) else v
                    for v in params
                ]
                return conn.execute(sql.replace("%s", "?"), args)

            async def execute(self, sql, params):
                return self.run(sql, params).rowcount

            async def fetch_all(self, sql, params):
                return [dict(row) for row in self.run(sql, params)]

            async def fetch_one(self, sql, params):
                return dict(self.run(sql, params).fetchone())

        service = QueryService(Db())
        service.index_report_pool_plan = AsyncMock(return_value=True)
        background = BackgroundTasks()
        request = BusinessStatusUpdateRequest(business_id="biz", status="SUC")
        result = asyncio.run(
            update_status_by_business_id(request, background, service),
        )
        assert result.updated_count == 3
        assert background.tasks
        conn.execute(
            "UPDATE swe_cron_report_pool_tasks SET task_id='f',status='running' WHERE id=6",
        )
        asyncio.run(background())
        request.status = "FAIL"
        assert (
            asyncio.run(
                update_status_by_business_id(
                    request,
                    BackgroundTasks(),
                    service,
                ),
            ).updated_count
            == 0
        )
        assert [
            tuple(row)
            for row in conn.execute(
                "SELECT status,index_synced FROM swe_cron_report_pool_tasks ORDER BY id",
            )
        ] == [
            ("success", 1),
            ("failed", 0),
            ("running", 0),
            ("running", 0),
            ("running", 0),
            ("success", 1),
        ]
        assert service.index_report_pool_plan.await_count == 2
