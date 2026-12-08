# -*- coding: utf-8 -*-
"""Persist one batch-scoped request to prefer future Worker claims."""

import hashlib

from .batch_failures import read_batch
from .batch_pause import lock_batch
from .batch_worker_ratio import BATCH_LINK, EXECUTION_LINK
from .dispatch_events import (
    BATCH_WORKER_PREEMPTION,
    EVENTS,
    preemption_key_prefix,
)
from .executions import RUN_TABLE
from .operations import IDENTITY_FIELDS, utc_now
from .run_accounting import occupied_run_sql, text_run_sql
from .storage import insert, transaction


class WorkerPreemptionUnavailable(Exception):
    pass


async def preempt_workers(db, caller, batch_id):
    receipt = await read_batch(db, caller, batch_id)
    if receipt.get("origin", "cron") != "cron":
        raise LookupError("cron_batch_not_found")
    digest = hashlib.sha256(receipt["receipt_id"].encode()).hexdigest()
    key = preemption_key_prefix(receipt["source_id"]) + digest[:40]
    async with transaction(db) as tx:
        # 先锁来源的模型池，再锁父任务与批次。领取也先锁模型池再建立读快照。
        await tx.fetch_all(
            "SELECT provider_id,model_id FROM swe_cron_dispatch_scope_leases "
            "WHERE source_id=%s ORDER BY provider_id,model_id FOR UPDATE",
            (receipt["source_id"],),
        )
        locked = await lock_batch(tx, receipt)
        if not locked or locked["source_id"] != caller.source_id:
            raise LookupError("cron_batch_not_found")
        existing = await tx.fetch_one(
            f"SELECT event_id FROM {EVENTS} WHERE event_key=%s", (key,)
        )
        if not existing:
            if locked["batch_paused"] or not await _has_worker_members(
                tx, receipt
            ):
                raise WorkerPreemptionUnavailable(
                    "cron_batch_preemption_unavailable"
                )
            await insert(
                tx,
                EVENTS,
                {
                    "event_id": key,
                    "event_key": key,
                    **{name: receipt[name] for name in IDENTITY_FIELDS},
                    "batch_id": receipt["batch_id"],
                    "event_type": BATCH_WORKER_PREEMPTION,
                    "actor_id": caller.actor_id,
                    "occurred_at": utc_now(),
                    "details_json": "{}",
                },
            )
    return {"batch_id": receipt["batch_id"], "worker_preempted": True}


async def _has_worker_members(db, receipt):
    return await db.fetch_one(
        f"SELECT r.execution_id FROM {RUN_TABLE} r JOIN ({BATCH_LINK}) ON {EXECUTION_LINK} "
        "WHERE c.receipt_id=%s AND "
        f"(r.status IN ('queued','dispatch_failed') OR {occupied_run_sql('r')}) "
        f"AND NOT {text_run_sql('r')} LIMIT 1",
        (receipt["receipt_id"],),
    )
