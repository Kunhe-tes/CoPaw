# -*- coding: utf-8 -*-
"""恢复巡检参数的环境变量读取与装配。"""

import asyncio
from types import SimpleNamespace

import pytest

from scheduler.app.services.cron.managed import runtime


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 32),
        ("", 32),
        ("  ", 32),
        ("1", 1),
        ("64", 64),
        ("200", 200),
        (" 48 ", 48),
        ("0", 32),
        ("201", 32),
        ("-5", 32),
        ("abc", 32),
        ("32.5", 32),
    ],
)
def test_managed_recovery_limit_reads_env(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv(runtime.MANAGED_RECOVERY_LIMIT_ENV, raising=False)
    else:
        monkeypatch.setenv(runtime.MANAGED_RECOVERY_LIMIT_ENV, raw)
    assert runtime.managed_recovery_limit() == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        (" ", None),
        ("1", 1),
        (" 30 ", 30),
        ("3600", 3600),
        ("0", None),
        ("3601", None),
        ("abc", None),
    ],
)
async def test_create_managed_worker_passes_env_limit_and_budget(
    monkeypatch,
    raw,
    expected,
):
    captured = {}

    class FakeWorker:
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)

    async def _ready(db):
        return None

    async def _rechecks(db):
        return False

    monkeypatch.setenv(runtime.MANAGED_RECOVERY_LIMIT_ENV, "96")
    if raw is None:
        monkeypatch.delenv(
            runtime.MANAGED_AUTO_RETRY_INTERVAL_ENV,
            raising=False,
        )
    else:
        monkeypatch.setenv(runtime.MANAGED_AUTO_RETRY_INTERVAL_ENV, raw)
    monkeypatch.setenv("SCHEDULER_MANAGED_DISPATCH_BUDGET_SECONDS", "12")
    monkeypatch.setattr(runtime, "assert_managed_schema_ready", _ready)
    monkeypatch.setattr(runtime, "assert_managed_board_schema_ready", _ready)
    monkeypatch.setattr(
        runtime,
        "enable_managed_capacity_accounting",
        lambda: None,
    )
    monkeypatch.setattr(
        runtime,
        "get_cron_scheduling_service",
        lambda: SimpleNamespace(bind_managed_feedback=lambda feedback: None),
    )
    monkeypatch.setattr(
        runtime,
        "ManagedCapacityFeedback",
        lambda db, *, report_pool_enabled: None,
    )
    monkeypatch.setattr(runtime, "prepare_recheck_storage", _rechecks)
    monkeypatch.setattr(runtime, "ManagedSweClient", lambda base: None)
    monkeypatch.setattr(
        runtime,
        "ManagedSweExecutionClient",
        lambda base: None,
    )
    monkeypatch.setattr(runtime, "ManagedPlatformClient", lambda config: None)
    monkeypatch.setattr(runtime, "platform_config", lambda: {})
    monkeypatch.setattr(runtime, "ManagedCapacityGate", lambda legacy: None)
    monkeypatch.setattr(
        runtime,
        "BatchRetryPolicy",
        lambda fetch: SimpleNamespace(read_overrides=None),
    )
    monkeypatch.setattr(runtime, "ManagedRecoveryWorker", FakeWorker)

    worker = await runtime.create_managed_worker(object())

    assert isinstance(worker, FakeWorker)
    assert captured["limit"] == 96
    assert captured["dispatch_budget_seconds"] == 12
    assert captured["auto_retry_interval_seconds"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [None, 1, 30])
async def test_only_auto_retry_uses_override(monkeypatch, override):
    worker = runtime.ManagedRecoveryWorker(
        None,
        None,
        None,
        None,
        auto_retry_interval_seconds=override,
    )
    seen = []

    async def record(lane, stop_event, interval):
        seen.append((lane, interval))

    async def dispatch(stop_event, interval):
        seen.append((worker._run_model_dispatch, interval))

    monkeypatch.setattr(worker, "_run_lane", record)
    monkeypatch.setattr(worker, "_run_model_dispatch", dispatch)
    await worker.run_loop(stop_event=asyncio.Event(), interval_seconds=5)
    assert seen.count((worker.auto_retry.tick, override or 5)) == 1
    seen.remove((worker.auto_retry.tick, override or 5))
    assert (worker.settlement.tick, 5) in seen
    assert (dispatch, 5) in seen
    assert all(i == 5 for _, i in seen)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 5),
        ("", 5),
        (" 12 ", 12),
        ("1", 1),
        ("60", 60),
        ("0", 5),
        ("61", 5),
        ("abc", 5),
    ],
)
def test_managed_dispatch_budget_reads_env(monkeypatch, raw, expected):
    name = "SCHEDULER_MANAGED_DISPATCH_BUDGET_SECONDS"
    if raw is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, raw)
    assert runtime.managed_dispatch_budget() == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 2),
        ("", 2),
        ("1", 1),
        ("5", 5),
        ("60", 60),
        (" 3 ", 3),
        ("0", 2),
        ("61", 2),
        ("-1", 2),
        ("abc", 2),
    ],
)
def test_managed_recovery_interval_reads_env(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv(
            runtime.MANAGED_RECOVERY_INTERVAL_ENV,
            raising=False,
        )
    else:
        monkeypatch.setenv(runtime.MANAGED_RECOVERY_INTERVAL_ENV, raw)
    assert runtime.managed_recovery_interval() == expected


@pytest.mark.asyncio
async def test_lifespan_passes_interval_env(monkeypatch):
    seen = {}

    class FakeWorker:
        async def run_loop(self, *, stop_event, interval_seconds):
            seen["interval"] = interval_seconds
            await stop_event.wait()

    app = SimpleNamespace(
        state=SimpleNamespace(
            managed_cron_runtime_prepared=True,
            managed_cron_worker=FakeWorker(),
        ),
    )
    monkeypatch.setenv(runtime.MANAGED_RECOVERY_INTERVAL_ENV, "5")

    async with runtime.managed_lifespan(app):
        await asyncio.sleep(0.01)
        assert seen["interval"] == 5
        assert app.state.managed_cron_runtime_ready is True

    assert app.state.managed_cron_runtime_ready is False
