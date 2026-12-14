# -*- coding: utf-8 -*-
from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from ....models.report_pool import (
    ReportPoolDispatchRequest,
    ReportPoolResponse,
)

REPORT_GENERATE_PATH = "/cust-business/cust/generate-html/retry-by-cust-skill"
logger = logging.getLogger(__name__)


class ReportPoolExternalError(RuntimeError):
    """The external report service rejected or malformed a dispatch."""


@dataclass(frozen=True)
class ReportPoolDispatchResult:
    task_id: str
    cust_uid: str
    result_id: str | None = None
    template_id: str | None = None
    template_result_id: str | None = None


class ReportPoolExternalClient:
    def __init__(
        self,
        base_url: str,
        *,
        http: httpx.AsyncClient | None = None,
        timeout: float = 60,
    ) -> None:
        base = base_url.strip().rstrip("/")
        if not base.startswith(("http://", "https://")):
            raise ValueError("report_pool_external_base_url_invalid")
        self.base_url = base
        self.http = http
        self.timeout = timeout

    async def dispatch(
        self,
        *,
        cust_uid: str,
        skill_id: str,
        sap_id: str,
        trace_id: str,
        factory_trace_id: str,
    ) -> ReportPoolDispatchResult:
        request = ReportPoolDispatchRequest(
            custUid=cust_uid,
            skillId=skill_id,
            sapId=sap_id,
            traceId=trace_id,
            forceRerun=True,
        )
        response = await self._post(request, factory_trace_id)
        if str(response.code) != "200":
            raise ReportPoolExternalError(
                f"report_pool_external_{str(response.code).lower()}",
            )
        task_id = response.data.task_id
        if not task_id or not task_id.strip():
            raise ReportPoolExternalError(
                "report_pool_external_task_id_missing",
            )
        match = next(
            (
                item
                for item in response.data.cust_result_list or ()
                if item.cust_uid == cust_uid
            ),
            None,
        )
        return ReportPoolDispatchResult(
            task_id=task_id,
            cust_uid=cust_uid,
            result_id=match.result_id if match is not None else None,
            template_id=response.data.template_id,
            template_result_id=response.data.template_result_id,
        )

    async def _post(
        self,
        request: ReportPoolDispatchRequest,
        factory_trace_id: str,
    ) -> ReportPoolResponse:
        url = f"{self.base_url}{REPORT_GENERATE_PATH}"
        try:
            if self.http is not None:
                response = await self.http.post(
                    url,
                    headers={
                        "Content-Type": "application/json",
                        "X-B3-Traceid": factory_trace_id,
                    },
                    json=request.model_dump(by_alias=True),
                    timeout=self.timeout,
                )
            else:
                async with httpx.AsyncClient(
                    timeout=self.timeout,
                    follow_redirects=False,
                ) as client:
                    response = await client.post(
                        url,
                        headers={
                            "Content-Type": "application/json",
                            "X-B3-Traceid": factory_trace_id,
                        },
                        json=request.model_dump(by_alias=True),
                    )
            if logger.isEnabledFor(logging.INFO):
                logger.info(
                    "Report generation response: status=%s body=%r",
                    response.status_code,
                    response.text,
                )
            response.raise_for_status()
            payload = response.json()
            return ReportPoolResponse.model_validate(payload)
        except ReportPoolExternalError:
            raise
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise ReportPoolExternalError(
                "report_pool_external_request_failed",
            ) from exc
