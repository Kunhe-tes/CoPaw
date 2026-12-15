# -*- coding: utf-8 -*-
from __future__ import annotations

import os
from collections import defaultdict
from urllib.parse import urlencode

from .skill_names import get_skill_names


def _report_url(row: dict) -> str | None:
    if (
        row.get("status") != "success"
        or not row.get("template_id")
        or not row.get("result_id")
    ):
        return None
    base = os.environ.get(
        "REPORT_POOL_REPORT_BASE_URL",
        "/console/reportView",
    ).strip()
    params = {
        "templateId": row["template_id"],
        "resultId": row["result_id"],
        "custUid": row["custuid"],
        "sapId": row["sap_id"],
        "bbkOrgId": row.get("bbk") or "",
        "source": row["source_id"],
        "hideMenu": "true",
    }
    if row.get("cust_name"):
        params["custName"] = row["cust_name"]
    return f"{base}?{urlencode(params)}"


class ReportPoolQueryService:
    def __init__(self, db):
        self.db = db

    async def reports(
        self,
        *,
        sap_id,
        source_id,
        trace_id,
        job_id,
        cust_uid=None,
        skill_id=None,
    ):
        clauses = ["sap_id=%s", "source_id=%s", "trace_id=%s", "job_id=%s"]
        params: list[str] = [sap_id, source_id, trace_id, job_id]
        if cust_uid:
            clauses.append("custuid=%s")
            params.append(cust_uid)
        if skill_id:
            clauses.append("skill_id=%s")
            params.append(skill_id)
        rows = await self.db.fetch_all(
            "SELECT t.id,t.custuid,t.cust_name,t.skill_id,t.status,t.attempt,"
            "COALESCE(NULLIF(p.error_type,''),t.error_type) AS error_type,"
            "COALESCE(NULLIF(p.error_reason,''),t.error_reason) AS error_reason,"
            "t.started_at,t.finished_at,COALESCE(t.template_id,p.template_id) AS template_id,"
            "COALESCE(t.result_id,p.result_id) AS result_id,t.sap_id,t.bbk,t.source_id "
            "FROM swe_cron_report_pool_tasks t LEFT JOIN swe_cron_subtasks p "
            "ON p.trace_id=t.trace_id AND p.task_id=t.task_id "
            "AND p.task_type='plan' AND p.custuid=t.custuid "
            "AND (p.skill_id=t.skill_id OR p.skill_id IS NULL) "
            "WHERE " + " AND ".join("t." + clause for clause in clauses) + " "
            "ORDER BY custuid,skill_id,id DESC",
            tuple(params),
        )
        grouped = defaultdict(list)
        for row in rows:
            grouped[(row["custuid"], row["skill_id"])].append(row)
        skill_names = await get_skill_names(
            self.db,
            source_id,
            (row["skill_id"] for row in rows),
        )
        items = []
        for history in grouped.values():
            latest = history[0]
            items.append(
                {
                    "report_task_id": latest["id"],
                    "custuid": latest["custuid"],
                    "cust_nm": latest.get("cust_name"),
                    "skill_id": latest["skill_id"],
                    "skill_name": skill_names.get(latest["skill_id"]),
                    "status": latest["status"],
                    "attempt": latest["attempt"],
                    "retry_count": max(0, len(history) - 1),
                    "error_type": latest.get("error_type"),
                    "error_reason": latest.get("error_reason"),
                    "retryable": latest["status"] == "failed",
                    "started_at": latest.get("started_at"),
                    "finished_at": latest.get("finished_at"),
                    "report_url": _report_url(latest),
                    "history": [
                        {
                            "attempt": row["attempt"],
                            "status": row["status"],
                            "error_reason": row.get("error_reason"),
                            "error_type": row.get("error_type"),
                            "report_url": _report_url(row),
                        }
                        for row in history
                    ],
                },
            )
        return {"items": items}

    async def member_statuses(self, *, source_id: str, targets: list[dict]):
        unique_targets = list(
            dict.fromkeys(
                (item["sap_id"], item["trace_id"], item["job_id"])
                for item in targets
            ),
        )
        if not unique_targets:
            return {"items": []}
        predicates = " OR ".join(
            "(sap_id=%s AND trace_id=%s AND job_id=%s)" for _ in unique_targets
        )
        params = (
            source_id,
            *(value for target in unique_targets for value in target),
        )
        rows = await self.db.fetch_all(
            "SELECT sap_id,trace_id,job_id,custuid,skill_id,status,id "
            "FROM swe_cron_report_pool_tasks WHERE source_id=%s AND ("
            + predicates
            + ") ORDER BY id DESC",
            params,
        )
        latest = {}
        for row in rows:
            member_key = (row["sap_id"], row["trace_id"], row["job_id"])
            report_key = (member_key, row["custuid"], row["skill_id"])
            latest.setdefault(report_key, row["status"])
        grouped = {}
        for (member_key, _custuid, _skill_id), status in latest.items():
            grouped.setdefault(member_key, []).append(status)
        items = []
        for sap_id, trace_id, job_id in unique_targets:
            statuses = grouped.get((sap_id, trace_id, job_id), [])
            member_status = (
                "no_report"
                if not statuses
                else (
                    "running"
                    if any(
                        status in {"queued", "dispatching", "running"}
                        for status in statuses
                    )
                    else (
                        "failed"
                        if any(status == "failed" for status in statuses)
                        else "success" if "success" in statuses else "skipped"
                    )
                )
            )
            items.append(
                {
                    "sapId": sap_id,
                    "traceId": trace_id,
                    "jobId": job_id,
                    "status": member_status,
                },
            )
        return {"items": items}
