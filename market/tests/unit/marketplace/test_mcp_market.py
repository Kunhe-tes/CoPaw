# -*- coding: utf-8 -*-
"""市场 MCP 管理路由测试."""

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock


def _make_app(tmp_path):
    from market.app.routers.mcp_market import router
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
    app = FastAPI()
    app.state.marketplace = svc
    app.include_router(router, prefix="/api")
    return app


def test_upload_mcp_returns_503_when_database_is_unavailable(tmp_path):
    app = _make_app(tmp_path)
    app.state.marketplace.db.is_connected = False
    client = TestClient(app)

    response = client.post(
        "/api/market/mcp/upload",
        data={
            "raw_json": json.dumps(
                {
                    "mcpServers": {
                        "demo": {
                            "transport": "stdio",
                            "command": "echo",
                        },
                    },
                },
            ),
        },
        headers={"X-Source-Id": "src_a", "X-Manager": "true"},
    )

    assert response.status_code == 503


def test_upload_payload_preserves_chinese_client_key():
    from market.app.routers.mcp_market import _extract_upload_payload

    client_key, name, _ = _extract_upload_payload(
        "connector.json",
        {
            "mcpServers": {
                "睿策小助策略推荐": {
                    "name": "睿策小助",
                    "url": "http://example.test/mcp",
                },
            },
        },
    )

    assert client_key == "睿策小助策略推荐"
    assert name == "睿策小助"


def test_publish_mcp_does_not_reject_duplicate_client_key(
    tmp_path,
):
    from market.marketplace.models import MarketItem

    app = _make_app(tmp_path)

    async def publish_duplicate_key(_source_id, req):
        return (
            MarketItem(
                item_id="item-2",
                item_type="mcp",
                client_key=req.client_key,
                name=req.name,
                creator_id=req.creator_id,
            ),
            False,
        )

    app.state.marketplace.publish_mcp = publish_duplicate_key
    response = TestClient(app).post(
        "/api/market/mcp",
        json={
            "client_key": "共享键",
            "name": "新连接器",
            "creator_id": "admin",
            "config": {"url": "http://example.test", "transport": "sse"},
        },
        headers={"X-Source-Id": "src_a", "X-Manager": "true"},
    )

    assert response.status_code == 201
    assert response.json()["item_id"] == "item-2"


def test_upload_mcp_returns_structured_name_conflict_for_confirmation():
    import asyncio

    from market.app.routers.mcp_market import _do_upload_publish
    from market.marketplace.service import MCPNameConflictError
    from market.marketplace.schemas import PublishMCPRequest

    class Service:
        async def publish_mcp(self, _source_id, _req):
            raise MCPNameConflictError(
                existing_item_id="item-existing",
                existing_name="同名连接器",
                existing_creator_id="admin",
                existing_creator_name="管理员",
                existing_version="1.2.0",
            )

    result = asyncio.run(
        _do_upload_publish(
            Service(),
            "src-a",
            PublishMCPRequest(
                client_key="client",
                name="同名连接器",
                creator_id="admin",
                config={"url": "http://example.test", "transport": "sse"},
            ),
        ),
    )

    assert result.conflict is True
    assert result.existing_item_id == "item-existing"
    assert result.existing_name == "同名连接器"
    assert result.existing_version == "1.2.0"
