# -*- coding: utf-8 -*-
"""清理操作只终结确认快照中仍在占用的执行。"""

import pytest

from tests.unit.scheduler.test_managed_cron_callbacks import (
    callback_setup,
)  # noqa: F401

from tests.unit.scheduler.test_managed_batch_retry import failed_batch


@pytest.mark.asyncio
@pytest.mark.parametrize("main_status", ["running", "success"])
async def test_cleanup_preserves_main_success_and_requires_confirmation_for_manual_retry(
    callback_setup,
    main_status,
):
    from scheduler.app.services.cron.managed.batch_retry import (
        BatchRetryService,
    )
    from scheduler.app.services.cron.managed.settlement import (
        ExecutionSettlement,
    )
    from scheduler.app.services.cron.managed.failure_policy import (
        is_model_failure,
    )
    from scheduler.app.services.cron.managed.worker_cleanup import (
        WorkerCleanupTargets,
        cleanup_workers,
        worker_cleanup_targets,
    )
    from tests.unit.scheduler.test_managed_batch_retry import retry_body
    from swe.app.crons.managed_results import ExecutionOutcome, ExecutionWriter

    db, _, _ = callback_setup
    caller, batch = await failed_batch(callback_setup)
    await db.execute(
        "UPDATE swe_cron_execution_runs SET status=%s,settled_status=NULL,"
        "settled_error_code=NULL,error_code=NULL,kind='batch',"
        "run_owner='swe',spec_json=JSON_SET(spec_json,'$.task_type','agent')",
        (main_status,),
    )
    await db.execute(
        "UPDATE swe_cron_job_states SET last_status=%s",
        (main_status,),
    )
    db.conn.executescript("""
        CREATE TABLE swe_cron_dispatch_intents (
            id INT, attempt_count INT, source_id TEXT COLLATE NOCASE,
            provider_id TEXT, model_id TEXT, status TEXT, batch_id TEXT
        );
        INSERT INTO swe_cron_dispatch_intents VALUES
            (1,2,'bank','legacy','model','pending','old-batch'),
            (2,2,'Bank','legacy','model','claimed','old-batch');
    """)
    targets = await worker_cleanup_targets(db, caller, None, None)
    assert len(targets["managed"]) == 1
    assert targets["legacy"] == []
    body = WorkerCleanupTargets.model_validate(targets)
    assert await cleanup_workers(db, caller, body) == {
        "cleared": 1,
        "skipped": 0,
    }
    row = await db.fetch_one("SELECT * FROM swe_cron_execution_runs")
    assert row["status"] == (
        "success" if main_status == "success" else "error"
    )
    assert row["settled_status"] == "error"
    assert row["settled_error_code"] == "cron_worker_cleared"
    assert not is_model_failure(row)
    assert await ExecutionSettlement(db).tick() == 0
    if main_status == "running":
        state = await db.fetch_one(
            "SELECT last_status,last_error FROM swe_cron_job_states",
        )
        assert state == {"last_status": "error", "last_error": "worker清理"}
        assert not await ExecutionWriter(db).complete(
            row["execution_id"],
            caller.job_key(row["job_id"]),
            "swe",
            ExecutionOutcome("error"),
        )
    assert await cleanup_workers(db, caller, body) == {
        "cleared": 0,
        "skipped": 1,
    }
    retry = BatchRetryService(db)
    preview = await retry.preview(caller, batch)
    assert preview["items"][0]["error_message"] == "worker清理"
    assert preview["items"][0]["retryable"] is True
    assert preview["items"][0]["requires_stopped_confirmation"] is True
    with pytest.raises(ValueError, match="cron_retry_confirmation_required"):
        await retry.retry(caller, batch, retry_body(preview))
    result = await retry.retry(
        caller,
        batch,
        retry_body(preview, stopped=True),
    )
    assert result["queued"] == 1
    assert result["results"][0]["execution_id"] != row["execution_id"]


@pytest.mark.asyncio
async def test_legacy_cleanup_confirmation_is_rejected(callback_setup):
    from dataclasses import replace
    from scheduler.app.services.cron.managed.worker_cleanup import (
        WorkerCleanupTargets,
        cleanup_workers,
        worker_cleanup_targets,
    )

    db, caller, _ = callback_setup
    with pytest.raises(PermissionError):
        await worker_cleanup_targets(db, caller, None, None)
    manager = replace(caller, is_manager=True)
    snapshot = await worker_cleanup_targets(db, manager, None, None)
    assert snapshot == {"managed": [], "legacy": []}
    targets = WorkerCleanupTargets.model_validate(
        {
            "managed": [],
            "legacy": [{"id": "1", "attempt_count": 2, "batch_id": "old"}],
        },
    )
    with pytest.raises(ValueError, match="legacy_worker_cleanup_retired"):
        await cleanup_workers(db, manager, targets)
