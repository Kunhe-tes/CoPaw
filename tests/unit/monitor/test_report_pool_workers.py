# -*- coding: utf-8 -*-
import pytest


class FakeDb:
    def __init__(self):
        self.fetch_one_calls = []
        self.fetch_all_calls = []

    async def fetch_one(self, query, params):
        self.fetch_one_calls.append((query, params))
        if "COUNT(*)" in query:
            return {"total": 1}
        if "worker_capacity" in query:
            return {
                "id": 1,
                "provider_id": "report_pool",
                "model_id": "default",
                "effective_workers": 2,
                "max_workers": 4,
                "success_count": 3,
                "failure_count": 1,
            }
        if "worker_policy" in query:
            return {
                "source_id": "SRC",
                "provider_id": "report_pool",
                "model_id": "default",
                "default_strategy_id": "standard",
                "strategy_id": "standard",
                "strategy_schedule": [],
                "enabled": 1,
                "strategy_enabled": 1,
                "min_workers": 1,
                "baseline_workers": 2,
                "max_workers": 4,
            }
        raise AssertionError(query)

    async def fetch_all(self, query, params):
        self.fetch_all_calls.append((query, params))
        if "DISTINCT skill_id" in query:
            return [{"skill_id": "SK1"}]
        if "dispatch_worker_capacity" in query:
            return []
        if "report_pool_tasks" in query:
            return [{"id": 7, "status": "queued", "skill_id": "SK1"}]
        raise AssertionError(query)


@pytest.mark.asyncio
async def test_report_pool_worker_read_returns_occupants_capacity_and_policy():
    from monitor.app.services.cron.report_pool_workers import (
        ReportPoolWorkerQuery,
    )

    db = FakeDb()
    result = await ReportPoolWorkerQuery(db).read(
        "SRC",
        page=1,
        page_size=20,
        skill_id="SK1",
    )
    assert result["total"] == 1
    assert result["occupants"][0]["id"] == 7
    assert result["current_capacity"]["provider_id"] == "report_pool"
    assert result["policy"]["strategy"]["baseline_workers"] == 2
    assert result["skills"] == ["SK1"]
    occupant_query = next(
        query
        for query, _ in db.fetch_all_calls
        if "report_pool_tasks" in query
    )
    assert "status IN ('queued','dispatching','running')" in occupant_query
    assert "skill_id=%s" in occupant_query
