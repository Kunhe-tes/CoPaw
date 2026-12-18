# -*- coding: utf-8 -*-
import json

import httpx
import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("customers", "result_id"),
    [
        ([{"custUid": "C1", "resultId": "R1"}], "R1"),
        ([{"custUid": "C2", "resultId": "R2"}], None),
        ([], None),
        (None, None),
    ],
)
async def test_report_client_posts_contract_and_returns_customer_task(
    customers,
    result_id,
):
    from scheduler.app.services.cron.report_pool.external_client import (
        ReportPoolExternalClient,
    )

    requests = []

    async def respond(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "code": "200",
                "message": "ok",
                "data": {
                    "templateId": "337",
                    "templateResultId": None,
                    "taskId": "T1",
                    "custResultList": customers,
                },
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond),
    ) as http:
        client = ReportPoolExternalClient("http://agentframework", http=http)
        result = await client.dispatch(
            cust_uid="C1",
            skill_id="SK1",
            sap_id="SAP1",
            trace_id="TRACE1",
            factory_trace_id="FACTORY1",
        )

    assert result.task_id == "T1"
    assert result.cust_uid == "C1"
    assert result.result_id == result_id
    assert requests[0].url.path == (
        "/cust-business/cust/generate-html/retry-by-cust-skill"
    )
    assert requests[0].headers["content-type"] == "application/json"
    assert requests[0].headers["x-b3-traceid"] == "FACTORY1"
    assert requests[0].headers.get("x-tenant-id") is None
    assert json.loads(requests[0].content) == {
        "custUid": "C1",
        "skillId": "SK1",
        "sapId": "SAP1",
        "traceId": "TRACE1",
        "forceRerun": True,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "error"),
    [
        (
            {"code": 400, "msg": "参数错误", "data": {}},
            "report_pool_external_400",
        ),
        (
            {"code": 500, "msg": "业务错误", "data": {}},
            "report_pool_external_500",
        ),
        (
            {
                "code": 200,
                "data": {
                    "custResultList": [{"custUid": "C1", "resultId": "R1"}],
                },
            },
            "report_pool_external_task_id_missing",
        ),
    ],
)
async def test_report_client_rejects_failed_or_missing_task(payload, error):
    from scheduler.app.services.cron.report_pool.external_client import (
        ReportPoolExternalClient,
        ReportPoolExternalError,
    )

    async def respond(_request):
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond),
    ) as http:
        client = ReportPoolExternalClient("http://agentframework", http=http)
        with pytest.raises(ReportPoolExternalError, match=error):
            await client.dispatch(
                cust_uid="C1",
                skill_id="SK1",
                sap_id="SAP1",
                trace_id="TRACE1",
                factory_trace_id="FACTORY1",
            )
