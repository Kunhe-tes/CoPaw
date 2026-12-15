# -*- coding: utf-8 -*-
"""Database-backed cron auth state tests."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from swe.app.crons import auth_state, auth_storage
from swe.app.crons.auth_repository import CronAuthRepository
from swe.config.context import encode_scope_id


@pytest.mark.asyncio
async def test_state_load_and_save_use_database_without_creating_files(
    tmp_path,
    monkeypatch,
):
    stored = {}

    async def save_state(scope_id, state):
        stored[scope_id] = state.model_copy(deep=True)

    async def load_state(scope_id):
        state = stored.get(scope_id)
        if state is None:
            return None
        row = state.model_dump()
        row["user_info"] = json.dumps(state.user_info)
        return row

    repository = SimpleNamespace(
        upsert=AsyncMock(side_effect=save_state),
        get=AsyncMock(side_effect=load_state),
    )
    repository.state_from_row = CronAuthRepository.state_from_row
    monkeypatch.setattr(
        auth_state,
        "get_cron_auth_repository",
        lambda: repository,
    )
    monkeypatch.setattr(
        auth_state,
        "get_tenant_secrets_dir",
        lambda _tenant: tmp_path / "scope-a" / ".secret",
    )
    state = auth_state.CronAuthState(user_info={"id": "alice"})

    await auth_state.save_cron_auth_state(state, tenant_id="tenant-a")
    loaded = await auth_state.load_cron_auth_state(tenant_id="tenant-a")

    repository.upsert.assert_awaited_once_with("scope-a", state)
    repository.get.assert_awaited_once_with("scope-a")
    assert loaded.user_info == {"id": "alice"}
    assert not (tmp_path / "scope-a" / ".secret" / "cron_auth.json").exists()


@pytest.mark.asyncio
async def test_database_write_failure_propagates(monkeypatch):
    repository = SimpleNamespace(
        upsert=AsyncMock(side_effect=RuntimeError("db")),
    )
    monkeypatch.setattr(
        auth_state,
        "get_cron_auth_repository",
        lambda: repository,
    )

    with pytest.raises(RuntimeError, match="db"):
        await auth_state.save_cron_auth_state(auth_state.CronAuthState())


@pytest.mark.asyncio
async def test_cleanup_deletes_matching_database_scopes(monkeypatch):
    keep = {
        "storage_scope_id": encode_scope_id("tenant-a", "RMASSIST"),
        "tenant_id": "tenant-a",
        "source_id": "RMASSIST",
    }
    delete = {
        "storage_scope_id": encode_scope_id("tenant-b", "PORTAL"),
        "tenant_id": "tenant-b",
        "source_id": "PORTAL",
    }
    repository = SimpleNamespace(
        list_rows=AsyncMock(return_value=[keep, delete]),
        delete=AsyncMock(),
    )
    monkeypatch.setattr(
        auth_state,
        "get_cron_auth_repository",
        lambda: repository,
    )

    result = await auth_state.cleanup_cron_auth_except_source()

    repository.delete.assert_awaited_once_with(delete["storage_scope_id"])
    assert result.kept_tenant_ids == [keep["storage_scope_id"]]
    assert result.deleted_tenant_ids == [delete["storage_scope_id"]]


def test_configure_repository_uses_existing_database_connection():
    database = SimpleNamespace(is_connected=True)

    auth_storage.configure_cron_auth_repository(database)
    try:
        assert isinstance(
            auth_storage.get_cron_auth_repository(),
            CronAuthRepository,
        )
        assert auth_storage.get_cron_auth_repository().db is database
    finally:
        auth_storage.set_cron_auth_repository(None)
