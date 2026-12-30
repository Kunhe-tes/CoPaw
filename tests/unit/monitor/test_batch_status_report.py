# -*- coding: utf-8 -*-
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock

import pytest

from monitor.app.services.cron.batch_status_report import (
    batch_ctes,
    collect,
    report_window,
    reportable,
)
from tests.unit.scheduler.test_managed_batch_retry import (
    failed_batch,
    retry_body,
)
from tests.unit.scheduler.test_managed_cron_callbacks import callback_setup


@pytest.mark.asyncio
async def test_snapshot_uses_placeholder_for_unnamed_task():
    reader = AsyncMock()
    reader.fetch_all.side_effect = [
        [
            {
                "batch_id": "internal-batch-id",
                "job_id": "internal-job-id",
                "job_name": None,
                "logical_fire_at": datetime(2026, 11, 24, 3),
                "status": "unavailable",
            },
        ],
        [],
        [],
        [],
    ]
    snapshot = await collect(
        reader,
        "S",
        date(2026, 11, 24),
        datetime(2026, 11, 24, 4, tzinfo=timezone.utc),
    )
    (batch,) = snapshot["batches"]
    assert batch["batch_id"] == "internal-batch-id"
    assert batch["name"] == "未命名任务"


@pytest.mark.asyncio
async def test_snapshot_preserves_batch_finished_at():
    reader = AsyncMock()
    reader.fetch_all.side_effect = [
        [
            {
                "batch_id": "finished",
                "job_name": "客户名单生成",
                "logical_fire_at": datetime(2026, 11, 24, 3),
                "finished_at": datetime(2026, 11, 24, 3, 25),
                "status": "completed",
                "member_count": 1,
                "done_count": 1,
                "success_count": 1,
                "failed_count": 0,
                "skipped_count": 0,
                "runtime_skipped_count": 0,
                "active_count": 0,
                "waiting_count": 0,
            },
        ],
        [],
        [],
        [],
        [],
    ]
    snapshot = await collect(
        reader,
        "S",
        date(2026, 11, 24),
        datetime(2026, 11, 24, 4, tzinfo=timezone.utc),
    )
    assert snapshot["batches"][0]["finished_at"] == "2026-11-24T03:25:00+00:00"


@pytest.mark.asyncio
async def test_snapshot_keeps_initial_batch_timings_during_retry(
    callback_setup,
    monkeypatch,
):
    from monitor.app.services.cron import batch_status_report
    from scheduler.app.services.cron.managed.batch_retry import (
        BatchRetryService,
    )

    db = callback_setup[0]
    caller, batch_id = await failed_batch(callback_setup)
    await db.execute("UPDATE swe_cron_job_states SET batch_follow_level=3")
    await db.execute(
        "UPDATE swe_cron_managed_dispatch_events SET occurred_at='2026-10-16 01:02:30' "
        "WHERE event_type='dispatching'",
    )
    await db.execute(
        "UPDATE swe_cron_execution_runs SET finished_at='2026-10-16 01:29:07', settled_at=NULL",
    )
    monkeypatch.setattr(
        batch_status_report,
        "batch_activity",
        AsyncMock(return_value={}),
    )
    monkeypatch.setattr(
        batch_status_report,
        "model_pools",
        AsyncMock(return_value=[]),
    )
    retry = BatchRetryService(db)
    await retry.retry(
        caller,
        batch_id,
        retry_body(await retry.preview(caller, batch_id)),
    )
    snapshot = await collect(
        db,
        "bank",
        date(2026, 10, 16),
        datetime(2026, 10, 16, 3, tzinfo=timezone.utc),
    )
    (batch,) = snapshot["batches"]
    assert batch["status"] == "pending"
    assert batch["started_at"] == "2026-10-16T01:02:30+00:00"
    assert batch["first_finished_at"] == "2026-10-16T01:29:07+00:00"
    assert batch["finished_at"] is None


@pytest.mark.asyncio
async def test_report_excludes_followed_batch_without_parent_definition(
    callback_setup,
):
    db = callback_setup[0]
    _, batch_id = await failed_batch(callback_setup)
    await db.execute("UPDATE swe_cron_job_states SET batch_follow_level=3")
    ctes, params = batch_ctes(
        "bank",
        date(2026, 10, 16),
        datetime(2026, 10, 16, 3, tzinfo=timezone.utc),
    )
    query = f"{ctes} SELECT batch_id FROM board_batches"
    assert await db.fetch_all(query, params) == [{"batch_id": batch_id}]

    await db.execute(
        "DELETE FROM swe_cron_jobs_v2 WHERE job_id = "
        "(SELECT job_id FROM swe_cron_managed_trigger_receipts "
        "WHERE batch_id = %s)",
        (batch_id,),
    )
    assert await db.fetch_all(query, params) == []


def test_business_window_preserves_original_day():
    now = datetime(2026, 11, 25, 1, tzinfo=timezone.utc)
    assert report_window(date(2026, 11, 24), now) == (
        datetime(2026, 11, 23, 16),
        datetime(2026, 11, 24, 16),
        now.replace(tzinfo=None),
    )


def test_only_skipped_batches_are_filtered():
    assert not reportable(
        {"status": "received", "member_count": 0, "runtime_skipped_count": 0},
    )
    assert not reportable(
        {"status": "completed", "member_count": 2, "runtime_skipped_count": 2},
    )
    assert reportable(
        {"status": "failed", "member_count": 2, "runtime_skipped_count": 1},
    )
    assert reportable(
        {"status": "completed", "member_count": 2, "runtime_skipped_count": 0},
    )
    assert reportable(
        {
            "status": "unavailable",
            "member_count": 0,
            "runtime_skipped_count": 0,
        },
    )
