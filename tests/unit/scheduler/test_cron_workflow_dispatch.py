# -*- coding: utf-8 -*-
"""Batch creation freezes workflow configuration identity and model pool."""

import json

import pytest

from scheduler.app.services.cron.workflow_binding import (
    resolve_workflow_batch_jobs,
)


class _Db:
    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    async def fetch_all(self, query, params):
        self.queries.append((query, params))
        return self.rows


@pytest.mark.asyncio
async def test_workflow_jobs_share_one_frozen_config_and_agent_is_untouched():
    db = _Db(
        [
            {
                "binding_id": "binding-1",
                "source_id": "RMASSIST",
                "current_version": 3,
                "enabled": 1,
                "config_json": json.dumps(
                    {"provider_id": "provider-a", "model_id": "model-a"},
                ),
            },
        ],
    )
    jobs = [
        {
            "id": "parent",
            "task_type": "workflow",
            "source_id": "RMASSIST",
            "workflow_binding_id": "binding-1",
        },
        {
            "job_id": "child",
            "task_type": "workflow",
            "source_id": "RMASSIST",
            "workflow_binding_id": "binding-1",
        },
        {"job_id": "agent", "task_type": "agent", "provider_id": "old"},
    ]

    await resolve_workflow_batch_jobs(jobs, db)

    assert len(db.queries) == 1
    assert db.queries[0][1] == ("binding-1",)
    assert jobs[0]["workflow_config_version"] == 3
    assert jobs[1]["provider_id"] == "provider-a"
    assert jobs[1]["model_id"] == "model-a"
    assert jobs[2] == {
        "job_id": "agent",
        "task_type": "agent",
        "provider_id": "old",
    }


@pytest.mark.asyncio
async def test_workflow_job_without_published_binding_fails_closed():
    db = _Db([])

    with pytest.raises(RuntimeError, match="binding"):
        await resolve_workflow_batch_jobs(
            [
                {
                    "id": "parent",
                    "task_type": "workflow",
                    "source_id": "RMASSIST",
                    "workflow_binding_id": "missing",
                },
            ],
            db,
        )
