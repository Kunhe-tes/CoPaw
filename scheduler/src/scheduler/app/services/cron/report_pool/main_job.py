# -*- coding: utf-8 -*-
"""个人报告池主任务归属解析。

与 Monitor 报告查询使用同一口径（decisions 0.7）：
1. 优先按已确认批次归属关系定位：
   报告行 → 执行运行（trace_id + tenant_id + source_id + job_id 完整身份）
   → 批次成员（initial_execution_id/current_execution_id + 完整成员身份）
   → 批次回执（batch_id + source_id），取回执的 job_id 为主任务 ID。
2. 兜底：jobs_v2 在 (job_id, tenant_id, source_id) 唯一、由 Scheduler 管理且未删除时，
   取非空 parent_job_id；否则回退为报告行自身 job_id。
3. 历史任务或归属关系缺失时按自身 job_id 归组展示，不报错、不丢行。
所有关联都带完整身份键，避免把同 ID 的不同来源/租户合并。
"""

from __future__ import annotations

IDENTITY_FIELDS = ("source_id", "sap_id", "trace_id", "job_id")


def identity_key(row) -> tuple:
    return tuple(row[name] for name in IDENTITY_FIELDS)


def _receipt_main_job_sql() -> str:
    # 成员与回执严格按契约使用 batch_id + source_id；成员与执行运行使用完整身份键。
    return (
        "SELECT c.job_id AS main_job_id "
        "FROM swe_cron_execution_runs r "
        "JOIN swe_cron_managed_batch_members m ON "
        "(m.initial_execution_id=r.execution_id "
        "OR m.current_execution_id=r.execution_id) "
        "AND m.tenant_id=r.tenant_id AND m.source_id=r.source_id "
        "AND m.agent_id=r.agent_id AND m.job_id=r.job_id "
        "JOIN swe_cron_managed_trigger_receipts c ON c.batch_id=m.batch_id "
        "AND c.source_id=m.source_id "
        "WHERE r.trace_id=%s AND r.tenant_id=%s AND r.source_id=%s "
        "AND r.job_id=%s AND c.job_id IS NOT NULL AND c.job_id<>'' "
        "ORDER BY c.created_at DESC, c.receipt_id DESC LIMIT 1"
    )


async def _resolve_one(fetch, key: tuple) -> str:
    source_id, sap_id, trace_id, job_id = key
    receipt = await fetch.fetch_one(
        _receipt_main_job_sql(),
        (trace_id, sap_id, source_id, job_id),
    )
    if receipt and receipt.get("main_job_id"):
        return receipt["main_job_id"]
    # 唯一性按 (job_id, tenant_id, source_id) 全量判定（LIMIT 2），
    # 仅当恰好一行且为 Scheduler 管理的未删除任务时采用其父任务。
    definitions = await fetch.fetch_all(
        "SELECT management_owner,deleted_at,parent_job_id FROM swe_cron_jobs_v2 "
        "WHERE job_id=%s AND tenant_id=%s AND source_id=%s LIMIT 2",
        (job_id, sap_id, source_id),
    )
    if len(definitions) == 1:
        definition = definitions[0]
        if (
            definition.get("management_owner") == "scheduler"
            and definition.get("deleted_at") is None
            and definition.get("parent_job_id")
        ):
            return definition["parent_job_id"]
    return job_id


async def resolve_main_job_id(fetch, row, cache: dict | None = None) -> str:
    """解析单条报告行的主任务 ID；`fetch` 需提供 fetch_one/fetch_all。"""
    key = identity_key(row)
    if cache is not None and key in cache:
        return cache[key]
    main_job_id = await _resolve_one(fetch, key)
    if cache is not None:
        cache[key] = main_job_id
    return main_job_id


async def resolve_main_job_ids(fetch, rows) -> dict[tuple, str]:
    """批量解析主任务 ID，按报告行身份键缓存，返回 {身份键: 主任务 ID}。"""
    cache: dict[tuple, str] = {}
    for row in rows:
        await resolve_main_job_id(fetch, row, cache)
    return cache
