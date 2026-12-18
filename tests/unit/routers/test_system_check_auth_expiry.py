# -*- coding: utf-8 -*-
"""Unit tests for manager system-check cron auth expiry API."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from swe.app.crons.auth_state import CronAuthState
from swe.config.context import encode_scope_id


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from swe.app.routers import system_check

    states = {}

    async def load_state(tenant_id=None, **_kwargs):
        value = states.get(tenant_id)
        if isinstance(value, Exception):
            raise value
        return value or CronAuthState()

    monkeypatch.setattr(system_check, "load_cron_auth_state", load_state)
    app = FastAPI()
    app.state.test_cron_auth_states = states
    app.include_router(system_check.router, prefix="/api")
    return TestClient(app)


def _save_state(
    client: TestClient,
    tenant_id: str,
    source_id: str,
    payload: dict,
) -> None:
    scope = encode_scope_id(tenant_id, source_id)
    try:
        client.app.state.test_cron_auth_states[scope] = (
            CronAuthState.model_validate(
                payload,
            )
        )
    except Exception as exc:
        client.app.state.test_cron_auth_states[scope] = exc


def test_batch_auth_expiry_requires_manager_or_admin(client: TestClient):
    response = client.post(
        "/api/system-check/cron-auth-expiry",
        json={"source_id": "RMASSIST", "tenant_ids": ["tenant-a"]},
    )
    assert response.status_code == 403


@pytest.mark.parametrize(
    ("payload", "expected_field"),
    [
        ({"source_id": "../bad", "tenant_ids": ["tenant-a"]}, "source_id"),
        ({"source_id": "RMASSIST", "tenant_ids": [""]}, "tenant_id"),
        (
            {"source_id": "RMASSIST", "tenant_ids": ["tenant-a", "tenant-a"]},
            "duplicate",
        ),
    ],
)
def test_batch_auth_expiry_rejects_invalid_identity_before_database_access(
    client: TestClient,
    payload: dict,
    expected_field: str,
):
    response = client.post(
        "/api/system-check/cron-auth-expiry",
        headers={"X-User-Role": "manager"},
        json=payload,
    )
    assert response.status_code == 400
    assert expected_field in response.text


def test_batch_auth_expiry_reads_source_scoped_database_state(
    client: TestClient,
):
    expiry = datetime.now(timezone.utc) + timedelta(hours=1)
    _save_state(
        client,
        "tenant-a",
        "RMASSIST",
        {
            "user_info": {"id": "user-a"},
            "user_info_expires_at": expiry.isoformat(),
            "auth_token": "secret-token",
            "cookie_header": "cookie=secret",
        },
    )

    response = client.post(
        "/api/system-check/cron-auth-expiry",
        headers={"X-User-Role": "manager", "X-Source-Id": "default"},
        json={"source_id": "RMASSIST", "tenant_ids": ["tenant-a"]},
    )

    assert response.status_code == 200
    assert response.json()["results"][0]["status"] == "valid"
    assert (
        response.json()["results"][0]["user_info_expires_at"]
        == expiry.isoformat()
    )
    assert "secret-token" not in response.text
    assert "cookie=secret" not in response.text


def test_batch_auth_expiry_classifies_database_states(client: TestClient):
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    _save_state(
        client,
        "valid-tenant",
        "RMASSIST",
        {
            "user_info": {"id": "valid"},
            "user_info_expires_at": future.isoformat(),
        },
    )
    _save_state(
        client,
        "expired-tenant",
        "RMASSIST",
        {
            "user_info": {"id": "expired"},
            "user_info_expires_at": past.isoformat(),
        },
    )
    _save_state(
        client,
        "unknown-tenant",
        "RMASSIST",
        {
            "user_info": {"id": "unknown"},
        },
    )
    client.app.state.test_cron_auth_states[
        encode_scope_id("invalid-tenant", "RMASSIST")
    ] = ValueError("invalid state")

    response = client.post(
        "/api/system-check/cron-auth-expiry",
        headers={"X-User-Role": "admin"},
        json={
            "source_id": "RMASSIST",
            "tenant_ids": [
                "valid-tenant",
                "expired-tenant",
                "missing-tenant",
                "invalid-tenant",
                "unknown-tenant",
            ],
        },
    )

    assert response.status_code == 200
    results = {item["tenant_id"]: item for item in response.json()["results"]}
    assert results["valid-tenant"]["status"] == "valid"
    assert results["expired-tenant"]["status"] == "expired"
    assert results["missing-tenant"]["status"] == "missing_state"
    assert (
        results["missing-tenant"]["message"] == "No cron auth state was found"
    )
    assert results["invalid-tenant"]["status"] == "invalid_content"
    assert results["unknown-tenant"]["status"] == "unknown"
