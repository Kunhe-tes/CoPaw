# -*- coding: utf-8 -*-
"""External personal report pool admission endpoint."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from .managed_cron import caller_identity

from ..database.connection import get_db_connection
from ..models.report_pool import (
    ReportPoolBatchRetryRequest,
    ReportPoolEnqueueRequest,
    ReportPoolEnqueueResponse,
    ReportPoolRetryRequest,
    ReportPoolRetryResponse,
)
from ..services.cron.managed.storage import transaction
from ..services.cron.report_pool.retry import retry_report_pool_tasks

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
    beijing = timezone(timedelta(hours=8))
    bounds = [
        (
            value.astimezone(beijing).replace(tzinfo=None)
            if value is not None and value.tzinfo is not None
            else value
        )
        for value in (start_time, end_time)
    ]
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
    return {
        "source_id": body.source_id,
        "sap_id": body.sap_id,
        "trace_id": body.trace_id,
        "job_id": body.job_id,
        "custuid": cust_uid,
        "skill_id": skill_id,
    }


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
            result = await retry_report_pool_tasks(tx, targets)
    except HTTPException:
        raise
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
