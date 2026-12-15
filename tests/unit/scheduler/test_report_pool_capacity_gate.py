# -*- coding: utf-8 -*-
import pytest


class FakeTx:
    def __init__(self):
        self.queries = []

    async def fetch_all(self, query, params):
        self.queries.append((query, params))
        return [{"occupied": 2}]


@pytest.mark.asyncio
async def test_report_pool_occupants_reduce_available_capacity(monkeypatch):
    from scheduler.app.services.cron import capacity_claim
    from scheduler.app.services.cron.managed.capacity import (
        CapacityPermit,
        ManagedCapacityGate,
    )

    async def capacity_snapshot(*_args, **_kwargs):
        return 3, 3

    monkeypatch.setattr(capacity_claim, "capacity_snapshot", capacity_snapshot)
    runtime = type("Runtime", (), {"_worker_id": "worker"})()
    gate = ManagedCapacityGate(runtime)
    permit = CapacityPermit(
        ("SRC", "report_pool", "default"),
        "worker",
        {"strategy_id": "default", "effective_workers": 3},
    )
    tx = FakeTx()

    available = await gate.available(tx, permit, {})

    assert available == 1
    assert "swe_cron_report_pool_tasks" in tx.queries[0][0]
