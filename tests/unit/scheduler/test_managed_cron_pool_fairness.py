# -*- coding: utf-8 -*-
"""一个热模型池或同任务并发限制不能挡住后面的可运行工作。"""

import asyncio
import importlib
import logging
from datetime import datetime, timedelta, timezone

import pytest

from tests.unit.scheduler.test_managed_cron_capacity import configure_pool
from tests.unit.scheduler.test_managed_cron_capacity_dispatch import (
    RuntimePolicy,
    ranked_batch_request,
    run_for,
)
from tests.unit.scheduler.test_managed_cron_dispatch_state import mode_setup
from tests.unit.scheduler.test_managed_cron_dispatcher import SweClient


def worker(setup, monkeypatch, *, limit=1, **options):
    from scheduler.app.services.cron import capacity_claim
    from scheduler.app.services.cron.managed.capacity import (
        ManagedCapacityGate,
    )
    from scheduler.app.services.cron.managed.operations import utc_now
    from scheduler.app.services.cron.managed.recovery import (
        ManagedRecoveryWorker,
    )

    db, _, management = setup
    configure_pool(db, utc_now() + timedelta(hours=8))
    monkeypatch.setattr(capacity_claim, "MANAGED_CAPACITY_ACCOUNTING", True)
    client = SweClient(db)
    return (
        ManagedRecoveryWorker(
            db,
            management.resources,
            management.platform,
            client,
            capacity=ManagedCapacityGate(RuntimePolicy()),
            limit=limit,
            **options,
        ),
        client,
    )


@pytest.mark.asyncio
async def test_refill_crosses_page_limit_and_stops_when_pool_is_full(
    mode_setup,
    monkeypatch,
    caplog,
):
    from scheduler.app.services.cron.managed import recovery

    monkeypatch.setattr(recovery, "monotonic", lambda: 0)
    rows = [await run_for(mode_setup, index) for index in range(4)]
    runtime, client = worker(mode_setup, monkeypatch)
    attempted = []
    dispatch = runtime.dispatcher.dispatch_registered

    async def tracked(execution_id, **options):
        attempted.append(execution_id)
        return await dispatch(execution_id, **options)

    monkeypatch.setattr(runtime.dispatcher, "dispatch_registered", tracked)
    # 提前完成 SWE 的日志初始化，再设置捕获级别。
    importlib.import_module("swe.app.crons.managed_results")
    for name in (
        recovery.__name__,
        "scheduler.app.services.cron.managed.dispatcher",
    ):
        caplog.set_level(logging.INFO, logger=name)
    await runtime._dispatch()

    assert client.calls == [row["execution_id"] for row in rows[:2]]
    assert attempted == [row["execution_id"] for row in rows[:2]]
    messages = [record.getMessage() for record in caplog.records]
    summary = next(
        message for message in messages if "phase=pool_end" in message
    )
    assert "claimed=2" in summary
    assert "pages=2" in summary
    assert "result=pool_full" in summary
    assert "budget_reached=False" in summary
    scan_id = summary.split("scan_id=", 1)[1].split()[0]
    pages = [
        message for message in messages if "phase=candidate_page" in message
    ]
    assert len(pages) == 2
    assert all(
        "query_ms=" in page
        and "claim_ms=" in page
        and f"scan_id={scan_id}" in page
        for page in pages
    )
    assert any(
        "phase=capacity" in message and "result=ready" in message
        for message in messages
    )
    assert any(
        "phase=parent_quota" in message and "elapsed_ms=" in message
        for message in messages
    )
    assert (
        sum(
            "http_confirmed=True" in message and "reconcile_ms=" in message
            for message in messages
        )
        == 2
    )
    sweep_end = next(
        message for message in messages if "phase=sweep_end" in message
    )
    assert f"scan_id={scan_id}" in sweep_end
    assert "claimed=2" in sweep_end


@pytest.mark.asyncio
async def test_scan_counts_only_claims_that_submit_delivery(
    mode_setup,
    monkeypatch,
    caplog,
):
    from scheduler.app.services.cron.managed import recovery

    first, second = [await run_for(mode_setup, index) for index in range(2)]
    runtime, client = worker(mode_setup, monkeypatch)
    dispatch = runtime.dispatcher.dispatch_registered

    async def skip_first(execution_id, **options):
        if execution_id == first["execution_id"]:
            return first
        return await dispatch(execution_id, **options)

    monkeypatch.setattr(runtime.dispatcher, "dispatch_registered", skip_first)
    caplog.set_level(logging.INFO, logger=recovery.__name__)

    assert await runtime._dispatch() == 2
    assert client.calls == [second["execution_id"]]
    summary = next(
        record.getMessage()
        for record in caplog.records
        if "phase=pool_end" in record.getMessage()
    )
    assert "checked=2" in summary
    assert "claimed=1" in summary


@pytest.mark.asyncio
async def test_refill_does_not_wait_for_swe_before_claiming_next_slot(
    mode_setup,
    monkeypatch,
):
    from scheduler.app.services.cron.managed import recovery

    monkeypatch.setattr(recovery, "monotonic", lambda: 0)
    db, _, _ = mode_setup
    rows = [await run_for(mode_setup, index) for index in range(3)]
    runtime, client = worker(mode_setup, monkeypatch)
    both_started = asyncio.Event()
    allow_accept = asyncio.Event()
    started = []
    execute = client.execute

    async def delayed_accept(row, caller):
        started.append(row["execution_id"])
        if len(started) == 2:
            both_started.set()
        await allow_accept.wait()
        return await execute(row, caller)

    monkeypatch.setattr(client, "execute", delayed_accept)
    sweep = asyncio.create_task(runtime._dispatch())
    try:
        await asyncio.wait_for(both_started.wait(), timeout=1)
        states = dict(
            db.conn.execute(
                "SELECT execution_id,status FROM swe_cron_execution_runs",
            ),
        )
        assert [states[row["execution_id"]] for row in rows] == [
            "dispatching",
            "dispatching",
            "queued",
        ]
    finally:
        allow_accept.set()
        await sweep
    assert started == [row["execution_id"] for row in rows[:2]]


@pytest.mark.asyncio
async def test_next_sweep_refills_while_a_swe_delivery_is_pending(
    mode_setup,
    monkeypatch,
):
    db, _, _ = mode_setup
    first, second, third = [
        (await run_for(mode_setup, index))["execution_id"]
        for index in range(3)
    ]
    runtime, client = worker(mode_setup, monkeypatch)
    release, slow_finished, third_accepted, stop = (
        asyncio.Event() for _ in range(4)
    )
    started = []
    execute = client.execute

    async def execute_with_slow_receipt(row, caller):
        execution_id = row["execution_id"]
        started.append(execution_id)
        if execution_id == first:
            try:
                await release.wait()
            finally:
                slow_finished.set()
        result = await execute(row, caller)
        if execution_id == second:
            db.conn.execute(
                "UPDATE swe_cron_execution_runs "
                "SET status='success',settled_status='success' WHERE execution_id=?",
                (second,),
            )
            db.conn.execute(
                "UPDATE swe_cron_execution_runs SET dispatch_lease_until=? "
                "WHERE execution_id=?",
                ("2000-01-01 00:00:00", first),
            )
        if execution_id == third:
            third_accepted.set()
        return result

    monkeypatch.setattr(client, "execute", execute_with_slow_receipt)
    task = asyncio.create_task(
        runtime.run_loop(stop_event=stop, interval_seconds=0.01),
    )
    try:
        await asyncio.wait_for(third_accepted.wait(), timeout=2)
        assert started == [first, second, third]
        assert not slow_finished.is_set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert slow_finished.is_set()
        current = db.conn.execute(
            "SELECT status,dispatch_owner FROM swe_cron_execution_runs "
            "WHERE execution_id=?",
            (first,),
        ).fetchone()
        assert current["status"] == "dispatching"
        assert current["dispatch_owner"]
    finally:
        release.set()
        stop.set()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelled_sweep_cancels_delivery_and_keeps_claim_for_recovery(
    mode_setup,
    monkeypatch,
):
    db, _, _ = mode_setup
    row = await run_for(mode_setup, 1)
    runtime, client = worker(mode_setup, monkeypatch)
    started = asyncio.Event()
    finished = asyncio.Event()
    allow_accept = asyncio.Event()
    fetch_rows = runtime.work.rows

    async def wait_on_next_page(*, running, **filters):
        if filters["attempted"]:
            await allow_accept.wait()
        return await fetch_rows(running=running, **filters)

    async def delayed_accept(_row, _caller):
        started.set()
        try:
            await allow_accept.wait()
        finally:
            finished.set()

    monkeypatch.setattr(runtime.work, "rows", wait_on_next_page)
    monkeypatch.setattr(client, "execute", delayed_accept)
    sweep = asyncio.create_task(runtime._dispatch())
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        sweep.cancel()
        with pytest.raises(asyncio.CancelledError):
            await sweep
        assert finished.is_set()
        current = db.conn.execute(
            "SELECT status,dispatch_lease_until FROM swe_cron_execution_runs "
            "WHERE execution_id=?",
            (row["execution_id"],),
        ).fetchone()
        assert current["status"] == "dispatching"
        assert current["dispatch_lease_until"] is not None
    finally:
        allow_accept.set()
        await asyncio.gather(sweep, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("options", "duration", "first_wave"),
    [({}, 3, 2), ({"dispatch_budget_seconds": 1}, 1, 1)],
)
async def test_refill_stops_starting_dispatches_when_budget_expires(
    mode_setup,
    monkeypatch,
    options,
    duration,
    first_wave,
    caplog,
):
    from scheduler.app.services.cron.managed import recovery

    rows = [await run_for(mode_setup, index) for index in range(3)]
    runtime, client = worker(mode_setup, monkeypatch, limit=3, **options)
    elapsed = 0
    claim = runtime.dispatcher._claim

    async def slow_claim(*args, **kwargs):
        nonlocal elapsed
        result = await claim(*args, **kwargs)
        elapsed += duration
        return result

    monkeypatch.setattr(recovery, "monotonic", lambda: elapsed)
    monkeypatch.setattr(runtime.dispatcher, "_claim", slow_claim)
    caplog.set_level(logging.INFO, logger=recovery.__name__)
    await runtime._dispatch()
    assert client.calls == [row["execution_id"] for row in rows[:first_wave]]
    summary = next(
        record.getMessage()
        for record in caplog.records
        if "phase=pool_end" in record.getMessage()
    )
    assert f"claimed={first_wave}" in summary
    assert f"scan_ms={duration * first_wave * 1000}" in summary
    assert f"over_budget_ms={1000 if duration == 3 else 0}" in summary
    assert "budget_reached=True" in summary

    await runtime._dispatch()
    assert client.calls == [row["execution_id"] for row in rows[:2]]


@pytest.mark.asyncio
async def test_full_hot_pool_does_not_starve_later_model_pool(
    mode_setup,
    monkeypatch,
):
    from scheduler.app.services.cron.managed.executions import ExecutionStore
    from scheduler.app.services.cron.managed.operations import utc_now
    from tests.unit.scheduler.test_managed_cron_management import (
        create_payload,
    )

    db, caller, management = mode_setup
    first = await run_for(mode_setup, 1)
    created = await management.create(
        caller,
        create_payload(
            "other-model",
            model_slot={"provider_id": "z-provider", "model": "z-model"},
        ),
    )
    second, _ = await ExecutionStore(db).enqueue(
        caller,
        created["job_id"],
        ranked_batch_request("other-model-claim", datetime.now(timezone.utc)),
    )
    runtime, client = worker(mode_setup, monkeypatch)
    busy = [await run_for(mode_setup, index) for index in (3, 4)]
    db.conn.executemany(
        "UPDATE swe_cron_execution_runs SET status='running' WHERE execution_id=?",
        [(row["execution_id"],) for row in busy],
    )
    db.conn.execute(
        "INSERT INTO swe_cron_dispatch_scope_leases VALUES ('bank','z-provider','z-model','worker',?)",
        ((utc_now() + timedelta(hours=8, minutes=5)).isoformat(" "),),
    )
    db.conn.execute(
        "INSERT INTO swe_cron_dispatch_worker_capacity VALUES (2,'bank','z-provider','z-model','default',2,?)",
        (utc_now().isoformat(" "),),
    )
    await runtime._dispatch()
    await runtime._dispatch()
    assert second["execution_id"] in client.calls
    assert first["execution_id"] not in client.calls


@pytest.mark.asyncio
async def test_concurrency_blocked_head_does_not_hide_other_task_in_same_pool(
    mode_setup,
    monkeypatch,
):
    from scheduler.app.services.cron.managed.executions import ExecutionStore
    from scheduler.app.services.cron.managed.operations import utc_now
    from swe.app.crons.managed_results import ExecutionWriter

    db, caller, _ = mode_setup
    busy = await run_for(mode_setup, 1)
    await ExecutionWriter(db).accept(
        busy["execution_id"],
        caller.job_key(busy["job_id"]),
    )
    db.conn.execute(
        "UPDATE swe_cron_execution_runs SET dispatch_lease_until=?",
        ((utc_now() + timedelta(minutes=5)).isoformat(" "),),
    )
    await ExecutionStore(db).enqueue(
        caller,
        busy["job_id"],
        ranked_batch_request(
            "next-period",
            utc_now().replace(tzinfo=timezone.utc),
        ),
    )
    other = await run_for(mode_setup, 2)
    runtime, client = worker(mode_setup, monkeypatch)
    await runtime._dispatch()
    assert client.calls == [other["execution_id"]]


@pytest.mark.asyncio
async def test_one_wave_resolves_model_policy_once_per_scope(
    mode_setup,
    monkeypatch,
):
    for index in range(3):
        await run_for(mode_setup, index)
    runtime, _ = worker(mode_setup, monkeypatch, limit=3)
    calls = []
    policy = runtime.dispatcher.capacity.runtime
    resolve = policy._resolve_worker_strategy

    async def counted(scope, now):
        calls.append(scope.model_dump())
        return await resolve(scope, now)

    monkeypatch.setattr(policy, "_resolve_worker_strategy", counted)
    await runtime._dispatch()
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_full_pool_keeps_redelivery_and_invalidated_work_reachable(
    mode_setup,
    monkeypatch,
):
    from scheduler.app.services.cron.managed.operations import utc_now
    from swe.app.crons.managed_results import ExecutionWriter

    db, caller, _ = mode_setup
    queued = await run_for(mode_setup, 1)
    row = await run_for(mode_setup, 2)
    invalidated = await run_for(mode_setup, 3)
    await ExecutionWriter(db).accept(
        row["execution_id"],
        caller.job_key(row["job_id"]),
    )
    runtime, client = worker(mode_setup, monkeypatch)
    db.conn.execute(
        "UPDATE swe_cron_dispatch_worker_capacity SET effective_workers=1",
    )
    db.conn.execute(
        "UPDATE swe_cron_jobs_v2 SET enabled=0 WHERE job_id=?",
        (invalidated["job_id"],),
    )
    await runtime._dispatch()
    assert client.calls == []
    result = await runtime.tick()
    assert result["model_redelivery"] == 1
    assert result["model_invalidation"] == 1
    assert set(client.calls) == {
        row["execution_id"],
        invalidated["execution_id"],
    }
    current = await db.fetch_one(
        "SELECT status FROM swe_cron_execution_runs WHERE execution_id=%s",
        (queued["execution_id"],),
    )
    assert current["status"] == "queued"


@pytest.mark.asyncio
async def test_wave_permit_cannot_be_reused_for_another_model_scope(
    mode_setup,
    monkeypatch,
):
    from dataclasses import replace

    row = await run_for(mode_setup, 1)
    runtime, client = worker(mode_setup, monkeypatch)
    permit = await runtime.dispatcher.capacity.prepare(row)
    with pytest.raises(ValueError, match="scope_conflict"):
        await runtime.dispatcher.dispatch_registered(
            row["execution_id"],
            capacity_permit=replace(permit, scope=("bank", "other", "other")),
        )
    assert not client.calls


@pytest.mark.asyncio
async def test_invalid_policy_in_one_scope_does_not_abort_other_scopes(
    mode_setup,
    monkeypatch,
):
    from scheduler.app.services.cron.managed.executions import ExecutionStore
    from scheduler.app.services.cron.managed.operations import utc_now
    from tests.unit.scheduler.test_managed_cron_management import (
        create_payload,
    )

    db, caller, management = mode_setup
    await run_for(mode_setup, 1)
    created = await management.create(
        caller,
        create_payload(
            "healthy-model",
            model_slot={"provider_id": "z-provider", "model": "z-model"},
        ),
    )
    healthy, _ = await ExecutionStore(db).enqueue(
        caller,
        created["job_id"],
        ranked_batch_request("healthy-claim", datetime.now(timezone.utc)),
    )
    runtime, client = worker(mode_setup, monkeypatch, limit=2)
    db.conn.execute(
        "INSERT INTO swe_cron_dispatch_scope_leases VALUES ('bank','z-provider','z-model','worker',?)",
        ((utc_now() + timedelta(hours=8, minutes=5)).isoformat(" "),),
    )
    db.conn.execute(
        "INSERT INTO swe_cron_dispatch_worker_capacity VALUES (2,'bank','z-provider','z-model','default',2,?)",
        (utc_now().isoformat(" "),),
    )
    policy = runtime.dispatcher.capacity.runtime
    resolve = policy._resolve_worker_strategy

    async def invalid_first(scope, now):
        if scope.provider_id == "tenant-provider":
            raise ValueError("invalid policy")
        return await resolve(scope, now)

    monkeypatch.setattr(policy, "_resolve_worker_strategy", invalid_first)
    await runtime._dispatch()
    assert client.calls == [healthy["execution_id"]]
