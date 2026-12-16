# -*- coding: utf-8 -*-
from __future__ import annotations

import json

from .capacity_history import CAPACITY_COLUMNS, _db_time
from .report_pool_lineage import LINEAGE_KEYS, resolve_main_job_ids, to_db_time
from .skill_names import get_skill_names


def _int_value(value) -> int:
    return int(value or 0)


def _pool_latest_tasks(source_id, start=None, end=None):
    """范围内执行行按谱系取最新（供池视图独立统计复用）。"""
    clauses = ["t.source_id=%s"]
    params: list[object] = [source_id]
    start_db, end_db = to_db_time(start), to_db_time(end)
    if start_db is not None and end_db is not None and start_db > end_db:
        raise ValueError("invalid_cron_time_range")
    if start_db is not None:
        clauses.append("t.enqueue_time >= %s")
        params.append(start_db)
    if end_db is not None:
        clauses.append("t.enqueue_time <= %s")
        params.append(end_db)
    latest = (
        "SELECT MAX(t.id) AS id FROM swe_cron_report_pool_tasks t "
        f"WHERE {' AND '.join(clauses)} "
        "GROUP BY t.source_id,t.sap_id,t.trace_id,t.job_id,t.custuid,t.skill_id"
    )
    return latest, tuple(params)


def _latest_tasks(source_id, start, end, skill_id=None):
    clauses = ["source_id=%s"]
    params: list[object] = [source_id]
    for column, value in (
        ("skill_id=%s", skill_id),
        ("enqueue_time >= %s", _db_time(start)),
        ("enqueue_time <= %s", _db_time(end)),
    ):
        if value is not None:
            clauses.append(column)
            params.append(value)
    return (
        "SELECT MAX(id) AS id FROM swe_cron_report_pool_tasks "
        f"WHERE {' AND '.join(clauses)} GROUP BY enqueue_id,custuid,skill_id",
        tuple(params),
    )


def _json_value(value):
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return None


class ReportPoolWorkerQuery:
    def __init__(self, db):
        self.db = db

    async def read_skill_tasks(
        self,
        source_id,
        skill_id,
        page,
        page_size,
        *,
        start=None,
        end=None,
    ):
        latest, params = _latest_tasks(source_id, start, end, skill_id)
        count = await self.db.fetch_one(
            f"SELECT COUNT(*) AS total FROM ({latest}) latest",
            params,
        )
        items = await self.db.fetch_all(
            "SELECT t.id,t.custuid,t.cust_name,t.sap_id,t.status,t.attempt,"
            "t.enqueue_time,t.started_at,t.finished_at "
            "FROM swe_cron_report_pool_tasks t "
            f"JOIN ({latest}) latest ON latest.id=t.id "
            "ORDER BY t.id DESC LIMIT %s OFFSET %s",
            (*params, page_size, (page - 1) * page_size),
        )
        return {"items": items, "total": int((count or {}).get("total") or 0)}

    async def read(
        self,
        source_id: str,
        *,
        page: int,
        page_size: int,
        capacity_page: int = 1,
        capacity_page_size: int = 20,
        skill_id=None,
        start=None,
        end=None,
    ):
        clauses = [
            "source_id=%s",
            "status IN ('dispatching','running')",
        ]
        params: list[object] = [source_id]
        if skill_id:
            clauses.append("skill_id=%s")
            params.append(skill_id)
        where = " AND ".join(clauses)
        count = await self.db.fetch_one(
            "SELECT COUNT(*) AS total FROM swe_cron_report_pool_tasks WHERE "
            + where,
            tuple(params),
        )
        occupants = await self.db.fetch_all(
            "SELECT id,sap_id,source_id,job_id,trace_id,skill_id,custuid,cust_name,"
            "status,retry_kind,attempt,enqueue_time,not_before_at,started_at "
            "FROM swe_cron_report_pool_tasks WHERE "
            + where
            + " ORDER BY CASE status WHEN 'running' THEN 0 ELSE 1 END,"
            "job_level DESC,enqueue_time ASC,id ASC LIMIT %s OFFSET %s",
            (*params, page_size, (page - 1) * page_size),
        )
        current = await self.db.fetch_one(
            "SELECT id,worker_id,source_id,provider_id,model_id,strategy_id,"
            "previous_workers,baseline_workers,min_workers,max_workers,effective_workers,"
            "pending_count,claimed_count,running_count,success_count,failure_count,error_rate,"
            "matched_rule,decision_reason,created_at FROM swe_cron_dispatch_worker_capacity "
            "WHERE source_id=%s AND provider_id='report_pool' AND model_id='default' "
            "ORDER BY id DESC LIMIT 1",
            (source_id,),
        )
        event_count = await self.db.fetch_one(
            "SELECT COUNT(*) AS total FROM swe_cron_dispatch_worker_capacity "
            "WHERE source_id=%s AND provider_id='report_pool' AND model_id='default'",
            (source_id,),
        )
        events = await self.db.fetch_all(
            "SELECT id,worker_id,source_id,provider_id,model_id,strategy_id,"
            "previous_workers,baseline_workers,min_workers,max_workers,effective_workers,"
            "pending_count,claimed_count,running_count,success_count,failure_count,error_rate,"
            "matched_rule,decision_reason,created_at FROM swe_cron_dispatch_worker_capacity "
            "WHERE source_id=%s AND provider_id='report_pool' AND model_id='default' "
            "ORDER BY id DESC LIMIT %s OFFSET %s",
            (
                source_id,
                capacity_page_size,
                (capacity_page - 1) * capacity_page_size,
            ),
        )
        policy = await self.db.fetch_one(
            "SELECT p.source_id,p.provider_id,p.model_id,p.default_strategy_id,"
            "p.strategy_schedule,p.enabled,p.created_at,p.updated_at,"
            "s.strategy_id,s.min_workers,s.baseline_workers,s.max_workers,"
            "s.adjust_interval_seconds,s.feedback_window_seconds,s.stale_execution_seconds,"
            "s.error_rate_rules,s.enabled AS strategy_enabled,s.description "
            "FROM swe_cron_dispatch_model_worker_policy p "
            "LEFT JOIN swe_cron_dispatch_worker_strategy s "
            "ON p.default_strategy_id=s.strategy_id "
            "WHERE p.source_id=%s AND p.provider_id='report_pool' AND p.model_id='default'",
            (source_id,),
        )
        if policy:
            policy["strategy_schedule"] = _json_value(
                policy.get("strategy_schedule"),
            )
            policy["error_rate_rules"] = _json_value(
                policy.get("error_rate_rules"),
            )
            policy["strategy"] = {
                "strategy_id": policy.get("strategy_id")
                or policy.get("default_strategy_id"),
                "min_workers": policy.get("min_workers"),
                "baseline_workers": policy.get("baseline_workers"),
                "max_workers": policy.get("max_workers"),
                "adjust_interval_seconds": policy.get(
                    "adjust_interval_seconds",
                ),
                "feedback_window_seconds": policy.get(
                    "feedback_window_seconds",
                ),
                "stale_execution_seconds": policy.get(
                    "stale_execution_seconds",
                ),
                "error_rate_rules": policy["error_rate_rules"],
                "description": policy.get("description") or "",
                "enabled": bool(policy.get("strategy_enabled", True)),
            }
            policy["strategy_schedule"] = (
                policy.get("strategy_schedule") or None
            )
            policy["enabled"] = bool(policy.get("enabled", True))
        for event in events:
            event["matched_rule"] = _json_value(event.get("matched_rule"))
        if current:
            current["matched_rule"] = _json_value(current.get("matched_rule"))
        latest, stats_params = _latest_tasks(source_id, start, end)
        skill_stats = await self.db.fetch_all(
            "SELECT t.skill_id, "
            "SUM(CASE WHEN status='queued' THEN 1 ELSE 0 END) AS queued, "
            "SUM(CASE WHEN status IN ('dispatching','running') THEN 1 ELSE 0 END) AS in_progress, "
            "SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) AS success, "
            "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed, "
            "SUM(CASE WHEN status='skipped' THEN 1 ELSE 0 END) AS skipped "
            "FROM swe_cron_report_pool_tasks t "
            f"JOIN ({latest}) latest ON latest.id=t.id GROUP BY t.skill_id "
            "ORDER BY queued DESC, in_progress DESC, t.skill_id",
            stats_params,
        )
        paused_skills = await self._paused_skills(source_id)
        all_paused = "*" in paused_skills
        for row in skill_stats:
            row["paused"] = all_paused or row.get("skill_id") in paused_skills
        skill_names = await get_skill_names(
            self.db,
            source_id,
            (row["skill_id"] for row in skill_stats),
        )
        return {
            "occupants": occupants,
            "total": int((count or {}).get("total") or 0),
            "page": page,
            "page_size": page_size,
            "current_capacity": current,
            "capacity_events": events,
            "capacity_events_total": int(
                (event_count or {}).get("total") or 0,
            ),
            "capacity_page": capacity_page,
            "capacity_page_size": capacity_page_size,
            "policy": policy,
            "skills": [
                row["skill_id"] for row in skill_stats if row.get("skill_id")
            ],
            "skill_names": skill_names,
            "skill_stats": skill_stats,
        }

    async def _paused_skills(self, source_id):
        rows = await self.db.fetch_all(
            "SELECT skill_id FROM swe_cron_report_pool_skill_pauses "
            "WHERE source_id=%s",
            (source_id,),
        )
        return {row["skill_id"] for row in rows if row.get("skill_id")}

    async def pause_status(self, source_id, *, skill_id=None):
        """读取当前渠道全部或指定技能的暂停标记。"""
        paused = await self._paused_skills(source_id)
        all_paused = "*" in paused
        skill_paused = None if skill_id is None else skill_id in paused
        return {
            "source_id": source_id,
            "all_paused": all_paused,
            "skill_paused": skill_paused,
            "paused": all_paused or bool(skill_paused),
        }

    async def skill_stats(self, source_id, *, start=None, end=None):
        """按技能统计当前渠道与入队时间范围内的最新报告状态。"""
        latest, params = _pool_latest_tasks(source_id, start, end)
        rows = await self.db.fetch_all(
            "SELECT t.skill_id, "
            "SUM(CASE WHEN t.status='queued' THEN 1 ELSE 0 END) AS queued, "
            "SUM(CASE WHEN t.status IN ('dispatching','running') THEN 1 ELSE 0 END) "
            "AS in_progress, "
            "SUM(CASE WHEN t.status='success' THEN 1 ELSE 0 END) AS success, "
            "SUM(CASE WHEN t.status='failed' THEN 1 ELSE 0 END) AS failed, "
            "SUM(CASE WHEN t.status='skipped' THEN 1 ELSE 0 END) AS skipped "
            "FROM swe_cron_report_pool_tasks t "
            f"JOIN ({latest}) latest ON latest.id=t.id "
            "GROUP BY t.skill_id "
            "ORDER BY queued DESC, in_progress DESC, t.skill_id ASC",
            params,
        )
        paused_skills = await self._paused_skills(source_id)
        all_paused = "*" in paused_skills
        stats = [
            {
                "skill_id": row.get("skill_id"),
                "queued": _int_value(row.get("queued")),
                "in_progress": _int_value(row.get("in_progress")),
                "success": _int_value(row.get("success")),
                "failed": _int_value(row.get("failed")),
                "skipped": _int_value(row.get("skipped")),
                "paused": all_paused or row.get("skill_id") in paused_skills,
            }
            for row in rows
        ]
        skills = [row["skill_id"] for row in stats if row.get("skill_id")]
        skill_names = await get_skill_names(self.db, source_id, skills)
        return {
            "source_id": source_id,
            "skill_stats": stats,
            "skill_names": skill_names,
            "skills": skills,
        }

    async def job_stats(self, source_id, *, start=None, end=None):
        """按解析后的主任务统计当前渠道与入队时间范围内的最新报告状态。"""
        latest, params = _pool_latest_tasks(source_id, start, end)
        rows = await self.db.fetch_all(
            "SELECT t.id, t.sap_id, t.trace_id, t.job_id, t.status "
            "FROM swe_cron_report_pool_tasks t "
            f"JOIN ({latest}) latest ON latest.id=t.id",
            params,
        )
        identities = [
            (row["sap_id"], row["trace_id"], row["job_id"]) for row in rows
        ]
        main_ids = await resolve_main_job_ids(self.db, source_id, identities)
        grouped: dict[str, dict] = {}

        def bucket(main_job_id):
            return grouped.setdefault(
                main_job_id,
                {
                    "main_job_id": main_job_id,
                    "queued": 0,
                    "in_progress": 0,
                    "success": 0,
                    "failed": 0,
                    "skipped": 0,
                },
            )

        for row in rows:
            main_job_id = (
                main_ids.get(
                    (row["sap_id"], row["trace_id"], row["job_id"]),
                )
                or row["job_id"]
            )
            item = bucket(main_job_id)
            status = row.get("status")
            if status == "queued":
                item["queued"] += 1
            elif status in {"dispatching", "running"}:
                item["in_progress"] += 1
            elif status == "success":
                item["success"] += 1
            elif status == "failed":
                item["failed"] += 1
            elif status == "skipped":
                item["skipped"] += 1
        job_stats = sorted(
            grouped.values(),
            key=lambda item: (
                -item["queued"],
                -item["in_progress"],
                item["main_job_id"] or "",
            ),
        )
        return {"source_id": source_id, "job_stats": job_stats}

    async def occupants(
        self,
        source_id,
        *,
        skill_id=None,
        page=1,
        page_size=20,
    ):
        """实时查询当前派发中/执行中的报告占用（不按时间范围过滤）。"""
        clauses = ["t.source_id=%s", "t.status IN ('dispatching','running')"]
        params: list[object] = [source_id]
        if skill_id:
            clauses.append("t.skill_id=%s")
            params.append(skill_id)
        where = " AND ".join(clauses)
        count = await self.db.fetch_one(
            "SELECT COUNT(*) AS total FROM swe_cron_report_pool_tasks t "
            f"WHERE {where}",
            tuple(params),
        )
        attempt_scope = " AND ".join(
            f"x.{key}=t.{key}" for key in LINEAGE_KEYS
        )
        occupants = await self.db.fetch_all(
            "SELECT t.id, t.task_id, t.sap_id, t.source_id, t.job_id, "
            "t.trace_id, t.skill_id, t.custuid, t.cust_name, t.status, "
            "t.retry_kind, t.attempt, t.job_level, t.enqueue_time, "
            "t.not_before_at, t.started_at, "
            "(SELECT COUNT(*) FROM swe_cron_report_pool_tasks x "
            f"WHERE {attempt_scope} AND x.id<=t.id) AS attempt_index, "
            "(SELECT COUNT(*) FROM swe_cron_report_pool_tasks x "
            f"WHERE {attempt_scope} AND x.id<=t.id "
            "AND x.retry_kind IN ('auto','manual') AND x.attempt>1) AS retry_count "
            "FROM swe_cron_report_pool_tasks t "
            f"WHERE {where} "
            "ORDER BY CASE t.status WHEN 'running' THEN 0 ELSE 1 END, "
            "t.job_level DESC, t.enqueue_time ASC, t.id ASC "
            "LIMIT %s OFFSET %s",
            (*params, page_size, (page - 1) * page_size),
        )
        skill_rows = await self.db.fetch_all(
            "SELECT DISTINCT skill_id FROM swe_cron_report_pool_tasks "
            "WHERE source_id=%s AND skill_id IS NOT NULL AND skill_id<>'' "
            "ORDER BY skill_id ASC",
            (source_id,),
        )
        skills = [row["skill_id"] for row in skill_rows if row.get("skill_id")]
        skill_names = await get_skill_names(self.db, source_id, skills)
        return {
            "source_id": source_id,
            "occupants": occupants,
            "total": int((count or {}).get("total") or 0),
            "page": page,
            "page_size": page_size,
            "skills": skills,
            "skill_names": skill_names,
        }

    async def capacity(
        self,
        source_id,
        *,
        start=None,
        end=None,
        page=1,
        page_size=20,
    ):
        """当前容量快照（不限时间）与按创建时间区间过滤的容量变动记录。"""
        start_db, end_db = to_db_time(start), to_db_time(end)
        if start_db is not None and end_db is not None and start_db > end_db:
            raise ValueError("invalid_cron_time_range")
        current = await self.db.fetch_one(
            f"SELECT {CAPACITY_COLUMNS} FROM swe_cron_dispatch_worker_capacity "
            "WHERE source_id=%s AND provider_id='report_pool' "
            "AND model_id='default' ORDER BY id DESC LIMIT 1",
            (source_id,),
        )
        clauses = [
            "source_id=%s",
            "provider_id='report_pool'",
            "model_id='default'",
        ]
        params: list[object] = [source_id]
        if start_db is not None:
            clauses.append("created_at >= %s")
            params.append(start_db)
        if end_db is not None:
            clauses.append("created_at <= %s")
            params.append(end_db)
        where = " AND ".join(clauses)
        count = await self.db.fetch_one(
            "SELECT COUNT(*) AS total FROM swe_cron_dispatch_worker_capacity "
            f"WHERE {where}",
            tuple(params),
        )
        events = await self.db.fetch_all(
            f"SELECT {CAPACITY_COLUMNS} "
            "FROM swe_cron_dispatch_worker_capacity "
            f"WHERE {where} ORDER BY created_at DESC, id DESC "
            "LIMIT %s OFFSET %s",
            (*params, page_size, (page - 1) * page_size),
        )
        for event in events:
            event["matched_rule"] = _json_value(event.get("matched_rule"))
        if current:
            current["matched_rule"] = _json_value(current.get("matched_rule"))
        return {
            "source_id": source_id,
            "current_capacity": current,
            "capacity_events": events,
            "capacity_events_total": int(
                (count or {}).get("total") or 0,
            ),
            "capacity_page": page,
            "capacity_page_size": page_size,
        }
