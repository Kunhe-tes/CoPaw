# -*- coding: utf-8 -*-
"""系统传输重投复用ID，最终结果只从共库读取。"""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from scheduler.app.services.cron.system.dispatch_worker import (
    SystemDispatchWorker,
)
from tests.unit.scheduler.test_system_cron_callbacks import ready
from tests.unit.scheduler.test_system_cron_management import USER, system_setup


@pytest.mark.asyncio
async def test_dispatch_sends_only_existing_run_and_does_not_wait_for_result(
    system_setup,
):
    store, job, body = await ready(system_setup)
    run = await store.accept(USER, body)
    swe = AsyncMock()
    swe.execute.return_value = {
        "accepted": True,
        "execution_id": run["execution_id"],
        "status": "accepted",
    }
    assert (
        await SystemDispatchWorker(store, system_setup[1], swe).run_once() == 1
    )
    sent_job, sent_run = swe.execute.call_args.args
    assert sent_job["job_id"] == job["job_id"]
    assert sent_run["execution_id"] == run["execution_id"]
    assert (await store.get(run["execution_id"]))["status"] == "dispatching"


@pytest.mark.asyncio
async def test_transport_loss_after_swe_accept_does_not_override_shared_result(
    system_setup,
):
    from swe.app.crons.system_results import SystemResultWriter

    db, _, now = system_setup
    store, job, body = await ready(system_setup)
    run = await store.accept(USER, body)
    writer = SystemResultWriter(db, clock=lambda: now[0])

    async def execute(sent_job, sent_run):
        await writer.accept(
            sent_run["execution_id"],
            job["job_id"],
            sent_run["dispatch_owner"],
        )
        raise TimeoutError()

    swe = AsyncMock()
    swe.execute.side_effect = execute
    await SystemDispatchWorker(store, system_setup[1], swe).run_once()
    assert (await store.get(run["execution_id"]))["status"] == "accepted"


@pytest.mark.asyncio
async def test_fallback_retries_failed_immediate_dispatch_with_same_id(
    system_setup,
):
    store, _, body = await ready(system_setup)
    run = await store.accept(USER, body)
    execution_id = run["execution_id"]
    swe = AsyncMock()
    swe.execute.side_effect = [
        TimeoutError(),
        {"accepted": True, "execution_id": execution_id},
    ]
    worker = SystemDispatchWorker(store, system_setup[1], swe)

    assert not await worker.dispatch(execution_id)
    assert await worker.run_once() == 0
    system_setup[2][0] += timedelta(seconds=10)
    assert await worker.run_once() == 1
    assert [
        call.args[1]["execution_id"] for call in swe.execute.await_args_list
    ] == [execution_id, execution_id]
    assert (await store.get(execution_id))["dispatch_attempt"] == 2


@pytest.mark.asyncio
async def test_fallback_candidate_does_not_duplicate_immediate_dispatch(
    system_setup,
):
    store, _, body = await ready(system_setup)
    run = await store.accept(USER, body)
    execution_id = run["execution_id"]
    candidates = await store.pending()
    store.pending = AsyncMock(return_value=candidates)
    sending = asyncio.Event()
    release = asyncio.Event()

    async def execute(_job, _run):
        sending.set()
        await release.wait()
        return {"accepted": True, "execution_id": execution_id}

    swe = AsyncMock()
    swe.execute.side_effect = execute
    worker = SystemDispatchWorker(store, system_setup[1], swe)
    immediate = asyncio.create_task(worker.dispatch(execution_id))
    try:
        await asyncio.wait_for(sending.wait(), timeout=2)
        assert await asyncio.wait_for(worker.run_once(), timeout=2) == 1
        swe.execute.assert_awaited_once()
    finally:
        release.set()
        assert await asyncio.wait_for(immediate, timeout=2)
