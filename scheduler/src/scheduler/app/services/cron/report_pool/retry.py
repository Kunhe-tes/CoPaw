# -*- coding: utf-8 -*-
from __future__ import annotations

from datetime import datetime

from ..managed.storage import transaction
from .dispatcher import OUTCOME_UNKNOWN

PROMPT_SUBTASK = (
    "EXISTS (SELECT 1 FROM swe_cron_subtasks p "
    "WHERE p.trace_id=failed.trace_id AND p.task_id=failed.task_id "
    "AND p.task_type='plan' AND p.custuid=failed.custuid "
    "AND (p.skill_id=failed.skill_id OR p.skill_id IS NULL) "
    "AND p.status IN ('FAIL','PART_SUC','TIMEOUT') "
    "AND INSTR(LOWER(COALESCE(p.error_type,'')),'prompt')>0)"
)

LINEAGE_COLUMNS = (
    "sap_id",
    "source_id",
    "trace_id",
    "job_id",
    "custuid",
    "skill_id",
)
LINEAGE_WHERE = " AND ".join(f"{column}=%s" for column in LINEAGE_COLUMNS)
AUTO_ROUND_LIMIT = 3
_RETRY_KINDS = {"auto", "manual", "rerun"}


def add_reason(reasons: dict[str, int], name: str, count: int = 1) -> None:
    reasons[name] = reasons.get(name, 0) + count


def lineage_params(target) -> tuple:
    return tuple(target[column] for column in LINEAGE_COLUMNS)


def _lineage_match(alias: str, reference: str) -> str:
    return " AND ".join(
        f"{alias}.{column}={reference}.{column}" for column in LINEAGE_COLUMNS
    )


def _round_start_sql(reference: str) -> str:
    """自动重试轮次起点。

    口径（decisions 0.2）：取「谱系内最后一个 retry_kind='rerun' 行 id」与
    「最新 enqueue 的首行 id」的较大值；SQL 用 CASE 表达 GREATEST 并兼容
    MySQL/SQLite 单测，NULL 视为 0。
    """
    last_rerun = (
        "(SELECT MAX(rerun.id) FROM swe_cron_report_pool_tasks rerun "
        f"WHERE {_lineage_match('rerun', reference)} "
        "AND rerun.retry_kind='rerun')"
    )
    latest_enqueue_first = (
        "(SELECT MIN(first_row.id) FROM swe_cron_report_pool_tasks first_row "
        f"WHERE {_lineage_match('first_row', reference)} "
        "AND first_row.enqueue_id=("
        "SELECT MAX(latest_enqueue.enqueue_id) "
        "FROM swe_cron_report_pool_tasks latest_enqueue "
        f"WHERE {_lineage_match('latest_enqueue', reference)}))"
    )
    return (
        "CASE WHEN COALESCE({last},0)>COALESCE({first},0) "
        "THEN COALESCE({last},0) ELSE COALESCE({first},0) END"
    ).format(last=last_rerun, first=latest_enqueue_first)


def _auto_round_count_sql(reference: str) -> str:
    """当前运行轮次内 retry_kind IN ('auto','rerun') 的行数（含首行/重跑行）。"""
    return (
        "(SELECT COUNT(*) FROM swe_cron_report_pool_tasks attempt_row "
        f"WHERE {_lineage_match('attempt_row', reference)} "
        f"AND attempt_row.id>={_round_start_sql(reference)} "
        "AND attempt_row.retry_kind IN ('auto','rerun'))"
    )


async def next_attempt(tx, target) -> int:
    """谱系最大 attempt + 1（跨 enqueue_id，避免重排后覆盖已有尝试）。"""
    row = await tx.fetch_one(
        "SELECT MAX(attempt) AS max_attempt FROM swe_cron_report_pool_tasks "
        f"WHERE {LINEAGE_WHERE}",
        lineage_params(target),
    )
    return int((row or {}).get("max_attempt") or 0) + 1


async def insert_attempt(
    tx,
    latest: dict,
    retry_kind: str,
    attempt: int,
    now: datetime,
) -> None:
    """在同一谱系与最新行 enqueue_id 下追加 queued 尝试行。"""
    if retry_kind not in _RETRY_KINDS:
        raise ValueError("invalid_report_pool_retry_kind")
    await tx.execute(
        "INSERT INTO swe_cron_report_pool_tasks "
        "(enqueue_id,source_id,trace_id,job_id,skill_id,sap_id,bbk,custuid,"
        "cust_name,factory_trace_id,job_level,enqueue_time,status,retry_kind,"
        "attempt,not_before_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
        f"'queued','{retry_kind}',%s,%s)",
        (
            latest["enqueue_id"],
            latest["source_id"],
            latest["trace_id"],
            latest["job_id"],
            latest["skill_id"],
            latest["sap_id"],
            latest["bbk"],
            latest["custuid"],
            latest.get("cust_name"),
            latest["factory_trace_id"],
            latest["job_level"],
            latest["enqueue_time"],
            attempt,
            now,
        ),
    )


def scoped_latest_sql(
    target: dict,
    *,
    enqueue_start: datetime | None = None,
    enqueue_end: datetime | None = None,
):
    """按谱系锁定最新行；技能/主任务范围额外限定入队时间区间。"""
    clauses = [LINEAGE_WHERE]
    params: list[object] = list(lineage_params(target))
    if enqueue_start is not None:
        clauses.append("enqueue_time>=%s")
        params.append(enqueue_start)
    if enqueue_end is not None:
        clauses.append("enqueue_time<=%s")
        params.append(enqueue_end)
    return (
        "SELECT * FROM swe_cron_report_pool_tasks WHERE "
        + " AND ".join(clauses)
        + " ORDER BY id DESC LIMIT 1 FOR UPDATE",
        tuple(params),
    )


async def _retry_one(
    tx,
    target: dict,
    now: datetime,
    confirmed_report_task_id: int | None,
    *,
    enqueue_start: datetime | None = None,
    enqueue_end: datetime | None = None,
) -> str:
    latest_sql, latest_params = scoped_latest_sql(
        target,
        enqueue_start=enqueue_start,
        enqueue_end=enqueue_end,
    )
    latest = await tx.fetch_one(latest_sql, latest_params)
    expected = target.get("expected_report_task_id")
    if (
        latest is not None
        and expected is not None
        and latest["id"] != expected
    ):
        return "report_attempt_changed"
    if latest is None or latest["status"] != "failed":
        return "latest_not_failed"
    if latest.get("error_type") == OUTCOME_UNKNOWN and (
        confirmed_report_task_id != latest["id"]
    ):
        return "dispatch_outcome_confirmation_required"
    in_flight = await tx.fetch_one(
        "SELECT id FROM swe_cron_report_pool_tasks WHERE "
        + LINEAGE_WHERE
        + " AND status IN ('queued','dispatching','running') LIMIT 1",
        lineage_params(target),
    )
    if in_flight:
        return "attempt_in_progress"
    attempt = await next_attempt(tx, target)
    await insert_attempt(tx, latest, "manual", attempt, now)
    return "queued"


def _target_key(target: dict) -> tuple:
    return tuple(target[column] for column in LINEAGE_COLUMNS)


def dedupe_targets(targets: list[dict]) -> list[dict]:
    """按完整谱系身份去重，保持首次出现顺序；重复目标不重复计数。"""
    unique: list[dict] = []
    seen: set[tuple] = set()
    for target in targets:
        key = _target_key(target)
        if key in seen:
            continue
        seen.add(key)
        unique.append(target)
    return unique


async def retry_report_pool_tasks(
    tx,
    targets: list[dict],
    *,
    confirmed_report_task_id: int | None = None,
    enqueue_start: datetime | None = None,
    enqueue_end: datetime | None = None,
) -> dict:
    now = datetime.now()
    reasons: dict[str, int] = {}
    queued = 0
    for target in dedupe_targets(targets):
        result = await _retry_one(
            tx,
            target,
            now,
            confirmed_report_task_id,
            enqueue_start=enqueue_start,
            enqueue_end=enqueue_end,
        )
        if result == "queued":
            queued += 1
        else:
            add_reason(reasons, result)
    skipped = sum(reasons.values())
    return {"queued": queued, "skipped": skipped, "reasons": reasons}


async def enqueue_due_auto_retries(db, *, limit: int = 100) -> int:
    now = datetime.now()
    rows = await db.fetch_all(
        "SELECT failed.* FROM swe_cron_report_pool_tasks failed "
        "WHERE failed.status='failed' "
        "AND COALESCE(failed.error_type,'')<>%s "
        f"AND {PROMPT_SUBTASK} "
        "AND failed.finished_at<=DATE_SUB(%s, INTERVAL 5 MINUTE) "
        f"AND {_auto_round_count_sql('failed')}<{AUTO_ROUND_LIMIT} "
        "AND NOT EXISTS (SELECT 1 FROM swe_cron_report_pool_tasks newer "
        f"WHERE {_lineage_match('newer', 'failed')} AND newer.id>failed.id) "
        "ORDER BY failed.id LIMIT %s",
        (OUTCOME_UNKNOWN, now, limit),
    )
    queued = 0
    for candidate in rows:
        async with transaction(db) as tx:
            latest = await tx.fetch_one(
                "SELECT failed.* FROM swe_cron_report_pool_tasks failed "
                f"WHERE failed.id=%s AND {PROMPT_SUBTASK} FOR UPDATE",
                (candidate["id"],),
            )
            if (
                latest is None
                or latest["status"] != "failed"
                or latest.get("error_type") == OUTCOME_UNKNOWN
            ):
                continue
            newer = await tx.fetch_one(
                "SELECT id FROM swe_cron_report_pool_tasks newer WHERE "
                + " AND ".join(
                    f"newer.{column}=%s" for column in LINEAGE_COLUMNS
                )
                + " AND newer.id>%s LIMIT 1",
                (*lineage_params(latest), latest["id"]),
            )
            if newer:
                continue
            round_count = await tx.fetch_one(
                "SELECT " + _auto_round_count_sql("failed") + " AS total "
                "FROM swe_cron_report_pool_tasks failed WHERE failed.id=%s",
                (latest["id"],),
            )
            if int((round_count or {}).get("total") or 0) >= AUTO_ROUND_LIMIT:
                continue
            attempt = await next_attempt(tx, latest)
            await insert_attempt(tx, latest, "auto", attempt, now)
            queued += 1
    return queued
