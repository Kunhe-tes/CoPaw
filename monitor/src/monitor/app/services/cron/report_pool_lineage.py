# -*- coding: utf-8 -*-
"""个人报告池谱系、主任务归属与失败聚合的共享查询辅助。

谱系身份 = ``(source_id, sap_id, trace_id, job_id, custuid, skill_id)``，
同一谱系内每次尝试是一行 ``swe_cron_report_pool_tasks``，按 ``id`` 升序。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from .capacity_history import _db_time as _capacity_db_time

LINEAGE_KEYS = (
    "source_id",
    "sap_id",
    "trace_id",
    "job_id",
    "custuid",
    "skill_id",
)
PLAN_FAILED_STATUSES = frozenset({"FAIL", "PART_SUC", "TIMEOUT"})
UNRECORDED_FAILURE_LABEL = "未记录类型"
REPORT_STATUS_FILTERS = {
    "queued": ("queued",),
    "in_progress": ("dispatching", "running"),
    # 兼容直接传入原始状态的调用方；running/dispatching 统一按进行中筛选。
    "running": ("dispatching", "running"),
    "dispatching": ("dispatching", "running"),
    "success": ("success",),
    "failed": ("failed",),
    "skipped": ("skipped",),
}
SORT_FIELDS = frozenset({"started_at", "finished_at"})
SORT_ORDERS = frozenset({"asc", "desc"})
IN_FLIGHT_STATUSES = frozenset({"queued", "dispatching", "running"})

_ROW_COLUMNS = (
    "t.id, t.enqueue_id, t.task_id, t.sap_id, t.source_id, "
    "t.trace_id, t.job_id, t.custuid, t.cust_name, t.skill_id, "
    "t.job_level, t.status, t.attempt, t.retry_kind, "
    "t.enqueue_time, t.not_before_at, t.started_at, t.finished_at, "
    "t.bbk, "
    "COALESCE(t.template_id, p.template_id) AS template_id, "
    "COALESCE(t.result_id, p.result_id) AS result_id, "
    "t.error_type AS row_error_type, t.error_reason AS row_error_reason, "
    "p.status AS plan_status, "
    "p.error_type AS plan_error_type, p.error_reason AS plan_error_reason "
)
_PLAN_JOIN = (
    "LEFT JOIN swe_cron_subtasks p ON p.trace_id=t.trace_id "
    "AND p.task_id=t.task_id AND p.task_type='plan' AND p.custuid=t.custuid "
    "AND (p.skill_id=t.skill_id OR p.skill_id IS NULL) "
)


def to_db_time(value):
    """带时区时间转 UTC+8 naive；naive 时间按北京时间原样保留。"""
    if value is None or isinstance(value, datetime):
        return _capacity_db_time(value)
    if isinstance(value, str):
        return _capacity_db_time(datetime.fromisoformat(value))
    return _capacity_db_time(value)


def normalize_status_filter(status):
    if status is None:
        return None
    key = str(status).strip().lower()
    if key not in REPORT_STATUS_FILTERS:
        raise ValueError("invalid_cron_report_status")
    return REPORT_STATUS_FILTERS[key]


def validate_sort(sort_by, sort_order):
    sort_by = sort_by or "finished_at"
    sort_order = (sort_order or "desc").lower()
    if sort_by not in SORT_FIELDS or sort_order not in SORT_ORDERS:
        raise ValueError("invalid_cron_report_sort")
    return sort_by, sort_order


def row_lineage_key(row):
    return tuple(row.get(key) for key in LINEAGE_KEYS)


def report_page_sql(
    scope_sql,
    where_sql,
    sort_by,
    sort_order,
    *,
    include_failures,
):
    """先取范围内最新尝试，再筛选和分页。排序参数已经 validate_sort 校验。"""
    order = (
        f"ORDER BY t.{sort_by} IS NULL, t.{sort_by} {sort_order}, t.id DESC"
    )
    failure_columns = ""
    failure_counts = ""
    if include_failures:
        failure_columns = (
            ", t.trace_id, t.task_id, t.custuid, t.skill_id, t.status"
        )
        failure_counts = f"""
            UNION ALL
            SELECT 'failure', NULL, COUNT(*), failures.error_type
            FROM (
                SELECT DISTINCT t.trace_id, t.task_id,
                    CASE WHEN TRIM(p.error_type)<>'' THEN p.error_type END AS error_type
                FROM filtered t
                {_PLAN_JOIN}
                WHERE t.status='failed' AND p.status IN ('FAIL','PART_SUC','TIMEOUT')
                  AND t.task_id IS NOT NULL AND t.task_id<>''
            ) failures
            GROUP BY failures.error_type
        """
    # DISTINCT 让 MySQL 物化并复用筛选结果。只为当前页的 ID 读取详情。
    return f"""
        WITH latest AS (
            SELECT MAX(t.id) AS id
            FROM swe_cron_report_pool_tasks t
            WHERE {scope_sql}
            GROUP BY t.source_id,t.sap_id,t.trace_id,t.job_id,t.custuid,t.skill_id
        ), filtered AS (
            SELECT DISTINCT t.id, t.{sort_by}{failure_columns}
            FROM latest JOIN swe_cron_report_pool_tasks t ON t.id=latest.id
            {where_sql}
        ), page_ids AS (
            SELECT t.id FROM filtered t
            {order} LIMIT %s OFFSET %s
        ), results AS (
            SELECT 'total' AS row_kind, NULL AS report_id,
                   COUNT(*) AS row_count, NULL AS failure_type FROM filtered
            UNION ALL
            SELECT 'page', id, NULL, NULL FROM page_ids
            {failure_counts}
        )
        SELECT results.row_kind, results.row_count, results.failure_type, {_ROW_COLUMNS}
        FROM results
        LEFT JOIN swe_cron_report_pool_tasks t ON t.id=results.report_id
        {_PLAN_JOIN}
        {order}
    """


def failure_summary(rows):
    types = [
        {
            "type": row["failure_type"],
            "label": row["failure_type"] or UNRECORDED_FAILURE_LABEL,
            "count": int(row["row_count"]),
        }
        for row in rows
    ]
    types.sort(
        key=lambda item: (
            -item["count"],
            item["type"] is None,
            item["type"] or "",
        ),
    )
    return {"total": sum(item["count"] for item in types), "types": types}


def lineage_rows_sql(where_sql):
    """返回匹配作用域的整条谱系尝试（按 id 升序）。"""
    return (
        "SELECT "
        + _ROW_COLUMNS
        + "FROM swe_cron_report_pool_tasks t "
        + _PLAN_JOIN
        + f"WHERE {where_sql} ORDER BY t.id"
    )


def _chunks(values, size):
    for index in range(0, len(values), size):
        yield values[index : index + size]


async def fetch_lineage_rows_for(db, keys):
    """批量读取若干谱系的全部尝试，按谱系分组并按 id 升序。"""
    unique_keys = list(dict.fromkeys(tuple(key) for key in keys))
    grouped = defaultdict(list)
    if not unique_keys:
        return grouped
    for chunk in _chunks(unique_keys, 50):
        predicates = []
        params = []
        for key in chunk:
            predicates.append(
                "("
                + " AND ".join(f"t.{column}=%s" for column in LINEAGE_KEYS)
                + ")",
            )
            params.extend(key)
        rows = await db.fetch_all(
            lineage_rows_sql(" OR ".join(predicates)),
            tuple(params),
        )
        for row in rows:
            grouped[row_lineage_key(row)].append(row)
    for rows in grouped.values():
        rows.sort(key=lambda row: row["id"])
    return grouped


def _clean_text(value):
    if value is None:
        return None
    text = str(value)
    return text if text.strip() else None


def resolve_error_fields(row):
    """按 decisions 0.5 解析错误字段与来源。

    失败 plan 子任务优先；否则取执行行自身错误；无错误返回 None。
    非失败行不暴露错误（派发中的 ``report_dispatch_started`` 仅为过程标记）。
    """
    if row.get("status") != "failed":
        return None, None, None
    plan_failed = row.get("plan_status") in PLAN_FAILED_STATUSES
    plan_type = (
        _clean_text(row.get("plan_error_type")) if plan_failed else None
    )
    plan_reason = (
        _clean_text(row.get("plan_error_reason")) if plan_failed else None
    )
    row_type = _clean_text(row.get("row_error_type"))
    row_reason = _clean_text(row.get("row_error_reason"))
    error_type = plan_type if plan_type is not None else row_type
    error_reason = plan_reason if plan_reason is not None else row_reason
    if plan_type is not None or plan_reason is not None:
        source = "subtask"
    elif row_type is not None or row_reason is not None:
        source = "pool"
    else:
        source = None
    return error_type, error_reason, source


def lineage_counts(rows):
    """统计整条谱系的真实重试/重跑次数及是否存在在途尝试。"""
    retry_count = 0
    rerun_rows = 0
    enqueue_ids = set()
    has_in_flight = False
    for row in rows:
        retry_kind = row.get("retry_kind")
        attempt = row.get("attempt") or 0
        if retry_kind in {"auto", "manual"} and int(attempt) > 1:
            retry_count += 1
        if retry_kind == "rerun":
            rerun_rows += 1
        enqueue_id = row.get("enqueue_id")
        if enqueue_id is not None:
            enqueue_ids.add(enqueue_id)
        if row.get("status") in IN_FLIGHT_STATUSES:
            has_in_flight = True
    rerun_count = rerun_rows + max(0, len(enqueue_ids) - 1)
    return {
        "retry_count": retry_count,
        "rerun_count": rerun_count,
        "has_in_flight": has_in_flight,
    }


def main_job_id_sql(alias: str) -> str:
    """按批次归属、唯一有效定义、当前任务的顺序解析主任务。"""
    return (
        "COALESCE((SELECT c.job_id FROM swe_cron_execution_runs r "
        "JOIN swe_cron_managed_batch_members m ON "
        "(m.initial_execution_id=r.execution_id OR m.current_execution_id=r.execution_id) "
        "AND m.tenant_id=r.tenant_id AND m.source_id=r.source_id "
        "AND m.agent_id=r.agent_id AND m.job_id=r.job_id "
        "JOIN swe_cron_managed_trigger_receipts c "
        "ON c.batch_id=m.batch_id AND c.source_id=m.source_id "
        f"WHERE r.source_id={alias}.source_id AND r.tenant_id={alias}.sap_id "
        f"AND r.trace_id={alias}.trace_id AND r.job_id={alias}.job_id "
        "AND c.job_id IS NOT NULL AND c.job_id<>'' "
        "ORDER BY c.created_at DESC, c.receipt_id DESC LIMIT 1), "
        "(SELECT CASE WHEN COUNT(*)=1 THEN MAX(CASE "
        "WHEN d.management_owner='scheduler' AND d.deleted_at IS NULL "
        "AND TRIM(d.parent_job_id)<>'' THEN d.parent_job_id END) END "
        f"FROM swe_cron_jobs_v2 d WHERE d.source_id={alias}.source_id "
        f"AND d.tenant_id={alias}.sap_id AND d.job_id={alias}.job_id), {alias}.job_id)"
    )


async def resolve_main_job_ids(db, source_id, identities):
    """按完整身份批量解析归属；与主任务列表复用同一 SQL 规则。"""
    unique = list(dict.fromkeys(identities))
    resolved = {}
    for chunk in _chunks(unique, 100):
        select_id = (
            "SELECT %s AS source_id,%s AS sap_id,%s AS trace_id,%s AS job_id"
        )
        keys = " UNION ALL ".join(select_id for _ in chunk)
        params = tuple(
            value for identity in chunk for value in (source_id, *identity)
        )
        rows = await db.fetch_all(
            "SELECT k.sap_id,k.trace_id,k.job_id, "
            + main_job_id_sql("k")
            + " AS main_job_id "
            + f"FROM ({keys}) k",
            params,
        )
        for row in rows:
            resolved[(row["sap_id"], row["trace_id"], row["job_id"])] = row[
                "main_job_id"
            ]
    return resolved
