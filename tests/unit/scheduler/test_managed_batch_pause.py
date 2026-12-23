# -*- coding: utf-8 -*-
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from tests.unit.scheduler.test_managed_cron_callbacks import (
    callback_setup,
)  # noqa: F401

from tests.unit.scheduler.test_managed_cron_callbacks import (
    body,
    create_source,
)
from tests.unit.scheduler.test_managed_batch_retry import (
    failed_batch,
    retry_body,
)
from tests.unit.scheduler.test_managed_cron_dispatcher import SweClient
from scheduler.app.services.cron.managed.batch_pause import (
    preview_skip_remaining,
    set_batch_paused,
    skip_remaining,
)
from scheduler.app.services.cron.managed.batch_retry import (
    BatchRetryConflict,
    BatchRetryService,
)
from scheduler.app.services.cron.managed.settlement import ExecutionSettlement
from scheduler.app.services.cron.managed.dispatcher import ExecutionDispatcher
from scheduler.app.services.cron.managed.work_query import ManagedWorkQuery


@pytest.mark.asyncio
async def test_pause_queues_auto_retry_but_blocks_manual_retry(
    callback_setup,
):
    db = callback_setup[0]
    caller, batch = await failed_batch(callback_setup)
    service = BatchRetryService(db)
    command = retry_body(await service.preview(caller, batch))
    assert (await set_batch_paused(db, caller, batch, True))["batch_paused"]
    assert await ExecutionSettlement(db).tick_counts() == (1, 1)
    with pytest.raises(BatchRetryConflict, match="cron_batch_paused"):
        await service.retry(caller, batch, command)
    member = await db.fetch_one("SELECT * FROM swe_cron_managed_batch_members")
    assert member["business_attempt"] == 2
    assert (await preview_skip_remaining(db, caller, batch))["skippable"] == 0
    execution = member["current_execution_id"]
    await db.execute(
        "UPDATE swe_cron_execution_runs SET not_before_at=%s WHERE execution_id=%s",
        (
            datetime.now(timezone.utc).replace(tzinfo=None)
            - timedelta(minutes=1),
            execution,
        ),
    )
    client = SweClient(db)
    dispatcher = ExecutionDispatcher(db, client)
    assert (await dispatcher.dispatch_registered(execution))[
        "status"
    ] == "queued"
    assert not client.calls
    assert await ManagedWorkQuery(db, 32).rows(running=False) == []
    await set_batch_paused(db, caller, batch, False)
    assert await ExecutionSettlement(db).tick_counts() == (0, 0)
    assert (await dispatcher.dispatch_registered(execution))[
        "status"
    ] == "accepted"
    assert client.calls == [execution]


@pytest.mark.asyncio
@pytest.mark.parametrize("ordinary_origin", [False, True])
async def test_pause_holds_queued_dispatch_until_resume(
    callback_setup,
    ordinary_origin,
):
    db = callback_setup[0]
    caller, batch = await failed_batch(callback_setup)
    service = BatchRetryService(db)
    result = await service.retry(
        caller,
        batch,
        retry_body(await service.preview(caller, batch)),
    )
    execution = result["results"][0]["execution_id"]
    if ordinary_origin:
        import json

        row = await db.fetch_one(
            "SELECT dispatch_meta_json FROM swe_cron_execution_runs WHERE execution_id=%s",
            (execution,),
        )
        meta = json.loads(row["dispatch_meta_json"])
        meta.pop("batch_id", None)
        await db.execute(
            "UPDATE swe_cron_execution_runs SET kind='ordinary',dispatch_meta_json=%s WHERE execution_id=%s",
            (json.dumps(meta), execution),
        )
    client = SweClient(db)
    dispatcher = ExecutionDispatcher(db, client)
    await set_batch_paused(db, caller, batch, True)
    assert (await dispatcher.dispatch_registered(execution))[
        "status"
    ] == "queued"
    assert not client.calls
    assert await ManagedWorkQuery(db, 32).rows(running=False) == []
    await set_batch_paused(db, caller, batch, False)
    assert (await dispatcher.dispatch_registered(execution))[
        "status"
    ] == "accepted"
    assert client.calls == [execution]
    await set_batch_paused(db, caller, batch, True)
    assert (
        await db.fetch_one(
            "SELECT status FROM swe_cron_execution_runs WHERE execution_id=%s",
            (execution,),
        )
    )["status"] == "accepted"


async def _check_paused_pool_idle_reset(feedback, now):
    from scheduler.app.services.cron.scheduling_service import (
        CronSchedulingService,
    )
    from tests.unit.scheduler.test_cron_scheduling_service import (
        _DispatchStore,
    )

    store = _DispatchStore([])
    store.worker_scopes = []
    store.latest_capacity = None
    store.scope_lease_allowed = False
    controller = CronSchedulingService(dispatch_store=store)
    controller.bind_managed_feedback(feedback)
    assert not await controller.adjust_worker_capacity_if_due(now_utc=now)
    assert len(store.scope_leases) == 1
    store.scope_leases.clear()
    store.scope_lease_allowed = True
    assert not await controller.adjust_worker_capacity_if_due(now_utc=now)
    assert not await controller.adjust_worker_capacity_if_due(
        now_utc=now + timedelta(minutes=1),
    )
    assert len(store.scope_leases) == 1
    assert not await controller.adjust_worker_capacity_if_due(
        now_utc=now + timedelta(minutes=5),
    )
    assert store.capacity == []
    assert len(store.scope_leases) == 2
    store.latest_capacity = {
        "created_at": now - timedelta(hours=3),
        "effective_workers": 2,
    }
    assert await controller.adjust_worker_capacity_if_due(
        now_utc=now + timedelta(minutes=10),
    )
    assert store.capacity[-1]["decision_reason"] == "idle_reset"
    return controller, store


@pytest.mark.asyncio
async def test_paused_batch_counts_only_inflight_runs_in_worker_feedback(
    callback_setup,
):
    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )
    from scheduler.app.services.cron.managed.scheduling import (
        ManagedSchedulingService,
    )

    db = callback_setup[0]
    caller, batch = await failed_batch(callback_setup)
    retry = BatchRetryService(db)
    result = await retry.retry(
        caller,
        batch,
        retry_body(await retry.preview(caller, batch)),
    )
    execution = result["results"][0]["execution_id"]
    await db.execute(
        "UPDATE swe_cron_execution_runs SET not_before_at=NULL, "
        "spec_json=JSON_SET(spec_json,'$.task_type','agent') "
        "WHERE execution_id=%s",
        (execution,),
    )
    scope = await db.fetch_one(
        "SELECT source_id,provider_id,model_id FROM swe_cron_execution_runs "
        "WHERE execution_id=%s",
        (execution,),
    )
    now = datetime(2026, 10, 19, 1, tzinfo=timezone.utc)
    window = {
        "since": now - timedelta(minutes=5),
        "now_utc": now,
        "scope": scope,
    }
    feedback = ManagedCapacityFeedback(db)
    await db.execute("UPDATE swe_cron_jobs_v2 SET task_type='agent'")
    await set_batch_paused(db, caller, batch, True)
    candidate = {**scope, "pending_only": 1}
    assert await feedback.scopes(now_utc=now) == [candidate]
    assert not await feedback.has_unpaused_pending(scope=scope, now_utc=now)
    assert (await feedback.summarize(**window))["pending_count"] == 0
    controller, store = await _check_paused_pool_idle_reset(feedback, now)

    created = await create_source(callback_setup, "batch_enabled")
    command = body(db, created, kind="batch", trigger="other-batch")
    command["scheduled_fire_at"] = "2026-10-19T09:00:00+08:00"
    other = await ManagedSchedulingService(db, clock=lambda: now).accept(
        caller,
        command,
        "batch",
    )
    assert other.get("batch_id"), other
    await db.execute("UPDATE swe_cron_jobs_v2 SET task_type='agent'")
    await db.execute(
        "UPDATE swe_cron_execution_runs SET spec_json=JSON_SET(spec_json,'$.task_type','agent') "
        "WHERE execution_id IN (SELECT current_execution_id "
        "FROM swe_cron_managed_batch_members WHERE batch_id=%s)",
        (other["batch_id"],),
    )
    assert await feedback.scopes(now_utc=now) == [candidate]
    assert await feedback.has_unpaused_pending(scope=scope, now_utc=now)
    assert (await feedback.summarize(**window))["pending_count"] == 1

    await set_batch_paused(db, caller, batch, False)
    assert (await feedback.summarize(**window))["pending_count"] == 2

    await db.execute(
        "UPDATE swe_cron_execution_runs SET status='accepted' WHERE execution_id=%s",
        (execution,),
    )
    await set_batch_paused(db, caller, batch, True)
    await set_batch_paused(db, caller, other["batch_id"], True)
    assert await feedback.scopes(now_utc=now) == [scope]
    # 发现已占用容量的执行后，不等暂停池的下一个复查周期。
    store.latest_capacity = None
    assert await controller.adjust_worker_capacity_if_due(
        now_utc=now + timedelta(minutes=11),
    )
    assert store.capacity[-1]["running_count"] == 1
    summary = await feedback.summarize(**window)
    assert summary["pending_count"] == 0
    assert summary["running_count"] == 1


@pytest.mark.asyncio
async def test_paused_queue_uses_no_worker_and_inflight_releases_after_settlement(
    callback_setup,
):
    from scheduler.app.services.cron.capacity_claim import _managed_occupants
    from scheduler.app.services.cron.managed.capacity import TransactionCursor
    from scheduler.app.services.cron.managed.settlement import (
        ExecutionSettlement,
    )
    from swe.app.crons.managed_results import ExecutionWriter, ExecutionOutcome

    db = callback_setup[0]
    caller, batch = await failed_batch(callback_setup)
    service = BatchRetryService(db)
    result = await service.retry(
        caller,
        batch,
        retry_body(await service.preview(caller, batch)),
    )
    execution = result["results"][0]["execution_id"]
    await db.execute(
        "UPDATE swe_cron_execution_runs SET spec_json=JSON_SET(spec_json,'$.task_type','agent') "
        "WHERE execution_id=%s",
        (execution,),
    )
    run = await db.fetch_one(
        "SELECT * FROM swe_cron_execution_runs WHERE execution_id=%s",
        (execution,),
    )
    scope = tuple(
        run[name] for name in ("source_id", "provider_id", "model_id")
    )
    cursor = TransactionCursor(db)
    await set_batch_paused(db, caller, batch, True)
    assert await _managed_occupants(cursor, scope) == 0
    await set_batch_paused(db, caller, batch, False)
    await ExecutionDispatcher(db, SweClient(db)).dispatch_registered(execution)
    await set_batch_paused(db, caller, batch, True)
    assert await _managed_occupants(cursor, scope) == 1
    writer = ExecutionWriter(db)
    key = tuple(
        run[name] for name in ("tenant_id", "source_id", "agent_id", "job_id")
    )
    assert await writer.start(execution, key, "pause-test-owner")
    await writer.complete(
        execution,
        key,
        "pause-test-owner",
        ExecutionOutcome("success"),
    )
    assert await _managed_occupants(cursor, scope) == 1
    await db.execute(
        "UPDATE swe_cron_executions SET async_status='success' "
        "WHERE id=(SELECT history_execution_id FROM swe_cron_execution_runs "
        "WHERE execution_id=%s)",
        (execution,),
    )
    await ExecutionSettlement(db).tick()
    assert await _managed_occupants(cursor, scope) == 0


@pytest.mark.asyncio
async def test_pause_is_source_and_role_scoped_and_visible_on_board(
    callback_setup,
):
    from monitor.app.services.cron.managed_board import ManagedBoardQuery
    from monitor.app.models.managed_board import BoardDetailQuery

    db = callback_setup[0]
    caller, batch = await failed_batch(callback_setup)
    with pytest.raises(PermissionError):
        await set_batch_paused(
            db,
            replace(caller, is_manager=False),
            batch,
            True,
        )
    with pytest.raises(LookupError):
        await set_batch_paused(
            db,
            replace(caller, source_id="other"),
            batch,
            True,
        )
    await set_batch_paused(db, caller, batch, True)
    listing = await ManagedBoardQuery(db).batches(caller.source_id)
    detail = await ManagedBoardQuery(db).detail(
        caller.source_id,
        batch,
        BoardDetailQuery(),
    )
    assert listing["items"][0]["batch_paused"]
    assert detail["batch"]["batch_paused"]
    assert detail["batch"]["status"] == "failed"


@pytest.mark.asyncio
async def test_pause_api_requires_manager_source_and_boolean_body(
    callback_setup,
):
    from fastapi import FastAPI
    from httpx import AsyncClient, ASGITransport
    from scheduler.app.routers import managed_batch_operations as api

    db = callback_setup[0]
    caller, batch = await failed_batch(callback_setup)
    app = FastAPI()
    app.include_router(api.router, prefix="/api")
    app.dependency_overrides[api.management_database] = lambda: db
    headers = {
        "X-User-Id": caller.actor_id,
        "X-Source-Id": caller.source_id,
        "X-User-Role": "manager",
    }
    path = f"/api/scheduler/cron/managed-dispatch/batches/{batch}/pause"
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        for value in [True, False]:
            result = await client.put(
                path,
                headers=headers,
                json={"paused": value},
            )
            assert result.status_code == 200
            assert result.json()["batch_paused"] is value
        assert (
            await client.put(path, headers=headers, json={"paused": "false"})
        ).status_code == 422
        assert (
            await client.put(
                path,
                headers=headers,
                json={"paused": True, "source_id": "other"},
            )
        ).status_code == 422
        assert (
            await client.put(
                path,
                headers={**headers, "X-User-Role": "user"},
                json={"paused": True},
            )
        ).status_code == 403
        assert (
            await client.put(
                path,
                headers={**headers, "X-Source-Id": "other"},
                json={"paused": True},
            )
        ).status_code == 404


async def paused_first_attempt(setup):
    from scheduler.app.services.cron.managed.scheduling import (
        ManagedSchedulingService,
    )

    db, caller, _ = setup
    created = await create_source(setup, "batch_enabled")
    response = await ManagedSchedulingService(
        db,
        clock=lambda: datetime(2026, 10, 16, 1, tzinfo=timezone.utc),
    ).accept(caller, body(db, created, kind="batch"), "batch")
    caller = replace(caller, is_manager=True)
    batch = response["batch_id"]
    await set_batch_paused(db, caller, batch, True)
    return db, caller, batch


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "protected",
    ["running", "retry", "attempted", "shared"],
)
async def test_skip_only_untouched_members(
    callback_setup,
    monkeypatch,
    protected,
):
    from tests.unit.scheduler.test_managed_batch_priority import batch
    from tests.unit.scheduler.test_managed_cron_executions import (
        stub_execution_models,
    )

    stub_execution_models(monkeypatch)
    db, caller, _ = callback_setup
    caller = replace(caller, is_manager=True)
    first, *others = await batch(callback_setup, "A", 0)
    member = await db.fetch_one(
        "SELECT * FROM swe_cron_managed_batch_members WHERE current_execution_id=%s",
        (first,),
    )
    batch_id = member["batch_id"]
    if protected == "shared":
        second = await batch(callback_setup, "B", 1)
        await db.execute(
            "UPDATE swe_cron_managed_batch_members SET current_execution_id=%s "
            "WHERE current_execution_id=%s",
            (first, second[0]),
        )
    elif protected == "retry":
        await db.execute(
            "UPDATE swe_cron_managed_batch_members SET business_attempt=2 "
            "WHERE current_execution_id=%s",
            (first,),
        )
    else:
        await db.execute(
            "UPDATE swe_cron_execution_runs SET status=%s,dispatch_attempt=1 "
            "WHERE execution_id=%s",
            ("running" if protected == "running" else "queued", first),
        )
    await set_batch_paused(db, caller, batch_id, True)
    lookup = "SELECT * FROM swe_cron_execution_runs WHERE execution_id=%s"
    before = await db.fetch_one(lookup, (first,))
    preview = await preview_skip_remaining(db, caller, batch_id)
    assert preview["skippable"] == len(others) > 0
    await skip_remaining(db, caller, batch_id, len(others))
    assert await db.fetch_one(lookup, (first,)) == before
    skipped = await db.fetch_all(
        "SELECT execution_id FROM swe_cron_execution_runs WHERE status='skipped'",
    )
    assert {row["execution_id"] for row in skipped} == set(others)


@pytest.mark.asyncio
async def test_skip_remaining_api_atomic_and_scoped(callback_setup):
    from fastapi import FastAPI
    from httpx import AsyncClient, ASGITransport
    from scheduler.app.routers import managed_batch_operations as api

    db, caller, batch = await paused_first_attempt(callback_setup)
    app = FastAPI()
    app.include_router(api.router, prefix="/api")
    app.dependency_overrides[api.management_database] = lambda: db
    headers = {
        "X-User-Id": caller.actor_id,
        "X-Source-Id": caller.source_id,
        "X-User-Role": "manager",
    }
    path = (
        f"/api/scheduler/cron/managed-dispatch/batches/{batch}/skip-remaining"
    )
    command = {"expected_count": 1}
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers=headers,
    ) as client:
        for override, code in [
            ({"X-User-Role": "user"}, 403),
            ({"X-Source-Id": "other"}, 404),
        ]:
            preview = await client.get(path, headers=override)
            result = await client.post(path, headers=override, json=command)
            assert preview.status_code == result.status_code == code
        for invalid in (0, True, -1):
            result = await client.post(path, json={"expected_count": invalid})
            assert result.status_code == 422
        assert (await client.get(path)).json()["skippable"] == 1
        stale = await client.post(path, json={"expected_count": 2})
        assert stale.status_code == 409
        assert (await client.get(path)).json()["skippable"] == 1
        result = await client.post(path, json=command)
        assert result.json() == {
            "batch_id": batch,
            "skipped": 1,
            "batch_paused": False,
        }
        assert (await client.post(path, json=command)).status_code == 409
    run = await db.fetch_one("SELECT * FROM swe_cron_execution_runs")
    assert run["status"] == "skipped" and run["finished_at"]
    assert run["error_code"] == "cron_batch_manually_skipped"
    assert (
        await ManagedWorkQuery(db, 32).rows(running=False, direct=True) == []
    )
    assert await ExecutionSettlement(db).tick_counts() == (1, 0)
