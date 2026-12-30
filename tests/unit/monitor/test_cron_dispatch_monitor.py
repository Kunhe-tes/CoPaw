# -*- coding: utf-8 -*-
from datetime import datetime

import pytest

from monitor.app.models.cron import (
    CronDispatchDetailQueryParams,
    CronDispatchPolicyItem,
)
from monitor.app.services.cron import query_service as query_service_module
from monitor.app.services.cron.query_service import QueryService


class FakeDb:
    def __init__(self, *, one_results=None, all_results=None):
        self.one_results = list(one_results or [])
        self.all_results = list(all_results or [])
        self.fetch_one_calls = []
        self.fetch_all_calls = []

    async def fetch_one(self, sql, params=None):
        self.fetch_one_calls.append((sql, params))
        return self.one_results.pop(0) if self.one_results else None

    async def fetch_all(self, sql, params=None):
        self.fetch_all_calls.append((sql, params))
        return self.all_results.pop(0) if self.all_results else []


def test_map_dispatch_policy_ignores_non_list_strategy_schedule():
    policy = QueryService()._map_dispatch_policy(
        {
            "source_id": "RMASSIST",
            "provider_id": "provider-a",
            "model_id": "model-a",
            "default_strategy_id": "strategy-a",
            "strategy_schedule": (
                '{"start_time":"16:00","end_time":"21:00",'
                '"strategy_id":"peak_1"}'
            ),
            "enabled": 1,
        },
    )

    assert policy.strategy_schedule is None


def test_map_dispatch_policy_filters_invalid_schedule_items():
    policy = QueryService()._map_dispatch_policy(
        {
            "source_id": "RMASSIST",
            "provider_id": "provider-a",
            "model_id": "model-a",
            "default_strategy_id": "strategy-a",
            "strategy_schedule": '[{"strategy_id":"peak_1"}, "invalid"]',
            "enabled": 1,
        },
    )

    assert policy.strategy_schedule == [{"strategy_id": "peak_1"}]


def test_dispatch_policy_item_accepts_strategy_schedule_without_validation():
    strategy_schedule = {"strategy_id": "peak_1"}
    policy = CronDispatchPolicyItem(
        source_id="RMASSIST",
        provider_id="provider-a",
        model_id="model-a",
        default_strategy_id="strategy-a",
        strategy_schedule=strategy_schedule,
    )

    assert policy.strategy_schedule == strategy_schedule
