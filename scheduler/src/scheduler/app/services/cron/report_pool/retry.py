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


def _reason(reasons: dict[str, int], name: str) -> None:
    reasons[name] = reasons.get(name, 0) + 1


async def _retry_one(
    tx,
    target: dict,
    now: datetime,
    confirmed_report_task_id: int | None,
) -> str:
    where = (
        "sap_id=%s AND source_id=%s AND trace_id=%s AND job_id=%s "
        "AND custuid=%s AND skill_id=%s"
    )
    params = (
        target["sap_id"],
        target["source_id"],
        target["trace_id"],
        target["job_id"],
        target["custuid"],
        target["skill_id"],
    )
    latest = await tx.fetch_one(
        "SELECT * FROM swe_cron_report_pool_tasks WHERE "
        + where
        + " ORDER BY id DESC LIMIT 1 FOR UPDATE",
        params,
    )
    if latest is None or latest["status"] != "failed":
        return "latest_not_failed"
    if latest.get("error_type") == OUTCOME_UNKNOWN and (
        confirmed_report_task_id != latest["id"]
    ):
        return "dispatch_outcome_confirmation_required"
    in_flight = await tx.fetch_one(
        "SELECT id FROM swe_cron_report_pool_tasks WHERE "
        + where
        + " AND status IN ('queued','dispatching','running') LIMIT 1",
        params,
    )
    if in_flight:
        return "attempt_in_progress"
    await tx.execute(
        "INSERT INTO swe_cron_report_pool_tasks "
        "(enqueue_id,source_id,trace_id,job_id,skill_id,sap_id,bbk,custuid,"
        "cust_name,factory_trace_id,job_level,enqueue_time,status,retry_kind,"
        "attempt,not_before_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
        "'queued','manual',%s,%s)",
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
            int(latest["attempt"]) + 1,
            now,
        ),
    )
    return "queued"


async def retry_report_pool_tasks(
    tx,
    targets: list[dict],
    *,
    confirmed_report_task_id: int | None = None,
) -> dict:
    now = datetime.now()
    reasons: dict[str, int] = {}
    queued = 0
    for target in targets:
        result = await _retry_one(tx, target, now, confirmed_report_task_id)
        if result == "queued":
            queued += 1
        else:
            _reason(reasons, result)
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
        "AND (SELECT COUNT(*) FROM swe_cron_report_pool_tasks attempts "
        "WHERE attempts.enqueue_id=failed.enqueue_id "
        "AND attempts.custuid=failed.custuid AND attempts.retry_kind='auto')<3 "
        "AND NOT EXISTS (SELECT 1 FROM swe_cron_report_pool_tasks newer "
        "WHERE newer.sap_id=failed.sap_id AND newer.source_id=failed.source_id "
        "AND newer.trace_id=failed.trace_id AND newer.job_id=failed.job_id "
        "AND newer.custuid=failed.custuid AND newer.skill_id=failed.skill_id "
        "AND newer.id>failed.id) "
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
                "SELECT id FROM swe_cron_report_pool_tasks WHERE sap_id=%s "
                "AND source_id=%s AND trace_id=%s AND job_id=%s "
                "AND custuid=%s AND skill_id=%s AND id>%s LIMIT 1",
                (
                    latest["sap_id"],
                    latest["source_id"],
                    latest["trace_id"],
                    latest["job_id"],
                    latest["custuid"],
                    latest["skill_id"],
                    latest["id"],
                ),
            )
            if newer:
                continue
            attempts = await tx.fetch_one(
                "SELECT COUNT(*) AS total FROM swe_cron_report_pool_tasks "
                "WHERE enqueue_id=%s AND custuid=%s AND retry_kind='auto'",
                (latest["enqueue_id"], latest["custuid"]),
            )
            if int((attempts or {}).get("total") or 0) >= 3:
                continue
            max_attempt = await tx.fetch_one(
                "SELECT MAX(attempt) AS latest_attempt FROM swe_cron_report_pool_tasks "
                "WHERE enqueue_id=%s AND custuid=%s",
                (latest["enqueue_id"], latest["custuid"]),
            )
            await tx.execute(
                "INSERT INTO swe_cron_report_pool_tasks "
                "(enqueue_id,source_id,trace_id,job_id,skill_id,sap_id,bbk,custuid,"
                "cust_name,factory_trace_id,job_level,enqueue_time,status,retry_kind,"
                "attempt,not_before_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued','auto',%s,%s)",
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
                    int((max_attempt or {}).get("latest_attempt") or 0) + 1,
                    now,
                ),
            )
            queued += 1
    return queued
