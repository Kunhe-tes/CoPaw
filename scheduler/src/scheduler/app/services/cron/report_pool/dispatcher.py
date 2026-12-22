# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from random import uniform
from uuid import uuid4

import httpx

from ..managed.storage import transaction
from .external_client import (
    ReportPoolDispatchResult,
    ReportPoolExternalClient,
)
from .pause import ALL_SKILLS, paused_skills

logger = logging.getLogger(__name__)
RUNNING_WRITE_ATTEMPTS = 3
OUTCOME_UNKNOWN = "report_dispatch_outcome_unknown"
UNKNOWN_REASON = "外部报告受理结果未知，确认原任务状态后可人工重试"
HANDOFF_TIMEOUT = 60
CLAIM_TIMEOUT = timedelta(minutes=5)
SCAN_CLAIMED = "claimed"
SCAN_CAPACITY_FULL = "capacity_full"
SCAN_NO_DUE = "no_due"
SCAN_LEASE_UNAVAILABLE = "lease_unavailable"


@dataclass(frozen=True)
class ClaimBatchOutcome:
    """一次渠道领取扫描的结果，用于区分补位可观测的四种分支。"""

    rows: list
    outcome: str
    available: int = 0
    claimed: int = 0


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

    async def prepare_capacity(self, source_id: str):
        return await self.capacity_gate.prepare(
            {
                "source_id": source_id,
                "provider_id": "report_pool",
                "model_id": "default",
            },
        )

    async def claim_batch(
        self,
        source_id: str,
        *,
        capacity_permit=None,
        limit: int | None = None,
    ):
        outcome = await self.claim_batch_result(
            source_id,
            capacity_permit=capacity_permit,
            limit=limit,
        )
        return outcome.rows

    async def claim_batch_result(
        self,
        source_id: str,
        *,
        capacity_permit=None,
        limit: int | None = None,
    ) -> ClaimBatchOutcome:
        """按渠道剩余额度批量领取，并返回可观测的扫描结果。"""
        permit = capacity_permit
        if permit is None:
            permit = await self.prepare_capacity(source_id)
        if permit is None:
            return ClaimBatchOutcome(
                rows=[],
                outcome=SCAN_LEASE_UNAVAILABLE,
            )
        async with transaction(self.db) as tx:
            if not await self.capacity_gate.lock(tx, permit):
                return ClaimBatchOutcome(
                    rows=[],
                    outcome=SCAN_LEASE_UNAVAILABLE,
                )
            paused = await paused_skills(tx, source_id)
            if ALL_SKILLS in paused:
                return ClaimBatchOutcome(rows=[], outcome=SCAN_NO_DUE)
            # Report pool capacity is shared by source and has no run ID to exclude.
            available = await self.capacity_gate.available(tx, permit, {})
            if limit is not None:
                available = min(available, limit)
            candidates = (
                "FROM swe_cron_report_pool_tasks t FORCE INDEX (idx_report_pool_source_queue) "
                "WHERE t.source_id=%s AND t.status='queued' "
                "AND (t.not_before_at IS NULL OR t.not_before_at<=%s) "
            )
            if paused:
                marks = ",".join("%s" for _ in paused)
                candidates += f"AND t.skill_id NOT IN ({marks}) "
            now = datetime.now()
            params = (source_id, now, *paused)
            if available <= 0:
                # 额度已满时再区分是否真有到期排队，供补位观测：
                # capacity_full=有到期排队但剩余额度 0；no_due=没有到期排队。
                due = await tx.fetch_one(
                    f"SELECT t.id {candidates}LIMIT 1",
                    params,
                )
                return ClaimBatchOutcome(
                    rows=[],
                    outcome=SCAN_CAPACITY_FULL if due else SCAN_NO_DUE,
                )
            rows = await tx.fetch_all(
                f"SELECT t.* {candidates}"
                "ORDER BY job_level DESC, enqueue_time ASC, id ASC "
                "LIMIT %s FOR UPDATE",
                (*params, available),
            )
            if not rows:
                return ClaimBatchOutcome(
                    rows=[],
                    outcome=SCAN_NO_DUE,
                    available=available,
                )
            ids = tuple(row["id"] for row in rows)
            placeholders = ", ".join(["%s"] * len(ids))
            # Dispatch ownership is checked by row ID and token together.
            token = uuid4().hex
            changed = await tx.execute(
                "UPDATE swe_cron_report_pool_tasks SET status='dispatching', "
                "started_at=%s, updated_at=%s, dispatch_token=%s, error_type=NULL "
                f"WHERE id IN ({placeholders}) AND status='queued'",
                (now, now, token, *ids),
            )
            if changed != len(rows):
                raise RuntimeError("report_pool_incomplete_batch_claim")
            claimed_rows = [{**row, "dispatch_token": token} for row in rows]
            return ClaimBatchOutcome(
                rows=claimed_rows,
                outcome=SCAN_CLAIMED,
                available=available,
                claimed=len(claimed_rows),
            )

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

    async def dispatch_one(self, source_id: str):
        rows = await self.claim_batch(source_id, limit=1)
        if not rows:
            return None
        return await self.dispatch_claimed(rows[0])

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
        changed = await self._mark_running(identity, result)
        if not changed:
            logger.warning(
                "报告池领取已失效，未回写运行状态 task_row_id=%s task_id=%s",
                row["id"],
                result.task_id,
            )
            return None
        return {
            "id": row["id"],
            "status": "running",
            "task_id": result.task_id,
        }

    async def _mark_running(
        self,
        identity,
        result: ReportPoolDispatchResult,
    ) -> int:
        # The external service has accepted the request. Retry only its DB write.
        attempt = 1
        while True:
            try:
                async with transaction(self.db) as tx:
                    return await tx.execute(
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
            except Exception as exc:
                if (
                    getattr(exc, "errno", None) != 1213
                    or attempt == RUNNING_WRITE_ATTEMPTS
                ):
                    logger.error(
                        "外部报告已受理，回写运行状态失败 task_row_id=%s task_id=%s",
                        identity[0],
                        result.task_id,
                    )
                    raise
                await asyncio.sleep(uniform(0.025, 0.05) * attempt)
                attempt += 1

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
