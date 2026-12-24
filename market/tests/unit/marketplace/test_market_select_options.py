# -*- coding: utf-8 -*-
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient


def _client(tmp_path, rows):
    from market.app.routers.mcp_browse import router as mcp_router
    from market.app.routers.skills_browse import router as skills_router
    from market.database.connection import DatabaseConnection
    from market.marketplace.service import MarketplaceService

    db = AsyncMock(spec=DatabaseConnection)
    db.is_connected = True
    db.fetch_all = AsyncMock(return_value=rows)
    db.fetch_one = AsyncMock()
    service = MarketplaceService(
        db=db,
        marketplace_root=tmp_path / "market",
        swe_root=tmp_path / "swe",
    )
    app = FastAPI()
    app.state.marketplace = service
    app.include_router(skills_router, prefix="/api")
    app.include_router(mcp_router, prefix="/api")
    return TestClient(app), db


def test_market_skill_list_returns_only_select_fields_without_stats(tmp_path):
    client, db = _client(
        tmp_path,
        [
            {
                "item_id": "skill-1",
                "skill_id": "stable-skill-id",
                "skill_name": "weather",
                "cn_name": "天气",
                "category_id": 3,
                "bbk_ids": "[]",
                "status": "active",
            },
        ],
    )

    response = client.get(
        "/api/market/skills",
        headers={"X-Source-Id": "src-a", "X-Bbk-Id": "100"},
    )

    assert response.status_code == 200
    assert response.json() == [
        {
            "item_id": "skill-1",
            "skill_id": "stable-skill-id",
            "name": "weather",
            "chinese_name": "天气",
        },
    ]
    db.fetch_one.assert_not_awaited()
    query = db.fetch_all.await_args.args[0]
    assert (
        "SELECT item_id, skill_id, skill_name, cn_name, category_id, bbk_ids, status"
        in query
    )


def test_market_mcp_list_returns_only_select_fields_without_stats(tmp_path):
    client, db = _client(
        tmp_path,
        [
            {
                "item_id": "mcp-1",
                "client_key": "weather-tool",
                "name": "weather",
                "chinese_name": "天气",
                "category_id": 3,
                "bbk_ids": "[]",
                "status": "active",
            },
        ],
    )

    response = client.get(
        "/api/market/mcp",
        headers={"X-Source-Id": "src-a", "X-Bbk-Id": "100"},
    )

    assert response.status_code == 200
    assert response.json() == [
        {"item_id": "mcp-1", "name": "weather", "chinese_name": "天气"},
    ]
    db.fetch_one.assert_not_awaited()
    query = db.fetch_all.await_args.args[0]
    assert (
        "SELECT item_id, name, chinese_name, category_id, bbk_ids, status"
        in query
    )
