# -*- coding: utf-8 -*-
"""只遍历已登记工作，按模型池轮转，不能从任务定义生成新触发。"""

from .executions import RUN_TABLE
from .batch_worker_ratio import BATCH_LINK, EXECUTION_LINK, PARENT_FIELDS
from .operations import IDENTITY_FIELDS, utc_now
from .run_accounting import (
    DIRECT_DISPATCH_KINDS,
    ModelWork,
    REDELIVERY_STATUSES,
    RUN_NOT_IN_PAUSED_BATCH_SQL,
    WAITING_STATUSES,
    direct_dispatch_sql,
    occupied_run_sql,
    standalone_direct_sql,
    text_run_sql,
)
from .date_policy import BEIJING
from .dependency_gate import DEPENDENCY_BLOCKED_SQL
from .temp_queue_control import CLAIMABLE_SQL, CONTROL, GENERATION, WATERMARK
from datetime import timezone

SCOPE_FIELDS = ("source_id", "provider_id", "model_id")
PARENT_PROJECTION = ",".join(
    f"parent.{name} AS parent_{name}" for name in IDENTITY_FIELDS
)
INVALIDATED = (
    "(d.deleted_at IS NOT NULL OR d.enabled=0 OR s.pause_reason IS NOT NULL "
    f"OR r.enqueued_state_version<CASE WHEN r.{GENERATION} IS NULL "
    f"THEN s.queue_invalidation_version ELSE s.{WATERMARK} END "
    f"OR (r.{GENERATION} IS NULL AND (d.run_start_date IS NOT NULL OR d.run_end_date IS NOT NULL) AND "
    "(d.run_start_date IS NULL OR d.run_end_date IS NULL OR d.run_start_date>%s OR d.run_end_date<%s)))"
)
_LANE_ORDER = "CASE WHEN r.dispatch_lane='urgent' THEN 0 ELSE 1 END"
_FOLLOW_ORDER = (
    "COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT("
    "r.dispatch_meta_json,'$.batch_follow_level')) AS SIGNED),0)"
)
_BATCH_RECEIVED = "COALESCE(JSON_UNQUOTE(JSON_EXTRACT(r.dispatch_meta_json,'$.batch_created_at')),(SELECT MIN(t.created_at) FROM swe_cron_managed_batch_members m JOIN swe_cron_managed_trigger_receipts t ON t.batch_id=m.batch_id AND t.source_id=m.source_id WHERE m.current_execution_id=r.execution_id AND m.source_id=r.source_id AND t.kind='batch' AND t.status='accepted'),'1000-01-01')"
_BATCH_FIRST = "COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT(r.dispatch_meta_json,'$.batch_queue_order')) AS UNSIGNED),(SELECT MIN(i.queue_order) FROM swe_cron_managed_batch_members m JOIN swe_cron_managed_batch_members b ON b.batch_id=m.batch_id JOIN swe_cron_execution_runs i ON i.execution_id=b.initial_execution_id WHERE m.current_execution_id=r.execution_id AND m.source_id=r.source_id),r.queue_order)"
_SORT_COLUMNS = (
    "dispatch_sort_lane",
    "dispatch_sort_follow",
    "dispatch_sort_batch_at",
    "dispatch_sort_batch_order",
    "dispatch_order",
    "queue_order",
)
_SORT_EXPRESSIONS = (
    _LANE_ORDER,
    _FOLLOW_ORDER,
    _BATCH_RECEIVED,
    _BATCH_FIRST,
    "r.dispatch_order",
    "r.queue_order",
)
_COMPLETE_SORT = "r.dispatch_sort_complete=1"
_REFILL_INDEX_HINT = (
    "/*+ JOIN_PREFIX(r) INDEX(r idx_managed_execution_waiting_sort) */ "
)
# 找池只扫生成列的等值前缀，投影列全部被索引覆盖，不再逐行判断候选资格；
# 具体某条能否派发由随后的候选查询过滤，这里放宽不会漏派。
_POOL_INDEX_HINT = "/*+ INDEX(r idx_managed_execution_waiting_pool) */ "
_SCOPE_PROJECTION = ",".join(f"r.{name}" for name in SCOPE_FIELDS)


def _order_by(expressions):
    lane, follow, *rest = expressions
    return f"{lane},{follow} DESC," + ",".join(rest)


def _batch_order(*, direct=False):
    """新工作使用冻结元数据，存量工作仍由真实回执和成员关系确定顺序。"""
    standalone_order = ""
    if direct:
        standalone = standalone_direct_sql("r")
        standalone_order = (
            f"CASE WHEN {standalone} THEN 0 ELSE 1 END,"
            f"CASE WHEN {standalone} THEN r.updated_at END,"
            f"CASE WHEN {standalone} THEN r.queue_order END,"
        )
    return f" ORDER BY {standalone_order}{_order_by(_SORT_EXPRESSIONS)}"


def _identity_match(left, right):
    return " AND ".join(
        f"{left}.{key}={right}.{key} AND {left}.{key} COLLATE utf8mb4_bin={right}.{key}"
        for key in IDENTITY_FIELDS
    )


def _occupied_for_job():
    return (
        f"(SELECT COUNT(*) FROM {RUN_TABLE} a WHERE {_identity_match('a', 'r')} "
        f"AND a.execution_id<>r.execution_id AND {occupied_run_sql('a')})"
    )


def _base(
    running,
    now=None,
    *,
    direct=False,
    with_parent=False,
    model_work=None,
):
    if running:
        status = "r.status IN ('running')"
    elif model_work is ModelWork.REDELIVERY:
        status = f"r.status IN {REDELIVERY_STATUSES}"
    elif model_work is not None:
        # 生成列与 queued/dispatch_failed 严格等价，作为索引等值前缀保证排序有序。
        status = "r.dispatch_waiting=1"
    else:
        status = f"r.status IN {WAITING_STATUSES + REDELIVERY_STATUSES}"
    parent_join = (
        " LEFT JOIN swe_cron_managed_trigger_receipts parent ON parent.receipt_id=("
        f"SELECT c.receipt_id FROM {BATCH_LINK} WHERE {EXECUTION_LINK} AND c.origin='cron' "
        "ORDER BY c.batch_paused DESC,c.batch_id LIMIT 1)"
        if with_parent
        else ""
    )
    sql = (
        f" FROM {RUN_TABLE} r JOIN swe_cron_jobs_v2 d ON {_identity_match('r', 'd')} "
        f"JOIN swe_cron_job_states s ON {_identity_match('r', 's')}{parent_join} "
        f"WHERE d.management_owner='scheduler' AND {status} "
        "AND JSON_UNQUOTE(JSON_EXTRACT(r.dispatch_meta_json,'$.protocol'))='scheduler_managed_v1' "
        "AND (r.dispatch_lease_until IS NULL OR r.dispatch_lease_until<=%s)"
    )
    moment = (now or utc_now()).replace(tzinfo=timezone.utc)
    timestamp = moment.replace(tzinfo=None).isoformat(" ")
    params = [timestamp]
    if not running:
        sql += f" AND {CLAIMABLE_SQL}"
        sql += (
            " AND (r.status NOT IN ('queued','dispatch_failed') "
            f"OR NOT {DEPENDENCY_BLOCKED_SQL})"
        )
        direction = "" if direct else "NOT "
        sql += f" AND {direction}{direct_dispatch_sql('r')}"
        # 两条派发路径均须在分页前排除已暂停的批次。
        sql += f" AND (r.status='accepted' OR {RUN_NOT_IN_PAUSED_BATCH_SQL})"
        sql += f" AND (r.not_before_at<=%s OR r.not_before_at IS NULL OR {INVALIDATED})"
        today = moment.astimezone(BEIJING).date().isoformat()
        params.extend((timestamp, today, today))
        # 独立任务照常交由 SWE 判断重叠；批内文本仍遵守任务级并发限制。
        standalone = f"{standalone_direct_sql('r')} OR " if direct else ""
        redelivery = (
            "r.status='accepted'"
            if direct
            else "r.status IN ('accepted','dispatching')"
        )
        sql += (
            f" AND ({standalone}{redelivery} OR {INVALIDATED} OR "
            f"{_occupied_for_job()} "
            "< CAST(JSON_UNQUOTE(JSON_EXTRACT(r.spec_json,'$.runtime.max_concurrency')) AS UNSIGNED))"
        )
        params.extend((today, today))
        if model_work is ModelWork.REFILL:
            sql += f" AND {_COMPLETE_SORT} AND NOT {INVALIDATED}"
            params.extend((today, today))
        elif model_work is ModelWork.INVALIDATED:
            sql += f" AND {INVALIDATED}"
            params.extend((today, today))
    return sql, params


def priority_candidates(scope, now, *, with_parent=False):
    """仅取需要新占容量的有效候选，不为清理失效队列或恢复受理请求留位。"""
    sql, params = _base(False, now, with_parent=with_parent)
    today = (
        now.replace(tzinfo=timezone.utc).astimezone(BEIJING).date().isoformat()
    )
    sql += (
        " AND r.status IN ('queued','dispatch_failed') "
        f"AND NOT {INVALIDATED} AND "
        + " AND ".join(f"r.{name}=%s" for name in SCOPE_FIELDS)
    )
    # 与 legacy_available_capacity 的取值顺序保持一致：父任务列必须排在
    # occupied_count/max_concurrency 之后，否则默认游标的 tuple 行会错位。
    fields = (
        ",".join(f"r.{name}" for name in IDENTITY_FIELDS)
        + f", {_occupied_for_job()} AS occupied_count, "
        "CAST(JSON_UNQUOTE(JSON_EXTRACT(r.spec_json,'$.runtime.max_concurrency')) AS UNSIGNED) AS max_concurrency"
    )
    if with_parent:
        fields += "," + PARENT_PROJECTION
    return (
        f"SELECT {fields}" + sql + _batch_order(),
        (*params, today, today, *scope),
    )


class ManagedWorkQuery:
    def __init__(self, db, limit):
        self.db = db
        self.limit = limit
        # 仅是本进程轮转位置，不存任务状态；重启从头仍能从共库找回全部工作。
        self.scope_after = None

    async def scopes(self):
        rows = await self._scope_page(self.scope_after)
        if not rows and self.scope_after is not None:
            rows = await self._scope_page(None)
        self.scope_after = (
            tuple(rows[-1][name] for name in SCOPE_FIELDS) if rows else None
        )
        return rows

    async def _scope_page(self, after):
        """只按生成列等值前缀找池，避免把整段排队行逐条做候选资格判断。"""
        where = "WHERE r.dispatch_waiting=1 AND r.dispatch_sort_complete=1"
        params = []
        if after is not None:
            where += f" AND ({_SCOPE_PROJECTION})>(%s,%s,%s)"
            params.extend(after)
        return await self.db.fetch_all(
            f"SELECT {_POOL_INDEX_HINT}DISTINCT {_SCOPE_PROJECTION} "
            f"FROM {RUN_TABLE} r {where} "
            f"ORDER BY {_SCOPE_PROJECTION} LIMIT %s",
            (*params, self.limit),
        )

    async def rows(
        self,
        *,
        running,
        scope=None,
        direct=False,
        full_parents=(),
        attempted=(),
        limit=None,
        with_parent=False,
        model_work=ModelWork.REFILL,
    ):
        now = utc_now()
        if (
            model_work is ModelWork.INVALIDATED
            and not running
            and not direct
            and not with_parent
            and not full_parents
        ):
            return await self._invalidated_rows(now, scope, attempted, limit)
        sql, params = _base(
            running,
            now,
            direct=direct,
            with_parent=with_parent,
            model_work=None if running or direct else model_work,
        )
        fields = "r.execution_id"
        today = (
            now.replace(tzinfo=timezone.utc)
            .astimezone(BEIJING)
            .date()
            .isoformat()
        )
        if with_parent:
            fields += (
                f",{PARENT_PROJECTION}, CASE WHEN r.status IN ('queued','dispatch_failed') "
                f"AND NOT {INVALIDATED} THEN 1 ELSE 0 END AS needs_worker"
            )
            params[:0] = (today, today)
        if scope is not None:
            sql += " AND " + " AND ".join(
                f"r.{name}=%s" for name in SCOPE_FIELDS
            )
            params.extend(scope[name] for name in SCOPE_FIELDS)
        if full_parents:
            keys = ",".join("(%s,%s,%s,%s)" for _ in full_parents)
            identity = ",".join(
                f"{field} COLLATE utf8mb4_bin"
                for field in PARENT_FIELDS.split(",")
            )
            sql += (
                " AND (r.status NOT IN ('queued','dispatch_failed') OR "
                f"{INVALIDATED} OR NOT EXISTS (SELECT 1 FROM {BATCH_LINK} "
                f"WHERE {EXECUTION_LINK} AND c.origin='cron' AND ({identity}) IN ({keys})))"
            )
            params.extend(
                (
                    today,
                    today,
                    *(value for key in full_parents for value in key),
                ),
            )
        if attempted:
            marks = ",".join("%s" for _ in attempted)
            sql += f" AND r.execution_id NOT IN ({marks})"
            params.extend(attempted)
        hint, order = self._page_order(running, direct, model_work, scope)
        return await self.db.fetch_all(
            f"SELECT {hint}{fields}{sql}{order} LIMIT %s",
            (*params, self.limit if limit is None else limit),
        )

    @staticmethod
    def _page_order(running, direct, model_work, scope):
        if running or (not direct and model_work is not ModelWork.REFILL):
            return "", " ORDER BY r.updated_at,r.queue_order"
        if direct:
            return "", _batch_order(direct=True)
        # 固定模型池时从顺序索引取前一页，避免从任务状态表驱动后全量排序。
        hint = _REFILL_INDEX_HINT if scope is not None else ""
        columns = tuple(f"r.{name}" for name in _SORT_COLUMNS)
        return hint, " ORDER BY " + _order_by(columns)

    async def _invalidated_rows(self, now, scope, attempted, limit):
        moment = now.replace(tzinfo=timezone.utc)
        today = moment.astimezone(BEIJING).date().isoformat()
        params = [moment.replace(tzinfo=None).isoformat(" "), today, today]
        if scope is None:
            scope_filter = ""
        else:
            scope_filter = " AND " + " AND ".join(
                f"r.{name}=%s" for name in SCOPE_FIELDS
            )
            params.extend(scope[name] for name in SCOPE_FIELDS)
        attempted_filter = ""
        if attempted:
            marks = ",".join("%s" for _ in attempted)
            attempted_filter = f" AND r.execution_id NOT IN ({marks})"
            params.extend(attempted)

        # DISTINCT keeps the filtered executions reusable by both batch lookups.
        return await self.db.fetch_all(
            "WITH invalidated_runs AS ("
            "SELECT DISTINCT r.execution_id,r.source_id,r.kind,r.updated_at,r.queue_order "
            f"FROM {RUN_TABLE} r JOIN swe_cron_jobs_v2 d ON {_identity_match('r', 'd')} "
            f"JOIN swe_cron_job_states s ON {_identity_match('r', 's')} "
            f"LEFT JOIN {CONTROL} tq ON tq.source_id=r.source_id "
            "WHERE d.management_owner='scheduler' AND r.dispatch_waiting=1 "
            "AND JSON_UNQUOTE(JSON_EXTRACT(r.dispatch_meta_json,'$.protocol'))='scheduler_managed_v1' "
            "AND (r.dispatch_lease_until IS NULL OR r.dispatch_lease_until<=%s) "
            f"AND (r.{GENERATION} IS NULL OR (tq.paused=0 AND tq.generation<=r.{GENERATION})) "
            f"AND {INVALIDATED} AND NOT ({text_run_sql('r')})"
            f"{scope_filter}{attempted_filter}), "
            "blocked_executions AS ("
            "SELECT DISTINCT r.source_id,r.execution_id FROM invalidated_runs r "
            "JOIN swe_cron_managed_batch_members m "
            "ON m.source_id=r.source_id AND m.current_execution_id=r.execution_id "
            "LEFT JOIN swe_cron_batch_dependencies bd "
            "ON bd.batch_id COLLATE utf8mb4_bin=m.batch_id "
            "AND bd.source_id COLLATE utf8mb4_bin=m.source_id AND bd.status<>'ready' "
            "LEFT JOIN swe_cron_managed_trigger_receipts p "
            "ON p.batch_id=m.batch_id AND p.source_id=m.source_id AND p.source_id=r.source_id "
            "AND p.kind='batch' AND p.status='accepted' AND p.batch_paused=1 "
            "WHERE bd.batch_id IS NOT NULL OR p.receipt_id IS NOT NULL), "
            "direct_batch_members AS ("
            "SELECT r.source_id,r.execution_id FROM invalidated_runs r "
            "JOIN swe_cron_managed_batch_members m "
            "ON m.source_id=r.source_id AND m.current_execution_id=r.execution_id "
            f"WHERE r.kind IN {DIRECT_DISPATCH_KINDS} UNION "
            "SELECT r.source_id,r.execution_id FROM invalidated_runs r "
            "JOIN swe_cron_managed_batch_members m "
            "ON m.source_id=r.source_id AND m.initial_execution_id=r.execution_id "
            f"WHERE r.kind IN {DIRECT_DISPATCH_KINDS}) "
            "SELECT r.execution_id FROM invalidated_runs r "
            "LEFT JOIN blocked_executions b ON b.source_id=r.source_id AND b.execution_id=r.execution_id "
            "LEFT JOIN direct_batch_members m ON m.source_id=r.source_id AND m.execution_id=r.execution_id "
            "WHERE b.execution_id IS NULL "
            f"AND (r.kind NOT IN {DIRECT_DISPATCH_KINDS} OR m.execution_id IS NOT NULL) "
            "ORDER BY r.updated_at,r.queue_order LIMIT %s",
            (*params, self.limit if limit is None else limit),
        )
