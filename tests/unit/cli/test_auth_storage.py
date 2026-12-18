# -*- coding: utf-8 -*-
"""CLI cron auth refresh uses the shared database repository."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from click.testing import CliRunner

from swe import database
from swe.app.crons import auth_storage
from swe.app.crons.auth_state import ResolvedAuthToken
from swe.cli import auth_cmd


def test_refresh_command_uses_database_for_tenant_discovery_and_refresh(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SWE_DB_HOST", "mysql")
    connection = SimpleNamespace(
        connect=AsyncMock(),
        close=AsyncMock(),
        is_connected=True,
    )
    monkeypatch.setattr(
        database,
        "DatabaseConnection",
        Mock(return_value=connection),
    )
    monkeypatch.setattr(
        database,
        "get_database_config",
        lambda: SimpleNamespace(host="mysql"),
    )
    monkeypatch.setattr(
        auth_cmd,
        "_discover_cron_auth_tenant_ids",
        AsyncMock(return_value=["alice", "bob"]),
    )
    monkeypatch.setattr(
        auth_cmd,
        "get_current_effective_tenant_id",
        lambda: None,
    )
    monkeypatch.setattr(
        auth_cmd,
        "get_tenant_secrets_dir",
        lambda tenant: tmp_path / tenant / ".secret",
    )
    seen = []

    async def prefetch(*, tenant_id):
        assert auth_storage.get_cron_auth_repository().db is connection
        seen.append(tenant_id)
        return ResolvedAuthToken(
            token="token",
            expires_at=None,
            reused=True,
            cookie_header="cookie",
        )

    monkeypatch.setattr(auth_cmd, "prefetch_auth_token", prefetch)
    result = CliRunner().invoke(auth_cmd.auth_group, ["refresh-token"])

    assert result.exit_code == 0, result.output
    assert "Cron auth synced for 2 tenant(s); 0 refreshed." in result.output
    assert seen == ["alice", "bob"]
    connection.connect.assert_awaited_once()
    connection.close.assert_awaited_once()
    assert auth_storage._repository is None
    for tenant in seen:
        assert (tmp_path / tenant / ".secret" / "envs.json").is_file()


def test_refresh_command_requires_database(monkeypatch):
    for name in (
        "SWE_DB_HOST",
        "SWE_DB_PORT",
        "SWE_DB_USER",
        "SWE_DB_ACCESS",
        "SWE_DB_NAME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        auth_cmd,
        "get_current_effective_tenant_id",
        lambda: None,
    )

    result = CliRunner().invoke(auth_cmd.auth_group, ["refresh-token"])

    assert result.exit_code != 0
    assert "cron auth database is not configured" in result.output
    assert auth_storage._repository is None
