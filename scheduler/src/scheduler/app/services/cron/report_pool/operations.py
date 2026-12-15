# -*- coding: utf-8 -*-
"""报告池看板管理操作：重跑、单条跳过、取消未完成、批量重试失败。

所有写操作都在短事务内锁定最新执行行并校验最新状态；批量操作按谱系
逐行提交，单行业务条件不满足时计入 skipped/reasons，不回滚其他行。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..managed.storage import transaction
from .main_job import identity_key, resolve_main_job_ids
from .retry import (
    LINEAGE_COLUMNS,
    LINEAGE_WHERE,
    add_reason,
    insert_attempt,
    lineage_params,
    next_attempt,
    retry_report_pool_tasks,
    scoped_latest_sql,
)

BEIJING = timezone(timedelta(hours=8))
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReportPoolScope:
    """批量操作作用域：成员、技能或主任务（技能/主任务带入队时间范围）。"""

    source_id: str
    scope: str
    sap_id: str | None = None
    trace_id: str | None = None
    job_id: str | None = None
    skill_id: str | None = None
    main_job_id: str | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None


def beijing_naive(value: datetime | None) -> datetime | None:
    """带时区时间统一转北京时间（UTC+8）naive；naive 时间按数据库口径原样使用。"""
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(BEIJING).replace(tzinfo=None)
    return value


def _scope_filter(scope: ReportPoolScope, *, unfinished: bool = False):
    clauses = ["source_id=%s"]
    params: list[object] = [scope.source_id]
    if scope.scope == "member":
        clauses.extend(["sap_id=%s", "trace_id=%s", "job_id=%s"])
        params.extend([scope.sap_id, scope.trace_id, scope.job_id])
    elif scope.scope == "skill":
        clauses.append("skill_id=%s")
        params.append(scope.skill_id)
    elif scope.scope != "job":
        raise ValueError("invalid_report_pool_scope")
    if scope.scope in ("skill", "job"):
        start = beijing_naive(scope.start_time)
        end = beijing_naive(scope.end_time)
        if start is not None and end is not None and start > end:
            raise ValueError("invalid_cron_time_range")
        if start is not None:
            clauses.append("enqueue_time>=%s")
            params.append(start)
        if end is not None:
            clauses.append("enqueue_time<=%s")
            params.append(end)
    if unfinished:
        clauses.append("status IN ('queued','dispatching','running')")
    return clauses, params


async def _filter_by_main_job(
    fetch,
    rows: list[dict],
    main_job_id: str | None,
):
    if main_job_id is None:
        raise ValueError("report_pool_main_job_required")
    if not rows:
        return []
    resolved = await resolve_main_job_ids(fetch, rows)
    return [
        row for row in rows if resolved.get(identity_key(row)) == main_job_id
    ]


async def _latest_reports_in_scope(db, scope: ReportPoolScope, *, status=None):
    """作用域内每个谱系取最新行。

    技能/主任务范围先按 enqueue_time 过滤范围内的行，再按谱系取 MAX(id)；
    主任务范围在取最新后再按解析出的 main_job_id 筛选。
    """
    clauses, params = _scope_filter(scope)
    where = " AND ".join(clauses)
    group = ", ".join(LINEAGE_COLUMNS)
    outer = ""
    outer_params: list[object] = []
    if status is not None:
        outer = " WHERE p.status=%s"
        outer_params.append(status)
    rows = await db.fetch_all(
        "SELECT p.* FROM swe_cron_report_pool_tasks p "
        "JOIN (SELECT MAX(id) AS id FROM swe_cron_report_pool_tasks "
        f"WHERE {where} GROUP BY {group}) latest ON latest.id=p.id"
        + outer
        + " ORDER BY p.id",
        tuple(params + outer_params),
    )
    rows = [dict(row) for row in rows]
    if scope.scope == "job":
        rows = await _filter_by_main_job(db, rows, scope.main_job_id)
    return rows


async def _unfinished_rows_in_scope(db, scope: ReportPoolScope):
    clauses, params = _scope_filter(scope, unfinished=True)
    rows = await db.fetch_all(
        "SELECT * FROM swe_cron_report_pool_tasks WHERE "
        + " AND ".join(clauses)
        + " ORDER BY id",
        tuple(params),
    )
    rows = [dict(row) for row in rows]
    if scope.scope == "job":
        rows = await _filter_by_main_job(db, rows, scope.main_job_id)
    return rows


def _target_from_row(row: dict) -> dict:
    return {
        column: row[column]
        for column in (
            "source_id",
            "sap_id",
            "trace_id",
            "job_id",
            "custuid",
            "skill_id",
        )
    }


def _scope_time_bounds(scope: ReportPoolScope):
    if scope.scope not in ("skill", "job"):
        return None, None
    return beijing_naive(scope.start_time), beijing_naive(scope.end_time)


def _retry_result(
    queued: int = 0,
    reasons: dict[str, int] | None = None,
) -> dict:
    reasons = dict(reasons or {})
    return {
        "queued": queued,
        "skipped": sum(reasons.values()),
        "reasons": reasons,
    }


async def _apply_batch(rows, apply_one, action: str):
    applied = 0
    reasons: dict[str, int] = {}
    for index, row in enumerate(rows):
        try:
            result = await apply_one(row)
        except Exception:
            logger.exception(
                "Report pool batch %s interrupted at row %s",
                action,
                row["id"],
            )
            # The current transaction may have committed before its response was lost.
            add_reason(reasons, "storage_error", len(rows) - index)
            break
        if result == "applied":
            applied += 1
        elif result is not None:
            add_reason(reasons, result)
    return applied, reasons


async def rerun_single(db, target: dict) -> dict:
    """单条重跑：要求最新行 success 且无在途行，追加 retry_kind='rerun' 行。"""
    now = datetime.now()
    async with transaction(db) as tx:
        latest = await tx.fetch_one(
            "SELECT * FROM swe_cron_report_pool_tasks WHERE "
            + LINEAGE_WHERE
            + " ORDER BY id DESC LIMIT 1 FOR UPDATE",
            lineage_params(target),
        )
        if latest is None:
            return _retry_result(reasons={"report_not_found": 1})
        expected = target.get("expected_report_task_id")
        if expected is not None and latest["id"] != expected:
            return _retry_result(reasons={"report_attempt_changed": 1})
        in_flight = await tx.fetch_one(
            "SELECT id FROM swe_cron_report_pool_tasks WHERE "
            + LINEAGE_WHERE
            + " AND status IN ('queued','dispatching','running') LIMIT 1",
            lineage_params(target),
        )
        if in_flight:
            return _retry_result(reasons={"attempt_in_progress": 1})
        if latest["status"] != "success":
            return _retry_result(reasons={"latest_not_completed": 1})
        attempt = await next_attempt(tx, target)
        await insert_attempt(tx, latest, "rerun", attempt, now)
    return _retry_result(queued=1)


async def rerun_batch(db, scope: ReportPoolScope) -> dict:
    """批量重跑作用域内最新报告为 success 的谱系；其余计 latest_not_completed。"""
    now = datetime.now()
    enqueue_start, enqueue_end = _scope_time_bounds(scope)

    async def apply_one(row):
        target = _target_from_row(row)
        async with transaction(db) as tx:
            latest_sql, latest_params = scoped_latest_sql(
                target,
                enqueue_start=enqueue_start,
                enqueue_end=enqueue_end,
            )
            latest = await tx.fetch_one(latest_sql, latest_params)
            if latest is None or latest["status"] != "success":
                return "latest_not_completed"
            in_flight = await tx.fetch_one(
                "SELECT id FROM swe_cron_report_pool_tasks WHERE "
                + LINEAGE_WHERE
                + " AND status IN ('queued','dispatching','running') LIMIT 1",
                lineage_params(target),
            )
            if in_flight:
                return "attempt_in_progress"
            attempt = await next_attempt(tx, target)
            await insert_attempt(tx, latest, "rerun", attempt, now)
        return "applied"

    rows = await _latest_reports_in_scope(db, scope)
    queued, reasons = await _apply_batch(rows, apply_one, "rerun")
    return _retry_result(queued=queued, reasons=reasons)


async def skip_task(db, source_id: str, report_task_id: int) -> dict:
    """单条排队任务跳过；按执行行 id + source_id 定位，仅 queued 可更新。"""
    async with transaction(db) as tx:
        row = await tx.fetch_one(
            "SELECT id,status FROM swe_cron_report_pool_tasks "
            "WHERE id=%s AND source_id=%s FOR UPDATE",
            (report_task_id, source_id),
        )
        if row is None:
            return {"skipped": 0, "reasons": {"not_found": 1}}
        if row["status"] != "queued":
            return {"skipped": 0, "reasons": {"not_queued": 1}}
        changed = await tx.execute(
            "UPDATE swe_cron_report_pool_tasks SET status='skipped', "
            "finished_at=NOW(), updated_at=NOW() "
            "WHERE id=%s AND source_id=%s AND status='queued'",
            (report_task_id, source_id),
        )
        if not changed:
            return {"skipped": 0, "reasons": {"not_queued": 1}}
    return {"skipped": 1, "reasons": {}}


async def cancel_unfinished(db, scope: ReportPoolScope) -> dict:
    """取消作用域内未完成报告。

    仅把 queued 置为 skipped；dispatching/running 属于外部已受理在途请求，
    不撤销、不改动，计入 skipped 与原因 in_flight_not_cancellable。
    """

    async def apply_one(row):
        if row["status"] in ("dispatching", "running"):
            return "in_flight_not_cancellable"
        # 只对枚举时仍排队的行开启短事务，锁内再次校验最新状态。
        async with transaction(db) as tx:
            current = await tx.fetch_one(
                "SELECT id,status FROM swe_cron_report_pool_tasks "
                "WHERE id=%s AND source_id=%s FOR UPDATE",
                (row["id"], scope.source_id),
            )
            if current is None:
                return None
            if current["status"] == "queued":
                changed = await tx.execute(
                    "UPDATE swe_cron_report_pool_tasks SET status='skipped', "
                    "finished_at=NOW(), updated_at=NOW() "
                    "WHERE id=%s AND source_id=%s AND status='queued'",
                    (row["id"], scope.source_id),
                )
                return "applied" if changed else "in_flight_not_cancellable"
            if current["status"] in ("dispatching", "running"):
                # 枚举后、加锁前刚被领取：按在途处理，不撤销。
                return "in_flight_not_cancellable"
            # 其他状态说明并发完成了，已不再属于未完成报告，不计数。
        return None

    rows = await _unfinished_rows_in_scope(db, scope)
    cancelled, reasons = await _apply_batch(rows, apply_one, "cancel")
    return {
        "cancelled": cancelled,
        "skipped": sum(reasons.values()),
        "reasons": reasons,
    }


async def retry_failed_batch(db, scope: ReportPoolScope) -> dict:
    """批量重试作用域内最新报告为 failed 的谱系。

    逐个执行成员级重试规则：受理结果未知且未确认记
    dispatch_outcome_confirmation_required，在途记 attempt_in_progress，
    锁内已非失败记 latest_not_failed；不提供 confirmedReportTaskId。
    """
    enqueue_start, enqueue_end = _scope_time_bounds(scope)

    async def apply_one(row):
        target = _target_from_row(row)
        async with transaction(db) as tx:
            single = await retry_report_pool_tasks(
                tx,
                [target],
                confirmed_report_task_id=None,
                enqueue_start=enqueue_start,
                enqueue_end=enqueue_end,
            )
        return (
            "applied"
            if single["queued"]
            else next(iter(single["reasons"]), None)
        )

    rows = await _latest_reports_in_scope(db, scope, status="failed")
    queued, reasons = await _apply_batch(rows, apply_one, "retry")
    return _retry_result(queued=queued, reasons=reasons)
