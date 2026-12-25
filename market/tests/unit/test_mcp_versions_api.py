# -*- coding: utf-8 -*-
"""MCP 版本浏览 API 集成测试 (T10)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _make_app(tmp_path):
    from market.app.routers import api_router
    from market.database.connection import DatabaseConnection
    from market.marketplace.service import MarketplaceService

    mock_db = AsyncMock(spec=DatabaseConnection)
    mock_db.is_connected = True
    mock_db.execute = AsyncMock(return_value=1)
    mock_db.fetch_one = AsyncMock(return_value=None)
    mock_db.fetch_all = AsyncMock(return_value=[])

    svc = MarketplaceService(
        db=mock_db,
        marketplace_root=tmp_path / "market",
        swe_root=tmp_path / "swe",
    )
    svc.mcp_market_registry.upsert_market_mcp = AsyncMock(return_value=True)
    app = FastAPI()
    app.state.marketplace = svc
    app.include_router(api_router, prefix="/api")
    return app


def _hdr_manager():
    return {
        "X-Source-Id": "src1",
        "X-Manager": "true",
        "X-User-Id": "admin",
        "X-User-Name": "admin",
    }


def _hdr_user():
    return {"X-Source-Id": "src1", "X-User-Id": "user1"}


@pytest.mark.asyncio
async def test_list_mcp_versions_returns_versions(tmp_path):
    """publish 之后 GET /market/mcp/{id}/versions 返回快照列表."""
    from market.marketplace.schemas import PublishMCPRequest

    app = _make_app(tmp_path)
    svc = app.state.marketplace
    item, _ = await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="d",
            creator_id="alice",
            creator_name="Alice",
            config={"name": "demo", "transport": "stdio", "command": "/a"},
            version="1.0.0",
        ),
    )
    client = TestClient(app)
    resp = client.get(
        f"/api/market/mcp/{item.item_id}/versions",
        headers=_hdr_user(),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "versions" in data
    assert len(data["versions"]) >= 1
    assert data["versions"][0]["version_id"] == "1.0.0"


@pytest.mark.asyncio
async def test_switch_mcp_version_updates_market_item(tmp_path):
    """T10：切版本同步 MarketItem creator/version (R8)."""
    from market.marketplace.schemas import PublishMCPRequest
    from market.marketplace.fs import load_index
    from market.marketplace.mcp_version_service import MCPVersionService

    app = _make_app(tmp_path)
    svc = app.state.marketplace

    item, _ = await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="a",
            creator_id="alice",
            creator_name="Alice",
            config={"name": "demo", "transport": "stdio", "command": "/a"},
            version="1.0.0",
        ),
    )
    await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="b",
            creator_id="bob",
            creator_name="Bob",
            config={"name": "demo", "transport": "stdio", "command": "/b"},
            version="2.0.0",
            overwrite=True,
        ),
    )
    current_version = next(
        version["version_id"]
        for version in MCPVersionService(
            tmp_path / "market",
        ).list_versions(
            "src1",
            item.item_id,
        )["versions"]
        if version["is_current"]
    )
    svc.db.fetch_one.return_value = {
        "version": current_version,
        "updator_id": "admin",
        "updator_name": "admin",
    }

    client = TestClient(app)
    resp = client.post(
        f"/api/market/mcp/{item.item_id}/versions/1.0.0/switch",
        headers=_hdr_manager(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["current_version"] == "1.0.0"

    # MarketItem 同步更新到 alice
    items = load_index(tmp_path / "market", "src1")
    item_after = next(i for i in items if i.item_id == item.item_id)
    assert item_after.version == "1.0.0"
    assert item_after.creator_id == "alice"
    update_call = next(
        call
        for call in svc.db.execute.await_args_list
        if call.args and "UPDATE swe_marketplace_mcps" in call.args[0]
    )
    assert update_call.args[1] == (
        "1.0.0",
        "admin",
        "admin",
        "src1",
        item.item_id,
    )


@pytest.mark.asyncio
async def test_switch_mcp_version_compensates_nas_when_tdsql_write_fails(
    tmp_path,
):
    from market.marketplace.fs import get_mcp_dir
    from market.marketplace.mcp_version_service import MCPVersionService
    from market.marketplace.schemas import PublishMCPRequest

    app = _make_app(tmp_path)
    svc = app.state.marketplace
    item, _ = await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="a",
            creator_id="alice",
            creator_name="Alice",
            config={"name": "demo", "transport": "stdio", "command": "/a"},
            version="1.0.0",
        ),
    )
    await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="b",
            creator_id="bob",
            creator_name="Bob",
            config={"name": "demo", "transport": "stdio", "command": "/b"},
            version="2.0.0",
            overwrite=True,
        ),
    )
    current_version = next(
        version["version_id"]
        for version in MCPVersionService(
            tmp_path / "market",
        ).list_versions(
            "src1",
            item.item_id,
        )["versions"]
        if version["is_current"]
    )
    svc.db.fetch_one.return_value = {
        "version": current_version,
        "updator_id": "bob",
        "updator_name": "Bob",
    }
    svc.db.execute.side_effect = RuntimeError("tdsql unavailable")

    response = TestClient(app).post(
        f"/api/market/mcp/{item.item_id}/versions/1.0.0/switch",
        headers=_hdr_manager(),
    )

    assert response.status_code == 503
    versions = MCPVersionService(
        tmp_path / "market",
    ).list_versions(
        "src1",
        item.item_id,
    )["versions"]
    assert (
        next(v for v in versions if v["is_current"])["version_id"]
        == current_version
    )
    config = json.loads(
        (
            get_mcp_dir(tmp_path / "market", "src1", item.item_id) / "mcp.json"
        ).read_text(encoding="utf-8"),
    )
    assert config["config"]["command"] == "/b"


@pytest.mark.asyncio
async def test_switch_mcp_version_requires_tdsql_before_mutating_nas(tmp_path):
    from market.marketplace.schemas import PublishMCPRequest

    app = _make_app(tmp_path)
    svc = app.state.marketplace
    item, _ = await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="a",
            creator_id="alice",
            creator_name="Alice",
            config={"name": "demo", "transport": "stdio", "command": "/a"},
            version="1.0.0",
        ),
    )
    execute_count_before_switch = svc.db.execute.await_count
    svc.db.is_connected = False

    response = TestClient(app).post(
        f"/api/market/mcp/{item.item_id}/versions/1.0.0/switch",
        headers=_hdr_manager(),
    )

    assert response.status_code == 503
    assert svc.db.execute.await_count == execute_count_before_switch


@pytest.mark.asyncio
async def test_switch_mcp_version_checks_connection_before_acquiring_lock(
    tmp_path,
):
    from contextlib import asynccontextmanager
    from market.marketplace.schemas import PublishMCPRequest

    app = _make_app(tmp_path)
    svc = app.state.marketplace
    item, _ = await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="a",
            creator_id="alice",
            config={"name": "demo", "transport": "stdio", "command": "/a"},
            version="1.0.0",
        ),
    )
    svc.db.is_connected = False

    @asynccontextmanager
    async def disconnected_lock(_name):
        if _name:
            raise RuntimeError("Database not connected")
        yield

    svc.db.named_lock = disconnected_lock
    response = TestClient(app).post(
        f"/api/market/mcp/{item.item_id}/versions/1.0.0/switch",
        headers=_hdr_manager(),
    )

    assert response.status_code == 503


@pytest.mark.asyncio
async def test_switch_mcp_version_maps_disconnect_during_lock_acquisition_to_503(
    tmp_path,
):
    from contextlib import asynccontextmanager
    from market.marketplace.schemas import PublishMCPRequest

    app = _make_app(tmp_path)
    svc = app.state.marketplace
    item, _ = await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="a",
            creator_id="alice",
            config={"name": "demo", "transport": "stdio", "command": "/a"},
            version="1.0.0",
        ),
    )

    @asynccontextmanager
    async def disconnect_while_acquiring(_name):
        svc.db.is_connected = False
        if _name:
            raise RuntimeError("Database not connected")
        yield

    svc.db.named_lock = disconnect_while_acquiring
    response = TestClient(app, raise_server_exceptions=False).post(
        f"/api/market/mcp/{item.item_id}/versions/1.0.0/switch",
        headers=_hdr_manager(),
    )

    assert response.status_code == 503


@pytest.mark.asyncio
async def test_skill_version_switch_uses_marketplace_source_lock(tmp_path):
    from market.marketplace.schemas import PublishSkillRequest

    app = _make_app(tmp_path)
    svc = app.state.marketplace
    item, _ = await svc.publish_skill(
        "src1",
        PublishSkillRequest(
            name="demo",
            description="demo skill",
            creator_id="alice",
            skill_json={"name": "demo"},
            skill_md='---\nname: demo\nversion: "1.0.0"\n---\n',
        ),
    )
    svc.db.named_lock.assert_called_with("market-source:src1")
    svc.db.fetch_one.return_value = {
        "version": item.version,
        "updator_id": "admin",
        "updator_name": "admin",
    }
    svc.db.named_lock.reset_mock()

    response = TestClient(app).post(
        f"/api/market/skills/{item.item_id}/versions/{item.version}/switch",
        headers=_hdr_manager(),
    )

    assert response.status_code == 200, response.text
    svc.db.named_lock.assert_called_once_with("market-source:src1")


@pytest.mark.asyncio
async def test_skill_version_switch_maps_disconnect_during_lock_acquisition_to_503(
    tmp_path,
):
    from contextlib import asynccontextmanager
    from market.marketplace.schemas import PublishSkillRequest

    app = _make_app(tmp_path)
    svc = app.state.marketplace
    item, _ = await svc.publish_skill(
        "src1",
        PublishSkillRequest(
            name="demo",
            description="demo skill",
            creator_id="alice",
            skill_json={"name": "demo"},
            skill_md='---\nname: demo\nversion: "1.0.0"\n---\n',
        ),
    )

    @asynccontextmanager
    async def disconnect_while_acquiring(_name):
        svc.db.is_connected = False
        if _name:
            raise RuntimeError("Database not connected")
        yield

    svc.db.named_lock = disconnect_while_acquiring
    response = TestClient(app, raise_server_exceptions=False).post(
        f"/api/market/skills/{item.item_id}/versions/{item.version}/switch",
        headers=_hdr_manager(),
    )

    assert response.status_code == 503


@pytest.mark.asyncio
async def test_switch_mcp_version_compensates_when_index_save_fails(
    tmp_path,
    monkeypatch,
):
    from market.app.routers import mcp_versions
    from market.marketplace.mcp_version_service import MCPVersionService
    from market.marketplace.schemas import PublishMCPRequest

    app = _make_app(tmp_path)
    svc = app.state.marketplace
    item, _ = await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="a",
            creator_id="alice",
            config={"name": "demo", "transport": "stdio", "command": "/a"},
            version="1.0.0",
        ),
    )
    await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="b",
            creator_id="bob",
            config={"name": "demo", "transport": "stdio", "command": "/b"},
            version="2.0.0",
            overwrite=True,
        ),
    )
    current_version = next(
        version["version_id"]
        for version in MCPVersionService(
            tmp_path / "market",
        ).list_versions(
            "src1",
            item.item_id,
        )["versions"]
        if version["is_current"]
    )
    svc.db.fetch_one.return_value = {
        "version": current_version,
        "updator_id": "admin",
        "updator_name": "admin",
    }
    original_save_index = mcp_versions.save_index
    calls = 0

    def fail_first_index_save(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("NAS write failed")
        return original_save_index(*args, **kwargs)

    monkeypatch.setattr(mcp_versions, "save_index", fail_first_index_save)
    response = TestClient(app, raise_server_exceptions=False).post(
        f"/api/market/mcp/{item.item_id}/versions/1.0.0/switch",
        headers=_hdr_manager(),
    )

    assert response.status_code == 503
    versions = MCPVersionService(
        tmp_path / "market",
    ).list_versions(
        "src1",
        item.item_id,
    )["versions"]
    assert (
        next(v for v in versions if v["is_current"])["version_id"]
        == current_version
    )


@pytest.mark.asyncio
async def test_delete_current_mcp_version_returns_400(tmp_path):
    from market.marketplace.schemas import PublishMCPRequest

    app = _make_app(tmp_path)
    svc = app.state.marketplace
    item, _ = await svc.publish_mcp(
        "src1",
        PublishMCPRequest(
            client_key="m1",
            name="demo",
            description="a",
            creator_id="alice",
            creator_name="Alice",
            config={"name": "demo", "transport": "stdio", "command": "/a"},
            version="1.0.0",
        ),
    )
    client = TestClient(app)
    resp = client.delete(
        f"/api/market/mcp/{item.item_id}/versions/1.0.0",
        headers=_hdr_manager(),
    )
    assert resp.status_code == 400
