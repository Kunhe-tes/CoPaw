# -*- coding: utf-8 -*-
"""只读共库执行历史，幂等保存 Scheduler 自己的派发收敛事实。"""

import json
import logging
from datetime import timedelta

from ..scheduling_service import configured_dispatched_stale_seconds
from .auto_retry import AutoBatchRetry
from .batch_members import BatchRelationUnavailable
from .batch_retry_policy import BatchRetryPolicyUnavailable
from .daily_retry_policy import utc_time
from .executions import RUN_TABLE
from .operations import utc_now
from .storage import transaction, update
from .dispatch_events import append_run_event
from .run_accounting import direct_dispatch_sql

logger = logging.getLogger(__name__)
PROTOCOL = (
    "JSON_UNQUOTE(JSON_EXTRACT(r.dispatch_meta_json,'$.protocol'))="
    "'scheduler_managed_v1'"
)
WORKER_RUN = f"{PROTOCOL} AND NOT {direct_dispatch_sql('r')}"
SUBTASK_TERMINAL = "('SUC','FAIL','PART_SUC','TIMEOUT')"


def _history_matches(run, history):
    if history is None:
        return False
    try:
        meta = json.loads(history.get("meta") or "{}")
    except (TypeError, ValueError):
        return False
    expected = {
        "management_owner": "scheduler",
        "managed_execution_id": run["execution_id"],
        "source_id": run["source_id"],
        "agent_id": run["agent_id"],
    }
    return (
        isinstance(meta, dict)
        and history["job_id"] == run["job_id"]
        and history["tenant_id"] == run["tenant_id"]
        and history["status"] == "success"
        and all(meta.get(name) == value for name, value in expected.items())
    )


class ExecutionSettlement:
    def __init__(self, db, *, limit=32, clock=None, retry_overrides=None):
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError("invalid_cron_settlement_limit")
        self.db = db
        self.limit = limit
        self.clock = clock or utc_now
        self.retry = AutoBatchRetry(self.clock)
        self.retry_overrides = retry_overrides
        self.subtask_timeout = timedelta(
            seconds=max(60, configured_dispatched_stale_seconds()),
        )
        # 仅是巡检位置；不缓存权威状态，重启仍从共库重新观察。
        self.after = 0

    async def tick(self):
        settled, _ = await self.tick_counts()
        return settled

    async def tick_counts(self):
        rows = await self._candidates(self.after)
        if not rows and self.after:
            rows = await self._candidates(0)
        if rows:
            self.after = rows[-1]["queue_order"]
        overrides = None if self.retry_overrides else {}
        if self.retry_overrides and any(
            row["status"] == "error" or row["async_status"] == "error"
            for row in rows
        ):
            try:
                overrides = await self.retry_overrides()
            except BatchRetryPolicyUnavailable:
                overrides = None
        settled = retried = 0
        for row in rows:
            try:
                changed, retries = await self._settle(row, overrides)
            except BatchRelationUnavailable:
                # 关联修复前保持未结算，避免每轮重复告警。
                continue
            except Exception as exc:
                logger.warning(
                    "结算事务未完成 execution_id=%s error_type=%s",
                    row["execution_id"],
                    type(exc).__name__,
                )
                continue
            settled += changed
            retried += retries
        return settled, retried

    async def _candidates(self, after):
        # 正在等待的正常异步执行不占扫描限额；不一致历史通过轮转避免挡住后续行。
        return await self.db.fetch_all(
            f"SELECT r.execution_id,r.queue_order,r.status,e.async_status FROM {RUN_TABLE} r "
            "LEFT JOIN swe_cron_executions e ON e.id=r.history_execution_id "
            "WHERE r.settled_status IS NULL AND r.queue_order>%s "
            "AND (r.status IN ('error','skipped','cancelled') OR "
            "(r.status='success' AND (e.id IS NULL OR e.async_status IN ('success','error') "
            "OR (COALESCE(r.started_at,r.accepted_at,r.created_at)<=%s "
            "AND EXISTS (SELECT 1 FROM swe_cron_managed_batch_members m "
            "WHERE m.current_execution_id=r.execution_id))))) "
            f"AND {PROTOCOL} ORDER BY r.queue_order LIMIT %s",
            (after, self.clock() - self.subtask_timeout, self.limit),
        )

    async def _outcome(self, tx, run, has_members):
        if run["status"] != "success":
            return {
                "settled_status": run["status"],
                "settled_error_code": run.get("error_code"),
            }
        history = await tx.fetch_one(
            "SELECT job_id,tenant_id,status,async_status,trace_id,meta "
            "FROM swe_cron_executions WHERE id=%s FOR UPDATE",
            (run["history_execution_id"],),
        )
        if not _history_matches(run, history):
            logger.warning(
                "执行历史关联未确认，保留异步占位 execution_id=%s",
                run["execution_id"],
            )
            return None
        status = history["async_status"]
        if status not in ("success", "error"):
            started = (
                run["started_at"] or run["accepted_at"] or run["created_at"]
            )
            if (
                has_members
                and started
                and utc_time(started) <= self.clock() - self.subtask_timeout
            ):
                return {
                    "settled_status": "error",
                    "settled_error_code": "cron_async_subtasks_timeout",
                }
            return None
        outcome = {
            "settled_status": status,
            "settled_error_code": (
                "cron_async_subtasks_failed" if status == "error" else None
            ),
        }
        if history["trace_id"]:
            counts = await tx.fetch_one(
                "SELECT COUNT(*) AS total, "
                "COUNT(CASE WHEN status<>'SUC' AND "
                "INSTR(COALESCE(error_type,'') COLLATE utf8mb4_bin,'Prompt')>0 "
                "THEN 1 END) AS failures FROM swe_cron_subtasks "
                f"WHERE trace_id=%s AND task_type='list' AND status IN {SUBTASK_TERMINAL}",
                (history["trace_id"],),
            )
            if counts["total"]:
                outcome["subtask_success_count"] = (
                    counts["total"] - counts["failures"]
                )
                outcome["subtask_failure_count"] = counts["failures"]
        return outcome

    async def _settle(self, candidate, overrides):
        execution_id = candidate["execution_id"]
        targets = []
        if candidate["status"] == "error" or (
            candidate["status"] == "success"
            and candidate["async_status"] != "success"
        ):
            targets = await self.retry.targets(self.db, execution_id)
        resolved_models = await self.retry.prepare_models(
            self.db,
            targets,
            execution_id,
            overrides,
        )
        async with transaction(self.db) as tx:
            try:
                locked = await self.retry.lock_targets(tx, targets)
            except BatchRelationUnavailable:
                # Broken batch links prevent retry, but do not prevent settlement.
                locked = []
            run = await tx.fetch_one(
                f"SELECT r.* FROM {RUN_TABLE} r WHERE execution_id=%s AND {PROTOCOL} FOR UPDATE",
                (execution_id,),
            )
            if (
                not run
                or run["settled_status"] is not None
                or run["status"] != candidate["status"]
            ):
                return 0, 0
            outcome = await self._outcome(tx, run, bool(targets))
            if outcome is None:
                return 0, 0
            # 历史状态在候选读取后发生变化时，下一轮按最新失败状态获取批次锁。
            if (
                candidate["async_status"] == "success"
                and run["status"] == "success"
                and outcome["settled_status"] == "error"
            ):
                return 0, 0
            if not await self._save(tx, run, outcome):
                return 0, 0
            retries = 0
            if (
                outcome["settled_status"] == "error"
                and outcome["settled_error_code"]
                != "cron_async_subtasks_timeout"
            ):
                for target in locked:
                    try:
                        retries += await self.retry.retry_locked(
                            tx,
                            target,
                            execution_id,
                            overrides,
                            resolved_models.get(target[1]),
                        )
                    except BatchRelationUnavailable:
                        # Broken member links should not repeat the result scan.
                        continue
        return 1, retries

    async def _save(self, tx, run, outcome):
        now = self.clock()
        values = {
            **outcome,
            "settled_at": now,
            "updated_at": now,
            "version": run["version"] + 1,
        }
        changed = await update(
            tx,
            RUN_TABLE,
            values,
            "execution_id=%s AND version=%s AND settled_status IS NULL",
            (run["execution_id"], run["version"]),
        )
        if changed:
            await append_run_event(tx, {**run, **values}, "settled")
        return changed
