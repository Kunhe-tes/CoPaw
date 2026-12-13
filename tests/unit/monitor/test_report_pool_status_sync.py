# -*- coding: utf-8 -*-
from unittest.mock import AsyncMock, Mock

import pytest


class FakeDb:
    def __init__(self):
        self.updates = []

    async def fetch_one(self, query, params):
        assert "swe_cron_subtasks" in query
        return {"error_type": "Factory", "error_reason": "failed"}

    async def fetch_all(self, query, params):
        assert "swe_cron_report_pool_tasks" in query
        return [
            {
                "id": 7,
                "sap_id": "SAP1",
                "source_id": "SRC",
                "trace_id": "TR1",
                "task_id": "TASK1",
            },
        ]

    async def execute(self, query, params):
        self.updates.append((query, params))
        return 1


@pytest.mark.asyncio
async def test_monitor_maps_failed_subtask_to_report_pool_failure():
    from monitor.app.services.subtask.query_service import QueryService

    db = FakeDb()
    count = await QueryService(db=db).settle_report_pool_task(
        trace_id="TR1",
        task_id="TASK1",
        subtask_status="FAIL",
    )
    assert count == 1
    assert db.updates[0][1] == ("failed", "Factory", "failed", 7)


@pytest.mark.asyncio
async def test_monitor_indexes_successful_subtask_and_marks_it_synced(
    monkeypatch,
):
    from monitor.app.services.subtask.query_service import QueryService

    db = FakeDb()
    service = QueryService(db=db)
    indexed = []

    async def index(**kwargs):
        indexed.append(kwargs)
        return True

    monkeypatch.setattr(service, "index_report_pool_plan", index)
    count = await service.settle_report_pool_task(
        trace_id="TR1",
        task_id="TASK1",
        subtask_status="SUC",
    )
    assert count == 1
    assert indexed[0]["report_task_id"] == 7
    assert db.updates[-1][1] == (7,)
    assert "index_synced=1" in db.updates[-1][0]


@pytest.mark.asyncio
async def test_missing_report_tables_do_not_interrupt_existing_sync(
    monkeypatch,
):
    from monitor.app.services.subtask.sync_service import SyncService

    users = [{"custUid": "C1", "bbkId": "110"}]
    query = Mock()
    query.batch_update_execution_async_status = AsyncMock(
        return_value=(1, 0, 1, users),
    )
    query.reconcile_report_pool_tasks = AsyncMock(
        side_effect=Exception(1146, "missing table"),
    )
    service = SyncService(query_service=query)
    push = Mock()
    monkeypatch.setattr(service, "_schedule_result_index_user_push", push)

    response = await service.sync_execution_async_status()

    assert response.success and response.total_success == 1
    push.assert_called_once_with(users)
