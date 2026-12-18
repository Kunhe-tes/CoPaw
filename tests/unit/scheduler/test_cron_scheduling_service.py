# -*- coding: utf-8 -*-
"""Scheduler cron scheduling service tests."""

from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from scheduler.app import _app as scheduler_app
from scheduler.app.services.cron.scheduling_service import (
    CronSchedulingService,
    WorkerScope,
    WorkerStrategy,
)


class _DispatchStore:
    async def scopes(self, **kwargs):
        return [scope.model_dump() for scope in self.worker_scopes]

    async def summarize(self, **kwargs):
        return await self.summarize_recent_completion_feedback(**kwargs)


    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = list(rows)
        self.claims: list[dict[str, Any]] = []
        self.dispatched: list[dict[str, Any]] = []
        self.unknown_dispatches: list[dict[str, Any]] = []
        self.completed: list[dict[str, Any]] = []
        self.failed: list[dict[str, Any]] = []
        self.child_batches: list[dict[str, Any]] = []
        self.execution_batches: list[dict[str, Any]] = []
        self.batch_upserts: list[dict[str, Any]] = []
        self.batch_count_updates: list[dict[str, Any]] = []
        self.parent_intents: list[dict[str, Any]] = []
        self.capacity: list[dict[str, Any]] = []
        self.stale_recoveries: list[dict[str, Any]] = []
        self.execution_reconciliations: list[dict[str, Any]] = []
        self.execution_receipts: list[dict[str, Any]] = []
        self.scope_leases: list[dict[str, Any]] = []
        self.scope_lease_allowed = True
        self.recovered_running_count: int | None = None
        self.worker_scopes: list[WorkerScope] = [
            WorkerScope(
                source_id="source-a",
                provider_id="default",
                model_id="default",
            ),
        ]
        self.strategy = WorkerStrategy(
            strategy_id="unit",
            min_workers=1,
            baseline_workers=1,
            max_workers=1,
            adjust_interval_seconds=300,
            feedback_window_seconds=300,
            stale_execution_seconds=7800,
            error_rate_rules=[],
        )
        self.latest_capacity: dict[str, Any] | None = {
            "effective_workers": 1,
            "created_at": datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc),
        }
        self.latest_capacity_reads = 0
        self.feedback = {
            "pending_count": 0,
            "claimed_count": 0,
            "running_count": 0,
            "success_count": 0,
            "failure_count": 0,
            "latency_p95_ms": 0,
        }


    async def resolve_worker_strategy(self, **kwargs):
        return self.strategy

    async def get_latest_worker_capacity(self, **kwargs):
        self.latest_capacity_reads += 1
        return self.latest_capacity

    async def acquire_scope_lease(self, **kwargs):
        self.scope_leases.append(kwargs)
        return self.scope_lease_allowed

    async def summarize_recent_completion_feedback(self, **kwargs):
        return dict(self.feedback)


    async def record_worker_capacity(self, **kwargs):
        self.capacity.append(kwargs)
        self.latest_capacity = {
            "effective_workers": kwargs["effective_workers"],
            "created_at": kwargs.get("recorded_at")
            or datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc),
        }


def test_scheduler_app_lifespan_wires_capacity_loop() -> None:
    source = inspect.getsource(scheduler_app.lifespan)

    assert "cron-capacity-service" in source
    assert "run_loop" in source
    assert "managed_cron_worker" in source


def test_scheduler_runtime_config_ignores_non_scheduler_stale_env(
    monkeypatch,
) -> None:
    from scheduler.app.services.cron import scheduling_service as module

    monkeypatch.delenv(
        "SCHEDULER_CRON_DISPATCHED_STALE_SECONDS",
        raising=False,
    )

    monkeypatch.setenv("OTHER_CRON_DISPATCHED_STALE_SECONDS", "9")

    assert module.configured_dispatched_stale_seconds() == 7200


@pytest.mark.asyncio
async def test_capacity_adjustment_is_interval_gated_and_separate() -> None:
    store = _DispatchStore([])
    store.strategy = WorkerStrategy(
        strategy_id="unit",
        min_workers=1,
        baseline_workers=1,
        max_workers=4,
        adjust_interval_seconds=300,
        feedback_window_seconds=300,
        stale_execution_seconds=7800,
        error_rate_rules=[
            {
                "min_error_rate": 0,
                "max_error_rate": 0,
                "operation": "add",
                "value": 1,
                "reason": "stable_success",
            },
        ],
    )
    store.latest_capacity = {
        "effective_workers": 1,
        "created_at": datetime(2026, 7, 1, 0, 50, tzinfo=timezone.utc),
    }
    store.feedback = {
        "pending_count": 5,
        "claimed_count": 0,
        "running_count": 1,
        "success_count": 4,
        "failure_count": 0,
        "latency_p95_ms": 100,
    }
    service = CronSchedulingService(
        dispatch_store=store,
        worker_id="scheduler-1",
        baseline_workers=1,
        max_workers=4,
        effective_workers=1,
        capacity_adjust_interval_seconds=300,
    )
    service.bind_managed_feedback(store)
    first = datetime(2026, 7, 1, 1, 0, tzinfo=timezone.utc)

    adjusted = await service.adjust_worker_capacity_if_due(now_utc=first)
    skipped = await service.adjust_worker_capacity_if_due(
        now_utc=first + timedelta(seconds=299),
    )

    assert adjusted is True
    assert skipped is False
    assert len(store.scope_leases) == 1
    assert store.scope_leases[0]["worker_id"] == "scheduler-1"
    assert service.effective_workers == 2
    assert store.capacity[0]["effective_workers"] == 2
    assert store.capacity[0]["decision_reason"] == "stable_success"
    assert store.claims == []


@pytest.mark.asyncio
async def test_idle_worker_resets_then_restarts_at_base_without_undoing_tuning():
    store = _DispatchStore([])
    scope = store.worker_scopes.pop()
    now = datetime(2026, 7, 1, 22, tzinfo=timezone.utc)
    store.strategy.baseline_workers = 10
    store.strategy.max_workers = 30
    store.latest_capacity = {
        "strategy_id": "unit",
        "effective_workers": 24,
        "created_at": now - timedelta(hours=2),
        "decision_reason": "model_adjustment",
    }

    async def known_scopes():
        return [scope.model_dump()]

    store.list_worker_scopes = known_scopes
    service = CronSchedulingService(
        dispatch_store=store,
    )
    service.bind_managed_feedback(store)
    assert await service.adjust_worker_capacity_if_due(now_utc=now)
    assert store.capacity[-1]["effective_workers"] == 10
    assert store.capacity[-1]["decision_reason"] == "idle_reset"
    store.latest_capacity.update(store.capacity[-1])
    store.strategy.strategy_id = "midnight"
    store.strategy.baseline_workers = 20
    assert (
        await service._effective_workers_for_scope(scope, store.strategy, now)
        == 20
    )
    store.latest_capacity.update(
        strategy_id="midnight",
        effective_workers=8,
        decision_reason="model_adjustment",
    )
    assert (
        await service._effective_workers_for_scope(scope, store.strategy, now)
        == 8
    )


@pytest.mark.asyncio
async def test_capacity_adjustment_rechecks_interval_after_acquiring_lease() -> (
    None
):
    store = _DispatchStore([])
    store.latest_capacity = {
        "effective_workers": 1,
        "created_at": datetime(2026, 7, 1, 0, 50, tzinfo=timezone.utc),
    }
    now = datetime(2026, 7, 1, 1, 0, tzinfo=timezone.utc)

    async def acquire_scope_lease(**kwargs):
        store.scope_leases.append(kwargs)
        store.latest_capacity = {
            "effective_workers": 2,
            "created_at": now - timedelta(seconds=1),
        }
        return True

    store.acquire_scope_lease = acquire_scope_lease
    service = CronSchedulingService(
        dispatch_store=store,
        worker_id="scheduler-2",
    )
    service.bind_managed_feedback(store)

    adjusted = await service.adjust_worker_capacity_if_due(now_utc=now)

    assert adjusted is False
    assert len(store.scope_leases) == 1
    assert store.latest_capacity_reads == 2
    assert store.capacity == []


def test_capacity_loop_default_check_interval_is_sixty_seconds() -> None:
    parameter = inspect.signature(CronSchedulingService.run_loop).parameters[
        "capacity_interval_seconds"
    ]

    assert parameter.default == 60


@pytest.mark.asyncio
async def test_capacity_adjustment_skips_scope_without_lease() -> None:
    store = _DispatchStore([])
    store.scope_lease_allowed = False
    store.latest_capacity = None
    store.feedback = {
        **store.feedback,
        "pending_count": 3,
        "success_count": 2,
        "failure_count": 0,
    }
    service = CronSchedulingService(
        dispatch_store=store,
        worker_id="scheduler-2",
        baseline_workers=1,
        max_workers=4,
    )
    service.bind_managed_feedback(store)

    adjusted = await service.adjust_worker_capacity_if_due(
        now_utc=datetime(2026, 7, 1, 1, 0, tzinfo=timezone.utc),
    )

    assert adjusted is False
    assert store.scope_leases
    assert store.capacity == []


@pytest.mark.asyncio
async def test_worker_strategy_adjusts_by_terminal_error_rate() -> None:
    store = _DispatchStore([])
    store.strategy = WorkerStrategy(
        strategy_id="halve-on-errors",
        min_workers=1,
        baseline_workers=4,
        max_workers=8,
        adjust_interval_seconds=60,
        feedback_window_seconds=300,
        stale_execution_seconds=7800,
        error_rate_rules=[
            {
                "min_error_rate": 0.5,
                "operation": "multiply",
                "value": 0.5,
                "reason": "high_error_rate",
            },
        ],
    )
    store.latest_capacity = {
        "effective_workers": 4,
        "created_at": datetime(2026, 7, 1, 0, 58, tzinfo=timezone.utc),
    }
    store.feedback = {
        "pending_count": 10,
        "claimed_count": 0,
        "running_count": 4,
        "success_count": 2,
        "failure_count": 2,
        "latency_p95_ms": 0,
    }
    service = CronSchedulingService(
        dispatch_store=store,
        worker_id="scheduler-1",
    )
    service.bind_managed_feedback(store)

    adjusted = await service.adjust_worker_capacity_if_due(
        now_utc=datetime(2026, 7, 1, 1, 0, tzinfo=timezone.utc),
    )

    assert adjusted is True
    assert store.capacity[0]["previous_workers"] == 4
    assert store.capacity[0]["effective_workers"] == 2
    assert store.capacity[0]["error_rate"] == 0.5
    assert store.capacity[0]["decision_reason"] == "high_error_rate"


@pytest.mark.parametrize(
    ("rate", "expected"),
    [
        (0, "zero"),
        (0.019, "low"),
        (0.02, "middle"),
        (0.05, "high"),
        (1, "high"),
    ],
)
def test_worker_error_rate_intervals_are_left_closed_and_right_open(
    rate,
    expected,
):
    from scheduler.app.services.cron.scheduling_service import (
        _match_error_rate_rule,
    )

    rules = [
        {"min_error_rate": 0, "max_error_rate": 0, "reason": "zero"},
        {"min_error_rate": 0, "max_error_rate": 0.02, "reason": "low"},
        {"min_error_rate": 0.02, "max_error_rate": 0.05, "reason": "middle"},
        {"min_error_rate": 0.05, "reason": "high"},
    ]
    assert _match_error_rate_rule(rules, rate)["reason"] == expected
