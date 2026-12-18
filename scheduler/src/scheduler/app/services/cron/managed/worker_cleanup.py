# -*- coding: utf-8 -*-
"""清理已确认的共享 Worker 占位，保留执行及审计记录。"""

import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from .batch_failures import require_manager
from .dispatch_events import (
    WORKER_CLEARED,
    WORKER_CLEARED_MESSAGE,
    append_run_event,
)
from .operations import utc_now
from .repository import IDENTITY_FIELDS
from .run_accounting import direct_dispatch_sql, occupied_run_sql
from .settlement import PROTOCOL
from .storage import transaction, update

RUNS = "swe_cron_execution_runs"
JOB_KEY = " AND ".join(
    f"{name}=%s AND {name} COLLATE utf8mb4_bin=%s" for name in IDENTITY_FIELDS
)
MANAGED_ACTIVE = f"{PROTOCOL} AND {occupied_run_sql('r')} AND NOT {direct_dispatch_sql('r')}"


class LegacyWorkerTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int = Field(gt=0)
    attempt_count: int = Field(ge=0)
    batch_id: str = Field(min_length=1, max_length=128)


class WorkerCleanupTargets(BaseModel):
    model_config = ConfigDict(extra="forbid")
    managed: list[Annotated[str, Field(min_length=1, max_length=128)]]
    legacy: list[LegacyWorkerTarget]


def _pool_filter(provider_id, model_id):
    conditions, params = [], []
    for column, value in zip(
        ("provider_id", "model_id"),
        (provider_id, model_id),
    ):
        if value is not None:
            conditions.append(f"{column} COLLATE utf8mb4_bin=%s")
            params.append(value)
    return "".join(f" AND {condition}" for condition in conditions), tuple(
        params,
    )


async def worker_cleanup_targets(db, caller, provider_id, model_id):
    require_manager(caller)
    scope = (caller.source_id, caller.source_id)
    pool, params = _pool_filter(provider_id, model_id)
    async with transaction(db) as tx:
        managed = await tx.fetch_all(
            f"SELECT r.execution_id FROM {RUNS} r "
            "WHERE r.source_id=%s AND r.source_id COLLATE utf8mb4_bin=%s "
            f"AND {MANAGED_ACTIVE}{pool} ORDER BY r.execution_id",
            (*scope, *params),
        )
    return {
        "managed": [row["execution_id"] for row in managed],
        "legacy": [],
    }


async def cleanup_workers(db, caller, targets):
    require_manager(caller)
    managed = sorted(set(targets.managed))
    if targets.legacy:
        raise ValueError("legacy_worker_cleanup_retired")
    now = utc_now()
    cleared = 0
    async with transaction(db) as tx:
        for execution_id in managed:
            cleared += await _clear_managed(tx, caller, execution_id, now)
    return {
        "cleared": cleared,
        "skipped": len(managed) - cleared,
    }


async def _clear_managed(tx, caller, execution_id, now):
    scope = (execution_id, caller.source_id, caller.source_id)
    registered = await tx.fetch_one(
        f"SELECT {','.join(IDENTITY_FIELDS)} FROM {RUNS} "
        "WHERE execution_id=%s AND source_id=%s AND source_id COLLATE utf8mb4_bin=%s",
        scope,
    )
    if registered is None:
        return False
    key = tuple(registered[name] for name in IDENTITY_FIELDS for _ in range(2))
    # SWE 开始或提交结果时也先锁定义，再锁执行和任务状态。
    await tx.fetch_one(
        f"SELECT job_id FROM swe_cron_jobs_v2 WHERE {JOB_KEY} FOR UPDATE",
        key,
    )
    row = await tx.fetch_one(
        f"SELECT r.* FROM {RUNS} r WHERE r.execution_id=%s "
        "AND r.source_id=%s AND r.source_id COLLATE utf8mb4_bin=%s "
        f"AND {MANAGED_ACTIVE} FOR UPDATE",
        scope,
    )
    if row is None:
        return False
    values = {
        "settled_status": "error",
        "settled_error_code": WORKER_CLEARED,
        "settled_at": now,
        "dispatch_owner": "",
        "dispatch_lease_until": None,
        "run_owner": "",
        "run_lease_until": None,
        "worker_feedback_used": 1,
        "updated_at": now,
        "version": row["version"] + 1,
    }
    main_failed = row["status"] != "success"
    if main_failed:
        values.update(
            status="error",
            error_code=WORKER_CLEARED,
            finished_at=now,
            result_json=json.dumps(
                {
                    "failure_type": "other",
                    "error_detail": WORKER_CLEARED_MESSAGE,
                },
                ensure_ascii=False,
            ),
        )
    await update(tx, RUNS, values, "execution_id=%s", (execution_id,))
    if row["status"] == "running":
        await _refresh_managed_runtime(tx, key, now)
    event_row = {**row, **values, "actor_id": caller.actor_id}
    if main_failed:
        await append_run_event(tx, event_row, "error")
    await append_run_event(tx, event_row, "settled")
    return True


async def _refresh_managed_runtime(tx, key, now):
    latest = await tx.fetch_one(
        f"SELECT status,error_code,result_json FROM {RUNS} WHERE {JOB_KEY} "
        "AND (started_at IS NOT NULL OR status='running') "
        "ORDER BY (status='running') DESC,started_order DESC,execution_id DESC LIMIT 1 FOR UPDATE",
        key,
    )
    if latest and latest["status"] == "running":
        return
    last_status = latest["status"] if latest else "error"
    last_error = WORKER_CLEARED_MESSAGE
    if latest:
        last_error = latest["error_code"]
        try:
            result = json.loads(latest.get("result_json") or "{}")
        except (TypeError, ValueError):
            result = {}
        detail = (
            result.get("error_detail") if isinstance(result, dict) else None
        )
        if last_error and isinstance(detail, str) and detail.strip():
            last_error = detail[:2048]
    await tx.execute(
        "UPDATE swe_cron_job_states SET last_status=%s,last_error=%s,"
        "state_version=state_version+1,updated_at=%s "
        f"WHERE {JOB_KEY} AND last_status='running'",
        (last_status, last_error, now, *key),
    )
