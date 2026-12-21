# -*- coding: utf-8 -*-
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class ReportPoolHistoryItem(BaseModel):
    report_task_id: int
    enqueue_id: int
    task_id: str | None = None
    attempt: int
    attempt_index: int
    retry_kind: str | None = None
    status: str
    error_type: str | None = None
    error_reason: str | None = None
    error_source: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    report_url: str | None = None


class ReportPoolReportItem(BaseModel):
    report_task_id: int
    enqueue_id: int
    task_id: str | None = None
    sap_id: str
    trace_id: str
    job_id: str
    main_job_id: str
    custuid: str
    cust_nm: str | None = None
    skill_id: str
    skill_name: str | None = None
    job_level: int | None = None
    status: str
    attempt: int
    attempt_index: int
    retry_count: int = 0
    rerun_count: int = 0
    retryable: bool = False
    rerunnable: bool = False
    skippable: bool = False
    error_type: str | None = None
    error_reason: str | None = None
    error_source: str | None = None
    enqueue_time: datetime | None = None
    not_before_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    report_url: str | None = None
    history: list[ReportPoolHistoryItem] = Field(default_factory=list)


# 兼容旧引用名。
ReportPoolItem = ReportPoolReportItem


class ReportPoolFailureType(BaseModel):
    type: str | None = None
    label: str
    count: int


class ReportPoolFailureSummary(BaseModel):
    total: int = 0
    types: list[ReportPoolFailureType] = Field(default_factory=list)


class ReportPoolReportsResponse(BaseModel):
    items: list[ReportPoolReportItem] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20
    failure_summary: ReportPoolFailureSummary = Field(
        default_factory=ReportPoolFailureSummary,
    )


class ReportPoolHistoryResponse(BaseModel):
    items: list[ReportPoolHistoryItem] = Field(default_factory=list)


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


class ReportPoolPauseStatus(BaseModel):
    source_id: str
    all_paused: bool
    skill_paused: bool | None = None
    paused: bool
