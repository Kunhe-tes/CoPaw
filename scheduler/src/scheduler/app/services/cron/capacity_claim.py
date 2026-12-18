# -*- coding: utf-8 -*-
"""Capacity reservation on the existing model-scope lease row."""

from typing import Mapping
from datetime import datetime
from .managed.run_accounting import direct_dispatch_sql, occupied_run_sql

# 仅由新版后台在完整表结构校验后启用，不是新增运维配置。
# 旧部署没有新表时沿用原统计，不探测或自动创建业务表。
MANAGED_CAPACITY_ACCOUNTING = False
# 仅后台就绪时为待运行任务让位；启动失败仍必须统计已有执行的真实占用。
MANAGED_PRIORITY_ENABLED = False


def enable_managed_capacity_accounting():
    """新运行时已就绪后，将其持久在途占位纳入共用模型池。"""
    global MANAGED_CAPACITY_ACCOUNTING
    MANAGED_CAPACITY_ACCOUNTING = True


def set_managed_priority(enabled):
    global MANAGED_PRIORITY_ENABLED
    MANAGED_PRIORITY_ENABLED = enabled


async def _managed_occupants(cur, scope, exclude_execution_id=None):
    await cur.execute(
        "SELECT COUNT(*) AS count FROM swe_cron_execution_runs r "
        "WHERE r.source_id=%s AND r.provider_id=%s AND r.model_id=%s "
        f"AND {occupied_run_sql('r')} AND NOT {direct_dispatch_sql('r')} "
        "AND r.execution_id<>%s "
        "AND JSON_UNQUOTE(JSON_EXTRACT(r.dispatch_meta_json,'$.protocol'))="
        "'scheduler_managed_v1'",
        (*scope, exclude_execution_id or ""),
    )
    rows = await cur.fetchall()
    return int(row_values(rows[0], ("count",))[0])


def row_values(row, names):
    return [row[name] for name in names] if isinstance(row, Mapping) else row


async def available_capacity(cur, scope, owner, now, policy, *, exclude_execution_id=None):
    available, _ = await capacity_snapshot(
        cur, scope, owner, now, policy, exclude_execution_id=exclude_execution_id,
    )
    return available


async def capacity_snapshot(
    cur,
    scope,
    owner,
    now,
    policy,
    *,
    exclude_execution_id=None,
):
    await cur.execute(
        "SELECT lock_owner, lease_expires_at "
        "FROM swe_cron_dispatch_scope_leases "
        "WHERE source_id=%s AND provider_id=%s AND model_id=%s FOR UPDATE",
        scope,
    )
    rows = await cur.fetchall()
    if not rows:
        return 0, 0
    lock_owner, expires = row_values(
        rows[0],
        ("lock_owner", "lease_expires_at"),
    )
    if isinstance(expires, str):
        expires = datetime.fromisoformat(expires)
    if lock_owner != owner or not expires or expires < now:
        return 0, 0
    await cur.execute(
        "SELECT effective_workers FROM swe_cron_dispatch_worker_capacity "
        "WHERE source_id=%s AND provider_id=%s AND model_id=%s "
        "AND strategy_id=%s "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (*scope, policy["strategy_id"]),
    )
    rows = await cur.fetchall()
    capacity = (
        int(row_values(rows[0], ("effective_workers",))[0])
        if rows
        else policy["effective_workers"]
    )
    capacity = max(policy["min_workers"], min(policy["max_workers"], capacity))
    managed = await _managed_occupants(cur, scope, exclude_execution_id)
    return max(0, capacity - managed), capacity


async def _mark_feedback_used(cur, samples):
    for key, table, id_column in (
        ("managed_runs", "swe_cron_execution_runs", "execution_id"),
        ("report_pool_tasks", "swe_cron_report_pool_tasks", "id"),
    ):
        ids = sorted(samples.get(key, []))
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ", ".join(["%s"] * len(chunk))
            await cur.execute(
                f"UPDATE {table} SET worker_feedback_used=1 "
                f"WHERE worker_feedback_used=0 AND {id_column} IN ({placeholders})",
                tuple(chunk),
            )
            if cur.rowcount != len(chunk):
                raise RuntimeError(
                    "Cron capacity feedback changed before publication",
                )


async def write_capacity(db, sql, params, *, feedback_samples=None):
    """Publish a capacity decision under the same lock used by claimers."""
    owner, source, provider, model = params[:4]
    async with db.acquire() as conn:
        await conn.begin()
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT lock_owner, lease_expires_at "
                    "FROM swe_cron_dispatch_scope_leases "
                    "WHERE source_id=%s AND provider_id=%s AND model_id=%s "
                    "FOR UPDATE",
                    (source, provider, model),
                )
                rows = await cur.fetchall()
                lease = (
                    row_values(rows[0], ("lock_owner", "lease_expires_at"))
                    if rows
                    else (None, None)
                )
                if lease[0] != owner or not lease[1] or lease[1] < params[-1]:
                    raise RuntimeError("Capacity scope lease lost")
                if feedback_samples:
                    await _mark_feedback_used(cur, feedback_samples)
                await cur.execute(sql, params)
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise
