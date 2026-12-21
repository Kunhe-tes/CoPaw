# -*- coding: utf-8 -*-
"""Schedule edits and current strategy reads use the same Scheduler policy."""

import json
import sqlite3
from datetime import datetime, timezone

import pytest

from tests.unit.scheduler.test_managed_cron_executions import execution_setup


@pytest.fixture
def policy_db(execution_setup, monkeypatch):
    from scheduler.app.services.cron import dispatch_intent_service

    db, _, _ = execution_setup
    db.conn.executescript("""
        CREATE TABLE swe_cron_dispatch_model_worker_policy (
            source_id TEXT, provider_id TEXT, model_id TEXT,
            default_strategy_id TEXT, strategy_schedule TEXT, enabled INTEGER
        );
        CREATE TABLE swe_cron_dispatch_worker_strategy (
            strategy_id TEXT COLLATE NOCASE PRIMARY KEY, min_workers INTEGER, baseline_workers INTEGER,
            max_workers INTEGER, adjust_interval_seconds INTEGER,
            feedback_window_seconds INTEGER, stale_execution_seconds INTEGER,
            error_rate_rules TEXT, enabled INTEGER, description TEXT
        );
        INSERT INTO swe_cron_dispatch_model_worker_policy VALUES
            ('bank','provider','model','normal','[]',1),
            ('other','provider','model','normal','[]',1);
        INSERT INTO swe_cron_dispatch_worker_strategy VALUES
            ('normal',1,2,4,300,300,7200,'[]',1,''),
            ('peak',1,5,12,300,600,7200,'[]',1,''),
            ('retired',1,2,4,300,300,7200,'[]',0,'');
    """)
    monkeypatch.setattr(
        dispatch_intent_service, "get_db_connection", lambda: db
    )
    return db


@pytest.mark.asyncio
async def test_worker_policy_edit_updates_runtime_selection_and_detects_stale_revision(
    policy_db,
):
    from scheduler.app.services.cron.managed.worker_policies import (
        PolicyConflict,
        WorkerPolicyUpdate,
        read_worker_policy,
        save_worker_policy,
    )
    from scheduler.app.services.cron.scheduling_service import (
        CronSchedulingService,
        WorkerScope,
    )

    db = policy_db
    runtime = CronSchedulingService()
    scope = WorkerScope(
        source_id="bank", provider_id="provider", model_id="model"
    )
    settings = await read_worker_policy(db, scope)
    assert {item["strategy_id"] for item in settings["strategies"]} == {
        "normal",
        "peak",
    }
    update = WorkerPolicyUpdate(
        revision=settings["revision"],
        default_strategy_id="normal",
        strategy_schedule=[
            {
                "start_time": "23:00",
                "end_time": "02:00",
                "strategy_id": "peak",
            },
        ],
    )
    await save_worker_policy(db, scope, update)
    for hour, expected in [(0, "peak"), (2, "normal"), (23, "peak")]:
        now = datetime(2026, 12, 8, hour, tzinfo=timezone.utc)
        assert (
            await runtime._resolve_worker_strategy(scope, now)
        ).strategy_id == expected
    with pytest.raises(PolicyConflict):
        await save_worker_policy(db, scope, update)
    settings = await read_worker_policy(db, scope)
    unknown = update.model_copy(
        update={
            "revision": settings["revision"],
            "default_strategy_id": "retired",
        }
    )
    with pytest.raises(ValueError, match="worker_policy_invalid_strategy"):
        await save_worker_policy(db, scope, unknown)
    other = db.conn.execute(
        "SELECT strategy_schedule FROM swe_cron_dispatch_model_worker_policy WHERE source_id='other'",
    ).fetchone()
    assert json.loads(other[0]) == []


@pytest.mark.asyncio
async def test_worker_policy_route_uses_trusted_source_and_manager_role(
    policy_db,
):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from scheduler.app.routers.managed_batch_operations import worker_router
    from scheduler.app.routers.managed_cron_management import (
        management_database,
    )

    app = FastAPI()
    app.include_router(worker_router)
    app.dependency_overrides[management_database] = lambda: policy_db
    path = "/scheduler/cron/managed-dispatch/workers/policy?provider_id=provider&model_id=model"
    detail = "/scheduler/cron/managed-dispatch/workers/strategies/detail"
    actor = {"x-user-id": "me", "x-source-id": "bank"}
    manager = {**actor, "x-user-role": "manager"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get(path, headers=actor)).status_code == 403
        response = await client.get(path, headers=manager)
        assert response.status_code == 200
        settings = response.json()
        assert settings["active_strategy"]["strategy_id"] == "normal"
        assert (
            await client.get(f"{detail}?strategy_id=peak", headers=actor)
        ).status_code == 403
        peak = await client.get(f"{detail}?strategy_id=peak", headers=manager)
        assert peak.status_code == 200
        assert peak.json()["strategy_id"] == "peak"
        assert peak.json()["max_workers"] == 12
        assert peak.json()["feedback_window_seconds"] == 600
        assert (
            await client.get(f"{detail}?strategy_id=retired", headers=manager)
        ).status_code == 404
        update = {
            "revision": settings["revision"],
            "default_strategy_id": "peak",
            "strategy_schedule": [],
        }
        global_manager = {**manager, "x-source-id": "default"}
        assert (
            await client.put(path, headers=global_manager, json=update)
        ).status_code == 403
        assert (
            await client.put(path, headers=manager, json=update)
        ).status_code == 204
        assert (
            await client.put(path, headers=manager, json=update)
        ).status_code == 409


@pytest.mark.asyncio
async def test_manager_can_create_a_strategy_then_assign_it(
    policy_db, monkeypatch
):
    from mysql.connector.errors import IntegrityError
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from scheduler.app.routers.managed_batch_operations import worker_router
    from scheduler.app.routers.managed_cron_management import (
        management_database,
    )

    execute = policy_db.execute

    async def execute_with_duplicate_error(query, params=None):
        try:
            return await execute(query, params)
        except sqlite3.IntegrityError as exc:
            raise IntegrityError(msg=str(exc), errno=1062) from exc

    monkeypatch.setattr(policy_db, "execute", execute_with_duplicate_error)
    app = FastAPI()
    app.include_router(worker_router)
    app.dependency_overrides[management_database] = lambda: policy_db
    root = "/scheduler/cron/managed-dispatch/workers"
    policy = f"{root}/policy?provider_id=provider&model_id=model"
    manager = {
        "x-user-id": "me",
        "x-source-id": "bank",
        "x-user-role": "manager",
    }
    admin = {**manager, "x-user-role": "admin"}
    strategy = {
        "strategy_id": "morning",
        "description": "Morning traffic",
        "min_workers": 1,
        "baseline_workers": 3,
        "max_workers": 6,
        "adjust_interval_seconds": 60,
        "feedback_window_seconds": 300,
        "stale_execution_seconds": 7200,
        "error_rate_rules": [
            {
                "min_error_rate": 0,
                "max_error_rate": 0.02,
                "operation": "add",
                "value": 2,
            },
        ],
    }
    actor = {
        key: value for key, value in manager.items() if key != "x-user-role"
    }
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 非管理者仍不可维护全局策略。
        assert (
            await client.post(
                f"{root}/strategies", headers=actor, json=strategy
            )
        ).status_code == 403
        invalid = {**strategy, "max_workers": 2}
        assert (
            await client.post(
                f"{root}/strategies", headers=manager, json=invalid
            )
        ).status_code == 422
        for reserved_id in ("default", " DEFAULT "):
            reserved = await client.post(
                f"{root}/strategies",
                headers=manager,
                json={**strategy, "strategy_id": reserved_id},
            )
            assert reserved.status_code == 409
            assert reserved.json()["detail"] == "worker_strategy_reserved_id"
        created = await client.post(
            f"{root}/strategies", headers=manager, json=strategy
        )
        assert created.status_code == 201
        assert created.json() == {
            "strategy_id": "morning",
            "description": "Morning traffic",
        }
        assert (
            await client.post(
                f"{root}/strategies", headers=admin, json=strategy
            )
        ).status_code == 409
        settings = (await client.get(policy, headers=admin)).json()
        assert settings["active_strategy"]["strategy_id"] == "normal"
        assert created.json() in settings["strategies"]
        update = {
            "revision": settings["revision"],
            "default_strategy_id": "morning",
            "strategy_schedule": [],
        }
        assert (
            await client.put(policy, headers=admin, json=update)
        ).status_code == 204
        active = (await client.get(policy, headers=admin)).json()[
            "active_strategy"
        ]
        assert active["strategy_id"] == "morning"
        assert active["error_rate_rules"][0]["max_error_rate"] == 0.02
        catalog = (
            await client.get(f"{root}/strategies", headers=admin)
        ).json()
        record = next(
            item
            for item in catalog["items"]
            if item["strategy_id"] == "morning"
        )
        strategy_path = f"{root}/strategies?strategy_id=morning"
        patch = {**strategy, "max_workers": 9, "revision": record["revision"]}
        edited = await client.put(strategy_path, headers=manager, json=patch)
        assert edited.status_code == 200
        assert (
            await client.put(strategy_path, headers=admin, json=patch)
        ).status_code == 409
        settings = (await client.get(policy, headers=admin)).json()
        assert settings["active_strategy"]["max_workers"] == 9
        removal = f'{strategy_path}&revision={edited.json()["revision"]}'
        assert (
            await client.delete(removal, headers=manager)
        ).status_code == 409
        update = {
            "revision": settings["revision"],
            "default_strategy_id": "normal",
            "strategy_schedule": [
                {
                    "strategy_id": "morning",
                    "start_time": "01:00",
                    "end_time": "02:00",
                }
            ],
        }
        assert (
            await client.put(policy, headers=admin, json=update)
        ).status_code == 204
        policy_db.conn.execute(
            "UPDATE swe_cron_dispatch_model_worker_policy SET strategy_schedule=? WHERE source_id='bank'",
            (
                json.dumps(
                    [
                        {
                            "strategy_id": "MORNING",
                            "start_time": "01:00",
                            "end_time": "02:00",
                        }
                    ]
                ),
            ),
        )
        assert (
            await client.delete(removal, headers=manager)
        ).status_code == 409
        settings = (await client.get(policy, headers=admin)).json()
        update.update(revision=settings["revision"], strategy_schedule=[])
        assert (
            await client.put(policy, headers=admin, json=update)
        ).status_code == 204
        assert (
            await client.delete(removal, headers=manager)
        ).status_code == 204
        assert (
            await client.get(
                f"{root}/strategies/detail?strategy_id=morning", headers=admin
            )
        ).status_code == 404
