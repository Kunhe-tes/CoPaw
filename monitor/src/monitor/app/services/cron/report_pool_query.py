# -*- coding: utf-8 -*-
from __future__ import annotations

import os
from urllib.parse import urlencode

from .report_pool_lineage import (
    LINEAGE_KEYS,
    fetch_lineage_rows_for,
    lineage_counts,
    lineage_rows_sql,
    main_job_id_sql,
    normalize_status_filter,
    read_failure_summary,
    report_page_sql,
    resolve_error_fields,
    resolve_main_job_ids,
    row_lineage_key,
    scoped_latest_from_sql,
    to_db_time,
    validate_sort,
)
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
        status=None,
        sort_by="finished_at",
        sort_order="desc",
        page=1,
        page_size=20,
    ):
        """客户经理维度列表：身份 + 来源固定，按谱系取最新并分页。"""
        clauses = [
            "t.source_id=%s",
            "t.sap_id=%s",
            "t.trace_id=%s",
            "t.job_id=%s",
        ]
        params: list[object] = [source_id, sap_id, trace_id, job_id]
        if cust_uid:
            clauses.append("t.custuid=%s")
            params.append(cust_uid)
        if skill_id:
            clauses.append("t.skill_id=%s")
            params.append(skill_id)
        return await self._list_response(
            source_id=source_id,
            scope_sql=" AND ".join(clauses),
            scope_params=params,
            status=status,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            page_size=page_size,
        )

    async def skill_reports(
        self,
        *,
        source_id,
        skill_id,
        start_time=None,
        end_time=None,
        cust_uid=None,
        status=None,
        sort_by="finished_at",
        sort_order="desc",
        page=1,
        page_size=20,
    ):
        """技能维度列表：来源 + 技能 + 入队时间范围（含端点）。"""
        start = to_db_time(start_time)
        end = to_db_time(end_time)
        if start is not None and end is not None and start > end:
            raise ValueError("invalid_cron_time_range")
        clauses = ["t.source_id=%s", "t.skill_id=%s"]
        params: list[object] = [source_id, skill_id]
        if cust_uid:
            clauses.append("t.custuid=%s")
            params.append(cust_uid)
        if start is not None:
            clauses.append("t.enqueue_time >= %s")
            params.append(start)
        if end is not None:
            clauses.append("t.enqueue_time <= %s")
            params.append(end)
        return await self._list_response(
            source_id=source_id,
            scope_sql=" AND ".join(clauses),
            scope_params=params,
            status=status,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            page_size=page_size,
        )

    async def job_reports(
        self,
        *,
        source_id,
        main_job_id,
        start_time=None,
        end_time=None,
        cust_uid=None,
        status=None,
        sort_by="finished_at",
        sort_order="desc",
        page=1,
        page_size=20,
    ):
        """主任务维度列表：先按入队时间取谱系最新，再解析并筛选主任务。"""
        start = to_db_time(start_time)
        end = to_db_time(end_time)
        if start is not None and end is not None and start > end:
            raise ValueError("invalid_cron_time_range")
        clauses = ["t.source_id=%s"]
        params: list[object] = [source_id]
        if cust_uid:
            clauses.append("t.custuid=%s")
            params.append(cust_uid)
        if start is not None:
            clauses.append("t.enqueue_time >= %s")
            params.append(start)
        if end is not None:
            clauses.append("t.enqueue_time <= %s")
            params.append(end)
        return await self._list_response(
            source_id=source_id,
            scope_sql=" AND ".join(clauses),
            scope_params=params,
            status=status,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            page_size=page_size,
            main_job_id=main_job_id,
        )

    async def report_history(
        self,
        *,
        source_id,
        sap_id,
        trace_id,
        job_id,
        cust_uid,
        skill_id,
        attempt_index=None,
    ):
        """按报告谱系身份查询全部尝试；可按 attempt_index 取单次尝试。"""
        if attempt_index is not None and int(attempt_index) < 1:
            raise ValueError("invalid_cron_report_attempt")
        identity = {
            "source_id": source_id,
            "sap_id": sap_id,
            "trace_id": trace_id,
            "job_id": job_id,
            "custuid": cust_uid,
            "skill_id": skill_id,
        }
        where_sql = " AND ".join(f"t.{column}=%s" for column in LINEAGE_KEYS)
        params = tuple(identity[column] for column in LINEAGE_KEYS)
        rows = await self.db.fetch_all(
            lineage_rows_sql(where_sql),
            params,
        )
        items = self._history_items(rows)
        if attempt_index is not None:
            items = [
                item
                for item in items
                if item["attempt_index"] == int(attempt_index)
            ]
        return {"items": items}

    async def _list_response(
        self,
        *,
        source_id,
        scope_sql,
        scope_params,
        status=None,
        sort_by="finished_at",
        sort_order="desc",
        page=1,
        page_size=20,
        main_job_id=None,
    ):
        if int(page) < 1 or not 1 <= int(page_size) <= 100:
            raise ValueError("invalid_cron_report_page")
        sort_by, sort_order = validate_sort(sort_by, sort_order)
        from_sql = scoped_latest_from_sql(scope_sql)
        clauses = ["1=1"]
        params = list(scope_params)
        allowed = normalize_status_filter(status)
        if allowed is not None:
            placeholders = ", ".join(["%s"] * len(allowed))
            clauses.append(f"t.status IN ({placeholders})")
            params.extend(allowed)
        if main_job_id is not None:
            clauses.append(main_job_id_sql("t") + "=%s")
            params.append(main_job_id)
        where_sql = "WHERE " + " AND ".join(clauses)
        bound_params = tuple(params)
        count = await self.db.fetch_one(
            "SELECT COUNT(*) AS total " + from_sql + where_sql,
            bound_params,
        )
        total = int(count["total"])
        offset = (int(page) - 1) * int(page_size)
        page_rows = []
        if offset < total:
            page_rows = await self.db.fetch_all(
                report_page_sql(from_sql, where_sql, sort_by, sort_order),
                (*bound_params, int(page_size), offset),
            )
        failure_summary = {"total": 0, "types": []}
        if total and (allowed is None or "failed" in allowed):
            failure_summary = await read_failure_summary(
                self.db,
                from_sql,
                where_sql,
                bound_params,
            )
        identities = [
            (row["sap_id"], row["trace_id"], row["job_id"])
            for row in page_rows
        ]
        if main_job_id is None:
            main_ids = await resolve_main_job_ids(
                self.db,
                source_id,
                identities,
            )
        else:
            main_ids = dict.fromkeys(identities, main_job_id)
        items = await self._enrich_items(source_id, page_rows, main_ids)
        return {
            "items": items,
            "total": total,
            "page": int(page),
            "page_size": int(page_size),
            "failure_summary": failure_summary,
        }

    def _history_items(self, rows):
        items = []
        for index, row in enumerate(sorted(rows, key=lambda r: r["id"]), 1):
            error_type, error_reason, error_source = resolve_error_fields(row)
            items.append(
                {
                    "report_task_id": row["id"],
                    "enqueue_id": row["enqueue_id"],
                    "task_id": row.get("task_id"),
                    "attempt": row["attempt"],
                    "attempt_index": index,
                    "retry_kind": row.get("retry_kind"),
                    "status": row["status"],
                    "error_type": error_type,
                    "error_reason": error_reason,
                    "error_source": error_source,
                    "started_at": row.get("started_at"),
                    "finished_at": row.get("finished_at"),
                    "report_url": _report_url(row),
                },
            )
        return items

    async def _enrich_items(self, source_id, page_rows, main_ids):
        if not page_rows:
            return []
        lineage_keys = list(
            dict.fromkeys(row_lineage_key(row) for row in page_rows),
        )
        lineages = await fetch_lineage_rows_for(self.db, lineage_keys)
        skill_names = await get_skill_names(
            self.db,
            source_id,
            (row["skill_id"] for row in page_rows),
        )
        items = []
        for row in page_rows:
            lineage = lineages.get(row_lineage_key(row)) or [row]
            counts = lineage_counts(lineage)
            attempt_index = sum(
                1 for item in lineage if item["id"] <= row["id"]
            )
            attempt_index = max(attempt_index, 1)
            error_type, error_reason, error_source = resolve_error_fields(row)
            main_job_id = (
                main_ids.get(
                    (row["sap_id"], row["trace_id"], row["job_id"]),
                )
                or row["job_id"]
            )
            status = row["status"]
            items.append(
                {
                    "report_task_id": row["id"],
                    "enqueue_id": row["enqueue_id"],
                    "task_id": row.get("task_id"),
                    "sap_id": row["sap_id"],
                    "trace_id": row["trace_id"],
                    "job_id": row["job_id"],
                    "main_job_id": main_job_id,
                    "custuid": row["custuid"],
                    "cust_nm": row.get("cust_name"),
                    "skill_id": row["skill_id"],
                    "skill_name": skill_names.get(row["skill_id"]),
                    "job_level": row.get("job_level"),
                    "status": status,
                    "attempt": row["attempt"],
                    "attempt_index": attempt_index,
                    "retry_count": counts["retry_count"],
                    "rerun_count": counts["rerun_count"],
                    "retryable": status == "failed",
                    "rerunnable": (
                        status == "success" and not counts["has_in_flight"]
                    ),
                    "skippable": status == "queued",
                    "error_type": error_type,
                    "error_reason": error_reason,
                    "error_source": error_source,
                    "enqueue_time": row.get("enqueue_time"),
                    "not_before_at": row.get("not_before_at"),
                    "started_at": row.get("started_at"),
                    "finished_at": row.get("finished_at"),
                    "report_url": _report_url(row),
                    "history": self._history_items(lineage),
                },
            )
        return items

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
