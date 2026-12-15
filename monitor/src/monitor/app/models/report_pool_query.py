# -*- coding: utf-8 -*-
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class ReportPoolHistoryItem(BaseModel):
    attempt: int
    status: str
    error_reason: str | None = None
    error_type: str | None = None
    report_url: str | None = None


class ReportPoolItem(BaseModel):
    report_task_id: int
    custuid: str
    cust_nm: str | None = None
    skill_id: str
    skill_name: str | None = None
    status: str
    attempt: int
    retry_count: int
    retryable: bool = False
    error_type: str | None = None
    error_reason: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    report_url: str | None = None
    history: list[ReportPoolHistoryItem] = Field(default_factory=list)


class ReportPoolReportsResponse(BaseModel):
    items: list[ReportPoolItem] = Field(default_factory=list)


class ReportPoolStatusTarget(BaseModel):
    sap_id: str = Field(alias="sapId", min_length=1, max_length=128)
    trace_id: str = Field(alias="traceId", min_length=1, max_length=128)
    job_id: str = Field(alias="jobId", min_length=1, max_length=128)


class ReportPoolStatusesRequest(BaseModel):
    items: list[ReportPoolStatusTarget] = Field(min_length=1, max_length=100)


class ReportPoolMemberStatus(BaseModel):
    sap_id: str = Field(alias="sapId")
    trace_id: str = Field(alias="traceId")
    job_id: str = Field(alias="jobId")
    status: str


class ReportPoolStatusesResponse(BaseModel):
    items: list[ReportPoolMemberStatus] = Field(default_factory=list)
