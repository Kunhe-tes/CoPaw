# -*- coding: utf-8 -*-
import pytest


class FakeDb:
    def __init__(self, latest_status):
        self.latest_status = latest_status

    async def fetch_all(self, query, params):
        if "swe_marketplace_skills" in query:
            assert params == ("SRC", "SK1")
            return [{"skill_id": "SK1", "skill_name": "经营方案"}]
        assert "swe_cron_report_pool_tasks" in query
        return [
            {
                "id": 2,
                "custuid": "C1",
                "cust_name": "张*",
                "skill_id": "SK1",
                "status": self.latest_status,
                "error_type": (
                    "HTTP" if self.latest_status == "failed" else None
                ),
                "attempt": 2,
                "error_reason": None,
                "started_at": None,
                "finished_at": None,
                "template_id": "TPL1",
                "result_id": "R1",
                "sap_id": "SAP1",
                "bbk": "110",
                "source_id": "SRC",
            },
            {
                "id": 1,
                "custuid": "C1",
                "cust_name": "张*",
                "skill_id": "SK1",
                "status": "failed",
                "attempt": 1,
                "error_reason": "失败",
                "started_at": None,
                "finished_at": None,
                "template_id": None,
                "result_id": None,
                "sap_id": "SAP1",
                "bbk": "110",
                "source_id": "SRC",
            },
        ]


class StatusDb:
    async def fetch_all(self, query, params):
        assert "source_id=%s" in query
        return [
            {
                "sap_id": "SAP1",
                "trace_id": "TR1",
                "job_id": "JOB1",
                "custuid": "C1",
                "skill_id": "SK1",
                "status": "success",
                "id": 3,
            },
            {
                "sap_id": "SAP1",
                "trace_id": "TR1",
                "job_id": "JOB1",
                "custuid": "C2",
                "skill_id": "SK1",
                "status": "failed",
                "id": 2,
            },
            {
                "sap_id": "SAP1",
                "trace_id": "TR1",
                "job_id": "JOB1",
                "custuid": "C2",
                "skill_id": "SK1",
                "status": "success",
                "id": 1,
            },
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize("latest_status", ["success", "failed"])
async def test_report_query_aggregates_latest_and_history(latest_status):
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    result = await ReportPoolQueryService(FakeDb(latest_status)).reports(
        sap_id="SAP1",
        source_id="SRC",
        trace_id="TR1",
        job_id="JOB1",
    )
    item = result["items"][0]
    assert item["status"] == latest_status
    assert item["retryable"] == (latest_status == "failed")
    assert item["retry_count"] == 1
    if latest_status == "success":
        assert item["report_url"].startswith("/console/reportView?")
    else:
        assert item["report_url"] is None
    assert item["history"][1]["status"] == "failed"


@pytest.mark.asyncio
async def test_member_statuses_aggregate_latest_per_customer_and_skill():
    from monitor.app.services.cron.report_pool_query import (
        ReportPoolQueryService,
    )

    result = await ReportPoolQueryService(StatusDb()).member_statuses(
        source_id="SRC",
        targets=[
            {"sap_id": "SAP1", "trace_id": "TR1", "job_id": "JOB1"},
            {"sap_id": "SAP2", "trace_id": "TR2", "job_id": "JOB2"},
        ],
    )
    assert [item["status"] for item in result["items"]] == [
        "failed",
        "no_report",
    ]
