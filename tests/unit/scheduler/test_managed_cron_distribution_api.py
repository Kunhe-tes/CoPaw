# -*- coding: utf-8 -*-
"""验证分发受理、指定结果及 current 的 HTTP 契约和 Header 隔离。"""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.unit.scheduler.test_managed_cron_distribution import (
    distribution_setup,
    payload,
    source,
)

HEADERS = {"X-User-Id": "alice", "X-Tenant-Id": "alice", "X-Source-Id": "bank"}


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [2, 1001])
async def test_broadcast_http_acceptance_pagination_current_and_schema_validation(
    distribution_setup,
    count,
):
    from scheduler.app.routers import managed_cron_broadcast

    db, _, _ = distribution_setup
    created = await source(distribution_setup)
    app = FastAPI()
    app.include_router(managed_cron_broadcast.router, prefix="/api")
    app.dependency_overrides[managed_cron_broadcast.management_database] = (
        lambda: db
    )
    path = f"/api/scheduler/cron/jobs/{created['job_id']}/broadcast"
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        assert (
            await client.get(path + "/tasks/current", headers=HEADERS)
        ).json() == {"task": None}
        targets = [{"tenant_id": f"user-{index}"} for index in range(count)]
        accepted = await client.post(
            path,
            headers=HEADERS,
            json=payload(targets=targets),
        )
        assert accepted.status_code == 202
        assert accepted.json()["pending_count"] == count
        task_id = accepted.json()["task_id"]
        page = await client.get(
            path + "/tasks/" + task_id + "?limit=1",
            headers=HEADERS,
        )
        assert page.status_code == 200
        assert page.json()["tenant_count"] == count
        assert len(page.json()["results"]) == 1
        current = await client.get(path + "/tasks/current", headers=HEADERS)
        assert current.json()["task"]["task_id"] == task_id
        changed_mode = await client.post(
            path,
            headers=HEADERS,
            json={**payload("new"), "enable_batch_dispatch": True},
        )
        assert changed_mode.status_code == 422
        forged = await client.get(
            path + "/tasks/" + task_id,
            headers={**HEADERS, "X-User-Id": "bob"},
        )
        assert forged.status_code == 404


@pytest.mark.asyncio
async def test_retry_distribution_submits_only_failed_items(
    distribution_setup,
):
    from scheduler.app.routers import managed_cron_broadcast
    from scheduler.app.services.cron.managed.distribution_worker import (
        BroadcastProcessor,
    )

    db, _, management = distribution_setup
    created = await source(distribution_setup)
    prepare = management.resources.prepare

    async def fail_carol(operation, caller):
        if caller.tenant_id == "carol":
            raise ValueError("unavailable")
        return await prepare(operation, caller)

    management.resources.prepare = fail_carol
    worker = BroadcastProcessor(db, management.resources, management.platform)
    app = FastAPI()
    app.include_router(managed_cron_broadcast.router, prefix="/api")
    app.dependency_overrides[managed_cron_broadcast.management_database] = (
        lambda: db
    )
    path = f"/api/scheduler/cron/jobs/{created['job_id']}/broadcast"
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        accepted = await client.post(path, headers=HEADERS, json=payload())
        original_id = accepted.json()["task_id"]
        await worker.process(original_id)
        original_path = f"{path}/tasks/{original_id}"
        original = (await client.get(original_path, headers=HEADERS)).json()
        first_failed = next(
            row for row in original["results"] if row["status"] == "failed"
        )
        retry_path = original_path + "/retry"
        body = {"request_id": "retry-failed"}
        denied = await client.post(
            retry_path,
            headers={**HEADERS, "X-User-Id": "bob"},
            json=body,
        )
        assert denied.status_code == 404
        retry = await client.post(retry_path, headers=HEADERS, json=body)
        assert retry.status_code == 202
        retry_id = retry.json()["task_id"]
        assert retry_id != original_id
        assert retry.json()["pending_count"] == 1
        repeated = await client.post(retry_path, headers=HEADERS, json=body)
        assert repeated.json()["task_id"] == retry_id

        management.resources.prepare = prepare
        await worker.process(retry_id)
        result = (
            await client.get(f"{path}/tasks/{retry_id}", headers=HEADERS)
        ).json()
        assert result["status"] == "succeeded"
        (row,) = result["results"]
        for field in (
            "tenant_id",
            "agent_id",
            "job_id",
            "cron",
            "offset_minutes",
        ):
            assert row[field] == first_failed[field]
        assert (
            await client.get(original_path, headers=HEADERS)
        ).json() == original
        for task_id in (original_id, retry_id):
            assert (
                await client.post(
                    f"{path}/tasks/{task_id}/retry",
                    headers=HEADERS,
                    json={"request_id": "different-request"},
                )
            ).status_code == 409
