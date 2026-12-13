# -*- coding: utf-8 -*-
from fastapi import APIRouter, Depends, Query, Request

from ..database.connection import get_db_connection
from ..models.report_pool_query import (
    ReportPoolReportsResponse,
    ReportPoolStatusesRequest,
    ReportPoolStatusesResponse,
)
from ..services.cron.report_pool_query import ReportPoolQueryService
from .managed_cron_board import manager_source

router = APIRouter(prefix="/monitor/report-pool", tags=["report-pool"])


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
