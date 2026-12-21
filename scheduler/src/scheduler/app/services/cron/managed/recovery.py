# -*- coding: utf-8 -*-
"""按共库登记恢复新链路工作，不扫描定义补生平台未送达的触发。"""

import asyncio
import json
import logging
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from time import monotonic
from uuid import uuid4

from .dispatcher import ExecutionDispatcher
from .temp_queue import recover_pushes, sweep_cleared
from .capacity import BatchWorkerQuotaReached, ModelPoolFull
from .dispatch_state import DispatchStateService
from .distribution import TASKS
from .distribution_worker import BroadcastProcessor
from .executions import RUN_TABLE
from .identity import CallerIdentity
from .management import ManagementService
from .operations import IDENTITY_FIELDS, JOURNAL, utc_now
from .work_query import ManagedWorkQuery
from .auto_pause import AutoPauseController
from .settlement import ExecutionSettlement
from .run_accounting import ModelWork, occupied_run_sql
from .async_batch_delete import AsyncBatchDelete
from .daily_retry_service import DailyFailureRetry
from .pause_group import PauseGroupService
from .recheck_worker import RecheckWorker, TABLE as RECHECK_TABLE
from .dependency_cleanup import DependencyCheckCleanup
from .dependency_worker import DependencyWorker

logger = logging.getLogger(__name__)
MANAGED_RECOVERY_LIMIT_MAX = 200
MANAGED_DISPATCH_BUDGET_DEFAULT = 5
INVALIDATION_INTERVAL_SECONDS = 10
INVALIDATION_PAGE_LIMIT = 16


@dataclass
class _ScopeScan:
    deadline: float
    full_parents: set
    counts: Counter
    with_parent: bool
    attempted: set = field(default_factory=set)


def _scan_log(scan_id, phase, *, scope=None, level=logging.INFO, **fields):
    if logger.isEnabledFor(level):
        values = {**(scope or {}), **fields}
        logger.log(
            level,
            "managed_dispatch_scan scan_id=%s phase=%s %s",
            scan_id,
            phase,
            " ".join(f"{key}={value}" for key, value in values.items()),
        )


def _elapsed_ms(started):
    return int((monotonic() - started) * 1000)


@asynccontextmanager
async def _model_deliveries():
    """正常停止时等待回执，取消时保留数据库中的领取租约。"""
    deliveries = {}
    try:
        yield deliveries
        await asyncio.gather(*deliveries.values())
    except BaseException:
        for task in deliveries.values():
            task.cancel()
        await asyncio.gather(*deliveries.values(), return_exceptions=True)
        raise


def _parent_quota_reached(row, full_parents):
    if not full_parents or not row.get("needs_worker"):
        return False
    parent = tuple(row[f"parent_{name}"] for name in IDENTITY_FIELDS)
    return parent in full_parents


class ManagedRecoveryWorker:
    def __init__(
        self,
        db,
        resources,
        platform,
        execution_client,
        *,
        limit=32,
        dispatch_budget_seconds=MANAGED_DISPATCH_BUDGET_DEFAULT,
        capacity=None,
        rechecks_enabled=False,
        retry_overrides=None,
    ):
        if (
            type(limit) is not int
            or not 1 <= limit <= MANAGED_RECOVERY_LIMIT_MAX
        ):
            raise ValueError("invalid_managed_recovery_limit")
        self.db = db
        self.limit = limit
        self.dispatch_budget_seconds = dispatch_budget_seconds
        self.retry_overrides = retry_overrides
        self.dispatcher = ExecutionDispatcher(
            db,
            execution_client,
            capacity=capacity,
        )
        self.broadcast = BroadcastProcessor(db, resources, platform)
        self.modes = DispatchStateService(db, platform)
        self.management = ManagementService(db, resources, platform)
        self.deletions = AsyncBatchDelete(db, self.management)
        self.work = ManagedWorkQuery(db, limit)
        self.auto_pause = AutoPauseController(db, platform, limit=limit)
        self.settlement = ExecutionSettlement(
            db,
            limit=limit,
            retry_overrides=retry_overrides,
        )
        self.daily_retry = DailyFailureRetry(
            db,
            page_size=min(limit, 100),
            dispatch_ordinary=self.dispatcher.dispatch_registered,
            retry_overrides=retry_overrides,
        )
        self.pause_groups = PauseGroupService(db, platform)
        self.rechecks = (
            RecheckWorker(db, execution_client, limit)
            if rechecks_enabled
            else None
        )
        self.dependency_cleanup = DependencyCheckCleanup(db)
        self.dependencies = DependencyWorker(db, limit=limit)

    async def tick(self):
        """执行一次恢复巡检，分开报告各类已有工作的处理数量。"""
        async with _model_deliveries() as deliveries:
            return await self._tick(deliveries)

    async def _tick(self, deliveries):
        rechecks = (
            (self._isolated("rechecks", self.rechecks.tick),)
            if self.rechecks
            else ()
        )
        results = dict(
            await asyncio.gather(
                self._isolated("auto_pause", self.auto_pause.tick),
                self._isolated("settled", self.settlement.tick_counts),
                self._isolated("broadcasts", self._broadcasts),
                self._isolated("deletions", self._deletions),
                self._isolated("pauses", self._pauses),
                self._isolated("modes", self._modes),
                self._isolated("cleanup", self._cleanup),
                self._isolated(
                    "dependency_cleanup",
                    self.dependency_cleanup.tick,
                ),
                self._isolated(
                    "dependency_timeouts",
                    self.dependencies.expire_due,
                ),
                self._isolated("dependencies", self.dependencies.tick),
                self._isolated("direct_dispatched", self._dispatch_direct),
                self._isolated("recovered", self._recover),
                self._isolated("daily_failure_retry", self.daily_retry.tick),
                self._isolated("temp_queue", self._temp_queue),
                self._isolated("temp_queue_clear", self._sweep_temp_queue),
                *(
                    self._isolated(name, lane)
                    for name, lane, _ in self._model_lanes(deliveries)
                ),
                *rechecks,
            ),
        )

        results["settled"], results["retried"] = results["settled"] or (0, 0)
        results["temp_queue"] += results.pop("temp_queue_clear")
        return results

    @staticmethod
    async def _isolated(name, callback):
        try:
            return name, await callback()
        except Exception as exc:
            # 一个工作域的临时异常不能阻断其他执行或泄漏外部异常原文。
            logger.warning(
                "新链路恢复巡检暂未完成 lane=%s error_type=%s",
                name,
                type(exc).__name__,
            )
            return name, 0

    async def _broadcasts(self):
        rows = await self.db.fetch_all(
            f"SELECT task_id FROM {TASKS} WHERE status IN ('queued','running') "
            "AND (lease_until IS NULL OR lease_until<=%s) ORDER BY created_order LIMIT %s",
            (utc_now().isoformat(" "), self.limit),
        )
        for row in rows:
            await self.broadcast.process(row["task_id"])
        return len(rows)

    async def _deletions(self):
        rows = await self.db.fetch_all(
            f"SELECT operation_id FROM {JOURNAL} WHERE action='batch_delete' "
            "AND status IN ('pending','running') AND (lease_until IS NULL OR lease_until<=%s) "
            "ORDER BY created_at, operation_id LIMIT %s",
            (utc_now().isoformat(" "), self.limit),
        )
        for row in rows:
            await self.deletions.process(row["operation_id"])
        return len(rows)

    async def _modes(self):
        rows = await self.db.fetch_all(
            f"SELECT operation_id FROM {JOURNAL} WHERE action='dispatch_state' "
            "AND status IN ('pending','running') AND (lease_until IS NULL OR lease_until<=%s) "
            "ORDER BY created_at, operation_id LIMIT %s",
            (utc_now().isoformat(" "), self.limit),
        )
        for row in rows:
            await self.modes.process(row["operation_id"])
        return len(rows)

    async def _pauses(self):
        rows = await self.db.fetch_all(
            f"SELECT operation_id FROM {JOURNAL} WHERE action='pause_group' AND status IN ('pending','running') "
            "AND (lease_until IS NULL OR lease_until<=%s) ORDER BY created_at,operation_id LIMIT %s",
            (utc_now().isoformat(" "), self.limit),
        )
        for row in rows:
            await self.pause_groups.process(row["operation_id"])
        return len(rows)

    async def _cleanup(self):
        joins = " AND ".join(f"r.{key}=j.{key}" for key in IDENTITY_FIELDS)
        rechecks = (
            f"AND NOT EXISTS (SELECT 1 FROM {RECHECK_TABLE} r WHERE {joins} AND r.status='running') "
            if self.rechecks
            else ""
        )
        rows = await self.db.fetch_all(
            f"SELECT j.* FROM {JOURNAL} j WHERE j.action='delete' "
            "AND j.status='pending' AND j.stage='cleanup_waiting' "
            "AND (j.lease_until IS NULL OR j.lease_until<=%s) "
            f"AND NOT EXISTS (SELECT 1 FROM {RUN_TABLE} r WHERE {joins} AND {occupied_run_sql('r')}) "
            f"{rechecks}ORDER BY j.updated_at, j.operation_id LIMIT %s",
            (utc_now().isoformat(" "), self.limit),
        )
        for row in rows:
            payload = json.loads(row["payload_json"])
            caller = CallerIdentity(
                row["tenant_id"],
                row["source_id"],
                row["agent_id"],
                row["actor_id"],
                bool(payload.get("actor_is_manager", False)),
            )
            await self.management.retry(
                caller,
                row["job_id"],
                row["operation_id"],
            )
        return len(rows)

    async def _execution_rows(self, *, running, scope=None):
        return await self.work.rows(running=running, scope=scope)

    async def _dispatch(self):
        async with _model_deliveries() as deliveries:
            return await self._scan_model_pools(deliveries)

    async def _scan_model_pools(self, deliveries):
        scan_id = uuid4().hex
        started = monotonic()
        totals = Counter()
        checked = 0
        result = "error"
        _scan_log(scan_id, "sweep_start")
        try:
            scopes = await self.work.scopes()
            _scan_log(
                scan_id,
                "find_pools",
                pools=len(scopes),
                elapsed_ms=_elapsed_ms(started),
            )
            for scope in scopes:
                totals["pools"] += 1
                try:
                    checked += await self._dispatch_scope(
                        scope,
                        deliveries,
                        scan_id=scan_id,
                        totals=totals,
                    )
                except Exception as exc:
                    totals["failed_pools"] += 1
                    if self.dispatcher.capacity is None:
                        _scan_log(
                            scan_id,
                            "pool_failure",
                            scope=scope,
                            level=logging.WARNING,
                            error_type=type(exc).__name__,
                        )
            result = "partial_error" if totals["failed_pools"] else "complete"
            return checked
        except asyncio.CancelledError:
            result = "cancelled"
            raise
        finally:
            _scan_log(
                scan_id,
                "sweep_end",
                result=result,
                pools=totals["pools"],
                failed_pools=totals["failed_pools"],
                pages=totals["pages"],
                checked=totals["checked"],
                claimed=totals["claimed"],
                budget_reached_pools=totals["budget_reached"],
                elapsed_ms=_elapsed_ms(started),
            )

    def _submit_delivery(self, deliveries, execution_id, deliver):
        task = asyncio.create_task(self._isolated("model_delivery", deliver))
        deliveries[execution_id] = task
        task.add_done_callback(lambda _: deliveries.pop(execution_id, None))

    async def _dispatch_scope(
        self,
        scope,
        deliveries,
        *,
        scan_id=None,
        totals=None,
    ):
        capacity = self.dispatcher.capacity
        if capacity is None:
            rows = await self._execution_rows(running=False, scope=scope)
            for row in rows:
                await self.dispatcher.dispatch_registered(
                    row["execution_id"],
                    model_work=ModelWork.REFILL,
                )
            if totals is not None:
                totals["checked"] += len(rows)
            return len(rows)

        scan_id = scan_id or uuid4().hex
        counts = Counter()
        started = monotonic()
        scan_started = None
        stage, stage_started = "capacity", started
        result = "error"
        _scan_log(
            scan_id,
            "pool_start",
            scope=scope,
            budget_ms=self.dispatch_budget_seconds * 1000,
        )

        def submit(execution_id, deliver):
            self._submit_delivery(deliveries, execution_id, deliver)
            counts["claimed"] += 1

        try:
            permit = await capacity.prepare(scope)
            _scan_log(
                scan_id,
                stage,
                scope=scope,
                result="ready" if permit is not None else "lease_unavailable",
                elapsed_ms=_elapsed_ms(stage_started),
            )
            if permit is None:
                result = "lease_unavailable"
                return 0

            stage, stage_started = "parent_quota", monotonic()
            quota_slots = await capacity.quota_slots(self.db, permit)
            full_parents = {
                parent for parent, slots in quota_slots.items() if slots <= 0
            }
            _scan_log(
                scan_id,
                stage,
                scope=scope,
                parents=len(quota_slots),
                full_parents=len(full_parents),
                elapsed_ms=_elapsed_ms(stage_started),
            )
            page_result = "next_page"
            scan_started = monotonic()
            deadline = scan_started + self.dispatch_budget_seconds
            scan = _ScopeScan(
                deadline,
                full_parents,
                counts,
                bool(quota_slots),
            )
            while monotonic() < deadline:
                # 配额路径保留较大的候选页，减少满额父任务积压导致的回查。
                page_size = (
                    MANAGED_RECOVERY_LIMIT_MAX
                    if scan.with_parent
                    else self.limit
                )
                counts["pages"] += 1
                stage, stage_started = "candidate_page", monotonic()
                rows = await self.work.rows(
                    running=False,
                    scope=scope,
                    full_parents=full_parents,
                    attempted=scan.attempted,
                    limit=page_size,
                    with_parent=scan.with_parent,
                )
                query_ms, with_parent = (
                    _elapsed_ms(stage_started),
                    scan.with_parent,
                )
                stage, stage_started = "page_claims", monotonic()
                before = counts.copy()
                page_result = await self._claim_scope_page(
                    rows,
                    page_size,
                    scan,
                    deliveries,
                    permit,
                    submit,
                )
                _scan_log(
                    scan_id,
                    "candidate_page",
                    scope=scope,
                    page=counts["pages"],
                    result=page_result,
                    page_size=page_size,
                    candidates=len(rows),
                    configured_page_size=self.limit,
                    parent_quota_filter=with_parent,
                    query_ms=query_ms,
                    claim_ms=_elapsed_ms(stage_started),
                    claimed=counts["claimed"] - before["claimed"],
                    checked=counts["checked"] - before["checked"],
                    inflight_skipped=counts["inflight_skipped"]
                    - before["inflight_skipped"],
                    quota_blocked=counts["quota_blocked"]
                    - before["quota_blocked"],
                )
                if page_result in {
                    "pool_full",
                    "candidates_exhausted",
                    "budget_reached",
                }:
                    break
            result = (
                "pool_full"
                if page_result == "pool_full"
                else "candidates_exhausted"
            )
            return counts["checked"]
        except asyncio.CancelledError:
            result = "cancelled"
            raise
        except Exception as exc:
            _scan_log(
                scan_id,
                "pool_failure",
                scope=scope,
                level=logging.WARNING,
                stage=stage,
                page=counts["pages"],
                error_type=type(exc).__name__,
                elapsed_ms=_elapsed_ms(stage_started),
            )
            raise
        finally:
            self._finish_scope_scan(
                scan_id,
                scope,
                result,
                counts,
                started,
                scan_started,
                totals,
            )

    def _finish_scope_scan(
        self,
        scan_id,
        scope,
        result,
        counts,
        started,
        scan_started,
        totals,
    ):
        deadline = (
            scan_started + self.dispatch_budget_seconds
            if scan_started is not None
            else None
        )
        finished = monotonic()
        budget_reached = deadline is not None and finished >= deadline
        if budget_reached and result in {
            "pool_full",
            "candidates_exhausted",
        }:
            result = "budget_reached"
        counts["budget_reached"] = int(budget_reached)
        if totals is not None:
            totals.update(counts)
        _scan_log(
            scan_id,
            "pool_end",
            scope=scope,
            result=result,
            pages=counts["pages"],
            checked=counts["checked"],
            claimed=counts["claimed"],
            quota_blocked=counts["quota_blocked"],
            inflight_skipped=counts["inflight_skipped"],
            elapsed_ms=int((finished - started) * 1000),
            scan_ms=(
                int((finished - scan_started) * 1000)
                if scan_started is not None
                else 0
            ),
            budget_ms=self.dispatch_budget_seconds * 1000,
            budget_reached=budget_reached,
            over_budget_ms=(
                int(max(0, finished - deadline) * 1000)
                if deadline is not None
                else 0
            ),
        )

    async def _claim_scope_page(
        self,
        rows,
        page_size,
        scan,
        deliveries,
        permit,
        submit,
    ):
        page_result = "next_page"
        for row in rows:
            if monotonic() >= scan.deadline:
                page_result = "budget_reached"
                break
            execution_id = row["execution_id"]
            scan.attempted.add(execution_id)
            if execution_id in deliveries:
                scan.counts["inflight_skipped"] += 1
                continue
            if _parent_quota_reached(row, scan.full_parents):
                scan.counts["quota_blocked"] += 1
                continue
            try:
                claim = await self.dispatcher.dispatch_registered(
                    execution_id,
                    capacity_permit=permit,
                    report_capacity=True,
                    submit_delivery=partial(submit, execution_id),
                    model_work=ModelWork.REFILL,
                )
            except ModelPoolFull:
                page_result = "pool_full"
                break
            except BatchWorkerQuotaReached as exc:
                scan.full_parents.add(exc.parent)
                scan.counts["quota_blocked"] += 1
                if not scan.with_parent:
                    scan.with_parent = True
                    page_result = "quota_filter_enabled"
                    break
            else:
                scan.counts["checked"] += 1
                if claim and claim.get("model_pool_filled"):
                    page_result = "pool_full"
                    break
        else:
            if len(rows) < page_size:
                page_result = "candidates_exhausted"
        return page_result

    async def _recover(self):
        rows = await self._execution_rows(running=True)
        for row in rows:
            await self.dispatcher.recover_registered(row["execution_id"])
        return len(rows)

    async def _maintain_model_runs(self, deliveries, model_work):
        started = monotonic()
        limit = (
            min(self.limit, INVALIDATION_PAGE_LIMIT)
            if model_work is ModelWork.INVALIDATED
            else self.limit
        )
        rows = await self.work.rows(
            running=False,
            model_work=model_work,
            limit=limit,
            attempted=tuple(deliveries),
        )
        claimed = 0

        def submit(execution_id, deliver):
            nonlocal claimed
            self._submit_delivery(deliveries, execution_id, deliver)
            claimed += 1

        for row in rows:
            execution_id = row["execution_id"]
            if execution_id not in deliveries:
                await self.dispatcher.dispatch_registered(
                    execution_id,
                    submit_delivery=partial(submit, execution_id),
                    model_work=model_work,
                )
        if rows:
            logger.info(
                "managed_dispatch_maintenance work=%s candidates=%s claimed=%s elapsed_ms=%s",
                model_work.value,
                len(rows),
                claimed,
                _elapsed_ms(started),
            )
        return claimed

    async def _dispatch_direct(self):
        rows = await self.work.rows(running=False, direct=True)
        for row in rows:
            await self.dispatcher.dispatch_registered(row["execution_id"])
        return len(rows)

    async def _temp_queue(self):
        return await recover_pushes(
            self.db,
            self.limit,
            read_retry_overrides=self.retry_overrides,
        )

    async def _sweep_temp_queue(self):
        return await sweep_cleared(self.db, self.limit)

    async def run_loop(
        self,
        *,
        stop_event,
        interval_seconds=2,
        temp_queue_clear_scan_interval_seconds=None,
    ):
        """各恢复工作域独立循环，长分发不阻塞执行派发和结果恢复。"""
        if interval_seconds <= 0:
            raise ValueError("invalid_managed_recovery_interval")
        clear_scan_interval = temp_queue_clear_scan_interval_seconds
        if clear_scan_interval is None:
            clear_scan_interval = interval_seconds
        if clear_scan_interval <= 0:
            raise ValueError("invalid_temp_queue_clear_scan_interval")
        lanes = (
            self.auto_pause.tick,
            self.settlement.tick,
            self._broadcasts,
            self._deletions,
            self._pauses,
            self._modes,
            self._cleanup,
            self.dependency_cleanup.tick,
            self.dependencies.expire_due,
            self.dependencies.tick,
            self._dispatch_direct,
            self._recover,
            self.daily_retry.tick,
            self._temp_queue,
        )
        if self.rechecks:
            lanes += (self.rechecks.tick,)
        tasks = [
            asyncio.create_task(
                self._run_lane(lane, stop_event, interval_seconds),
                name=f"managed-recovery:{lane.__name__}",
            )
            for lane in lanes
        ]
        tasks.append(
            asyncio.create_task(
                self._run_lane(
                    self._sweep_temp_queue,
                    stop_event,
                    clear_scan_interval,
                ),
                name="managed-recovery:_sweep_temp_queue",
            ),
        )
        tasks.append(
            asyncio.create_task(
                self._run_model_dispatch(stop_event, interval_seconds),
                name="managed-recovery:_dispatch",
            ),
        )
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def _model_lanes(self, deliveries):
        return (
            ("dispatched", partial(self._scan_model_pools, deliveries), 0),
            (
                "model_redelivery",
                partial(
                    self._maintain_model_runs,
                    deliveries,
                    ModelWork.REDELIVERY,
                ),
                0,
            ),
            (
                "model_invalidation",
                partial(
                    self._maintain_model_runs,
                    deliveries,
                    ModelWork.INVALIDATED,
                ),
                INVALIDATION_INTERVAL_SECONDS,
            ),
        )

    async def _run_model_dispatch(self, stop_event, interval):
        async with _model_deliveries() as deliveries:
            await asyncio.gather(
                *(
                    self._run_lane(
                        lane,
                        stop_event,
                        max(interval, minimum_interval),
                        name=name,
                    )
                    for name, lane, minimum_interval in self._model_lanes(
                        deliveries,
                    )
                ),
            )

    async def _run_lane(self, lane, stop_event, interval, *, name=None):
        name = name or lane.__name__
        while not stop_event.is_set():
            await self._isolated(name, lane)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass
