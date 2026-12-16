# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import logging
import os
from time import monotonic

from .....config.constant import REPORT_POOL_EXTERNAL_BASE_URL_ENV
from ..managed.capacity import ManagedCapacityGate
from ..scheduling_service import get_cron_scheduling_service
from .dispatcher import ReportPoolDispatcher
from .external_client import ReportPoolExternalClient
from .retry import enqueue_due_auto_retries

logger = logging.getLogger(__name__)
MAINTENANCE_INTERVAL_SECONDS = 2


class ReportPoolWorker:
    def __init__(self, db, *, interval_seconds: float = 1) -> None:
        self.db = db
        self.interval_seconds = interval_seconds
        self.dispatcher = ReportPoolDispatcher(
            db,
            ReportPoolExternalClient(
                os.environ.get(REPORT_POOL_EXTERNAL_BASE_URL_ENV, ""),
            ),
            ManagedCapacityGate(get_cron_scheduling_service()),
        )

    @staticmethod
    async def assert_storage_ready(db) -> None:
        await db.fetch_all(
            "SELECT id,enqueue_id,source_id,trace_id,job_id,skill_id,sap_id,bbk,"
            "custuid,status,retry_kind,attempt,task_id,index_synced,"
            "worker_feedback_used,dispatch_token FROM swe_cron_report_pool_tasks LIMIT 0",
        )

    async def run_loop(self, stop_event: asyncio.Event) -> None:
        deliveries: set[asyncio.Task] = set()
        try:
            await self._scan_until_stopped(stop_event, deliveries)
            await asyncio.gather(*deliveries)
        finally:
            for task in deliveries:
                task.cancel()
            await asyncio.gather(*deliveries, return_exceptions=True)

    async def _scan_until_stopped(self, stop_event, deliveries):
        next_maintenance_at = monotonic()
        while not stop_event.is_set():
            if monotonic() >= next_maintenance_at:
                await self._maintain_queue()
                next_maintenance_at = (
                    monotonic() + MAINTENANCE_INTERVAL_SECONDS
                )
            if await self._submit_due(stop_event, deliveries):
                continue
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=self.interval_seconds,
                )
            except asyncio.TimeoutError:
                pass

    async def _maintain_queue(self):
        try:
            await self.dispatcher.recover_stale_claims()
            await enqueue_due_auto_retries(self.db)
        except Exception:
            logger.exception("报告池自动重试扫描失败")

    async def _submit_due(self, stop_event, deliveries):
        rows = await self.db.fetch_all(
            "SELECT DISTINCT source_id FROM swe_cron_report_pool_tasks "
            "WHERE status='queued' "
            "AND (not_before_at IS NULL OR not_before_at<=NOW())",
        )
        if not rows:
            # 没有到期排队任务：记录 no_due，便于观测 1 秒等待扫描。
            logger.info("report_pool_dispatch_scan result=no_due")
            return 0
        submitted = 0
        for row in rows:
            if stop_event.is_set():
                break
            source_id = row["source_id"]
            try:
                submitted += await self._submit_source(source_id, deliveries)
            except Exception:
                logger.exception("报告池领取失败 source_id=%s", source_id)
        return submitted

    async def _submit_source(self, source_id, deliveries):
        started = monotonic()
        permit = await self.dispatcher.prepare_capacity(source_id)
        if permit is None:
            logger.info(
                "report_pool_dispatch_scan source_id=%s "
                "result=lease_unavailable elapsed_ms=%s",
                source_id,
                int((monotonic() - started) * 1000),
            )
            return 0
        outcome = await self.dispatcher.claim_batch_result(
            source_id,
            capacity_permit=permit,
        )
        rows = outcome.rows
        for row in rows:
            task = asyncio.create_task(self._deliver(row))
            deliveries.add(task)
            task.add_done_callback(deliveries.discard)
        # 区分 lease_unavailable/capacity_full/no_due/claimed；
        # claimed 时附带 available/claimed 数，不改变既有等待与优先级策略。
        logger.info(
            "report_pool_dispatch_scan source_id=%s result=%s "
            "effective_workers=%s available=%s claimed=%s inflight=%s "
            "elapsed_ms=%s",
            source_id,
            outcome.outcome,
            permit.policy["effective_workers"],
            outcome.available,
            outcome.claimed,
            len(deliveries),
            int((monotonic() - started) * 1000),
        )
        return len(rows)

    async def _deliver(self, row):
        try:
            await self.dispatcher.dispatch_claimed(row)
        except Exception:
            logger.exception("报告池派发失败 task_row_id=%s", row["id"])
