# -*- coding: utf-8 -*-
from scheduler.app.services.cron.dispatch_intent_service import (
    compute_batch_dispatch_order,
)
import json
from unittest.mock import AsyncMock
import pytest
from datetime import datetime


def test_user_priority_precedes_branch_and_heat():
    rows = [
        {"job_id": "hot", "tenant_id": "a", "viewer_heat_score": 999},
        {
            "job_id": "branch",
            "tenant_id": "b",
            "viewer_heat_score": 10,
            "payload": {"dispatch_priority": {"branch_rank": 1}},
        },
        {
            "job_id": "user",
            "tenant_id": "c",
            "viewer_heat_score": 0,
            "payload": {"dispatch_priority": {"user_rank": 1}},
        },
    ]
    assert [r["job_id"] for r in compute_batch_dispatch_order(rows)] == [
        "user",
        "branch",
        "hot",
    ]


def test_equal_user_rank_uses_branch_rank_before_heat():
    rows = [
        {
            "job_id": "a",
            "viewer_heat_score": 500,
            "payload": {"dispatch_priority": {"user_rank": 1}},
        },
        {
            "job_id": "b",
            "viewer_heat_score": 0,
            "payload": {
                "dispatch_priority": {"user_rank": 1, "branch_rank": 1}
            },
        },
    ]
    assert [r["job_id"] for r in compute_batch_dispatch_order(rows)] == [
        "b",
        "a",
    ]
