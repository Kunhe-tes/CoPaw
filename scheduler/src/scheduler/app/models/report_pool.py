# -*- coding: utf-8 -*-
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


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
    expected_report_task_id: int | None = Field(
        default=None,
        alias="expectedReportTaskId",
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
        if self.batch_id and (self.trace_id or self.job_id):
            raise ValueError("report_pool_retry_batch_target_conflict")
        if not self.batch_id and not (self.trace_id and self.job_id):
            raise ValueError("report_pool_retry_batch_target_required")
        return self


class ReportPoolRetryResponse(BaseModel):
    queued: int
    skipped: int
    reasons: dict[str, int] = Field(default_factory=dict)


class ReportPoolRerunRequest(BaseModel):
    """单条重跑已完成报告；身份与重试一致，复用同一谱系。"""

    model_config = ConfigDict(populate_by_name=True)

    source_id: str = Field(alias="sourceId", min_length=1, max_length=64)
    sap_id: str = Field(alias="sapId", min_length=1, max_length=64)
    trace_id: str = Field(alias="traceId", min_length=1, max_length=64)
    job_id: str = Field(alias="jobId", min_length=1, max_length=64)
    cust_uid: str = Field(alias="custUid", min_length=1, max_length=64)
    skill_id: str = Field(alias="skillId", min_length=1, max_length=64)
    expected_report_task_id: int | None = Field(
        default=None,
        alias="expectedReportTaskId",
        gt=0,
    )


class ReportPoolScopeRequest(BaseModel):
    """批量操作作用域：成员（sapId+traceId+jobId）、技能或主任务（+入队时间范围）。"""

    model_config = ConfigDict(populate_by_name=True)

    source_id: str = Field(alias="sourceId", min_length=1, max_length=64)
    scope: Literal["member", "skill", "job"]
    sap_id: str | None = Field(
        default=None,
        alias="sapId",
        min_length=1,
        max_length=64,
    )
    trace_id: str | None = Field(
        default=None,
        alias="traceId",
        min_length=1,
        max_length=64,
    )
    job_id: str | None = Field(
        default=None,
        alias="jobId",
        min_length=1,
        max_length=64,
    )
    skill_id: str | None = Field(
        default=None,
        alias="skillId",
        min_length=1,
        max_length=64,
    )
    main_job_id: str | None = Field(
        default=None,
        alias="mainJobId",
        min_length=1,
        max_length=64,
    )
    start_time: datetime | None = Field(default=None, alias="startTime")
    end_time: datetime | None = Field(default=None, alias="endTime")

    @model_validator(mode="after")
    def validate_scope(self):
        if self.scope == "member":
            if not (self.sap_id and self.trace_id and self.job_id):
                raise ValueError("report_pool_scope_member_identity_required")
        elif self.scope == "skill":
            if not self.skill_id:
                raise ValueError("report_pool_scope_skill_required")
        elif self.scope == "job":
            if not self.main_job_id:
                raise ValueError("report_pool_scope_job_required")
        return self


class ReportPoolSourceRetryRequest(BaseModel):
    """按当前渠道和所选入队时间范围重试所有技能的失败任务。"""

    model_config = ConfigDict(populate_by_name=True)

    source_id: str = Field(alias="sourceId", min_length=1, max_length=64)
    scope: Literal["source"]
    start_time: datetime = Field(alias="startTime")
    end_time: datetime = Field(alias="endTime")


class ReportPoolTaskSkipRequest(BaseModel):
    """单条排队任务跳过；按执行行主键与被调用渠道定位。"""

    model_config = ConfigDict(populate_by_name=True)

    source_id: str = Field(alias="sourceId", min_length=1, max_length=64)
    report_task_id: int = Field(alias="reportTaskId", gt=0)


class ReportPoolPauseRequest(BaseModel):
    """按技能暂停或恢复个人报告；不传 skillId 时作用于当前渠道全部技能。"""

    model_config = ConfigDict(populate_by_name=True)

    source_id: str = Field(alias="sourceId", min_length=1, max_length=64)
    paused: bool = Field(strict=True)
    skill_id: str | None = Field(
        default=None,
        alias="skillId",
        min_length=1,
        max_length=64,
    )

    @field_validator("skill_id")
    @classmethod
    def validate_skill_id(cls, value):
        if value == "*":
            raise ValueError("report_pool_invalid_skill")
        return value


class ReportPoolSkipResponse(BaseModel):
    skipped: int
    reasons: dict[str, int] = Field(default_factory=dict)


class ReportPoolCancelResponse(BaseModel):
    cancelled: int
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
    result_id: str | None = Field(default=None, alias="resultId")


class ReportPoolResponseData(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    template_id: str | None = Field(default=None, alias="templateId")
    template_result_id: str | None = Field(
        default=None,
        alias="templateResultId",
    )
    template_name: str | None = Field(default=None, alias="templateName")
    task_id: str | None = Field(default=None, alias="taskId")
    message: str | None = None
    cust_result_list: list[ReportPoolCustomerResult] | None = Field(
        default=None,
        alias="custResultList",
    )


class ReportPoolResponse(BaseModel):
    code: int | str
    msg: str = ""
    data: ReportPoolResponseData = Field(
        default_factory=ReportPoolResponseData,
    )
