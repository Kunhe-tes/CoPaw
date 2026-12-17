# -*- coding: utf-8 -*-
"""提供已登记新版批成员的自动重试判定，不扫描失败记录。"""

import json
from datetime import datetime, timedelta, timezone

from .batch_failures import display_error_messages, member_rows
from .batch_follow import read_batch_follow_level
from .temp_queue_control import TEMP_ORIGIN, WATERMARK, read_control
from .batch_members import MEMBERS, RECEIPTS, BatchRelationUnavailable
from .batch_pause import lock_batch
from .batch_retry import BatchRetryGrant, BatchRetryService, _utc
from .batch_retry_policy import BatchRetryPolicyUnavailable, max_batch_attempts
from .definition import request_hash
from .dispatch_events import append_run_event
from .failure_policy import is_model_failure
from .executions import ExecutionConflict, JOB_WHERE
from .identity import CallerIdentity
from .operations import IDENTITY_FIELDS, utc_now
from .model_resolution import resolve_agent_model

RETRY_DELAY_SECONDS = 300


class AutoRetryModelUnavailable(RuntimeError):
    """Retry model resolution must be completed before opening the transaction."""


def _naive(value):
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return _utc(parsed).replace(tzinfo=None)


class AutoBatchRetry:
    def __init__(self, clock=utc_now):
        self.clock = clock

    @staticmethod
    async def targets(db, execution_id):
        # 普通执行也可被真实批次复用，不能仅依据 dispatch_meta_json 判定。
        return await db.fetch_all(
            "SELECT p.receipt_id,p.batch_id,p.members_json,p.batch_paused,"
            "p.kind,p.status,p.origin,"
            "p.tenant_id,p.source_id,p.agent_id,p.job_id,m.member_id,m.job_id AS target_job_id,"
            "m.tenant_id AS target_tenant_id,m.agent_id AS target_agent_id "
            f"FROM {MEMBERS} m LEFT JOIN {RECEIPTS} p ON p.batch_id=m.batch_id "
            "AND p.source_id=m.source_id AND p.kind='batch' AND p.status='accepted' "
            "WHERE m.current_execution_id=%s ORDER BY m.batch_id,m.member_id",
            (execution_id,),
        )

    async def lock_targets(self, tx, targets):
        locked = []
        for target in targets:
            if not target["receipt_id"]:
                raise BatchRelationUnavailable("cron_batch_receipt_missing")
            control = (
                await read_control(tx, target["source_id"], lock=True)
                if target.get("origin") == TEMP_ORIGIN
                else None
            )
            receipt = await lock_batch(tx, target)
            if not receipt or any(
                receipt.get(k) != target.get(k)
                for k in (
                    *IDENTITY_FIELDS,
                    "batch_id",
                    "origin",
                    "kind",
                    "status",
                )
            ):
                raise BatchRelationUnavailable("cron_batch_receipt_changed")
            locked.append((receipt, target["member_id"], control))
        if targets:
            first = targets[0]
            key = (
                first["target_tenant_id"],
                first["source_id"],
                first["target_agent_id"],
                first["target_job_id"],
            )
            if key != tuple(first[name] for name in IDENTITY_FIELDS):
                await tx.fetch_one(
                    f"SELECT job_id FROM swe_cron_jobs_v2 WHERE {JOB_WHERE} FOR UPDATE",
                    key,
                )
        return locked

    async def prepare_models(self, db, targets, execution_id, overrides):
        """Resolve Agent models before acquiring transaction locks."""
        resolved = {}
        for target in targets:
            if target.get("origin") == TEMP_ORIGIN or not target.get(
                "receipt_id",
            ):
                continue
            model = await self._prepare_target_model(
                db,
                target,
                execution_id,
                overrides,
            )
            if model is not None:
                resolved[target["member_id"]] = model
        return resolved

    async def _prepare_target_model(
        self,
        db,
        target,
        execution_id,
        overrides,
    ):
        try:
            rows = await member_rows(
                db,
                target,
                member_ids=(target["member_id"],),
            )
        except BatchRelationUnavailable:
            return None
        if not rows:
            return None
        row = dict(rows[0])
        if not self._preflight_current(row, execution_id):
            return None
        # Mirror the async failure before settlement commits it.
        if row["status"] == "success" and row["settled_status"] is None:
            row["settled_status"] = "error"
            row["settled_error_code"] = "cron_async_subtasks_failed"
        attempts = (
            max_batch_attempts(overrides, row["source_id"])
            if overrides is not None
            else 0
        )
        if not await self._eligible(db, row, attempts):
            return None
        if row["enqueued_state_version"] < (
            row.get("current_queue_invalidation_version") or 0
        ):
            return None
        definition = await db.fetch_one(
            f"SELECT spec_json,creator_user_id,tenant_id,source_id,agent_id "
            f"FROM swe_cron_jobs_v2 WHERE {JOB_WHERE}",
            tuple(row[name] for name in IDENTITY_FIELDS),
        )
        if definition is None:
            return None
        spec = json.loads(definition["spec_json"])
        if spec.get("task_type") != "agent":
            return None
        return await resolve_agent_model(definition, spec)

    @staticmethod
    def _preflight_current(row, execution_id):
        return (
            row["execution_id"] == execution_id
            and row["definition_version"] == row["current_definition_version"]
            and row["current_pause_reason"]
            not in {"auto_unread_threshold", "manual"}
        )

    async def retry_locked(
        self,
        tx,
        target,
        execution_id,
        overrides,
        resolved_model=None,
    ):
        receipt, member_id, control = target
        # 批次暂停只阻止派发，单任务暂停仍终止本次重试。
        rows = await member_rows(
            tx,
            receipt,
            lock=True,
            member_ids=(member_id,),
        )
        row = rows[0]
        if row["execution_id"] != execution_id:
            return False
        if row["definition_version"] != row["current_definition_version"]:
            return False
        attempts = (
            max_batch_attempts(overrides, row["source_id"])
            if overrides is not None
            else None
        )
        if not await self._eligible(tx, row, attempts):
            return False
        reason = row["current_pause_reason"]
        if reason in {"auto_unread_threshold", "manual"}:
            await append_run_event(
                tx,
                {**row, "updated_at": self.clock()},
                "auto_retry_blocked",
                {
                    "reason": reason,
                    "business_attempt": row["business_attempt"],
                },
            )
            return False
        watermark = (
            WATERMARK if control is not None else "queue_invalidation_version"
        )
        if row["enqueued_state_version"] < (
            row.get(f"current_{watermark}") or 0
        ):
            return False
        if overrides is None:
            raise BatchRetryPolicyUnavailable(
                "cron_batch_retry_config_unavailable",
            )
        if (
            control is None
            and row.get("temp_queue_generation") is None
            and json.loads(row["current_spec_json"]).get("task_type")
            == "agent"
            and resolved_model is None
        ):
            raise AutoRetryModelUnavailable("cron_retry_model_not_prepared")
        try:
            return await self._enqueue(
                tx,
                receipt,
                row,
                control=control,
                resolved_model=resolved_model,
            )
        except ExecutionConflict as exc:
            if str(exc) not in {
                "cron_job_deleted",
                "cron_job_not_ready",
                "cron_job_disabled",
                "cron_job_outside_date_range",
                "cron_definition_version_conflict",
            }:
                raise
            return False

    @staticmethod
    async def _eligible(tx, row, max_attempts):
        failed = row["status"] == "error" or (
            row["status"] == "success" and row["settled_status"] == "error"
        )
        if not failed or (
            max_attempts is not None
            and row["business_attempt"] >= max_attempts
        ):
            return False
        await display_error_messages(tx, [row])
        return is_model_failure(row, row.get("_history"))

    async def _enqueue(
        self,
        tx,
        receipt,
        row,
        *,
        control=None,
        resolved_model=None,
    ):
        key = tuple(row[name] for name in IDENTITY_FIELDS)
        caller = CallerIdentity(*key[:3], row["actor_id"])
        digest = request_hash(
            [
                "auto_retry",
                receipt["batch_id"],
                row["member_id"],
                row["execution_id"],
            ],
        )
        finished = (
            row["finished_at"]
            if row["status"] == "error"
            else row["settled_at"]
        )
        due = _naive(finished or self.clock()) + timedelta(
            seconds=RETRY_DELAY_SECONDS,
        )
        run = await BatchRetryService._enqueue(
            tx,
            caller,
            row,
            receipt["batch_id"],
            digest,
            follow_level=(
                await read_batch_follow_level(tx, receipt)
                if control is None
                else 0
            ),
            temp_generation=(
                control["generation"] if control is not None else None
            ),
            grant=BatchRetryGrant(key, require_manager=False),
            retry_at=due.replace(tzinfo=timezone.utc),
            resolved_model=resolved_model,
        )
        await append_run_event(
            tx,
            run,
            "auto_retry_scheduled",
            {
                "business_attempt": row["business_attempt"] + 1,
                "previous_execution_id": row["execution_id"],
            },
        )
        return True
