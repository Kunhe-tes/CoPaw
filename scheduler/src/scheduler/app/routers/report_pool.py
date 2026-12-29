# -*- coding: utf-8 -*-
"""External personal report pool admission endpoint."""

from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from .managed_cron import caller_identity

from ..database.connection import get_db_connection
from ..models.report_pool import (
    ReportPoolBatchRetryRequest,
    ReportPoolCancelResponse,
    ReportPoolEnqueueRequest,
    ReportPoolEnqueueResponse,
    ReportPoolPauseRequest,
    ReportPoolRerunRequest,
    ReportPoolRetryRequest,
    ReportPoolRetryResponse,
    ReportPoolScopeRequest,
    ReportPoolSkipResponse,
    ReportPoolSourceRetryRequest,
    ReportPoolTaskSkipRequest,
)
from ..services.cron.managed.storage import transaction
from ..services.cron.report_pool.operations import (
    ReportPoolScope,
    beijing_naive,
    cancel_unfinished,
    rerun_batch,
    rerun_single,
    retry_failed_batch,
    skip_task,
)
from ..services.cron.report_pool.retry import (
    dedupe_targets,
    retry_report_pool_tasks,
)
from ..services.cron.report_pool.pause import set_pause

router = APIRouter(
    prefix="/scheduler/cron/report-pool",
    tags=["report-pool"],
)


@router.post("/skill-tasks/skip")
async def skip_queued_skill_tasks(
    skill_id: str = Query(alias="skillId", min_length=1, max_length=128),
    caller=Depends(caller_identity),
    db=Depends(get_db_connection),
    start_time: datetime | None = None,
    end_time: datetime | None = None,
):
    if not caller.is_manager:
        raise HTTPException(403, "cron_batch_manager_required")
    clauses = ["source_id=%s", "skill_id=%s", "status='queued'"]
    params: list[object] = [caller.source_id, skill_id]
    bounds = [beijing_naive(value) for value in (start_time, end_time)]
    start, end = bounds
    if start is not None and end is not None and start > end:
        raise HTTPException(400, "invalid_cron_time_range")
    for clause, value in zip(
        ("enqueue_time >= %s", "enqueue_time <= %s"),
        bounds,
    ):
        if value is not None:
            clauses.append(clause)
            params.append(value)
    skipped = await db.execute(
        "UPDATE swe_cron_report_pool_tasks SET status='skipped', "
        "finished_at=NOW(),updated_at=NOW() "
        f"WHERE {' AND '.join(clauses)}",
        tuple(params),
    )
    return {"skipped": skipped}


def _target(body, *, cust_uid: str, skill_id: str) -> dict:
    target = {
        "source_id": body.source_id,
        "sap_id": body.sap_id,
        "trace_id": body.trace_id,
        "job_id": body.job_id,
        "custuid": cust_uid,
        "skill_id": skill_id,
    }
    expected = getattr(body, "expected_report_task_id", None)
    if expected is not None:
        target["expected_report_task_id"] = expected
    return target


async def _report_job_level(tx, body: ReportPoolEnqueueRequest) -> int:
    params = (body.job_id, body.sap_id, body.source_id)
    definitions = await tx.fetch_all(
        "SELECT agent_id,parent_job_id,parent_tenant_id,parent_source_id,"
        "parent_agent_id FROM swe_cron_jobs_v2 "
        "WHERE job_id=%s AND tenant_id=%s AND source_id=%s "
        "AND management_owner='scheduler' AND deleted_at IS NULL LIMIT 2",
        params,
    )
    if len(definitions) > 1:
        return 0
    agent_filter = ""
    if definitions:
        definition = definitions[0]
        agent_filter = " AND agent_id=%s"
        if definition["parent_job_id"]:
            params = (
                definition["parent_job_id"],
                definition["parent_tenant_id"],
                definition["parent_source_id"],
                definition["parent_agent_id"],
            )
        else:
            params = (*params, definition["agent_id"])
    state = await tx.fetch_one(
        "SELECT batch_follow_level FROM swe_cron_job_states "
        "WHERE job_id=%s AND tenant_id=%s AND source_id=%s" + agent_filter,
        params,
    )
    return int((state or {}).get("batch_follow_level") or 0)


@router.post("/retry", response_model=ReportPoolRetryResponse)
async def retry_report_pool(
    body: ReportPoolRetryRequest,
    db=Depends(get_db_connection),
) -> ReportPoolRetryResponse:
    try:
        async with transaction(db) as tx:
            result = await retry_report_pool_tasks(
                tx,
                [
                    _target(
                        body,
                        cust_uid=body.cust_uid,
                        skill_id=body.skill_id,
                    ),
                ],
                confirmed_report_task_id=body.confirmed_report_task_id,
            )
    except Exception as exc:
        raise HTTPException(503, "report_pool_storage_unavailable") from exc
    return ReportPoolRetryResponse.model_validate(result)


@router.post("/retry-batch", response_model=ReportPoolRetryResponse)
async def retry_report_pool_batch(
    body: ReportPoolBatchRetryRequest,
    db=Depends(get_db_connection),
) -> ReportPoolRetryResponse:
    try:
        async with transaction(db) as tx:
            if body.batch_id:
                batch = await tx.fetch_one(
                    "SELECT batch_id FROM swe_cron_managed_trigger_receipts "
                    "WHERE batch_id=%s AND source_id COLLATE utf8mb4_bin=%s "
                    "AND tenant_id COLLATE utf8mb4_bin=%s "
                    "AND kind='batch' AND status='accepted'",
                    (body.batch_id, body.source_id, body.sap_id),
                )
                if not batch:
                    raise HTTPException(404, "report_pool_batch_not_found")
                rows = await tx.fetch_all(
                    "SELECT DISTINCT r.tenant_id AS sap_id,r.source_id,r.trace_id,r.job_id,"
                    "p.custuid,p.skill_id FROM swe_cron_managed_batch_members m "
                    "JOIN swe_cron_execution_runs r ON "
                    "(r.execution_id=m.initial_execution_id OR r.execution_id=m.current_execution_id) "
                    "AND r.source_id COLLATE utf8mb4_bin=m.source_id "
                    "AND r.tenant_id COLLATE utf8mb4_bin=m.tenant_id "
                    "AND r.agent_id COLLATE utf8mb4_bin=m.agent_id "
                    "AND r.job_id COLLATE utf8mb4_bin=m.job_id "
                    "JOIN swe_cron_report_pool_tasks p ON p.sap_id=r.tenant_id "
                    "AND p.source_id=r.source_id AND p.trace_id=r.trace_id AND p.job_id=r.job_id "
                    "WHERE m.batch_id=%s AND m.source_id COLLATE utf8mb4_bin=%s",
                    (body.batch_id, body.source_id),
                )
                targets = [
                    {
                        "source_id": row["source_id"],
                        "sap_id": row["sap_id"],
                        "trace_id": row["trace_id"],
                        "job_id": row["job_id"],
                        "custuid": row["custuid"],
                        "skill_id": row["skill_id"],
                    }
                    for row in rows
                ]
            else:
                rows = await tx.fetch_all(
                    "SELECT custuid, skill_id FROM swe_cron_report_pool_tasks "
                    "WHERE sap_id=%s AND source_id=%s AND trace_id=%s AND job_id=%s "
                    "GROUP BY custuid, skill_id",
                    (body.sap_id, body.source_id, body.trace_id, body.job_id),
                )
                targets = [
                    _target(
                        body,
                        cust_uid=row["custuid"],
                        skill_id=row["skill_id"],
                    )
                    for row in rows
                ]
            # `/retry-batch` 保持兼容；同一谱系目标只执行一次，避免重复计数。
            result = await retry_report_pool_tasks(tx, dedupe_targets(targets))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "report_pool_storage_unavailable") from exc
    return ReportPoolRetryResponse.model_validate(result)


def _require_manager(caller) -> None:
    if not caller.is_manager:
        raise HTTPException(403, "cron_batch_manager_required")


def _require_source(caller, source_id: str) -> None:
    if caller.source_id != source_id:
        raise HTTPException(403, "report_pool_source_forbidden")


def _scope_from_body(
    body: ReportPoolScopeRequest | ReportPoolSourceRetryRequest,
) -> ReportPoolScope:
    start = beijing_naive(body.start_time)
    end = beijing_naive(body.end_time)
    if start is not None and end is not None and start > end:
        raise HTTPException(400, "invalid_cron_time_range")
    if isinstance(body, ReportPoolSourceRetryRequest):
        return ReportPoolScope(
            source_id=body.source_id,
            scope=body.scope,
            start_time=start,
            end_time=end,
        )
    return ReportPoolScope(
        source_id=body.source_id,
        scope=body.scope,
        sap_id=body.sap_id,
        trace_id=body.trace_id,
        job_id=body.job_id,
        skill_id=body.skill_id,
        main_job_id=body.main_job_id,
        start_time=start,
        end_time=end,
    )


@router.post("/rerun", response_model=ReportPoolRetryResponse)
async def rerun_report_pool(
    body: ReportPoolRerunRequest,
    caller=Depends(caller_identity),
    db=Depends(get_db_connection),
) -> ReportPoolRetryResponse:
    _require_manager(caller)
    _require_source(caller, body.source_id)
    try:
        result = await rerun_single(
            db,
            _target(body, cust_uid=body.cust_uid, skill_id=body.skill_id),
        )
    except Exception as exc:
        raise HTTPException(503, "report_pool_storage_unavailable") from exc
    return ReportPoolRetryResponse.model_validate(result)


@router.post("/rerun-batch", response_model=ReportPoolRetryResponse)
async def rerun_report_pool_batch(
    body: ReportPoolScopeRequest,
    caller=Depends(caller_identity),
    db=Depends(get_db_connection),
) -> ReportPoolRetryResponse:
    _require_manager(caller)
    _require_source(caller, body.source_id)
    scope = _scope_from_body(body)
    try:
        result = await rerun_batch(db, scope)
    except Exception as exc:
        raise HTTPException(503, "report_pool_storage_unavailable") from exc
    return ReportPoolRetryResponse.model_validate(result)


@router.post("/tasks/skip", response_model=ReportPoolSkipResponse)
async def skip_report_pool_task(
    body: ReportPoolTaskSkipRequest,
    caller=Depends(caller_identity),
    db=Depends(get_db_connection),
) -> ReportPoolSkipResponse:
    _require_manager(caller)
    _require_source(caller, body.source_id)
    try:
        result = await skip_task(db, body.source_id, body.report_task_id)
    except Exception as exc:
        raise HTTPException(503, "report_pool_storage_unavailable") from exc
    return ReportPoolSkipResponse.model_validate(result)


@router.post("/pause")
async def pause_report_pool(
    body: ReportPoolPauseRequest,
    caller=Depends(caller_identity),
    db=Depends(get_db_connection),
):
    _require_manager(caller)
    _require_source(caller, body.source_id)
    try:
        return await set_pause(
            db,
            body.source_id,
            paused=body.paused,
            skill_id=body.skill_id,
            actor_id=getattr(caller, "actor_id", ""),
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "report_pool_storage_unavailable") from exc


@router.post("/cancel-unfinished", response_model=ReportPoolCancelResponse)
async def cancel_unfinished_report_pool(
    body: ReportPoolScopeRequest | ReportPoolSourceRetryRequest,
    caller=Depends(caller_identity),
    db=Depends(get_db_connection),
) -> ReportPoolCancelResponse:
    _require_manager(caller)
    _require_source(caller, body.source_id)
    scope = _scope_from_body(body)
    try:
        result = await cancel_unfinished(db, scope)
    except Exception as exc:
        raise HTTPException(503, "report_pool_storage_unavailable") from exc
    return ReportPoolCancelResponse.model_validate(result)


@router.post("/retry-failed-batch", response_model=ReportPoolRetryResponse)
async def retry_failed_report_pool_batch(
    body: ReportPoolScopeRequest | ReportPoolSourceRetryRequest,
    caller=Depends(caller_identity),
    db=Depends(get_db_connection),
) -> ReportPoolRetryResponse:
    _require_manager(caller)
    _require_source(caller, body.source_id)
    scope = _scope_from_body(body)
    try:
        result = await retry_failed_batch(db, scope)
    except Exception as exc:
        raise HTTPException(503, "report_pool_storage_unavailable") from exc
    return ReportPoolRetryResponse.model_validate(result)


def _unique_customers(body: ReportPoolEnqueueRequest):
    unique = []
    seen = set()
    duplicated = 0
    for customer in body.custs:
        if customer.cust_uid in seen:
            duplicated += 1
            continue
        seen.add(customer.cust_uid)
        unique.append(customer)
    return unique, duplicated


@router.post(
    "/enqueues",
    response_model=ReportPoolEnqueueResponse,
    status_code=201,
)
async def enqueue_report_pool(
    body: ReportPoolEnqueueRequest,
    db=Depends(get_db_connection),
) -> ReportPoolEnqueueResponse:
    customers, duplicated = _unique_customers(body)
    now = datetime.now()
    try:
        async with transaction(db) as tx:
            if body.request_id:
                existing = await tx.fetch_one(
                    "SELECT id,accepted_count,duplicated_count,skipped_count "
                    "FROM swe_cron_report_pool_enqueues "
                    "WHERE sap_id=%s AND source_id=%s AND request_id=%s FOR UPDATE",
                    (body.sap_id, body.source_id, body.request_id),
                )
                if existing:
                    return ReportPoolEnqueueResponse(
                        enqueueId=existing["id"],
                        accepted=existing["accepted_count"],
                        duplicated=existing["duplicated_count"],
                        skipped=existing["skipped_count"],
                    )

            job_level = await _report_job_level(tx, body)
            enqueue_id = await tx.execute_with_lastrowid(
                "INSERT INTO swe_cron_report_pool_enqueues "
                "(request_id,source_id,trace_id,job_id,skill_id,sap_id,bbk,"
                "job_level,custs,accepted_count,duplicated_count,skipped_count,enqueue_time) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    body.request_id,
                    body.source_id,
                    body.trace_id,
                    body.job_id,
                    body.skill_id,
                    body.sap_id,
                    body.bbk,
                    job_level,
                    json.dumps(
                        [
                            item.model_dump(by_alias=True)
                            for item in body.custs
                        ],
                        ensure_ascii=False,
                    ),
                    len(customers),
                    duplicated,
                    0,
                    now,
                ),
            )
            await tx.execute_many(
                "INSERT INTO swe_cron_report_pool_tasks "
                "(enqueue_id,source_id,trace_id,job_id,skill_id,sap_id,bbk,"
                "custuid,cust_name,factory_trace_id,job_level,enqueue_time,"
                "status,retry_kind,not_before_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued','auto',%s)",
                [
                    (
                        enqueue_id,
                        body.source_id,
                        body.trace_id,
                        body.job_id,
                        body.skill_id,
                        body.sap_id,
                        body.bbk,
                        customer.cust_uid,
                        customer.cust_name,
                        body.factory_trace_id,
                        job_level,
                        now,
                        now,
                    )
                    for customer in customers
                ],
            )
    except Exception as exc:
        if "duplicate" in str(exc).lower() and body.request_id:
            existing = await db.fetch_one(
                "SELECT id,accepted_count,duplicated_count,skipped_count "
                "FROM swe_cron_report_pool_enqueues "
                "WHERE sap_id=%s AND source_id=%s AND request_id=%s",
                (body.sap_id, body.source_id, body.request_id),
            )
            if existing:
                return ReportPoolEnqueueResponse(
                    enqueueId=existing["id"],
                    accepted=existing["accepted_count"],
                    duplicated=existing["duplicated_count"],
                    skipped=existing["skipped_count"],
                )
        raise HTTPException(503, "report_pool_storage_unavailable") from exc
    return ReportPoolEnqueueResponse(
        enqueueId=enqueue_id,
        accepted=len(customers),
        duplicated=duplicated,
        skipped=0,
    )
