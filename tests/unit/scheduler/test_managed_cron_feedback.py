# -*- coding: utf-8 -*-
"""只根据已确认的共库收敛事实提供新队列容量反馈。"""

import json
from datetime import datetime, timedelta

import pytest

from scheduler.app.services.cron.managed.settlement import ExecutionSettlement

from tests.unit.scheduler.test_managed_cron_executions import execution_setup
from tests.unit.scheduler.test_managed_cron_settlement import (
    completed as settle_fixture,
)


async def completed(execution_setup, async_status=None):
    return await settle_fixture(execution_setup, async_status, kind="batch")


@pytest.mark.asyncio
@pytest.mark.parametrize("scoped", [False, True])
async def test_queue_snapshot_counts_batch_runs_and_excludes_paused_pending(
    execution_setup,
    scoped,
):
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )

    db, _, _ = execution_setup
    db.conn.executescript("""
        INSERT INTO swe_cron_execution_runs
            (execution_id,source_id,provider_id,model_id,kind,status,spec_json,
             dispatch_meta_json,not_before_at)
        VALUES
            ('pending','bank','p','m','batch','queued','{}','{}',NULL),
            ('paused','bank','p','m','batch','dispatch_failed','{}','{}',NULL),
            ('claimed','bank','p','m','batch','dispatching','{}','{}',NULL),
            ('running','bank','p','m','batch','success','{}','{}',NULL),
            ('future','bank','p','m','batch','queued','{}','{}','2026-12-16 10:01:00'),
            ('manual','bank','p','m','manual','queued','{}','{}',NULL),
            ('text','bank','p','m','batch','queued','{"task_type":"text"}','{}',NULL),
            ('other-model','bank','p','other','batch','queued','{}','{}',NULL);
        INSERT INTO swe_cron_managed_trigger_receipts
            (receipt_id,batch_id,source_id,kind,status,batch_paused)
        VALUES ('r1','b1','bank','batch','accepted',1),
               ('r2','b1','bank','batch','accepted',1),
               ('r3','b2','other','batch','accepted',1);
        INSERT INTO swe_cron_managed_batch_members
            (batch_id,member_id,tenant_id,source_id,agent_id,job_id,
             initial_execution_id,current_execution_id,business_attempt,
             member_role,dispatch_order,version,created_at,updated_at)
        VALUES ('b1','paused','tenant','bank','agent','j1','old','paused',2,'child',1,1,'now','now'),
               ('b1','claimed','tenant','bank','agent','j2','claimed','claimed',1,'child',2,1,'now','now'),
               ('b1','running','tenant','bank','agent','j3','running','running',1,'child',3,1,'now','now'),
               ('b2','pending','tenant','other','agent','j4','pending','pending',1,'child',1,1,'now','now');
    """)
    now = datetime(2026, 12, 16, 10)
    scope = {"source_id": "bank", "provider_id": "p", "model_id": "m"}
    counts = await ManagedCapacityFeedback(db).summarize(
        since=now - timedelta(minutes=5),
        now_utc=now,
        scope=scope if scoped else None,
    )
    assert (
        counts["pending_count"],
        counts["claimed_count"],
        counts["running_count"],
    ) == (
        1 if scoped else 2,
        1,
        1,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["ordinary", "manual", "batch"])
async def test_direct_result_does_not_enter_worker_feedback(
    execution_setup,
    kind,
):
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.managed.operations import utc_now

    db, _, _ = execution_setup
    await settle_fixture(execution_setup, "success", kind=kind)
    if kind == "batch":
        db.conn.execute("UPDATE swe_cron_jobs_v2 SET task_type='text'")
        db.conn.execute(
            "UPDATE swe_cron_execution_runs SET spec_json=JSON_SET(spec_json,'$.task_type','text')",
        )
    feedback = ManagedCapacityFeedback(db)
    now = utc_now()
    assert await feedback.scopes(now_utc=now) == []
    assert await ExecutionSettlement(db).tick() == 1
    value = await feedback.summarize(
        since=now - timedelta(minutes=1),
        now_utc=now + timedelta(minutes=1),
        unused_only=True,
    )
    assert value["success_count"] == value["failure_count"] == 0
    assert value["feedback_samples"] == {"managed_runs": []}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "task_type", "error_detail"),
    [
        ("success", "workflow", ""),
        ("error", "workflow", ""),
        ("error", "", "workflow secret value missing: cookie"),
        ("error", "", "workflow secret value missing: auth_token"),
    ],
)
async def test_workflow_without_subtasks_or_credentials_skips_main_feedback(
    execution_setup,
    status,
    task_type,
    error_detail,
):
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.managed.operations import utc_now

    db, _, _ = execution_setup
    run, _ = await settle_fixture(
        execution_setup,
        "success",
        status=status,
        kind="batch",
    )
    await db.execute(
        "UPDATE swe_cron_execution_runs "
        "SET spec_json=JSON_SET(spec_json,'$.task_type',%s), result_json=%s "
        "WHERE execution_id=%s",
        (
            task_type,
            json.dumps(
                {"failure_type": "other", "error_detail": error_detail},
            ),
            run["execution_id"],
        ),
    )
    feedback = ManagedCapacityFeedback(db)
    assert await ExecutionSettlement(db).tick() == 1
    now = utc_now()
    value = await feedback.summarize(
        since=now - timedelta(minutes=1),
        now_utc=now,
        unused_only=True,
    )
    assert value["success_count"] == value["failure_count"] == 0
    assert value["feedback_samples"] == {"managed_runs": []}


@pytest.mark.asyncio
async def test_workflow_feedback_uses_only_frozen_subtask_counts(
    execution_setup,
):
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.managed.operations import utc_now

    db, _, _ = execution_setup
    run, history = await completed(execution_setup)
    await db.execute(
        "UPDATE swe_cron_execution_runs "
        "SET spec_json=JSON_SET(spec_json,'$.task_type','workflow') "
        "WHERE execution_id=%s",
        (run["execution_id"],),
    )
    await db.execute(
        "UPDATE swe_cron_executions SET trace_id='workflow-trace' WHERE id=%s",
        (history,),
    )
    await db.execute(
        "INSERT INTO swe_cron_subtasks(trace_id,task_id,status,error_type) VALUES "
        "('workflow-trace','ok','SUC',NULL), "
        "('workflow-trace','model','FAIL','HTTP,Prompt'), "
        "('workflow-trace','business','PART_SUC','HTTP'), "
        "('workflow-trace','pending',NULL,NULL), "
        "('other-trace','model','FAIL','Prompt')",
    )
    await db.execute(
        "INSERT INTO swe_cron_subtasks(trace_id,task_id,status,error_type,task_type) VALUES "
        "('workflow-trace','plan-ok','SUC',NULL,'plan'), "
        "('workflow-trace','plan-fail','FAIL','Prompt','plan')",
    )
    feedback = ManagedCapacityFeedback(db)
    now = utc_now()
    args = {
        "since": now - timedelta(minutes=1),
        "now_utc": now + timedelta(minutes=1),
    }
    assert await ExecutionSettlement(db).tick() == 0
    assert (await feedback.summarize(**args))["success_count"] == 0
    await db.execute(
        "UPDATE swe_cron_executions SET async_status='error',error_type='Prompt' WHERE id=%s",
        (history,),
    )
    assert await ExecutionSettlement(db).tick() == 1
    await db.execute(
        "INSERT INTO swe_cron_subtasks(trace_id,task_id,status,error_type) VALUES ('workflow-trace','late','FAIL','Prompt')",
    )
    await db.execute(
        "UPDATE swe_cron_subtasks SET status='SUC' WHERE task_id='pending'",
    )
    assert await ExecutionSettlement(db).tick() == 0
    value = await feedback.summarize(**args)
    assert value["subtask_success_count"] == 2
    assert value["subtask_failure_count"] == 1
    assert value["success_count"] == 2
    assert value["failure_count"] == 1


@pytest.mark.asyncio
async def test_feedback_skips_scheduler_timeout_without_async_result(
    execution_setup,
):
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.managed.operations import utc_now

    db, _, _ = execution_setup
    row, _ = await completed(execution_setup)
    now = utc_now()
    await db.execute(
        "UPDATE swe_cron_execution_runs SET settled_status='error', settled_at=%s, "
        "settled_error_code='cron_async_subtasks_timeout' WHERE execution_id=%s",
        (now, row["execution_id"]),
    )
    value = await ManagedCapacityFeedback(db).summarize(
        since=now - timedelta(minutes=1),
        now_utc=now + timedelta(minutes=1),
    )
    assert value["success_count"] == value["failure_count"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error_type,failures",
    [
        ("Prompt", 1),
        ("Business", 0),
        ("prompt", 0),
        ("Prompt ", 1),
        ("Business,Prompt", 1),
        (None, 0),
    ],
)
async def test_feedback_waits_for_async_and_counts_observed_completion_once(
    execution_setup,
    error_type,
    failures,
):
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.managed.operations import utc_now

    db, _, _ = execution_setup
    row, history = await completed(execution_setup)
    feedback = ManagedCapacityFeedback(db)
    now = utc_now()
    args = {
        "since": now - timedelta(minutes=10),
        "now_utc": now + timedelta(minutes=1),
        "scope": {
            "source_id": "bank",
            "provider_id": "tenant-provider",
            "model_id": "tenant-model",
        },
    }
    value = await feedback.summarize(**args)
    assert value["running_count"] == 1
    assert value["success_count"] == value["failure_count"] == 0
    await db.execute(
        "UPDATE swe_cron_executions SET async_status='error',error_type=%s WHERE id=%s",
        (error_type, history),
    )
    assert await ExecutionSettlement(db).tick() == 1
    assert await ExecutionSettlement(db).tick() == 0
    value = await feedback.summarize(**args)
    assert value["running_count"] == 0
    assert value["failure_count"] == failures
    assert value["success_count"] == 1 - failures
    assert (
        await db.fetch_one(
            "SELECT status FROM swe_cron_execution_runs WHERE execution_id=%s",
            (row["execution_id"],),
        )
    )["status"] == "success"


@pytest.mark.asyncio
async def test_worker_scopes_require_scheduler_job_without_protocol_marker(
    execution_setup,
):
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.managed.operations import utc_now

    db, _, _ = execution_setup
    row, _ = await completed(execution_setup)
    feedback = ManagedCapacityFeedback(db)
    scopes = await feedback.scopes(now_utc=utc_now())
    assert scopes == [
        {
            "source_id": "bank",
            "provider_id": "tenant-provider",
            "model_id": "tenant-model",
        },
    ]
    await db.execute(
        "UPDATE swe_cron_execution_runs SET dispatch_meta_json='{}' WHERE execution_id=%s",
        (row["execution_id"],),
    )
    now = utc_now()
    assert await feedback.scopes(now_utc=now) == scopes
    assert await feedback.scopes(now_utc=now, source_ids=["bank"]) == scopes
    assert await feedback.scopes(now_utc=now, source_ids=["another"]) == []
    await db.execute(
        "INSERT INTO swe_cron_execution_runs "
        "(execution_id,tenant_id,source_id,agent_id,job_id,provider_id,model_id,"
        "kind,status,spec_json) "
        "SELECT 'due',tenant_id,source_id,agent_id,job_id,provider_id,model_id,"
        "'batch','queued',spec_json FROM swe_cron_execution_runs WHERE execution_id=%s",
        (row["execution_id"],),
    )
    # 未结算成功优先于同池等待任务，不能被暂停检查挡住。
    assert (
        await feedback.scopes(now_utc=now, source_ids=["bank", "other"])
        == scopes
    )
    await db.execute("UPDATE swe_cron_jobs_v2 SET task_type='text'")
    assert await feedback.scopes(now_utc=now) == []
    await db.execute("UPDATE swe_cron_jobs_v2 SET task_type='agent'")
    await db.execute("UPDATE swe_cron_jobs_v2 SET management_owner='legacy'")
    assert await feedback.scopes(now_utc=now) == []
    await db.execute(
        "UPDATE swe_cron_jobs_v2 SET management_owner='scheduler', agent_id='different-agent'",
    )
    assert await feedback.scopes(now_utc=now) == []


@pytest.mark.asyncio
async def test_feedback_is_scope_isolated_and_uses_settled_time_not_primary_time(
    execution_setup,
):
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.managed.operations import utc_now

    db, _, _ = execution_setup
    _, _history = await completed(execution_setup, "success")
    feedback = ManagedCapacityFeedback(db)
    await ExecutionSettlement(db).tick()
    now = utc_now()
    args = {
        "since": now - timedelta(seconds=30),
        "now_utc": now + timedelta(seconds=1),
    }
    scope = {
        "source_id": "bank",
        "provider_id": "tenant-provider",
        "model_id": "tenant-model",
    }
    assert (await feedback.summarize(**args, scope=scope))[
        "success_count"
    ] == 1
    assert (
        await feedback.summarize(
            **args,
            scope={**scope, "source_id": "another"},
        )
    )["success_count"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_scope_exists", [False, True])
async def test_one_capacity_controller_merges_old_and_new_feedback_once(
    execution_setup,
    legacy_scope_exists,
):
    from datetime import datetime, timezone
    from scheduler.app.services.cron.managed.executions import (
        ExecutionRequest,
        ExecutionStore,
    )
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.scheduling_service import (
        CronSchedulingService,
        WorkerScope,
        WorkerStrategy,
    )
    from tests.unit.scheduler.test_cron_scheduling_service import (
        _DispatchStore,
    )

    db, caller, _ = execution_setup
    run, history = await completed(execution_setup, "error")
    await db.execute(
        "UPDATE swe_cron_executions SET trace_id='child-trace',error_type='Prompt' WHERE id=%s",
        (history,),
    )
    await db.execute(
        "INSERT INTO swe_cron_subtasks(trace_id,task_id,status,error_type) VALUES ('child-trace','child','FAIL','Prompt')",
    )
    now = datetime.now(timezone.utc)
    await ExecutionStore(db).enqueue(
        caller,
        run["job_id"],
        ExecutionRequest("batch", "next", scheduled_at=now),
    )
    legacy = _DispatchStore([])
    legacy.scopes = (
        [
            WorkerScope(
                source_id="bank",
                provider_id="tenant-provider",
                model_id="tenant-model",
            ),
        ]
        if legacy_scope_exists
        else []
    )
    legacy.latest_capacity = None
    legacy.feedback = {"success_count": 9, "failure_count": 0}
    legacy.strategy = WorkerStrategy(
        min_workers=1,
        baseline_workers=4,
        max_workers=8,
        adjust_interval_seconds=60,
        feedback_window_seconds=60,
        error_rate_rules=[
            {"min_error_rate": 0.001, "operation": "multiply", "value": 0.5},
        ],
    )
    runtime = CronSchedulingService(
        dispatch_store=legacy,
        worker_id="controller",
    )
    assert await ExecutionSettlement(db).tick() == 1
    runtime.bind_managed_feedback(ManagedCapacityFeedback(db))
    assert await runtime.adjust_worker_capacity_if_due(
        now_utc=now + timedelta(seconds=1),
    )
    assert len(legacy.capacity) == 1
    decision = legacy.capacity[0]
    assert decision["source_id"] == "bank"
    assert decision["success_count"] == 9
    assert decision["failure_count"] == 1
    assert decision["subtask_success_count"] == 0
    assert decision["subtask_failure_count"] == 1
    assert decision["error_rate"] == 0.1
    assert decision["effective_workers"] == 2
    assert not await runtime.adjust_worker_capacity_if_due(
        now_utc=now + timedelta(seconds=2),
    )


@pytest.mark.asyncio
async def test_partial_feedback_failure_never_publishes_half_a_capacity_decision(
    execution_setup,
):
    from datetime import datetime, timezone
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.scheduling_service import (
        CronSchedulingService,
        WorkerScope,
    )
    from tests.unit.scheduler.test_cron_scheduling_service import (
        _DispatchStore,
    )

    db, _, _ = execution_setup
    await completed(execution_setup)
    legacy = _DispatchStore([])
    legacy.scopes = [
        WorkerScope(
            source_id="bank",
            provider_id="tenant-provider",
            model_id="tenant-model",
        ),
    ]
    legacy.latest_capacity = None
    new = ManagedCapacityFeedback(db)

    async def unavailable(**_kwargs):
        raise RuntimeError("sensitive_password_must_not_escape")

    new.summarize = unavailable
    runtime = CronSchedulingService(dispatch_store=legacy)
    runtime.bind_managed_feedback(new)
    with pytest.raises(
        RuntimeError,
        match="cron_managed_feedback_unavailable",
    ) as error:
        await runtime.adjust_worker_capacity_if_due(
            now_utc=datetime.now(timezone.utc),
        )
    assert "sensitive_password" not in str(error.value)
    assert legacy.capacity == []


@pytest.mark.asyncio
async def test_failed_parallel_feedback_reaps_the_other_read(execution_setup):
    import asyncio
    from datetime import datetime, timezone
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.scheduling_service import (
        CronSchedulingService,
        WorkerScope,
    )
    from tests.unit.scheduler.test_cron_scheduling_service import (
        _DispatchStore,
    )

    db, _, _ = execution_setup
    await completed(execution_setup)
    legacy = _DispatchStore([])
    legacy.scopes = [
        WorkerScope(
            source_id="bank",
            provider_id="tenant-provider",
            model_id="tenant-model",
        ),
    ]
    legacy.latest_capacity = None
    started, cleaned, release = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )

    async def slow_old(**_kwargs):
        started.set()
        try:
            await release.wait()
            return {}
        finally:
            cleaned.set()

    async def failed_new(**_kwargs):
        await started.wait()
        raise ConnectionError("private_connection_details")

    legacy.summarize_recent_completion_feedback = slow_old
    new = ManagedCapacityFeedback(db)
    new.summarize = failed_new
    runtime = CronSchedulingService(dispatch_store=legacy)
    runtime.bind_managed_feedback(new)
    try:
        with pytest.raises(
            RuntimeError,
            match="cron_managed_feedback_unavailable",
        ):
            await runtime.adjust_worker_capacity_if_due(
                now_utc=datetime.now(timezone.utc),
            )
        assert cleaned.is_set()
    finally:
        release.set()
        await asyncio.sleep(0)
