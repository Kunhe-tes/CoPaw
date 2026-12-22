# -*- coding: utf-8 -*-
"""向唯一容量调整器提供新协议的已确认运行反馈，不重跑业务。"""

from datetime import timedelta, timezone

from .executions import RUN_TABLE
from .operations import IDENTITY_FIELDS
from .settlement import WORKER_RUN
from .storage import transaction
from .run_accounting import (
    RUN_NOT_IN_PAUSED_BATCH_SQL,
    occupied_run_sql,
    text_run_sql,
)
from .failure_policy import (
    worker_history_join_sql,
    worker_missing_workflow_auth_sql,
    worker_model_failure_sql,
)

METRICS = (
    "pending_count",
    "claimed_count",
    "running_count",
    "success_count",
    "failure_count",
    "subtask_success_count",
    "subtask_failure_count",
)
DUE_RUN_SQL = (
    "(r.status IN ('queued','dispatch_failed') "
    "AND (r.not_before_at IS NULL OR r.not_before_at<=%s))"
)
POOL_RUN_SQL = (
    f"r.kind NOT IN ('ordinary','manual') AND NOT ({text_run_sql('r')})"
)
JOB_JOIN = " AND ".join(f"r.{name}=d.{name}" for name in IDENTITY_FIELDS)
MODEL_RUNS = (
    f"FROM {RUN_TABLE} r JOIN swe_cron_jobs_v2 d ON {JOB_JOIN} "
    "WHERE d.management_owner='scheduler' AND d.task_type <> 'text' "
    "AND r.kind='batch' "
)


def _paused_executions_cte(source_filter):
    return (
        "WITH paused_executions AS ("
        "SELECT DISTINCT pm.source_id,pm.current_execution_id AS execution_id "
        "FROM swe_cron_managed_trigger_receipts p "
        "JOIN swe_cron_managed_batch_members pm "
        "ON pm.batch_id=p.batch_id AND pm.source_id=p.source_id "
        "WHERE p.kind='batch' AND p.status='accepted' AND p.batch_paused=1"
        f"{source_filter}) "
    )


def _utc_text(value):
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat(" ")


def _report_pool_time_text(value):
    """Match the Beijing wall-clock timestamps in the report task table."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    beijing = timezone(timedelta(hours=8))
    return value.astimezone(beijing).replace(tzinfo=None).isoformat(" ")


def _scope_filter(scope):
    if scope is None:
        return "", ()
    names = ("source_id", "provider_id", "model_id")
    return (
        " AND " + " AND ".join(f"r.{name}=%s" for name in names),
        tuple(scope[name] for name in names),
    )


def _pool_key(row):
    # 与执行表 utf8mb4_bin 的分组规则一致，忽略尾部空格。
    return tuple(
        row[name].rstrip(" ")
        for name in ("source_id", "provider_id", "model_id")
    )


class ManagedCapacityFeedback:
    def __init__(self, db, *, report_pool_enabled=False):
        self.db = db
        self.report_pool_enabled = report_pool_enabled

    async def scopes(self, *, now_utc, source_ids=None):
        """仅待派发的候选池在取得调容租约后再核实暂停状态。"""
        source_params = tuple(source_ids or ())
        placeholders = ",".join("%s" for _ in source_params)
        source_filter = f"source_id IN ({placeholders})"
        pool_source = f" WHERE {source_filter}" if source_params else ""
        run_source = f" AND r.{source_filter}" if source_params else ""
        pool_match = (
            "SELECT pool.* FROM (SELECT DISTINCT source_id,provider_id,model_id "
            f"FROM {RUN_TABLE}{pool_source}) pool WHERE EXISTS ("
            f"SELECT 1 {MODEL_RUNS}"
            "AND r.source_id=pool.source_id AND r.provider_id=pool.provider_id "
            "AND r.model_id=pool.model_id "
        )
        # 同一快照内读取，避免执行在查询之间切换状态导致漏池。
        async with transaction(self.db, read_snapshot=True) as tx:
            due = await tx.fetch_all(
                f"{pool_match}AND {DUE_RUN_SQL})",
                (*source_params, _utc_text(now_utc)),
            )
            running = await tx.fetch_all(
                f"{pool_match}AND r.status IN ('dispatching','accepted','running'))",
                source_params,
            )
            unsettled = await tx.fetch_all(
                "SELECT DISTINCT r.source_id,r.provider_id,r.model_id "
                f"{MODEL_RUNS}AND r.status='success' AND r.settled_status IS NULL"
                + run_source,
                source_params,
            )
        # 已占用容量的模型池优先，即使同池还有等待任务也无需检查暂停。
        unique = {_pool_key(row): {**row, "pending_only": 1} for row in due}
        for row in (*running, *unsettled):
            unique[_pool_key(row)] = row
        if not self.report_pool_enabled:
            return [unique[key] for key in sorted(unique)]
        source_clause = f" AND {source_filter}" if source_params else ""
        report_scopes = await self.db.fetch_all(
            "SELECT DISTINCT source_id,'report_pool' AS provider_id,"
            "'default' AS model_id FROM swe_cron_report_pool_tasks "
            "WHERE (status IN ('queued','dispatching','running') OR "
            "(status IN ('success','failed') "
            "AND COALESCE(error_type,'')<>'report_dispatch_outcome_unknown' "
            "AND finished_at IS NOT NULL "
            "AND finished_at >= DATE_SUB(%s, INTERVAL 1 DAY) "
            "AND worker_feedback_used=0))" + source_clause,
            (_report_pool_time_text(now_utc), *source_params),
        )
        for row in report_scopes:
            unique[_pool_key(row)] = row
        return [unique[key] for key in sorted(unique)]

    async def has_unpaused_pending(self, *, scope, now_utc):
        clause, params = _scope_filter(scope)
        row = await self.db.fetch_one(
            f"SELECT 1 AS active {MODEL_RUNS}{clause} "
            f"AND {DUE_RUN_SQL} AND {RUN_NOT_IN_PAUSED_BATCH_SQL} LIMIT 1",
            (*params, _utc_text(now_utc)),
        )
        return row is not None

    async def summarize(
        self,
        *,
        since,
        now_utc,
        scope=None,
        unused_only=False,
    ):
        if scope and scope.get("provider_id") == "report_pool":
            return await self._summarize_report_pool(
                since=since,
                now_utc=now_utc,
                scope=scope,
                unused_only=unused_only,
            )
        clause, params = _scope_filter(scope)
        start, now = _utc_text(since), _utc_text(now_utc)
        paused_source_filter = " AND p.source_id=%s" if params else ""
        state = await self.db.fetch_one(
            _paused_executions_cte(paused_source_filter)
            + f"SELECT SUM(CASE WHEN {DUE_RUN_SQL} AND paused.execution_id IS NULL "
            "THEN 1 ELSE 0 END) AS pending_count, "
            "SUM(CASE WHEN r.status='dispatching' THEN 1 ELSE 0 END) AS claimed_count, "
            "SUM(CASE WHEN r.status IN ('accepted','running') OR "
            "(r.status='success' AND r.settled_status IS NULL) THEN 1 ELSE 0 END) AS running_count "
            f"FROM {RUN_TABLE} r LEFT JOIN paused_executions paused "
            "ON paused.execution_id=r.execution_id AND paused.source_id=r.source_id "
            "AND r.status IN ('queued','dispatch_failed') "
            f"WHERE {POOL_RUN_SQL} "
            f"AND ({DUE_RUN_SQL} OR {occupied_run_sql('r')}) "
            f"AND (r.settled_status IS NULL OR r.settled_at>=%s){clause}",
            (*params[:1], now, now, start, *params),
        )
        model_failure = worker_model_failure_sql()
        main_sample = (
            "COALESCE(JSON_UNQUOTE(JSON_EXTRACT(r.spec_json,'$.task_type')),'')<>'workflow' "
            "AND r.subtask_success_count IS NULL "
            "AND COALESCE(r.settled_error_code,'')<>'cron_async_subtasks_timeout'"
        )
        expressions = {
            "success_count": (
                f"CASE WHEN {main_sample} AND "
                "(r.settled_status='success' OR "
                f"(r.settled_status='error' AND NOT {model_failure})) "
                "THEN 1 ELSE 0 END"
            ),
            "failure_count": (
                f"CASE WHEN {main_sample} AND r.settled_status='error' "
                f"AND {model_failure} THEN 1 ELSE 0 END"
            ),
            "subtask_success_count": "r.subtask_success_count",
            "subtask_failure_count": "r.subtask_failure_count",
        }
        fields = [
            (
                f"{expression} AS {name}"
                if unused_only
                else f"SUM({expression}) AS {name}"
            )
            for name, expression in expressions.items()
        ]
        if unused_only:
            fields.insert(0, "r.execution_id")
        unused = " AND r.worker_feedback_used=0" if unused_only else ""
        rows = await self.db.fetch_all(
            f"SELECT {', '.join(fields)} FROM {RUN_TABLE} r "
            f"LEFT JOIN swe_cron_executions h ON {worker_history_join_sql()} "
            f"WHERE {WORKER_RUN} AND r.settled_at BETWEEN %s AND %s{unused}{clause} "
            f"AND NOT ({worker_missing_workflow_auth_sql()})",
            (start, now, *params),
        )
        # 跳过的未开始工作、未知 HTTP 回执不伪装成模型执行失败。
        counts = {name: int((state or {}).get(name) or 0) for name in METRICS}
        samples = []
        for row in rows:
            for name in expressions:
                counts[name] += int(row[name] or 0)
            if unused_only and any(row[name] for name in expressions):
                samples.append(row["execution_id"])
        counts["success_count"] += counts["subtask_success_count"]
        counts["failure_count"] += counts["subtask_failure_count"]
        return {
            **counts,
            "latency_p95_ms": 0,
            "feedback_samples": {"managed_runs": samples},
        }

    async def _summarize_report_pool(
        self,
        *,
        since,
        now_utc,
        scope,
        unused_only,
    ):
        start = _report_pool_time_text(since)
        now = _report_pool_time_text(now_utc)
        source_id = scope["source_id"]
        state = await self.db.fetch_one(
            "SELECT "
            "SUM(CASE WHEN status='queued' AND "
            "(not_before_at IS NULL OR not_before_at<=%s) THEN 1 ELSE 0 END) AS pending_count, "
            "SUM(CASE WHEN status='dispatching' THEN 1 ELSE 0 END) AS claimed_count, "
            "SUM(CASE WHEN status='running' THEN 1 ELSE 0 END) AS running_count "
            "FROM swe_cron_report_pool_tasks WHERE source_id=%s "
            "AND (status IN ('queued','dispatching','running') OR finished_at>=%s)",
            (now, source_id, start),
        )
        rows = await self.db.fetch_all(
            "SELECT id, "
            "CASE WHEN status='success' THEN 1 ELSE 0 END AS success_count, "
            "CASE WHEN status='failed' THEN 1 ELSE 0 END AS failure_count "
            "FROM swe_cron_report_pool_tasks WHERE source_id=%s "
            "AND status IN ('success','failed') "
            "AND COALESCE(error_type,'')<>'report_dispatch_outcome_unknown' "
            "AND finished_at BETWEEN %s AND %s "
            + ("AND worker_feedback_used=0 " if unused_only else ""),
            (source_id, start, now),
        )
        successes = sum(int(row["success_count"] or 0) for row in rows)
        failures = sum(int(row["failure_count"] or 0) for row in rows)
        counts = {name: int((state or {}).get(name) or 0) for name in METRICS}
        counts["success_count"] = successes
        counts["failure_count"] = failures
        return {
            **counts,
            "latency_p95_ms": 0,
            "feedback_samples": {
                "report_pool_tasks": (
                    [
                        row["id"]
                        for row in rows
                        if row["success_count"] or row["failure_count"]
                    ]
                    if unused_only
                    else []
                ),
            },
        }
