# -*- coding: utf-8 -*-
from contextlib import asynccontextmanager

import pytest


class FakeDb:
    def __init__(self):
        self.one = None
        self.all = []
        self.calls = []

    @asynccontextmanager
    async def transaction(self):
        yield self

    async def fetch_one(self, query, params):
        self.calls.append((query, params))
        return self.one

    async def fetch_all(self, query, params):
        self.calls.append((query, params))
        return self.all.pop(0)


@pytest.mark.asyncio
async def test_report_pool_scope_is_discovered_for_capacity_adjustment():
    from datetime import datetime, timezone

    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )

    db = FakeDb()
    db.all = [
        [],
        [],
        [],
        [
            {
                "source_id": "SRC",
                "provider_id": "report_pool",
                "model_id": "default",
            },
        ],
    ]
    scopes = await ManagedCapacityFeedback(
        db,
        report_pool_enabled=True,
    ).scopes(now_utc=datetime(2026, 12, 14, 13, 10, tzinfo=timezone.utc))
    assert db.calls[0][1][0] == "2026-12-14 13:10:00"
    assert db.calls[1][1] == db.calls[2][1] == ()
    assert db.calls[3][1][0] == "2026-12-14 21:10:00"
    assert scopes == [
        {
            "source_id": "SRC",
            "provider_id": "report_pool",
            "model_id": "default",
        },
    ]


@pytest.mark.asyncio
async def test_report_pool_feedback_counts_terminals_and_returns_unused_ids():
    from datetime import datetime, timedelta, timezone

    from scheduler.app.services.cron.managed.feedback import (
        ManagedCapacityFeedback,
    )

    db = FakeDb()
    db.one = {"pending_count": 2, "claimed_count": 1, "running_count": 3}
    db.all = [
        [
            {"id": 12, "success_count": 1, "failure_count": 0},
            {"id": 13, "success_count": 0, "failure_count": 1},
        ],
    ]
    now = datetime(2026, 12, 14, 13, 10, tzinfo=timezone.utc)
    result = await ManagedCapacityFeedback(db).summarize(
        since=now - timedelta(minutes=5),
        now_utc=now,
        scope={
            "source_id": "SRC",
            "provider_id": "report_pool",
            "model_id": "default",
        },
        unused_only=True,
    )
    assert result["pending_count"] == 2
    assert result["claimed_count"] == 1
    assert result["running_count"] == 3
    assert result["success_count"] == 1
    assert result["failure_count"] == 1
    assert result["feedback_samples"] == {"report_pool_tasks": [12, 13]}
    assert db.calls[0][1] == (
        "2026-12-14 21:10:00",
        "SRC",
        "2026-12-14 21:05:00",
    )
    assert db.calls[1][1] == (
        "SRC",
        "2026-12-14 21:05:00",
        "2026-12-14 21:10:00",
    )
