# -*- coding: utf-8 -*-
"""Schedule a delayed retry while settling an eligible report failure."""

from .report_pool_lineage import LINEAGE_KEYS

AUTO_ROUND_LIMIT = 3
LINEAGE_WHERE = " AND ".join(f"{column}=%s" for column in LINEAGE_KEYS)


async def queue_report_pool_retry(cursor, report_id: int) -> None:
    """Append an eligible retry using the transaction that settled the failure."""
    identity = ",".join(f"failed.{column}" for column in LINEAGE_KEYS)
    await cursor.execute(
        f"SELECT {identity} FROM swe_cron_report_pool_tasks failed "
        "JOIN swe_cron_subtasks p "
        "ON p.trace_id=failed.trace_id AND p.task_id=failed.task_id "
        "AND p.custuid=failed.custuid "
        "AND (p.skill_id=failed.skill_id OR p.skill_id IS NULL) "
        "WHERE failed.id=%s "
        "AND COALESCE(failed.error_type,'')<>'report_dispatch_outcome_unknown' "
        "AND p.task_type='plan' AND p.status IN ('FAIL','PART_SUC','TIMEOUT') "
        "AND INSTR(LOWER(COALESCE(p.error_type,'')),'prompt')>0",
        (report_id,),
    )
    lineage = await cursor.fetchone()
    if lineage is None:
        return

    # Use the same latest-id lock as manual retry.
    await cursor.execute(
        "SELECT id FROM swe_cron_report_pool_tasks "
        f"WHERE {LINEAGE_WHERE} ORDER BY id DESC LIMIT 1 FOR UPDATE",
        lineage,
    )
    if await cursor.fetchone() != (report_id,):
        return

    await cursor.execute(
        "SELECT id,enqueue_id,retry_kind,attempt FROM swe_cron_report_pool_tasks "
        f"WHERE {LINEAGE_WHERE} ORDER BY id ASC",
        lineage,
    )
    attempts = await cursor.fetchall()
    latest_enqueue = max(row[1] for row in attempts)
    first_of_enqueue = next(
        row[0] for row in attempts if row[1] == latest_enqueue
    )
    last_rerun = max(
        (row[0] for row in attempts if row[2] == "rerun"),
        default=0,
    )
    round_start = max(first_of_enqueue, last_rerun)
    round_count = sum(
        row_id >= round_start and kind in {"auto", "rerun"}
        for row_id, _, kind, _ in attempts
    )
    if round_count >= AUTO_ROUND_LIMIT:
        return

    attempt = max(row[3] for row in attempts) + 1
    await cursor.execute(
        "INSERT INTO swe_cron_report_pool_tasks "
        "(enqueue_id,source_id,trace_id,job_id,skill_id,sap_id,bbk,custuid,"
        "cust_name,factory_trace_id,job_level,enqueue_time,status,retry_kind,"
        "attempt,not_before_at) "
        "SELECT enqueue_id,source_id,trace_id,job_id,skill_id,sap_id,bbk,custuid,"
        "cust_name,factory_trace_id,job_level,enqueue_time,'queued','auto',"
        "%s,DATE_ADD(finished_at, INTERVAL 5 MINUTE) "
        "FROM swe_cron_report_pool_tasks WHERE id=%s",
        (attempt, report_id),
    )
