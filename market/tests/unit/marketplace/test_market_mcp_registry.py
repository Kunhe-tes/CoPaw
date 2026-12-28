# -*- coding: utf-8 -*-
"""市场 MCP 元数据 Registry 测试."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from market.marketplace.mcp_market_registry import MCPMarketRegistry
from market.marketplace.errors import MarketplaceDatabaseUnavailableError


@pytest.mark.asyncio
async def test_list_market_mcps_maps_tdsql_metadata_to_market_items():
    db = MagicMock()
    db.is_connected = True
    db.fetch_all = AsyncMock(
        return_value=[
            {
                "item_id": "mcp-item-1",
                "client_key": "weather",
                "name": "Weather",
                "chinese_name": "天气",
                "description": "weather tool",
                "guidance": "use it",
                "version": "1.0.1",
                "creator_id": "admin",
                "creator_name": "管理员",
                "updator_id": "updater",
                "updator_name": "更新人",
                "category_id": None,
                "bbk_ids": ["100"],
                "content_path": "/market/mcp-item-1/mcp.json",
                "status": "active",
                "created_at": None,
                "updated_at": None,
            },
        ],
    )

    registry = MCPMarketRegistry(db)
    items = await registry.list_market_mcps(
        source_id="src-1",
        user_bbk_id="100",
    )

    assert len(items) == 1
    assert items[0].item_type == "mcp"
    assert items[0].client_key == "weather"
    assert items[0].bbk_ids == ["100"]
    assert items[0].content_path == "/market/mcp-item-1/mcp.json"
    assert items[0].updater_id == "updater"
    assert items[0].updater_name == "更新人"
    sql = db.fetch_all.call_args.args[0]
    assert "FROM swe_marketplace_mcps" in sql
    assert "updator_id, updator_name" in sql
    assert db.fetch_all.call_args.args[1] == ("src-1",)


@pytest.mark.asyncio
async def test_get_market_mcp_filters_inactive_rows():
    db = MagicMock()
    db.is_connected = True
    db.fetch_one = AsyncMock(return_value=None)

    registry = MCPMarketRegistry(db)

    assert (
        await registry.get_market_mcp(
            source_id="src-1",
            item_id="mcp-item-1",
        )
        is None
    )
    sql = db.fetch_one.call_args.args[0]
    assert "status = 'active'" in sql


@pytest.mark.asyncio
async def test_market_mcp_queries_raise_when_database_is_unavailable():
    db = MagicMock()
    db.is_connected = False
    registry = MCPMarketRegistry(db)

    with pytest.raises(MarketplaceDatabaseUnavailableError):
        await registry.list_market_mcps("src-1")

    with pytest.raises(MarketplaceDatabaseUnavailableError):
        await registry.get_market_mcp("src-1", "mcp-item-1")


@pytest.mark.asyncio
async def test_upsert_market_mcp_updates_only_row_with_matching_item_id():
    from market.marketplace.models import MarketItem

    db = MagicMock()
    db.is_connected = True
    db.fetch_one = AsyncMock(return_value={"id": 1})
    db.execute = AsyncMock(return_value=1)

    await MCPMarketRegistry(db).upsert_market_mcp(
        source_id="src-a",
        item=MarketItem(
            item_id="item-a",
            item_type="mcp",
            client_key="复用键",
            name="连接器 A",
            creator_id="admin",
        ),
        content_path="/mcp/item-a/config.json",
    )

    lookup_sql, lookup_params = db.fetch_one.call_args.args
    assert "source_id = %s AND item_id = %s" in lookup_sql
    assert lookup_params == ("src-a", "item-a")
    update_sql, update_params = db.execute.call_args.args
    assert "ON DUPLICATE KEY" not in update_sql
    assert "WHERE source_id = %s AND item_id = %s" in update_sql
    assert update_params[-2:] == ("src-a", "item-a")


@pytest.mark.asyncio
async def test_upsert_market_mcp_preserves_updater_when_not_provided():
    from market.marketplace.models import MarketItem

    db = MagicMock()
    db.is_connected = True
    db.fetch_one = AsyncMock(return_value={"id": 1})
    db.execute = AsyncMock(return_value=1)

    await MCPMarketRegistry(db).upsert_market_mcp(
        source_id="src-a",
        item=MarketItem(
            item_id="item-a",
            item_type="mcp",
            client_key="weather",
            name="Weather",
            creator_id="creator",
        ),
        content_path="/market/item-a/mcp.json",
    )

    update_sql = db.execute.call_args.args[0]
    assert "updator_id = COALESCE(NULLIF(%s, ''), updator_id)" in update_sql
    assert (
        "updator_name = COALESCE(NULLIF(%s, ''), updator_name)" in update_sql
    )


@pytest.mark.asyncio
async def test_upsert_market_mcp_inserts_new_item_even_when_client_key_is_reused():
    from market.marketplace.models import MarketItem

    db = MagicMock()
    db.is_connected = True
    db.fetch_one = AsyncMock(return_value=None)
    db.execute = AsyncMock(return_value=1)

    await MCPMarketRegistry(db).upsert_market_mcp(
        source_id="src-a",
        item=MarketItem(
            item_id="item-b",
            item_type="mcp",
            client_key="复用键",
            name="连接器 B",
            creator_id="admin",
        ),
        content_path="/mcp/item-b/config.json",
    )

    insert_sql, insert_params = db.execute.call_args.args
    assert insert_sql.lstrip().startswith("INSERT INTO swe_marketplace_mcps")
    assert "ON DUPLICATE KEY" not in insert_sql
    assert insert_params[:3] == ("src-a", "item-b", "复用键")
