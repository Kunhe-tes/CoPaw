# -*- coding: utf-8 -*-
"""Read list subtasks linked to a source-authorized batch attempt."""

import json

from .managed_board_sql import time_text
from .skill_names import get_skill_names

TERMINAL_STATUSES = {"SUC", "FAIL", "PART_SUC", "TIMEOUT"}
LIST_SUBTASK_FILTER = (
    "trace_id=%s AND trace_id COLLATE utf8mb4_bin=%s AND task_type='list'"
)


async def attempt_subtasks(db, run, page, page_size):
    trace = run.get("trace_id")
    result = {"page": page, "page_size": page_size, "items": [], "total": 0}
    if not trace:
        return result
    count = await db.fetch_one(
        f"SELECT COUNT(*) AS total FROM swe_cron_subtasks WHERE {LIST_SUBTASK_FILTER}",
        (trace, trace),
    )
    rows = await db.fetch_all(
        "SELECT task_id,status,error_type,error_reason,created_at,updated_at "
        f"FROM swe_cron_subtasks WHERE {LIST_SUBTASK_FILTER} "
        "ORDER BY id LIMIT %s OFFSET %s",
        (trace, trace, page_size, (page - 1) * page_size),
    )
    result["total"] = int(count["total"])
    result["items"] = [
        {
            "task_id": row["task_id"],
            "status": row["status"],
            "error_type": row["error_type"],
            "error_reason": row["error_reason"],
            "started_at": time_text(row["created_at"], local=True),
            "finished_at": (
                time_text(row["updated_at"], local=True)
                if row["status"] in TERMINAL_STATUSES
                else None
            ),
        }
        for row in rows
    ]
    return result


async def attempt_subtask_detail(db, run, task_id):
    trace = run.get("trace_id")
    if not trace:
        raise LookupError("cron_subtask_not_found")
    row = await db.fetch_one(
        "SELECT id,task_id,cust_nm,custuid,bbk_org_id,factory_trace_id "
        f"FROM swe_cron_subtasks WHERE {LIST_SUBTASK_FILTER} "
        "AND task_id=%s AND task_id COLLATE utf8mb4_bin=%s",
        (trace, trace, task_id, task_id),
    )
    if row is None:
        raise LookupError("cron_subtask_not_found")
    subtask_id = row.pop("id")
    row["skill_ids"] = await _skill_ids(db, run, subtask_id)
    names = await get_skill_names(
        db,
        run.get("source_id"),
        row["skill_ids"],
    )
    row["skill_names"] = [
        names.get(skill_id, skill_id) for skill_id in row["skill_ids"]
    ]
    return row


async def _skill_ids(db, run, subtask_id):
    if run.get("history_execution_id") is not None:
        rows = await db.fetch_all(
            "SELECT DISTINCT skill_id FROM swe_cron_result_index "
            "WHERE subtask_id=%s AND execution_id=%s "
            "AND source_id COLLATE utf8mb4_bin=%s ORDER BY skill_id",
            (subtask_id, run["history_execution_id"], run["source_id"]),
        )
        skills = [item["skill_id"] for item in rows if item["skill_id"]]
        if skills:
            return skills
    try:
        spec = json.loads(run.get("spec_json") or "{}")
    except (TypeError, ValueError):
        return []
    value = spec.get("skill_ids") if isinstance(spec, dict) else None
    if not isinstance(value, str):
        return []
    skills = {item.strip() for item in value.split(",") if item.strip()}
    return list(skills) if len(skills) == 1 else []
