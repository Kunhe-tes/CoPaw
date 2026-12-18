# -*- coding: utf-8 -*-
from datetime import datetime

from fastapi import APIRouter, Depends, Query

from ..database.connection import get_db_connection
from ..models.report_pool_query import (
    ReportPoolHistoryResponse,
    ReportPoolReportsResponse,
    ReportPoolStatusesRequest,
    ReportPoolStatusesResponse,
)
from ..services.cron.report_pool_query import ReportPoolQueryService
from .managed_cron_board import check_range, manager_source

router = APIRouter(prefix="/monitor/report-pool", tags=["report-pool"])

_STATUS_PATTERN = (
    "^(queued|in_progress|success|failed|skipped|running|dispatching)$"
)
_SORT_FIELD_PATTERN = "^(started_at|finished_at)$"
_SORT_ORDER_PATTERN = "^(asc|desc)$"


@router.get("/reports", response_model=ReportPoolReportsResponse)
async def report_pool_reports(
    sap_id: str = Query(alias="sapId", min_length=1, max_length=128),
    trace_id: str = Query(alias="traceId", min_length=1, max_length=128),
    job_id: str = Query(alias="jobId", min_length=1, max_length=128),
    cust_uid: str | None = Query(
        default=None,
        alias="custUid",
        max_length=128,
    ),
    skill_id: str | None = Query(
        default=None,
        alias="skillId",
        max_length=128,
    ),
    status: str | None = Query(default=None, pattern=_STATUS_PATTERN),
    sort_by: str = Query(
        default="finished_at",
        alias="sortBy",
        pattern=_SORT_FIELD_PATTERN,
    ),
    sort_order: str = Query(
        default="desc",
        alias="sortOrder",
        pattern=_SORT_ORDER_PATTERN,
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, alias="pageSize", ge=1, le=100),
    source=Depends(manager_source),
    db=Depends(get_db_connection),
) -> ReportPoolReportsResponse:
    return ReportPoolReportsResponse.model_validate(
        await ReportPoolQueryService(db).reports(
            sap_id=sap_id,
            source_id=source,
            trace_id=trace_id,
            job_id=job_id,
            cust_uid=cust_uid,
            skill_id=skill_id,
            status=status,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            page_size=page_size,
        ),
    )


@router.get("/skill-reports", response_model=ReportPoolReportsResponse)
async def report_pool_skill_reports(
    skill_id: str = Query(alias="skillId", min_length=1, max_length=128),
    start_time: datetime | None = Query(default=None, alias="startTime"),
    end_time: datetime | None = Query(default=None, alias="endTime"),
    cust_uid: str | None = Query(
        default=None,
        alias="custUid",
        max_length=128,
    ),
    status: str | None = Query(default=None, pattern=_STATUS_PATTERN),
    sort_by: str = Query(
        default="finished_at",
        alias="sortBy",
        pattern=_SORT_FIELD_PATTERN,
    ),
    sort_order: str = Query(
        default="desc",
        alias="sortOrder",
        pattern=_SORT_ORDER_PATTERN,
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, alias="pageSize", ge=1, le=100),
    source=Depends(manager_source),
    db=Depends(get_db_connection),
) -> ReportPoolReportsResponse:
    check_range(start_time, end_time)
    return ReportPoolReportsResponse.model_validate(
        await ReportPoolQueryService(db).skill_reports(
            source_id=source,
            skill_id=skill_id,
            start_time=start_time,
            end_time=end_time,
            cust_uid=cust_uid,
            status=status,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            page_size=page_size,
        ),
    )


@router.get("/job-reports", response_model=ReportPoolReportsResponse)
async def report_pool_job_reports(
    main_job_id: str = Query(alias="mainJobId", min_length=1, max_length=128),
    start_time: datetime | None = Query(default=None, alias="startTime"),
    end_time: datetime | None = Query(default=None, alias="endTime"),
    cust_uid: str | None = Query(
        default=None,
        alias="custUid",
        max_length=128,
    ),
    status: str | None = Query(default=None, pattern=_STATUS_PATTERN),
    sort_by: str = Query(
        default="finished_at",
        alias="sortBy",
        pattern=_SORT_FIELD_PATTERN,
    ),
    sort_order: str = Query(
        default="desc",
        alias="sortOrder",
        pattern=_SORT_ORDER_PATTERN,
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, alias="pageSize", ge=1, le=100),
    source=Depends(manager_source),
    db=Depends(get_db_connection),
) -> ReportPoolReportsResponse:
    check_range(start_time, end_time)
    return ReportPoolReportsResponse.model_validate(
        await ReportPoolQueryService(db).job_reports(
            source_id=source,
            main_job_id=main_job_id,
            start_time=start_time,
            end_time=end_time,
            cust_uid=cust_uid,
            status=status,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            page_size=page_size,
        ),
    )


@router.get("/reports/history", response_model=ReportPoolHistoryResponse)
async def report_pool_report_history(
    sap_id: str = Query(alias="sapId", min_length=1, max_length=128),
    trace_id: str = Query(alias="traceId", min_length=1, max_length=128),
    job_id: str = Query(alias="jobId", min_length=1, max_length=128),
    cust_uid: str = Query(alias="custUid", min_length=1, max_length=128),
    skill_id: str = Query(alias="skillId", min_length=1, max_length=128),
    attempt_index: int | None = Query(
        default=None,
        alias="attemptIndex",
        ge=1,
    ),
    source=Depends(manager_source),
    db=Depends(get_db_connection),
) -> ReportPoolHistoryResponse:
    return ReportPoolHistoryResponse.model_validate(
        await ReportPoolQueryService(db).report_history(
            source_id=source,
            sap_id=sap_id,
            trace_id=trace_id,
            job_id=job_id,
            cust_uid=cust_uid,
            skill_id=skill_id,
            attempt_index=attempt_index,
        ),
    )


@router.post("/member-statuses", response_model=ReportPoolStatusesResponse)
async def report_pool_member_statuses(
    request: ReportPoolStatusesRequest,
    source=Depends(manager_source),
    db=Depends(get_db_connection),
) -> ReportPoolStatusesResponse:
    return ReportPoolStatusesResponse.model_validate(
        await ReportPoolQueryService(db).member_statuses(
            source_id=source,
            targets=[item.model_dump() for item in request.items],
        ),
    )
