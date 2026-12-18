# -*- coding: utf-8 -*-
"""Subtask read access follows the specific attempt within its batch member."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.unit.scheduler.test_managed_batch_retry import (
    failed_batch,
    retry_body,
)
from tests.unit.scheduler.test_managed_cron_callbacks import callback_setup


@pytest.mark.asyncio
async def test_reads_original_attempt_subtasks_and_customer_detail(
    callback_setup,
):
    from monitor.app.routers.managed_cron_board import board_service, router
    from monitor.app.services.cron.managed_board import ManagedBoardQuery
    from scheduler.app.services.cron.managed.batch_retry import (
        BatchRetryService,
    )

    db = callback_setup[0]
    caller, batch = await failed_batch(callback_setup)
    member = await db.fetch_one("SELECT * FROM swe_cron_managed_batch_members")
    initial = member["initial_execution_id"]
    db.conn.executescript("""
        DROP TABLE IF EXISTS swe_cron_subtasks;
        CREATE TABLE swe_cron_subtasks (
            id INTEGER PRIMARY KEY, trace_id TEXT, task_id TEXT, task_type TEXT, status TEXT,
            factory_trace_id TEXT, error_type TEXT, error_reason TEXT,
            custuid TEXT, cust_nm TEXT, bbk_org_id TEXT, created_at TEXT, updated_at TEXT
        );
        CREATE TABLE swe_cron_result_index (
            source_id TEXT, execution_id INTEGER, subtask_id INTEGER, skill_id TEXT
        );
        CREATE TABLE swe_marketplace_skills (
            source_id TEXT, skill_id TEXT, cn_name TEXT, skill_name TEXT
        );
        INSERT INTO swe_marketplace_skills VALUES
            ('other','skill-1','其他渠道名称',NULL),
            ('bank','skill-1','经营方案',NULL);
        INSERT INTO swe_cron_subtasks VALUES
            (1,'initial-trace','async-task','list','FAIL','factory-1','Prompt','模型无响应',
             'customer-1','测试客户','001','2026-12-08 09:00:00','2026-12-08 09:02:00'),
            (2,'different-trace','outside','list','SUC',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL),
            (3,'initial-trace','second','list',NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2026-12-08 09:01:00',NULL),
            (4,'initial-trace','plan-task','plan','SUC',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
        UPDATE swe_cron_execution_runs SET trace_id='initial-trace',
            spec_json=JSON_SET(spec_json,'$.skill_ids','frozen-skill'),
            settled_status='error', settled_error_code='cron_async_subtasks_failed';
        INSERT INTO swe_cron_result_index
            SELECT 'bank',history_execution_id,1,'skill-1' FROM swe_cron_execution_runs;
    """)
    board = ManagedBoardQuery(db)
    retry = BatchRetryService(db)
    await retry.retry(
        caller,
        batch,
        retry_body(await retry.preview(caller, batch)),
    )
    latest = await db.fetch_one(
        "SELECT current_execution_id FROM swe_cron_managed_batch_members",
    )
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[board_service] = lambda: ManagedBoardQuery(db)
    base = f"/monitor/cron/managed-dispatch/batches/{batch}/members/{initial}/attempts"
    headers = {
        "x-user-id": "manager",
        "x-source-id": "bank",
        "x-user-role": "manager",
    }
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        attempts = (await client.get(base, headers=headers)).json()["items"]
        assert (
            attempts[0]["settled_error_code"] == "cron_async_subtasks_failed"
        )
        path = f"{base}/{initial}/subtasks"
        response = await client.get(f"{path}?page_size=1", headers=headers)
        assert response.status_code == 200
        assert response.json()["total"] == 2
        assert response.json()["items"] == [
            {
                "task_id": "async-task",
                "status": "FAIL",
                "error_type": "Prompt",
                "error_reason": "模型无响应",
                "started_at": "2026-12-08T09:00:00+08:00",
                "finished_at": "2026-12-08T09:02:00+08:00",
            },
        ]
        detail = await client.get(
            f"{path}/detail?task_id=async-task",
            headers=headers,
        )
        assert detail.json() == {
            "task_id": "async-task",
            "cust_nm": "测试客户",
            "custuid": "customer-1",
            "bbk_org_id": "001",
            "factory_trace_id": "factory-1",
            "skill_ids": ["skill-1"],
            "skill_names": ["经营方案"],
        }
        second = await client.get(
            f"{path}/detail?task_id=second",
            headers=headers,
        )
        assert second.json()["skill_ids"] == ["frozen-skill"]
        assert (
            await client.get(f"{path}/detail?task_id=outside", headers=headers)
        ).status_code == 404
        assert (
            await client.get(path, headers={**headers, "x-source-id": "other"})
        ).status_code == 404
        assert (
            await client.get(path, headers={**headers, "x-user-role": "user"})
        ).status_code == 403
        assert (
            await client.get(f"{base}/unknown/subtasks", headers=headers)
        ).status_code == 404
        current = await client.get(
            f'{base}/{latest["current_execution_id"]}/subtasks',
            headers=headers,
        )
        assert current.json()["items"] == []
        current_id = latest["current_execution_id"]
        db.conn.execute(
            "UPDATE swe_cron_execution_runs SET trace_id='different-trace',status='running',"
            "spec_json=JSON_SET(spec_json,'$.task_type','agent') WHERE execution_id=?",
            (current_id,),
        )
        occupied = await client.get(
            f"/monitor/cron/managed-dispatch/workers/occupants/managed:{current_id}/subtasks",
            headers=headers,
            params={"attempt_id": current_id},
        )
        assert occupied.status_code == 200
        assert [row["task_id"] for row in occupied.json()["items"]] == [
            "outside",
        ]
