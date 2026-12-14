# -*- coding: utf-8 -*-
from __future__ import annotations

import json

from .capacity_history import _db_time
from .skill_names import get_skill_names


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
