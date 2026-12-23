# -*- coding: utf-8 -*-
import asyncio
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest


class FakeTx:
    def __init__(self, row):
        self.row, self.updates = row, []

    async def fetch_one(self, *_args):
        return self.row

    async def execute(self, query, params):
        self.updates.append((query, params))
        return 1


class FakeDb:
    def __init__(self, row):
        self.tx = FakeTx(row)
        self.rows = []

    async def fetch_one(self, *args):
        return await self.tx.fetch_one(*args)

    async def execute(self, *args):
        return await self.tx.execute(*args)

    async def fetch_all(self, query, params=None):
        if "LIMIT %s FOR UPDATE" in query:
            return [self.tx.row] if self.tx.row else []
        return self.rows

    def acquire(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        pass

    async def start_transaction(self):
        pass

    async def commit(self):
        pass

    async def rollback(self):
        pass

    def transaction(self):
        return self


class Client:
    async def dispatch(self, **_kwargs):
        from scheduler.app.services.cron.report_pool.external_client import (
            ReportPoolDispatchResult,
        )

        return ReportPoolDispatchResult(task_id="T1", cust_uid="C1")


class CapacityGate:
    def __init__(self, available=1):
        self.available_count = available
        self.rows = []

    async def prepare(self, row):
        self.rows.append(("prepare", row))
        return object()

    async def lock(self, _tx, _permit):
        return True

    async def available(self, _tx, _permit, _row):
        return self.available_count


@pytest.mark.asyncio
async def test_dispatch_claims_and_marks_running():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ReportPoolDispatcher,
    )

    db = FakeDb(
        {
            "id": 1,
            "custuid": "C1",
            "skill_id": "S1",
            "sap_id": "SAP",
            "trace_id": "TR",
            "factory_trace_id": "FACTORY",
        },
    )
    gate = CapacityGate()
    result = await ReportPoolDispatcher(db, Client(), gate).dispatch_one(
        "SRC",
    )
    assert result["status"] == "running"
    assert any("status='running'" in query for query, _ in db.tx.updates)
    assert gate.rows[0][1]["provider_id"] == "report_pool"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("write_results", "exception_errno"),
    [
        pytest.param([1213, 1], None, id="deadlock-then-success"),
        pytest.param([1213, 0], None, id="deadlock-then-claim-lost"),
        pytest.param(
            [1213, 1213, 1213],
            1213,
            id="deadlock-retries-exhausted",
        ),
        pytest.param([1205], 1205, id="non-deadlock-error"),
    ],
)
async def test_dispatch_retries_only_the_running_write(
    write_results,
    exception_errno,
    monkeypatch,
):
    from mysql.connector.errors import InternalError
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ReportPoolDispatcher,
    )

    row = {
        "id": 1,
        "dispatch_token": "claim",
        "custuid": "C1",
        "skill_id": "S1",
        "sap_id": "SAP",
        "trace_id": "TR",
        "factory_trace_id": "FACTORY",
    }
    db = FakeDb(row)
    transactions = []

    @asynccontextmanager
    async def track_transaction():
        transactions.append("begin")
        try:
            yield
        finally:
            transactions.append("end")

    monkeypatch.setattr(db, "transaction", track_transaction)
    db.tx.execute = AsyncMock(
        side_effect=[
            1,  # Record that the external call is starting.
            *(
                InternalError(errno=value) if value > 1 else value
                for value in write_results
            ),
        ],
    )
    client = Client()
    client.dispatch = AsyncMock(wraps=client.dispatch)
    dispatcher = ReportPoolDispatcher(db, client, CapacityGate())

    if exception_errno is not None:
        with pytest.raises(InternalError) as raised:
            await dispatcher.dispatch_claimed(row)
        assert raised.value.errno == exception_errno
    else:
        expected = {"id": 1, "status": "running", "task_id": "T1"}
        assert await dispatcher.dispatch_claimed(row) == (
            expected if write_results[-1] == 1 else None
        )

    client.dispatch.assert_awaited_once()
    assert transactions == ["begin", "end"] * len(write_results)
    writes = db.tx.execute.await_args_list[1:]
    assert len(writes) == len(write_results)
    for write in writes:
        query, params = write.args
        assert "status='running'" in query
        assert params[0] == "T1"
        assert params[-2:] == (1, "claim")


@pytest.mark.asyncio
async def test_dispatch_does_not_claim_when_capacity_is_full():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ReportPoolDispatcher,
    )

    db = FakeDb(
        {
            "id": 1,
            "custuid": "C1",
            "skill_id": "S1",
            "sap_id": "SAP",
            "trace_id": "TR",
        },
    )
    result = await ReportPoolDispatcher(
        db,
        Client(),
        CapacityGate(0),
    ).dispatch_one("SRC")
    assert result is None
    assert db.tx.updates == []


@pytest.mark.asyncio
async def test_worker_dispatches_multiple_claims_in_one_source_concurrently(
    monkeypatch,
):
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ClaimBatchOutcome,
    )
    from scheduler.app.services.cron.report_pool.worker import ReportPoolWorker

    monkeypatch.setenv(
        "SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL",
        "http://report.example",
    )
    db = FakeDb(None)
    db.rows = [{"source_id": "SRC"}]
    worker = ReportPoolWorker(db)
    permit = SimpleNamespace(policy={"effective_workers": 3})
    prepare = AsyncMock(return_value=permit)
    monkeypatch.setattr(worker.dispatcher, "prepare_capacity", prepare)
    claim = AsyncMock(
        return_value=ClaimBatchOutcome(
            rows=[{"id": 1}, {"id": 2}],
            outcome="claimed",
            available=3,
            claimed=2,
        ),
    )
    monkeypatch.setattr(worker.dispatcher, "claim_batch_result", claim)
    both_started = asyncio.Event()
    release = asyncio.Event()
    started = []

    async def dispatch(row):
        started.append(row["id"])
        if len(started) == 2:
            both_started.set()
        await release.wait()

    monkeypatch.setattr(worker.dispatcher, "dispatch_claimed", dispatch)
    deliveries = set()
    try:
        assert await worker._submit_due(asyncio.Event(), deliveries) == 2
        await asyncio.wait_for(both_started.wait(), timeout=1)
        assert set(started) == {1, 2}
        prepare.assert_awaited_once_with("SRC")
        claim.assert_awaited_once_with("SRC", capacity_permit=permit)
    finally:
        release.set()
        await asyncio.gather(*deliveries)


@pytest.mark.asyncio
@pytest.mark.parametrize("updated", [2, 1])
async def test_claim_batch_reserves_available_capacity_atomically(
    monkeypatch,
    updated,
):
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ReportPoolDispatcher,
    )

    db = FakeDb(None)
    gate = CapacityGate(2)
    lock = AsyncMock(return_value=True)
    available = AsyncMock(return_value=2)
    fetch = AsyncMock(side_effect=[[], [{"id": 8}, {"id": 3}]])
    update = AsyncMock(return_value=updated)
    transaction_events = []

    @asynccontextmanager
    async def capture_transaction():
        transaction_events.append("begin")
        try:
            yield
        except BaseException:
            transaction_events.append("rollback")
            raise
        transaction_events.append("commit")

    monkeypatch.setattr(db, "transaction", capture_transaction)
    monkeypatch.setattr(gate, "lock", lock)
    monkeypatch.setattr(gate, "available", available)
    monkeypatch.setattr(db, "fetch_all", fetch)
    monkeypatch.setattr(db, "execute", update)
    dispatcher = ReportPoolDispatcher(db, Client(), gate)

    if updated == 2:
        claimed = await dispatcher.claim_batch("SRC")
        assert [row["id"] for row in claimed] == [8, 3]
        token = update.await_args.args[1][2]
        assert all(row["dispatch_token"] == token for row in claimed)
        assert transaction_events == ["begin", "commit"]
    else:
        with pytest.raises(
            RuntimeError,
            match="report_pool_incomplete_batch_claim",
        ):
            await dispatcher.claim_batch("SRC")
        assert transaction_events == ["begin", "rollback"]

    lock.assert_awaited_once()
    available.assert_awaited_once()
    assert fetch.await_count == 2
    assert (
        "swe_cron_report_pool_skill_pauses" in fetch.await_args_list[0].args[0]
    )
    select_sql, select_params = fetch.await_args.args
    assert "ORDER BY job_level DESC, enqueue_time ASC, id ASC" in select_sql
    assert "FORCE INDEX (idx_report_pool_source_queue)" in select_sql
    assert "NOT IN" not in select_sql
    assert select_params[0] == "SRC"
    assert select_params[-1] == 2
    update.assert_awaited_once()
    update_sql, update_params = update.await_args.args
    assert "WHERE id IN (%s, %s) AND status='queued'" in update_sql
    assert update_params[3:] == (8, 3)


@pytest.mark.asyncio
async def test_worker_resumes_queue_scan_after_database_disconnect(caplog):
    from mysql.connector.errors import OperationalError
    from scheduler.app.services.cron.report_pool.worker import ReportPoolWorker

    caplog.set_level("INFO")
    stop = asyncio.Event()
    delivered = asyncio.Event()
    scan_results = iter(
        (
            OperationalError(msg="Lost connection during query", errno=2013),
            OperationalError(msg="Cannot connect to MySQL server", errno=2003),
            [{"source_id": "SRC"}],
        ),
    )
    queued_row = {"id": 42}

    async def fetch_all(_query):
        result = next(scan_results, None)
        if isinstance(result, Exception):
            raise result
        if result is not None:
            return result
        await delivered.wait()
        stop.set()
        return []

    async def dispatch_claimed(_row):
        delivered.set()

    db = SimpleNamespace(fetch_all=AsyncMock(side_effect=fetch_all))
    worker = ReportPoolWorker(db, interval_seconds=0.001)
    worker.dispatcher = SimpleNamespace(
        recover_stale_claims=AsyncMock(),
        prepare_capacity=AsyncMock(
            return_value=SimpleNamespace(policy={"effective_workers": 1}),
        ),
        claim_batch_result=AsyncMock(
            return_value=SimpleNamespace(
                rows=[queued_row],
                outcome="claimed",
                available=1,
            ),
        ),
        dispatch_claimed=AsyncMock(side_effect=dispatch_claimed),
    )

    await asyncio.wait_for(worker.run_loop(stop), timeout=2)

    assert db.fetch_all.await_count == 4
    worker.dispatcher.dispatch_claimed.assert_awaited_once_with(queued_row)
    assert caplog.text.count("报告池到期队列扫描失败") == 1
    assert "报告池到期队列扫描恢复" in caplog.text


@pytest.mark.asyncio
async def test_worker_waits_only_after_a_scan_without_claims(monkeypatch):
    from scheduler.app.services.cron.report_pool import worker as report_worker

    monkeypatch.setenv(
        "SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL",
        "http://report.example",
    )
    worker = report_worker.ReportPoolWorker(FakeDb(None))
    submit = AsyncMock(side_effect=[1] + [0] * 61)
    maintain = AsyncMock()
    monkeypatch.setattr(worker, "_submit_due", submit)
    monkeypatch.setattr(worker, "_maintain_queue", maintain)
    now = 0
    monkeypatch.setattr(report_worker, "monotonic", lambda: now)
    stop = asyncio.Event()

    async def wait_for(waiter, timeout):
        nonlocal now
        assert submit.await_count == now + 2
        assert timeout == 1
        assert maintain.await_count == 1 + now // 60
        if now == 60:
            stop.set()
            await waiter
            return
        now += timeout
        waiter.close()
        raise asyncio.TimeoutError

    monkeypatch.setattr(report_worker.asyncio, "wait_for", wait_for)
    await worker._scan_until_stopped(stop, set())
    assert maintain.await_count == 2


@pytest.mark.asyncio
async def test_recovers_old_claims_without_replaying_started_requests():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        OUTCOME_UNKNOWN,
        ReportPoolDispatcher,
    )

    with sqlite3.connect(":memory:") as connection:
        connection.execute(
            "CREATE TABLE swe_cron_report_pool_tasks "
            "(id,status,dispatch_token,error_type,error_reason,"
            "started_at,updated_at,finished_at,created_at)",
        )
        old = datetime.now() - timedelta(minutes=6)
        connection.executemany(
            "INSERT INTO swe_cron_report_pool_tasks "
            "(id,status,dispatch_token,error_type,updated_at) VALUES (?,'dispatching',?,?,?)",
            [
                (1, "unsent", None, old),
                (2, "sending", "report_dispatch_started", old),
                (3, None, None, old),
                (4, "fresh", None, datetime.now()),
            ],
        )

        class Db:
            async def execute(self, query, params):
                return connection.execute(
                    query.replace("%s", "?"),
                    params,
                ).rowcount

        await ReportPoolDispatcher(
            Db(),
            Client(),
            CapacityGate(),
        ).recover_stale_claims()

        assert connection.execute(
            "SELECT status,error_type,dispatch_token FROM swe_cron_report_pool_tasks ORDER BY id",
        ).fetchall() == [
            ("queued", None, None),
            ("failed", OUTCOME_UNKNOWN, None),
            ("failed", OUTCOME_UNKNOWN, None),
            ("dispatching", None, "fresh"),
        ]


@pytest.mark.asyncio
async def test_read_timeout_is_recorded_as_unknown_outcome():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        OUTCOME_UNKNOWN,
        ReportPoolDispatcher,
    )

    class ClientWithTimeout:
        async def dispatch(self, **_kwargs):
            raise httpx.ReadTimeout("response not received")

    db = FakeDb(
        {
            "id": 1,
            "custuid": "C1",
            "skill_id": "S1",
            "sap_id": "SAP",
            "trace_id": "TR",
            "factory_trace_id": "FACTORY",
        },
    )
    result = await ReportPoolDispatcher(
        db,
        ClientWithTimeout(),
        CapacityGate(),
    ).dispatch_one(
        "SRC",
    )

    assert result["status"] == "failed"
    assert db.tx.updates[-1][1][1] == OUTCOME_UNKNOWN


class ScanDb:
    """claim_batch_result 观测分支测试用轻量 DB。"""

    def __init__(self, due_row=None, rows=None, paused=()):
        self.due_row = due_row
        self.rows = rows or []
        self.fetch_all_calls = []
        self.paused = paused
        self.pause_reads = []
        self.probes = []
        self.updates = []

    def transaction(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def fetch_one(self, query, params=None):
        assert "status='queued'" in query
        self.probes.append((query, params))
        return self.due_row

    async def fetch_all(self, query, params=None):
        if "swe_cron_report_pool_skill_pauses" in query:
            self.pause_reads.append(params)
            return [{"skill_id": skill} for skill in self.paused]
        self.fetch_all_calls.append((query, params))
        return self.rows

    async def execute(self, query, params=None):
        self.updates.append((query, params))
        return len(self.rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("available", [0, 2])
async def test_pause_list_filters_claims_and_capacity_probes(available):
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ReportPoolDispatcher,
    )

    db = ScanDb(paused=("SK1", "SK'2"))
    dispatcher = ReportPoolDispatcher(db, Client(), CapacityGate(available))
    await dispatcher.claim_batch_result("SRC")
    assert db.pause_reads == [("SRC",)]
    [(sql, params)] = db.fetch_all_calls + db.probes
    assert "FORCE INDEX (idx_report_pool_source_queue)" in sql
    assert "t.skill_id NOT IN (%s,%s)" in sql
    assert params[2:4] == db.paused

    db.paused = ("SK1", "*")
    outcome = await dispatcher.claim_batch_result("SRC")
    assert outcome.outcome == "no_due"
    assert len(db.pause_reads) == 2
    assert len(db.fetch_all_calls + db.probes) == 1
    assert not db.updates


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("due_row", "expected"),
    [
        ({"id": 9}, "capacity_full"),
        (None, "no_due"),
    ],
)
async def test_claim_batch_result_distinguishes_capacity_full_and_no_due(
    due_row,
    expected,
):
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ReportPoolDispatcher,
    )

    db = ScanDb(due_row=due_row)
    outcome = await ReportPoolDispatcher(
        db,
        Client(),
        CapacityGate(0),
    ).claim_batch_result("SRC", capacity_permit=object())

    assert outcome.outcome == expected
    assert outcome.rows == []
    assert outcome.available == 0
    assert outcome.claimed == 0
    assert db.fetch_all_calls == []


@pytest.mark.asyncio
async def test_claim_batch_result_reports_claimed_with_available_and_claimed():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ReportPoolDispatcher,
    )

    db = ScanDb(
        rows=[
            {"id": 8, "status": "queued"},
            {"id": 3, "status": "queued"},
        ],
    )
    outcome = await ReportPoolDispatcher(
        db,
        Client(),
        CapacityGate(4),
    ).claim_batch_result("SRC", capacity_permit=object())

    assert outcome.outcome == "claimed"
    assert outcome.available == 4
    assert outcome.claimed == 2
    assert [row["id"] for row in outcome.rows] == [8, 3]
    assert all("dispatch_token" in row for row in outcome.rows)


@pytest.mark.asyncio
async def test_claim_batch_result_reports_lease_unavailable_when_lock_lost():
    from scheduler.app.services.cron.report_pool.dispatcher import (
        ReportPoolDispatcher,
    )

    db = ScanDb()
    gate = CapacityGate(4)
    lock = AsyncMock(return_value=False)
    gate.lock = lock
    outcome = await ReportPoolDispatcher(
        db,
        Client(),
        gate,
    ).claim_batch_result(
        "SRC",
        capacity_permit=object(),
    )
    assert outcome.outcome == "lease_unavailable"
    assert outcome.rows == []
    lock.assert_awaited_once()


class LogDb(FakeDb):
    def __init__(self):
        super().__init__(None)
        self.rows = []


@pytest.mark.asyncio
async def test_worker_logs_lease_unavailable_for_issue04(monkeypatch, caplog):
    import logging

    from scheduler.app.services.cron.report_pool.worker import ReportPoolWorker

    monkeypatch.setenv(
        "SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL",
        "http://report.example",
    )
    worker = ReportPoolWorker(LogDb())
    monkeypatch.setattr(
        worker.dispatcher,
        "prepare_capacity",
        AsyncMock(return_value=None),
    )
    with caplog.at_level(
        logging.INFO,
        logger="scheduler.app.services.cron.report_pool.worker",
    ):
        assert await worker._submit_source("SRC", set()) == 0
    assert (
        "report_pool_dispatch_scan source_id=SRC result=lease_unavailable"
        in caplog.text
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("result", ["capacity_full", "no_due"])
async def test_worker_logs_capacity_full_and_no_due_for_issue04(
    monkeypatch,
    caplog,
    result,
):
    import logging

    from scheduler.app.services.cron.report_pool.dispatcher import (
        ClaimBatchOutcome,
    )
    from scheduler.app.services.cron.report_pool.worker import ReportPoolWorker

    monkeypatch.setenv(
        "SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL",
        "http://report.example",
    )
    worker = ReportPoolWorker(LogDb())
    permit = SimpleNamespace(policy={"effective_workers": 3})
    monkeypatch.setattr(
        worker.dispatcher,
        "prepare_capacity",
        AsyncMock(return_value=permit),
    )
    monkeypatch.setattr(
        worker.dispatcher,
        "claim_batch_result",
        AsyncMock(return_value=ClaimBatchOutcome(rows=[], outcome=result)),
    )
    with caplog.at_level(
        logging.INFO,
        logger="scheduler.app.services.cron.report_pool.worker",
    ):
        assert await worker._submit_source("SRC", set()) == 0
    assert (
        f"report_pool_dispatch_scan source_id=SRC result={result}"
        in caplog.text
    )
    assert "effective_workers=3" in caplog.text


@pytest.mark.asyncio
async def test_worker_logs_claimed_with_available_and_claimed_counts(
    monkeypatch,
    caplog,
):
    import logging

    from scheduler.app.services.cron.report_pool.dispatcher import (
        ClaimBatchOutcome,
    )
    from scheduler.app.services.cron.report_pool.worker import ReportPoolWorker

    monkeypatch.setenv(
        "SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL",
        "http://report.example",
    )
    worker = ReportPoolWorker(LogDb())
    permit = SimpleNamespace(policy={"effective_workers": 3})
    monkeypatch.setattr(
        worker.dispatcher,
        "prepare_capacity",
        AsyncMock(return_value=permit),
    )
    monkeypatch.setattr(
        worker.dispatcher,
        "claim_batch_result",
        AsyncMock(
            return_value=ClaimBatchOutcome(
                rows=[{"id": 1}],
                outcome="claimed",
                available=2,
                claimed=1,
            ),
        ),
    )
    monkeypatch.setattr(
        worker.dispatcher,
        "dispatch_claimed",
        AsyncMock(return_value=None),
    )
    deliveries: set[asyncio.Task] = set()
    with caplog.at_level(
        logging.INFO,
        logger="scheduler.app.services.cron.report_pool.worker",
    ):
        assert await worker._submit_source("SRC", deliveries) == 1
        await asyncio.gather(*deliveries)
    assert (
        "report_pool_dispatch_scan source_id=SRC result=claimed" in caplog.text
    )
    assert "available=2" in caplog.text
    assert "claimed=1" in caplog.text


@pytest.mark.asyncio
async def test_worker_logs_no_due_when_scan_has_no_due_source(
    monkeypatch,
    caplog,
):
    import logging

    from scheduler.app.services.cron.report_pool.worker import ReportPoolWorker

    monkeypatch.setenv(
        "SCHEDULER_REPORT_POOL_EXTERNAL_BASE_URL",
        "http://report.example",
    )
    worker = ReportPoolWorker(LogDb())
    with caplog.at_level(
        logging.INFO,
        logger="scheduler.app.services.cron.report_pool.worker",
    ):
        assert await worker._submit_due(asyncio.Event(), set()) == 0
    assert "report_pool_dispatch_scan result=no_due" in caplog.text
