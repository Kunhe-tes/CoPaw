# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

import httpx

from ..managed.storage import transaction
from .external_client import (
    ReportPoolDispatchResult,
    ReportPoolExternalClient,
)

OUTCOME_UNKNOWN = "report_dispatch_outcome_unknown"
UNKNOWN_REASON = "外部报告受理结果未知，确认原任务状态后可人工重试"
HANDOFF_TIMEOUT = 60
CLAIM_TIMEOUT = timedelta(minutes=5)


@dataclass(frozen=True)
class ReportPoolScope:
    sap_id: str
    source_id: str


class ReportPoolDispatcher:
    """Claim and dispatch report-pool rows through the external service."""

    def __init__(
        self,
        db,
        client: ReportPoolExternalClient,
        capacity_gate,
    ) -> None:
        self.db = db
        self.client = client
        self.capacity_gate = capacity_gate

    async def claim_one(self, scope: ReportPoolScope):
        now = datetime.now()
        permit = await self.capacity_gate.prepare(
            {
                "source_id": scope.source_id,
                "provider_id": "report_pool",
                "model_id": "default",
            },
        )
        if permit is None:
            return None
        async with transaction(self.db) as tx:
            if not await self.capacity_gate.lock(tx, permit):
                return None
            row = await tx.fetch_one(
                "SELECT * FROM swe_cron_report_pool_tasks "
                "WHERE sap_id=%s AND source_id=%s AND status='queued' "
                "AND (not_before_at IS NULL OR not_before_at<=%s) "
                "ORDER BY job_level DESC, enqueue_time ASC, id ASC "
                "LIMIT 1 FOR UPDATE",
                (scope.sap_id, scope.source_id, now),
            )
            if row is None:
                return None
            if await self.capacity_gate.available(tx, permit, row) <= 0:
                return None
            token = uuid4().hex
            changed = await tx.execute(
                "UPDATE swe_cron_report_pool_tasks SET status='dispatching', "
                "started_at=%s, updated_at=%s, dispatch_token=%s, error_type=NULL "
                "WHERE id=%s AND status='queued'",
                (now, now, token, row["id"]),
            )
            return {**row, "dispatch_token": token} if changed else None

    async def recover_stale_claims(self) -> None:
        now = datetime.now()
        cutoff = now - CLAIM_TIMEOUT
        # A legacy claim has no token, so it may already have reached the service.
        await self.db.execute(
            "UPDATE swe_cron_report_pool_tasks SET status='failed', "
            "error_type=%s,error_reason=%s,finished_at=%s,updated_at=%s,dispatch_token=NULL "
            "WHERE status='dispatching' AND COALESCE(updated_at,started_at,created_at)<=%s "
            "AND (dispatch_token IS NULL OR error_type='report_dispatch_started')",
            (OUTCOME_UNKNOWN, UNKNOWN_REASON, now, now, cutoff),
        )
        await self.db.execute(
            "UPDATE swe_cron_report_pool_tasks SET status='queued', "
            "started_at=NULL,updated_at=%s,dispatch_token=NULL "
            "WHERE status='dispatching' AND COALESCE(updated_at,started_at,created_at)<=%s "
            "AND dispatch_token IS NOT NULL AND error_type IS NULL",
            (now, cutoff),
        )

    async def dispatch_one(self, scope: ReportPoolScope):
        row = await self.claim_one(scope)
        if row is None:
            return None
        return await self.dispatch_claimed(row)

    async def dispatch_claimed(self, row):
        identity = (row["id"], row["dispatch_token"])
        changed = await self.db.execute(
            "UPDATE swe_cron_report_pool_tasks "
            "SET error_type='report_dispatch_started', updated_at=%s "
            "WHERE id=%s AND dispatch_token=%s AND status='dispatching' AND error_type IS NULL",
            (datetime.now(), *identity),
        )
        if not changed:
            return None
        try:
            result = await asyncio.wait_for(
                self.client.dispatch(
                    cust_uid=row["custuid"],
                    skill_id=row["skill_id"],
                    sap_id=row["sap_id"],
                    trace_id=row["trace_id"],
                    factory_trace_id=row["factory_trace_id"],
                ),
                timeout=HANDOFF_TIMEOUT,
            )
        except Exception as exc:
            cause = exc.__cause__ or exc
            unknown = isinstance(
                cause,
                (TimeoutError, httpx.TransportError),
            ) and not isinstance(
                cause,
                (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout),
            )
            await self._mark_failed(
                identity,
                OUTCOME_UNKNOWN if unknown else type(exc).__name__,
                UNKNOWN_REASON if unknown else str(exc),
            )
            return {"id": row["id"], "status": "failed"}
        await self._mark_running(identity, result)
        return {
            "id": row["id"],
            "status": "running",
            "task_id": result.task_id,
        }

    async def _mark_running(self, identity, result: ReportPoolDispatchResult):
        async with transaction(self.db) as tx:
            await tx.execute(
                "UPDATE swe_cron_report_pool_tasks SET status='running', "
                "task_id=%s, template_id=%s, template_result_id=%s, result_id=%s, "
                "updated_at=%s, error_type=NULL, dispatch_token=NULL "
                "WHERE id=%s AND dispatch_token=%s AND status='dispatching'",
                (
                    result.task_id,
                    result.template_id,
                    result.template_result_id,
                    result.result_id,
                    datetime.now(),
                    *identity,
                ),
            )

    async def _mark_failed(self, identity, error_type: str, reason: str):
        async with transaction(self.db) as tx:
            await tx.execute(
                "UPDATE swe_cron_report_pool_tasks SET status='failed', "
                "finished_at=%s, error_type=%s, error_reason=%s, updated_at=%s, dispatch_token=NULL "
                "WHERE id=%s AND dispatch_token=%s AND status='dispatching'",
                (
                    datetime.now(),
                    error_type[:128],
                    reason[:2048],
                    datetime.now(),
                    *identity,
                ),
            )
