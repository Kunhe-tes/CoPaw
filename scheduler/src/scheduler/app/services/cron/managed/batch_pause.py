# -*- coding: utf-8 -*-
"""Pause one accepted batch without changing job definitions or timers."""

from .batch_failures import read_batch
from .batch_members import MEMBERS, RECEIPTS
from .executions import JOB_WHERE, RUN_TABLE
from .operations import IDENTITY_FIELDS, utc_now
from .storage import transaction


async def batch_for_execution(db, row):
    # Ordinary callbacks may own a run subsequently reused by a real batch.
    return await db.fetch_one(
        f"SELECT c.* FROM {RECEIPTS} c JOIN {MEMBERS} m "
        "ON m.batch_id=c.batch_id AND m.source_id=c.source_id "
        "WHERE c.source_id=%s "
        "AND c.kind='batch' AND c.status='accepted' "
        "AND m.current_execution_id=%s "
        "ORDER BY c.batch_paused DESC,c.batch_id LIMIT 1",
        (row["source_id"], row["execution_id"]),
    )


async def lock_batch(tx, receipt):
    # Same parent-definition -> receipt -> target-definition order as retries.
    await tx.fetch_one(
        f"SELECT job_id FROM swe_cron_jobs_v2 WHERE {JOB_WHERE} FOR UPDATE",
        tuple(receipt[name] for name in IDENTITY_FIELDS),
    )
    return await tx.fetch_one(
        f"SELECT * FROM {RECEIPTS} WHERE receipt_id=%s FOR UPDATE",
        (receipt["receipt_id"],),
    )


async def set_batch_paused(db, caller, batch_id, paused):
    receipt = await read_batch(db, caller, batch_id)
    if receipt.get("origin", "cron") != "cron":
        raise LookupError("cron_batch_not_found")
    async with transaction(db) as tx:
        await lock_batch(tx, receipt)
        # Recheck ownership and receipt state after the lock.
        current = await read_batch(tx, caller, batch_id, lock=True)
        await tx.execute(
            f"UPDATE {RECEIPTS} SET batch_paused=%s WHERE receipt_id=%s",
            (int(paused), current["receipt_id"]),
        )
    return {"batch_id": batch_id, "batch_paused": paused}


class SkipRemainingConflict(Exception):
    """The paused batch changed since the manager opened the confirmation."""


# Only untouched first attempts belong to this operation. A shared execution
# must remain available to its other batch, even if that batch is paused too.
_SKIPPABLE = (
    "status='queued' AND dispatch_attempt=0 AND dispatch_owner='' "
    "AND dispatch_lease_until IS NULL AND accepted_at IS NULL AND started_at IS NULL "
    "AND (execution_id,tenant_id COLLATE utf8mb4_bin,source_id COLLATE utf8mb4_bin,"
    "agent_id COLLATE utf8mb4_bin,job_id COLLATE utf8mb4_bin) IN ("
    "SELECT m.current_execution_id,m.tenant_id,m.source_id,m.agent_id,m.job_id "
    f"FROM {MEMBERS} m WHERE m.source_id=%s AND m.batch_id=%s "
    "AND m.business_attempt=1 AND m.initial_execution_id=m.current_execution_id "
    f"AND NOT EXISTS (SELECT 1 FROM {MEMBERS} other "
    "WHERE other.current_execution_id=m.current_execution_id "
    "AND other.batch_id<>m.batch_id))"
)


def _require_paused(receipt):
    if receipt["origin"] != "cron":
        raise LookupError("cron_batch_not_found")
    if not receipt["batch_paused"]:
        raise SkipRemainingConflict("cron_batch_not_paused")


async def preview_skip_remaining(db, caller, batch_id):
    receipt = await read_batch(db, caller, batch_id)
    _require_paused(receipt)
    row = await db.fetch_one(
        f"SELECT COUNT(*) AS skippable FROM {RUN_TABLE} WHERE {_SKIPPABLE}",
        (caller.source_id, batch_id),
    )
    return {"batch_id": batch_id, "skippable": row["skippable"]}


async def skip_remaining(db, caller, batch_id, expected_count):
    receipt = await read_batch(db, caller, batch_id)
    _require_paused(receipt)
    async with transaction(db) as tx:
        await lock_batch(tx, receipt)
        current = await read_batch(tx, caller, batch_id, lock=True)
        _require_paused(current)
        now = utc_now()
        skipped = await tx.execute(
            f"UPDATE {RUN_TABLE} SET status='skipped',"
            "error_code='cron_batch_manually_skipped',finished_at=%s,"
            f"updated_at=%s,version=version+1 WHERE {_SKIPPABLE}",
            (now, now, caller.source_id, batch_id),
        )
        if skipped != expected_count:
            raise SkipRemainingConflict("cron_batch_skip_count_changed")
        await tx.execute(
            f"UPDATE {RECEIPTS} SET batch_paused=0 WHERE receipt_id=%s",
            (current["receipt_id"],),
        )
    return {"batch_id": batch_id, "skipped": skipped, "batch_paused": False}
