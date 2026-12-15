# -*- coding: utf-8 -*-
import sqlite3
from datetime import datetime, timezone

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
        if "MAX(id) AS id" in query:
            assert params == (
                "SRC",
                datetime(2026, 12, 14, 21),
                datetime(2026, 12, 14, 22),
            )
            with sqlite3.connect(":memory:") as conn:
                conn.row_factory = sqlite3.Row
                conn.executescript("""
                    CREATE TABLE swe_cron_report_pool_tasks (
                        id INTEGER PRIMARY KEY, source_id TEXT, enqueue_id INTEGER,
                        custuid TEXT, skill_id TEXT, status TEXT
                    );
                    INSERT INTO swe_cron_report_pool_tasks VALUES
                        (1,'SRC',1,'C1','SK1','failed'),
                        (2,'SRC',1,'C1','SK1','success'),
                        (3,'SRC',1,'C2','SK1','failed'),
                        (4,'SRC',1,'C2','SK1','queued'),
                        (5,'SRC',2,'C1','SK1','success'),
                        (6,'OTHER',3,'C1','SK1','failed');
                    ALTER TABLE swe_cron_report_pool_tasks ADD COLUMN enqueue_time TEXT;
                    UPDATE swe_cron_report_pool_tasks SET enqueue_time='2026-12-14 21:30:00';
                    UPDATE swe_cron_report_pool_tasks SET enqueue_time='2026-12-13 21:30:00' WHERE id=5;
                """)
                return [
                    dict(row)
                    for row in conn.execute(
                        query.replace("%s", "?"),
                        (
                            params[0],
                            params[1].isoformat(" "),
                            params[2].isoformat(" "),
                        ),
                    )
                ]
        if "swe_marketplace_skills" in query:
            assert params == ("SRC", "SK1")
            return [{"skill_id": "SK1", "skill_name": "经营方案"}]
        if "dispatch_worker_capacity" in query:
            return []
        if "report_pool_tasks" in query:
            return [{"id": 7, "status": "running", "skill_id": "SK1"}]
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
        start=datetime(2026, 12, 14, 13, tzinfo=timezone.utc),
        end=datetime(2026, 12, 14, 14, tzinfo=timezone.utc),
    )
    assert result["total"] == 1
    assert result["occupants"][0]["id"] == 7
    assert result["current_capacity"]["provider_id"] == "report_pool"
    assert result["policy"]["strategy"]["baseline_workers"] == 2
    assert result["skills"] == ["SK1"]
    assert result["skill_names"] == {"SK1": "经营方案"}
    assert result["skill_stats"] == [
        {
            "skill_id": "SK1",
            "queued": 1,
            "in_progress": 0,
            "skipped": 0,
            "success": 1,
            "failed": 0,
        },
    ]
    occupant_query = next(
        query
        for query, _ in db.fetch_all_calls
        if "report_pool_tasks" in query
    )
    assert "status IN ('dispatching','running')" in occupant_query
    assert "status IN ('dispatching','running')" in db.fetch_one_calls[0][0]
    assert result["skill_stats"][0]["queued"] == 1
    assert "skill_id=%s" in occupant_query
