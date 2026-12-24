# -*- coding: utf-8 -*-
"""Regression tests for request-lazy MCP clients."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from swe.agents.react_agent import SWEAgent
from swe.app.mcp.lazy_client import (
    LazyMCPClient,
    MCPToolDiscoveryCache,
    MCPToolDiscoveryError,
    _consume_task_completion,
    mcp_tool_json_schema,
)


def _tool(name: str = "weather") -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        description="Return the weather.",
        inputSchema={"type": "object", "properties": {}},
    )


@pytest.mark.asyncio
async def test_discovery_cache_exposes_strict_public_lookup():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    discover = AsyncMock(side_effect=RuntimeError("discovery failed"))

    with pytest.raises(MCPToolDiscoveryError) as error:
        await cache.get_or_discover_or_raise("strict-key", discover)

    assert error.value.original_error_type == "RuntimeError"
    assert await cache.get_or_discover("strict-key", discover) == []
    discover.assert_awaited_once()


@pytest.mark.asyncio
async def test_lazy_client_reuses_discovery_without_connecting_again():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    discovery_client = SimpleNamespace(
        connect=AsyncMock(),
        list_tools=AsyncMock(return_value=[_tool()]),
        close=AsyncMock(),
    )
    create_client = AsyncMock(return_value=discovery_client)
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:v1",
        create_client=create_client,
        discovery_cache=cache,
    )

    assert [tool.name for tool in await client.list_tools()] == ["weather"]
    assert [tool.name for tool in await client.list_tools()] == ["weather"]

    assert create_client.await_count == 1
    discovery_client.connect.assert_awaited_once()
    discovery_client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_lazy_client_caches_failed_discovery_as_empty():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    discovery_client = SimpleNamespace(
        connect=AsyncMock(),
        list_tools=AsyncMock(side_effect=RuntimeError("discovery failed")),
        close=AsyncMock(),
    )
    create_client = AsyncMock(return_value=discovery_client)
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:v1",
        create_client=create_client,
        discovery_cache=cache,
    )

    assert await client.list_tools() == []
    assert await client.list_tools() == []
    with pytest.raises(MCPToolDiscoveryError) as error:
        await client.list_tools_or_raise()

    assert error.value.original_error_type == "RuntimeError"
    create_client.assert_awaited_once()
    discovery_client.list_tools.assert_awaited_once()
    discovery_client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_lazy_client_caches_internal_discovery_cancellation_as_failure():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    discovery_client = SimpleNamespace(
        connect=AsyncMock(),
        list_tools=AsyncMock(side_effect=asyncio.CancelledError),
        close=AsyncMock(),
    )
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:internal-cancel",
        create_client=AsyncMock(return_value=discovery_client),
        discovery_cache=cache,
    )

    assert await client.list_tools() == []
    with pytest.raises(MCPToolDiscoveryError) as error:
        await client.list_tools_or_raise()

    assert error.value.original_error_type == "CancelledError"
    discovery_client.list_tools.assert_awaited_once()


@pytest.mark.asyncio
async def test_lazy_client_ignores_internal_close_cancellation():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    discovery_client = SimpleNamespace(
        connect=AsyncMock(),
        list_tools=AsyncMock(return_value=[_tool()]),
        close=AsyncMock(side_effect=asyncio.CancelledError),
    )
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:close-cancel",
        create_client=AsyncMock(return_value=discovery_client),
        discovery_cache=cache,
    )

    assert [tool.name for tool in await client.list_tools_or_raise()] == [
        "weather",
    ]


@pytest.mark.asyncio
async def test_lazy_client_propagates_waiter_cancellation_without_cancelling_discovery():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    discovery_started = asyncio.Event()
    release_discovery = asyncio.Event()

    async def discover_tools():
        discovery_started.set()
        await release_discovery.wait()
        return [_tool()]

    discovery_client = SimpleNamespace(
        connect=AsyncMock(),
        list_tools=AsyncMock(side_effect=discover_tools),
        close=AsyncMock(),
    )
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:external-cancel",
        create_client=AsyncMock(return_value=discovery_client),
        discovery_cache=cache,
    )
    request = asyncio.create_task(client.list_tools_or_raise())
    await asyncio.wait_for(discovery_started.wait(), timeout=0.5)

    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request

    release_discovery.set()
    assert [tool.name for tool in await client.list_tools_or_raise()] == [
        "weather",
    ]
    discovery_client.list_tools.assert_awaited_once()


@pytest.mark.asyncio
async def test_lazy_client_times_out_and_logs_cached_failure(monkeypatch):
    from swe.app.mcp import lazy_client as lazy_client_module

    info = Mock()
    monkeypatch.setattr(lazy_client_module.logger, "info", info)
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    close_finished = asyncio.Event()

    async def close_client():
        close_finished.set()

    discovery_client = SimpleNamespace(
        connect=AsyncMock(),
        list_tools=AsyncMock(side_effect=asyncio.Event().wait),
        close=AsyncMock(side_effect=close_client),
    )
    create_client = AsyncMock(return_value=discovery_client)
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:v1",
        create_client=create_client,
        discovery_cache=cache,
        discovery_timeout=0.01,
    )

    assert await asyncio.wait_for(client.list_tools(), timeout=0.5) == []
    assert await client.list_tools() == []
    await asyncio.wait_for(close_finished.wait(), timeout=0.5)

    assert "cached the failure result" in info.call_args.args[0]
    assert "caching an empty tool list" not in info.call_args.args[0]
    assert info.call_args.kwargs["exc_info"] is None

    create_client.assert_awaited_once()
    discovery_client.list_tools.assert_awaited_once()
    discovery_client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_detached_task_failure_is_logged_with_client_context(
    monkeypatch,
):
    from swe.app.mcp import lazy_client as lazy_client_module

    warning = Mock()
    monkeypatch.setattr(lazy_client_module.logger, "warning", warning)

    async def fail():
        raise RuntimeError("detached MCP cleanup failed")

    task = asyncio.create_task(fail())
    await asyncio.sleep(0)

    _consume_task_completion(task, "weather-mcp")

    assert "client=%s" in warning.call_args.args[0]
    assert warning.call_args.args[1] == "weather-mcp"
    assert str(warning.call_args.args[3]) == "detached MCP cleanup failed"
    assert warning.call_args.kwargs["exc_info"][1] is task.exception()


@pytest.mark.asyncio
async def test_lazy_client_timeout_does_not_wait_for_hanging_close():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    close_started = asyncio.Event()
    close_cancelled = asyncio.Event()

    async def close_client():
        close_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            close_cancelled.set()
            raise

    discovery_client = SimpleNamespace(
        connect=AsyncMock(),
        list_tools=AsyncMock(side_effect=asyncio.Event().wait),
        close=AsyncMock(side_effect=close_client),
    )
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:v1",
        create_client=AsyncMock(return_value=discovery_client),
        discovery_cache=cache,
        discovery_timeout=0.01,
    )

    assert await asyncio.wait_for(client.list_tools(), timeout=0.2) == []
    await asyncio.wait_for(close_started.wait(), timeout=0.2)
    assert discovery_client.close.await_count == 1
    await asyncio.wait_for(close_cancelled.wait(), timeout=1.5)


@pytest.mark.asyncio
async def test_lazy_client_uses_frozen_tool_snapshot_without_discovery():
    create_client = AsyncMock()
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:v1",
        create_client=create_client,
        discovery_cache=MCPToolDiscoveryCache(),
        frozen_tools=[
            {
                "name": "weather",
                "description": "Return frozen weather.",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ],
    )

    tools = await client.list_tools()

    assert tools[0].name == "weather"
    assert tools[0].description == "Return frozen weather."
    assert create_client.await_count == 0


@pytest.mark.asyncio
async def test_lazy_client_connects_only_when_the_tool_is_called():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    await cache.put("tenant:user:weather:v1", [_tool()])
    call_client = SimpleNamespace(
        connect=AsyncMock(),
        call_tool=AsyncMock(
            return_value=SimpleNamespace(
                content=[{"type": "text", "text": "sunny"}],
                meta={"source": "weather"},
                isError=False,
            ),
        ),
        close=AsyncMock(),
    )
    create_client = AsyncMock(return_value=call_client)
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:v1",
        create_client=create_client,
        discovery_cache=cache,
    )

    assert [tool.name for tool in await client.list_tools()] == ["weather"]
    assert create_client.await_count == 0

    result = await client.call_tool("weather", {"city": "Shanghai"})

    assert result.content == [{"type": "text", "text": "sunny"}]
    call_client.connect.assert_awaited_once()
    call_client.call_tool.assert_awaited_once_with(
        "weather",
        {"city": "Shanghai"},
        meta=None,
    )
    call_client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_lazy_call_preserves_tool_error_when_close_also_fails():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    call_client = SimpleNamespace(
        connect=AsyncMock(),
        call_tool=AsyncMock(side_effect=RuntimeError("tool failed")),
        close=AsyncMock(side_effect=RuntimeError("close failed")),
    )
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:v1",
        create_client=AsyncMock(return_value=call_client),
        discovery_cache=cache,
    )

    with pytest.raises(RuntimeError, match="tool failed"):
        await client.call_tool("weather")

    call_client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_lazy_call_returns_success_when_close_fails():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    call_client = SimpleNamespace(
        connect=AsyncMock(),
        call_tool=AsyncMock(return_value=SimpleNamespace(content=[])),
        close=AsyncMock(side_effect=RuntimeError("close failed")),
    )
    client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:v1",
        create_client=AsyncMock(return_value=call_client),
        discovery_cache=cache,
    )

    result = await client.call_tool("weather")

    assert result.content == []
    call_client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_agent_registers_cached_lazy_tool_without_connecting_until_call():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    tool = _tool()
    await cache.put("tenant:user:weather:v1", [tool])

    class CallableTool:
        on_progress_callback = None

        async def __call__(self, **_kwargs):
            yield SimpleNamespace(
                content=[{"type": "text", "text": "sunny"}],
            )

    callable_tool = CallableTool()
    call_client = SimpleNamespace(
        connect=AsyncMock(),
        close=AsyncMock(),
        get_callable_function=AsyncMock(return_value=callable_tool),
    )
    create_client = AsyncMock(return_value=call_client)
    lazy_client = LazyMCPClient(
        name="weather-mcp",
        discovery_key="tenant:user:weather:v1",
        create_client=create_client,
        discovery_cache=cache,
    )

    class Toolkit:
        def __init__(self):
            self.tools: dict[str, SimpleNamespace] = {}

        def register_tool_function(self, tool_func, **kwargs):
            self.tools[kwargs["func_name"]] = SimpleNamespace(
                original_func=tool_func,
                mcp_name=None,
            )

    agent = object.__new__(SWEAgent)
    agent._mcp_clients = [lazy_client]
    agent._source_tool_versions = ()
    agent._agent_config = SimpleNamespace(
        tools=SimpleNamespace(builtin_tools={}),
    )
    agent.toolkit = Toolkit()
    agent._reset_watchdog = lambda: None

    await agent.register_mcp_clients()

    assert create_client.await_count == 0
    assert agent.toolkit.tools["weather"].mcp_name == "weather-mcp"

    response_stream = await agent.toolkit.tools["weather"].original_func()
    responses = [response async for response in response_stream]

    assert responses[0].content == [{"type": "text", "text": "sunny"}]
    call_client.connect.assert_awaited_once()
    call_client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_agent_discovers_lazy_mcp_clients_concurrently_in_order():
    first_started = asyncio.Event()
    second_started = asyncio.Event()
    allow_discovery = asyncio.Event()

    class SlowLazyClient(LazyMCPClient):
        def __init__(self, name: str, tool_name: str) -> None:
            super().__init__(
                name=name,
                discovery_key=f"test:{name}",
                create_client=AsyncMock(),
                discovery_cache=MCPToolDiscoveryCache(),
            )
            self.tool_name = tool_name

        async def list_tools(self):
            if self.name == "first-mcp":
                first_started.set()
                await second_started.wait()
            else:
                second_started.set()
            await allow_discovery.wait()
            return [_tool(self.tool_name)]

        def get_tool_function(self, tool):
            async def _call(**_kwargs):
                yield SimpleNamespace(content=[])

            _call.__name__ = tool.name
            return _call

    class Toolkit:
        def __init__(self):
            self.tools: dict[str, SimpleNamespace] = {}
            self.registered_tool_names: list[str] = []

        def register_tool_function(self, tool_func, **kwargs):
            tool_name = kwargs["func_name"]
            self.registered_tool_names.append(tool_name)
            self.tools[tool_name] = SimpleNamespace(
                original_func=tool_func,
                mcp_name=None,
            )

    first_client = SlowLazyClient("first-mcp", "first_tool")
    second_client = SlowLazyClient("second-mcp", "second_tool")
    agent = object.__new__(SWEAgent)
    agent._mcp_clients = [first_client, second_client]
    agent._source_tool_versions = ()
    agent._agent_config = SimpleNamespace(
        tools=SimpleNamespace(builtin_tools={}),
    )
    agent.toolkit = Toolkit()
    agent._reset_watchdog = lambda: None

    register_task = asyncio.create_task(agent.register_mcp_clients())
    await asyncio.wait_for(first_started.wait(), timeout=0.5)
    await asyncio.wait_for(second_started.wait(), timeout=0.5)
    allow_discovery.set()

    await asyncio.wait_for(register_task, timeout=1)

    assert agent.toolkit.registered_tool_names == [
        "first_tool",
        "second_tool",
    ]
    assert agent.toolkit.tools["first_tool"].mcp_name == "first-mcp"
    assert agent.toolkit.tools["second_tool"].mcp_name == "second-mcp"


@pytest.mark.asyncio
async def test_lazy_clients_share_one_inflight_discovery_for_the_same_scope():
    cache = MCPToolDiscoveryCache(ttl_seconds=60)
    discovery_started = asyncio.Event()
    allow_discovery = asyncio.Event()

    async def discover():
        discovery_started.set()
        await allow_discovery.wait()
        return [_tool()]

    first = asyncio.create_task(
        cache.get_or_discover("tenant:user:weather:v1", discover),
    )
    await discovery_started.wait()
    second = asyncio.create_task(
        cache.get_or_discover("tenant:user:weather:v1", discover),
    )
    allow_discovery.set()

    first_tools, second_tools = await asyncio.gather(first, second)

    assert [tool.name for tool in first_tools] == ["weather"]
    assert [tool.name for tool in second_tools] == ["weather"]


@pytest.mark.asyncio
async def test_discovery_cache_evicts_oldest_entry_at_capacity():
    cache = MCPToolDiscoveryCache(ttl_seconds=60, capacity=1)
    await cache.put("first", [_tool("first")])
    await cache.put("second", [_tool("second")])
    discover_first = AsyncMock(return_value=[_tool("first")])

    assert [
        tool.name
        for tool in await cache.get_or_discover("second", AsyncMock())
    ] == [
        "second",
    ]
    assert [
        tool.name
        for tool in await cache.get_or_discover("first", discover_first)
    ] == ["first"]
    discover_first.assert_awaited_once()


def test_mcp_tool_json_schema_preserves_complete_input_schema():
    tool = SimpleNamespace(
        name="search",
        description="Search indexed documents.",
        inputSchema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    )

    schema = mcp_tool_json_schema(tool)

    assert schema["function"]["parameters"] == tool.inputSchema
