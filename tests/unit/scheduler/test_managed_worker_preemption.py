# -*- coding: utf-8 -*-
"""A worker preemption request wins newly available slots without taking in-flight slots."""

from datetime import timedelta

import pytest

from tests.unit.scheduler.test_managed_batch_follow_level import (
    database,
    manager,
    seed_batch,
)
from tests.unit.scheduler.test_managed_cron_capacity import (
    Cursor,
    configure_pool,
)
from tests.unit.scheduler.test_managed_cron_capacity_dispatch import dispatcher


@pytest.mark.asyncio
async def test_preempted_batch_wins_new_slots_and_yields_during_backoff(
    database, monkeypatch
):
    from scheduler.app.services.cron import capacity_claim
    from scheduler.app.services.cron.managed.batch_worker_preemption import (
        preempt_workers,
    )
    from scheduler.app.services.cron.managed.operations import utc_now
    from scheduler.app.services.cron.managed.work_query import ManagedWorkQuery

    db = database
    _, ordinary = seed_batch(db, "other", 5)
    priority_parent, priority = seed_batch(db, "priority", 0)
    db.conn.execute(
        "ALTER TABLE swe_cron_execution_runs ADD COLUMN version INTEGER DEFAULT 1"
    )
    db.conn.execute(
        "ALTER TABLE swe_cron_execution_runs ADD COLUMN actor_id TEXT DEFAULT 'alice'"
    )
    caller = manager()
    db.conn.execute(
        "UPDATE swe_cron_execution_runs SET provider_id='tenant-provider',model_id='tenant-model'"
    )
    db.conn.execute(
        "UPDATE swe_cron_execution_runs SET dispatch_lane='urgent' WHERE execution_id=?",
        (ordinary[0],),
    )
    now = utc_now()
    service = dispatcher(db, [now], monkeypatch)
    monkeypatch.setattr(capacity_claim, "MANAGED_PRIORITY_ENABLED", True)
    scope = {
        "source_id": "bank",
        "provider_id": "tenant-provider",
        "model_id": "tenant-model",
    }
    locks = []
    fetch_all = db.fetch_all

    async def capture_locks(query, params=None):
        if "FOR UPDATE" in query:
            locks.append((query, params))
        return await fetch_all(query, params)

    monkeypatch.setattr(db, "fetch_all", capture_locks)
    result = await preempt_workers(db, caller, "priority")
    assert "swe_cron_dispatch_scope_leases" in locks[0][0]
    assert locks[0][1] == (caller.source_id,)
    assert "swe_cron_jobs_v2" in locks[1][0]
    assert result == await preempt_workers(db, caller, "priority")
    with pytest.raises(LookupError):
        await preempt_workers(db, manager(source="other"), "priority")
    event = await db.fetch_one(
        "SELECT COUNT(*) AS count FROM swe_cron_managed_dispatch_events WHERE event_type='batch_worker_preemption'"
    )
    assert event["count"] == 1
    rows = await ManagedWorkQuery(db, 1).rows(
        running=False,
        scope=scope,
        full_parents={("alice", "bank", "default", priority_parent)},
    )
    assert [row["execution_id"] for row in rows] == priority
    normal_run = await db.fetch_one(
        "SELECT * FROM swe_cron_execution_runs WHERE execution_id=%s",
        (ordinary[0],),
    )
    priority_run = await db.fetch_one(
        "SELECT * FROM swe_cron_execution_runs WHERE execution_id=%s",
        (priority[0],),
    )
    assert await service._claim(normal_run, True) is None
    assert (await service._claim(priority_run, True))[
        "status"
    ] == "dispatching"
    assert (await service._claim(normal_run, True))["status"] == "dispatching"
    db.conn.execute(
        "UPDATE swe_cron_execution_runs SET status='queued',dispatch_lease_until=NULL,not_before_at=? WHERE execution_id=?",
        ((now + timedelta(minutes=1)).isoformat(" "), priority[0]),
    )
    rows = await ManagedWorkQuery(db, 2).rows(running=False, scope=scope)
    assert priority[0] not in [row["execution_id"] for row in rows]


@pytest.mark.asyncio
async def test_preemption_reserves_legacy_slot_only_while_ready(
    database, monkeypatch
):
    from scheduler.app.services.cron import capacity_claim
    from scheduler.app.services.cron.managed.batch_worker_preemption import (
        preempt_workers,
    )
    from scheduler.app.services.cron.managed.operations import utc_now

    db = database
    seed_batch(db, "priority", 0)
    now = utc_now()
    scope = ("bank", "tenant-provider", "tenant-model")
    db.conn.execute(
        "UPDATE swe_cron_execution_runs SET provider_id=?,model_id=?",
        scope[1:],
    )
    configure_pool(db, now + timedelta(hours=8))
    monkeypatch.setattr(capacity_claim, "MANAGED_CAPACITY_ACCOUNTING", True)
    monkeypatch.setattr(capacity_claim, "MANAGED_PRIORITY_ENABLED", True)
    await preempt_workers(db, manager(), "priority")
    policy = {
        "strategy_id": "default",
        "effective_workers": 2,
        "min_workers": 1,
        "max_workers": 2,
    }
    assert (
        await capacity_claim.legacy_available_capacity(
            Cursor(db), scope, "worker", now + timedelta(hours=8), policy
        )
        == 0
    )
    db.conn.execute(
        "UPDATE swe_cron_managed_trigger_receipts SET batch_paused=1"
    )
    assert (
        await capacity_claim.legacy_available_capacity(
            Cursor(db), scope, "worker", now + timedelta(hours=8), policy
        )
        == 2
    )
