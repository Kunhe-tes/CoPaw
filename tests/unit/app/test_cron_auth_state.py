# -*- coding: utf-8 -*-
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from swe.app.crons import auth_state
from swe.app.crons.auth_repository import STATE_FIELDS, _scope_metadata
from swe.app.routers import auth as auth_router
from swe.config.context import encode_scope_id


def test_auth_token_reuse_window_is_ten_minutes(monkeypatch):
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    monkeypatch.setattr(auth_state, "utc_now", lambda: now)

    def reusable(minutes_remaining):
        state = auth_state.CronAuthState(
            auth_token="cached",
            auth_token_expires_at=now + timedelta(minutes=minutes_remaining),
        )
        return auth_state._is_auth_token_reusable(state)

    assert not reusable(10)
    assert reusable(11)


@pytest.fixture
def memory_repository(monkeypatch):
    class MemoryRepository:
        def __init__(self):
            self.states = {}

        async def get(self, scope_id):
            state = self.states.get(scope_id)
            if state is None:
                return None
            row = state.model_dump()
            row["user_info"] = json.dumps(state.user_info)
            return row

        async def upsert(self, scope_id, state):
            self.states[scope_id] = state.model_copy(deep=True)

        async def delete(self, scope_id):
            self.states.pop(scope_id, None)

        async def list_rows(self, after, limit):
            scopes = sorted(
                scope
                for scope in self.states
                if after is None or scope.encode() > after.encode()
            )[:limit]
            rows = []
            for scope in scopes:
                state = self.states[scope]
                row = state.model_dump()
                row["storage_scope_id"] = scope
                tenant_id, source_id = _scope_metadata(scope)
                row["tenant_id"] = tenant_id
                row["source_id"] = source_id
                row["user_info"] = json.dumps(state.user_info)
                rows.append(row)
            return rows

        @staticmethod
        def state_from_row(row):
            values = {key: row[key] for key in STATE_FIELDS}
            values["user_info"] = json.loads(values["user_info"])
            return auth_state.CronAuthState.model_validate(values)

    repository = MemoryRepository()
    monkeypatch.setattr(
        auth_state,
        "get_cron_auth_repository",
        lambda: repository,
    )
    return repository


@pytest.fixture
def workspace_dir(tmp_path, monkeypatch, memory_repository):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(
        auth_state,
        "get_tenant_secrets_dir",
        lambda _tenant: tmp_path / "tenant-secret",
    )
    return workspace


@pytest.mark.asyncio
async def test_save_cron_auth_state_uses_database_scope_for_tenant(
    tmp_path,
    monkeypatch,
    memory_repository,
):
    tenant_secret = tmp_path / "tenant-a" / ".secret"
    workspace_dir = tmp_path / "tenant-a" / "workspaces" / "default"

    monkeypatch.setattr(
        auth_state,
        "get_tenant_secrets_dir",
        lambda _tenant: tenant_secret,
    )

    await auth_state.save_cron_auth_state(
        auth_state.CronAuthState(user_info={"id": 1}),
        tenant_id="tenant-a",
        workspace_dir=workspace_dir,
    )

    assert memory_repository.states["tenant-a"].user_info == {"id": 1}


@pytest.mark.asyncio
async def test_cleanup_cron_auth_except_source_keeps_rmassist_only(
    memory_repository,
):
    keep_scope = encode_scope_id("tenant-a", "RMASSIST")
    force_delete_scope = encode_scope_id("tenant-force", "RMASSIST")
    delete_scope = encode_scope_id("tenant-b", "PORTAL")
    legacy_keep = "default_RMASSIST"
    raw_tenant = "tenant-c"

    for tenant_id in (
        keep_scope,
        force_delete_scope,
        delete_scope,
        legacy_keep,
        raw_tenant,
    ):
        memory_repository.states[tenant_id] = auth_state.CronAuthState(
            user_info={"id": tenant_id},
        )

    result = await auth_state.cleanup_cron_auth_except_source(
        force_delete_tenant_ids=["tenant-force"],
    )

    assert set(result.deleted_tenant_ids) == {
        delete_scope,
        force_delete_scope,
        raw_tenant,
    }
    assert result.deleted_dirs == []
    assert result.forced_deleted_tenant_ids == [force_delete_scope]
    assert set(result.kept_tenant_ids) == {legacy_keep, keep_scope}
    assert result.missing_tenant_ids == []
    assert set(memory_repository.states) == {keep_scope, legacy_keep}


@pytest.mark.asyncio
async def test_cleanup_cron_auth_except_source_dry_run_does_not_delete(
    memory_repository,
):
    delete_scope = encode_scope_id("tenant-b", "PORTAL")
    memory_repository.states[delete_scope] = auth_state.CronAuthState(
        user_info={"id": 1},
    )

    result = await auth_state.cleanup_cron_auth_except_source(
        dry_run=True,
    )

    assert result.dry_run is True
    assert result.deleted_tenant_ids == [delete_scope]
    assert result.deleted_dirs == []
    assert result.forced_deleted_tenant_ids == []
    assert delete_scope in memory_repository.states


def test_merge_auth_token_into_cookie_uses_token_when_cookie_is_empty():
    assert auth_state.merge_auth_token_into_cookie("", "new-token") == (
        "com.cmb.dw.rtl.sso.token=new-token"
    )


@pytest.mark.asyncio
async def test_ensure_user_info_reuses_existing_state_when_not_near_expiry(
    monkeypatch,
    workspace_dir,
):
    state = await auth_state.save_user_info_from_access_token(
        "access-1",
        cookie_header="foo=bar; com.cmb.dw.rtl.sso.token=access-1",
        workspace_dir=workspace_dir,
    )
    original_refreshed_at = state.user_info_refreshed_at

    get_user_info_calls: list[str] = []

    def fake_get_user_info(access_token: str):
        get_user_info_calls.append(access_token)
        return {"userInfo": {"token": access_token}, "exp": 1776937265}

    monkeypatch.setattr(auth_state, "get_user_info", fake_get_user_info)

    reused = await auth_state.ensure_user_info_from_access_token(
        "access-2",
        cookie_header="foo=bar; com.cmb.dw.rtl.sso.token=access-2",
        workspace_dir=workspace_dir,
    )

    assert get_user_info_calls == []
    assert reused.reused is True
    assert reused.state.user_info == state.user_info
    assert reused.state.user_info_refreshed_at == original_refreshed_at
    assert reused.state.cookie_header == (
        "foo=bar; com.cmb.dw.rtl.sso.token=access-2"
    )


@pytest.mark.asyncio
async def test_ensure_user_info_refreshes_when_near_expiry(
    monkeypatch,
    workspace_dir,
):
    state = await auth_state.save_user_info_from_access_token(
        "access-1",
        cookie_header="foo=bar; com.cmb.dw.rtl.sso.token=access-1",
        workspace_dir=workspace_dir,
    )
    state.user_info_expires_at = auth_state.utc_now() + timedelta(hours=1)
    await auth_state.save_cron_auth_state(state, workspace_dir=workspace_dir)

    get_user_info_calls: list[str] = []

    def fake_get_user_info(access_token: str):
        get_user_info_calls.append(access_token)
        return {
            "userInfo": {"token": access_token, "fresh": True},
            "exp": 1776937265,
        }

    monkeypatch.setattr(auth_state, "get_user_info", fake_get_user_info)

    refreshed = await auth_state.ensure_user_info_from_access_token(
        "access-2",
        cookie_header="foo=bar; com.cmb.dw.rtl.sso.token=access-2",
        workspace_dir=workspace_dir,
    )

    assert get_user_info_calls == ["access-2"]
    assert refreshed.reused is False
    assert refreshed.state.user_info == {
        "token": "access-2",
        "fresh": True,
    }
    assert refreshed.state.cookie_header == (
        "foo=bar; com.cmb.dw.rtl.sso.token=access-2"
    )


@pytest.mark.asyncio
async def test_issue_auth_token_persists_plain_auth_token(
    monkeypatch,
    workspace_dir,
):
    await auth_state.save_user_info_from_access_token(
        "access-1",
        cookie_header="foo=bar; com.cmb.dw.rtl.sso.token=access-1",
        workspace_dir=workspace_dir,
    )

    captured = {}

    def fake_get_auth_token(user_info):
        captured["user_info"] = user_info
        return "plain-auth-token"

    monkeypatch.setattr(auth_state, "get_auth_token", fake_get_auth_token)

    resolved = await auth_state.issue_auth_token(workspace_dir=workspace_dir)
    state = await auth_state.load_cron_auth_state(workspace_dir=workspace_dir)

    assert captured["user_info"] == {"value": "access-1"}
    assert resolved.token == "plain-auth-token"
    assert state.auth_token == "plain-auth-token"


@pytest.mark.asyncio
async def test_resolve_auth_token_for_execution_returns_empty_when_user_info_missing(
    workspace_dir,
):
    resolved = await auth_state.resolve_auth_token_for_execution(
        workspace_dir=workspace_dir,
    )

    assert resolved.token is None
    assert resolved.cookie_header is None
    assert resolved.expires_at is None


@pytest.mark.asyncio
async def test_resolve_auth_token_returns_cookie_for_empty_stored_cookie(
    monkeypatch,
    workspace_dir,
):
    state = auth_state.CronAuthState(
        user_info={"id": 1},
        user_info_expires_at=auth_state.utc_now() + timedelta(hours=1),
        cookie_header="",
    )
    await auth_state.save_cron_auth_state(state, workspace_dir=workspace_dir)

    monkeypatch.setattr(
        auth_state,
        "get_auth_token",
        lambda _payload: "auth-123",
    )

    resolved = await auth_state.resolve_auth_token_for_execution(
        workspace_dir=workspace_dir,
    )

    assert resolved.cookie_header == "com.cmb.dw.rtl.sso.token=auth-123"


@pytest.mark.asyncio
async def test_resolve_auth_token_for_execution_includes_cookie_header(
    monkeypatch,
    workspace_dir,
):
    await auth_state.save_user_info_from_access_token(
        "access-1",
        cookie_header="foo=bar; com.cmb.dw.rtl.sso.token=access-1; theme=dark",
        workspace_dir=workspace_dir,
    )

    monkeypatch.setattr(
        auth_state,
        "get_auth_token",
        lambda _payload: "auth-123",
    )

    resolved = await auth_state.resolve_auth_token_for_execution(
        workspace_dir=workspace_dir,
    )

    assert resolved.token == "auth-123"
    assert resolved.cookie_header == (
        "foo=bar; com.cmb.dw.rtl.sso.token=auth-123; theme=dark"
    )


def test_sync_identity_envs_from_cookie_updates_present_values_only(
    tmp_path,
    monkeypatch,
):
    secret_dir = tmp_path / "tenant-secret"
    secret_dir.mkdir()
    envs_path = secret_dir / "envs.json"
    envs_path.write_text(
        '{"bbkOrgId":"old-bbk","brnOrgId":"old-brn",'
        '"sapId":"old-sap","rtlPstId":"old-position",'
        '"custom":"keep"}',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        auth_state,
        "get_tenant_secrets_dir",
        lambda _tenant: secret_dir,
    )

    updated_keys = auth_state.sync_identity_envs_from_cookie(
        "com.cmb.dw.rtl.sso.vbbk=new-bbk; "
        "com.cmb.dw.rtl.sso.vorgcode=; "
        "userid=new-sap; "
        "positionID=new-position",
        tenant_id="tenant-a",
    )

    assert updated_keys == ["bbkOrgId", "rtlPstId", "sapId"]
    assert auth_state.load_envs(envs_path) == {
        "bbkOrgId": "new-bbk",
        "brnOrgId": "old-brn",
        "sapId": "new-sap",
        "rtlPstId": "new-position",
        "custom": "keep",
    }


@pytest.mark.asyncio
async def test_configure_cron_auth_always_refreshes_user_info(monkeypatch):
    async def fake_get_agent_for_request(_request):
        return SimpleNamespace(tenant_id="tenant-a", workspace_dir="/tmp/ws")

    saved_args = {}

    monkeypatch.setattr(
        auth_router,
        "get_agent_for_request",
        fake_get_agent_for_request,
    )
    monkeypatch.setattr(
        auth_router,
        "extract_access_token_from_cookie",
        lambda cookie: "token-from-cookie",
    )

    async def fake_save_user_info_from_access_token(*args, **kwargs):
        saved_args["args"] = args
        saved_args["kwargs"] = kwargs
        return auth_state.CronAuthState()

    monkeypatch.setattr(
        auth_router,
        "save_user_info_from_access_token",
        fake_save_user_info_from_access_token,
    )
    resolve_token = AsyncMock(
        return_value=auth_state.ResolvedAuthToken(
            token="issued-token",
            expires_at=auth_state.utc_now() + timedelta(hours=2),
            reused=False,
            cookie_header="cookie-with-issued-token",
        ),
    )
    monkeypatch.setattr(
        auth_router,
        "resolve_auth_token_for_execution",
        resolve_token,
    )
    monkeypatch.setattr(
        auth_router,
        "get_auth_snapshot",
        AsyncMock(
            return_value=auth_state.CronAuthSnapshot(
                configured=True,
                user_info_expires_at=None,
                auth_token_expires_at=(
                    auth_state.utc_now() + timedelta(hours=2)
                ),
                has_auth_token=True,
            ),
        ),
    )

    response = await auth_router.configure_cron_auth(
        auth_router.CronAuthConfigureRequest(
            cookie="foo=bar; com.cmb.dw.rtl.sso.token=token-from-cookie",
        ),
        request=SimpleNamespace(),
    )

    assert response["user_info_status"] == "refreshed"
    assert saved_args["args"] == ("token-from-cookie",)
    assert saved_args["kwargs"]["cookie_header"] == (
        "foo=bar; com.cmb.dw.rtl.sso.token=token-from-cookie"
    )
    resolve_token.assert_awaited_once_with(
        tenant_id="tenant-a",
        workspace_dir="/tmp/ws",
    )


@pytest.mark.asyncio
async def test_configure_cron_auth_returns_refreshed_status(monkeypatch):
    async def fake_get_agent_for_request(_request):
        return SimpleNamespace(tenant_id="tenant-a", workspace_dir="/tmp/ws")

    monkeypatch.setattr(
        auth_router,
        "get_agent_for_request",
        fake_get_agent_for_request,
    )
    monkeypatch.setattr(
        auth_router,
        "extract_access_token_from_cookie",
        lambda cookie: "token-from-cookie",
    )
    monkeypatch.setattr(
        auth_router,
        "save_user_info_from_access_token",
        AsyncMock(
            side_effect=lambda *args, **kwargs: auth_state.CronAuthState(),
        ),
    )
    resolve_token = AsyncMock(
        return_value=auth_state.ResolvedAuthToken(
            token="issued-token",
            expires_at=auth_state.utc_now() + timedelta(hours=2),
            reused=False,
            cookie_header="cookie-with-issued-token",
        ),
    )
    monkeypatch.setattr(
        auth_router,
        "resolve_auth_token_for_execution",
        resolve_token,
    )
    monkeypatch.setattr(
        auth_router,
        "get_auth_snapshot",
        AsyncMock(
            return_value=auth_state.CronAuthSnapshot(
                configured=True,
                user_info_expires_at=None,
                auth_token_expires_at=(
                    auth_state.utc_now() + timedelta(hours=2)
                ),
                has_auth_token=True,
            ),
        ),
    )
    monkeypatch.setattr(
        auth_router,
        "sync_identity_envs_from_cookie",
        lambda *args, **kwargs: ["bbkOrgId", "sapId"],
    )

    response = await auth_router.configure_cron_auth(
        auth_router.CronAuthConfigureRequest(
            cookie="foo=bar; com.cmb.dw.rtl.sso.token=token-from-cookie",
        ),
        request=SimpleNamespace(),
    )

    assert response["user_info_status"] == "refreshed"
    assert response["env_synced_keys"] == ["bbkOrgId", "sapId"]
    resolve_token.assert_awaited_once_with(
        tenant_id="tenant-a",
        workspace_dir="/tmp/ws",
    )


@pytest.mark.asyncio
async def test_configure_cron_auth_rejects_missing_issued_token(monkeypatch):
    monkeypatch.setattr(
        auth_router,
        "get_agent_for_request",
        AsyncMock(
            return_value=SimpleNamespace(
                tenant_id="tenant-a",
                workspace_dir="/tmp/ws",
            ),
        ),
    )
    monkeypatch.setattr(
        auth_router,
        "extract_access_token_from_cookie",
        lambda _cookie: "token-from-cookie",
    )
    monkeypatch.setattr(
        auth_router,
        "save_user_info_from_access_token",
        AsyncMock(return_value=auth_state.CronAuthState()),
    )
    monkeypatch.setattr(
        auth_router,
        "resolve_auth_token_for_execution",
        AsyncMock(
            return_value=auth_state.ResolvedAuthToken(
                token=None,
                expires_at=None,
                reused=False,
                cookie_header=None,
            ),
        ),
    )

    with pytest.raises(HTTPException) as exc_info:
        await auth_router.configure_cron_auth(
            auth_router.CronAuthConfigureRequest(
                cookie="com.cmb.dw.rtl.sso.token=token-from-cookie",
            ),
            request=SimpleNamespace(),
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "cron auth is not configured"


@pytest.mark.asyncio
@pytest.mark.parametrize("reused", [False, True])
async def test_refresh_cron_auth_token_returns_latest_credentials(
    monkeypatch,
    reused,
):
    expires_at = auth_state.utc_now() + timedelta(hours=2)
    captured = {}
    monkeypatch.setattr(
        auth_router,
        "get_agent_for_request",
        AsyncMock(
            side_effect=AssertionError("workspace lookup should be skipped"),
        ),
    )

    async def fake_resolve_auth_token_for_execution(**kwargs):
        captured.update(kwargs)
        return auth_state.ResolvedAuthToken(
            token="latest-token",
            expires_at=expires_at,
            reused=reused,
            cookie_header=("foo=bar; com.cmb.dw.rtl.sso.token=latest-token"),
        )

    monkeypatch.setattr(
        auth_router,
        "resolve_auth_token_for_execution",
        fake_resolve_auth_token_for_execution,
    )
    cache_logs = []
    monkeypatch.setattr(
        auth_router.logger,
        "info",
        lambda message, *args: cache_logs.append(
            message % args if args else message,
        ),
    )
    response_headers = {}
    raw_response = SimpleNamespace(headers=response_headers)
    request_scope = encode_scope_id("tenant-a", "RMASSIST")

    result = await auth_router.refresh_cron_auth_token(
        request=SimpleNamespace(
            state=SimpleNamespace(
                tenant_id="tenant-a",
                source_id="RMASSIST",
                scope_id=request_scope,
            ),
        ),
        response=raw_response,
    )

    assert captured == {
        "tenant_id": request_scope,
    }
    assert result == auth_router.CronAuthTokenResponse(
        token="latest-token",
        cookie="foo=bar; com.cmb.dw.rtl.sso.token=latest-token",
        expires_at=expires_at,
        reused=reused,
    )
    assert cache_logs == [
        f"Cron auth token cache {'hit' if reused else 'miss'}",
    ]
    assert response_headers == {
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
    }


@pytest.mark.asyncio
async def test_refresh_cron_auth_token_rejects_unconfigured_state(monkeypatch):
    monkeypatch.setattr(
        auth_router,
        "get_agent_for_request",
        AsyncMock(
            side_effect=AssertionError("workspace lookup should be skipped"),
        ),
    )
    monkeypatch.setattr(
        auth_router,
        "resolve_auth_token_for_execution",
        AsyncMock(
            side_effect=lambda **_kwargs: auth_state.ResolvedAuthToken(
                token=None,
                expires_at=None,
                reused=False,
                cookie_header=None,
            ),
        ),
    )

    with pytest.raises(HTTPException) as exc_info:
        await auth_router.refresh_cron_auth_token(
            request=SimpleNamespace(
                state=SimpleNamespace(tenant_id="tenant-a"),
            ),
            response=SimpleNamespace(headers={}),
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "cron auth is not configured"


@pytest.mark.asyncio
async def test_refresh_cron_auth_token_rejects_expired_user_info(monkeypatch):
    monkeypatch.setattr(
        auth_router,
        "get_agent_for_request",
        AsyncMock(
            side_effect=AssertionError("workspace lookup should be skipped"),
        ),
    )

    async def fake_resolve_auth_token_for_execution(**_kwargs):
        raise ValueError("cron auth user_info is expired")

    monkeypatch.setattr(
        auth_router,
        "resolve_auth_token_for_execution",
        fake_resolve_auth_token_for_execution,
    )

    with pytest.raises(HTTPException) as exc_info:
        await auth_router.refresh_cron_auth_token(
            request=SimpleNamespace(
                state=SimpleNamespace(tenant_id="tenant-a"),
            ),
            response=SimpleNamespace(headers={}),
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "cron auth user_info is expired"


@pytest.mark.asyncio
async def test_cleanup_cron_auth_endpoint_returns_summary(monkeypatch):
    observed = {}

    async def fake_cleanup_cron_auth_except_source(**kwargs):
        observed.update(kwargs)
        return auth_state.CronAuthCleanupResult(
            deleted_tenant_ids=["tenant-a"],
            deleted_dirs=["C:/workspace/tenant-a"],
            forced_deleted_tenant_ids=["tenant-a"],
            kept_tenant_ids=["tenant-b"],
            missing_tenant_ids=["tenant-c"],
            dry_run=True,
        )

    monkeypatch.setattr(
        auth_router,
        "cleanup_cron_auth_except_source",
        fake_cleanup_cron_auth_except_source,
    )

    response = await auth_router.cleanup_cron_auth(
        auth_router.CronAuthCleanupRequest(
            dry_run=True,
            force_delete_tenant_ids=["tenant-a"],
        ),
    )

    assert observed == {
        "keep_source_id": "RMASSIST",
        "force_delete_tenant_ids": ["tenant-a"],
        "dry_run": True,
    }
    assert response["deleted_count"] == 1
    assert response["kept_count"] == 1
    assert response["missing_count"] == 1
    assert response["deleted_tenant_ids"] == ["tenant-a"]
    assert response["deleted_dirs"] == ["C:/workspace/tenant-a"]
    assert response["forced_deleted_tenant_ids"] == ["tenant-a"]
    assert response["force_delete_tenant_ids"] == ["tenant-a"]


def test_raise_if_user_info_expired_does_not_write_stdout(
    capsys,
    monkeypatch,
):
    """未过期时只写 debug 日志，不能污染观测 JSONL 的 stdout 出口。"""
    state = auth_state.CronAuthState(
        user_info={"id": 1},
        user_info_expires_at=auth_state.utc_now() + timedelta(hours=1),
    )
    debug = MagicMock()
    monkeypatch.setattr(auth_state.logger, "debug", debug)

    auth_state._raise_if_user_info_expired(state)

    assert capsys.readouterr().out == ""
    debug.assert_called_once()
    assert "user_info expires_at" in debug.call_args.args[0]
