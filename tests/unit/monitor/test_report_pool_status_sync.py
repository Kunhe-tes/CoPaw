# -*- coding: utf-8 -*-
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest


@pytest.mark.asyncio
async def test_running_poll_is_neither_terminal_nor_a_query_failure(
    monkeypatch,
):
    from monitor.app.models.subtask import SubtaskModel
    from monitor.app.services.subtask.sync_service import SyncService

    subtask = SubtaskModel(
        task_id="TASK1",
        trace_id="TR1",
        task_type="plan",
        filename="plan.html",
    )
    query = AsyncMock()
    query.get_today_pending_subtasks.return_value = [subtask]
    service = SyncService(query_service=query)
    response = Mock(status_code=200)
    response.json.return_value = {
        "returnCode": "SUC0000",
        "body": {"status": "RUNNING"},
    }
    monkeypatch.setattr(service, "_is_configured", lambda: True)
    monkeypatch.setattr(
        service,
        "_get_client",
        AsyncMock(return_value=Mock(post=AsyncMock(return_value=response))),
    )
    result = await service.sync_subtask_status()
    assert (
        result.total_scanned,
        result.total_updated,
        result.total_failed,
    ) == (1, 0, 0)
    query.update_subtask_status.assert_not_awaited()
    query.settle_report_pool_task.assert_not_awaited()


class FakeDb:
    def __init__(self):
        self.updates = []
        self.begin = AsyncMock()
        self.commit = AsyncMock()
        self.rollback = AsyncMock()
        self.fetchone = AsyncMock(return_value=None)

    @asynccontextmanager
    async def acquire(self):
        yield self

    @asynccontextmanager
    async def cursor(self):
        yield self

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
        if query.startswith("UPDATE"):
            self.updates.append((query, params))
        self.rowcount = 1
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
