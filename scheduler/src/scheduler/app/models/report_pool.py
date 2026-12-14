# -*- coding: utf-8 -*-
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ReportPoolCustomer(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    cust_uid: str = Field(alias="custUid", min_length=1, max_length=64)
    cust_name: str | None = Field(
        default=None,
        alias="custName",
        max_length=255,
    )


class ReportPoolEnqueueRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    request_id: str | None = Field(
        default=None,
        alias="requestId",
        max_length=64,
    )
    source_id: str = Field(alias="sourceId", min_length=1, max_length=64)
    trace_id: str = Field(alias="traceId", min_length=1, max_length=64)
    factory_trace_id: str = Field(min_length=1, max_length=64)
    job_id: str = Field(alias="jobId", min_length=1, max_length=64)
    skill_id: str = Field(alias="skillId", min_length=1, max_length=64)
    sap_id: str = Field(alias="sapId", min_length=1, max_length=64)
    bbk: str = Field(min_length=1, max_length=64)
    custs: list[ReportPoolCustomer] = Field(min_length=1, max_length=1000)


class ReportPoolEnqueueResponse(BaseModel):
    enqueue_id: int = Field(alias="enqueueId")
    accepted: int
    duplicated: int
    skipped: int = 0


class ReportPoolRetryRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    source_id: str = Field(alias="sourceId", min_length=1, max_length=64)
    sap_id: str = Field(alias="sapId", min_length=1, max_length=64)
    trace_id: str = Field(alias="traceId", min_length=1, max_length=64)
    job_id: str = Field(alias="jobId", min_length=1, max_length=64)
    cust_uid: str = Field(alias="custUid", min_length=1, max_length=64)
    skill_id: str = Field(alias="skillId", min_length=1, max_length=64)
    confirmed_report_task_id: int | None = Field(
        default=None,
        alias="confirmedReportTaskId",
        gt=0,
    )


class ReportPoolBatchRetryRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    source_id: str = Field(alias="sourceId", min_length=1, max_length=64)
    sap_id: str = Field(alias="sapId", min_length=1, max_length=64)
    batch_id: str | None = Field(default=None, alias="batchId", max_length=64)
    trace_id: str | None = Field(default=None, alias="traceId", max_length=64)
    job_id: str | None = Field(default=None, alias="jobId", max_length=64)

    @model_validator(mode="after")
    def validate_target(self):
        if self.batch_id:
            if self.trace_id or self.job_id:
                raise ValueError("report_pool_retry_batch_target_conflict")
            return self
        if not self.trace_id or not self.job_id:
            raise ValueError("report_pool_retry_batch_target_required")
        return self


class ReportPoolRetryResponse(BaseModel):
    queued: int
    skipped: int
    reasons: dict[str, int] = Field(default_factory=dict)


class ReportPoolDispatchRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    cust_uid: str = Field(alias="custUid", min_length=1, max_length=128)
    skill_id: str = Field(alias="skillId", min_length=1, max_length=128)
    sap_id: str = Field(alias="sapId", min_length=1, max_length=128)
    trace_id: str = Field(alias="traceId", min_length=1, max_length=128)
    force_rerun: bool = Field(default=True, alias="forceRerun")


class ReportPoolCustomerResult(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    cust_uid: str = Field(alias="custUid", min_length=1, max_length=128)
    task_id: str | None = Field(default=None, alias="taskId")
    result_id: str | None = Field(default=None, alias="resultId")


class ReportPoolResponseData(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    template_id: str | None = Field(default=None, alias="templateId")
    template_result_id: str | None = Field(
        default=None,
        alias="templateResultId",
    )
    template_name: str | None = Field(default=None, alias="templateName")
    message: str | None = None
    cust_result_list: list[ReportPoolCustomerResult] = Field(
        default_factory=list,
        alias="custResultList",
    )


class ReportPoolResponse(BaseModel):
    code: int | str
    msg: str = ""
    data: ReportPoolResponseData = Field(
        default_factory=ReportPoolResponseData,
    )
