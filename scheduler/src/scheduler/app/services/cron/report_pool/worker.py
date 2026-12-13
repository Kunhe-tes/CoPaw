# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import logging
import os

from .....config.constant import REPORT_POOL_EXTERNAL_BASE_URL_ENV
from ..managed.capacity import ManagedCapacityGate
from ..scheduling_service import get_cron_scheduling_service
from .dispatcher import ReportPoolDispatcher, ReportPoolScope
from .external_client import ReportPoolExternalClient
from .retry import enqueue_due_auto_retries

logger = logging.getLogger(__name__)


class ReportPoolWorker:
    def __init__(self, db, *, interval_seconds: float = 2) -> None:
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
        while not stop_event.is_set():
            try:
                await self.dispatcher.recover_stale_claims()
                await enqueue_due_auto_retries(self.db)
            except Exception:
                logger.exception("报告池自动重试扫描失败")
            scopes = await self.db.fetch_all(
                "SELECT DISTINCT sap_id, source_id "
                "FROM swe_cron_report_pool_tasks "
                "WHERE status='queued' "
                "AND (not_before_at IS NULL OR not_before_at<=NOW())",
            )
            for row in scopes:
                if stop_event.is_set():
                    break
                try:
                    await self.dispatcher.dispatch_one(
                        ReportPoolScope(row["sap_id"], row["source_id"]),
                    )
                except Exception:
                    logger.exception(
                        "报告池派发巡检失败 sap_id=%s source_id=%s",
                        row.get("sap_id"),
                        row.get("source_id"),
                    )
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=self.interval_seconds,
                )
            except asyncio.TimeoutError:
                pass
