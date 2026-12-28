# -*- coding: utf-8 -*-
"""Request-lazy MCP client backed by a short-lived discovery cache."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

logger = logging.getLogger(__name__)

_MCP_TOOL_DISCOVERY_TIMEOUT_SECONDS = 10.0
_MCP_DISCOVERY_CLOSE_TIMEOUT_SECONDS = 1.0


@dataclass(frozen=True)
class _DiscoveryEntry:
    tools: tuple[Any, ...]
    expires_at: float
    error_type: str | None = None
    error_message: str | None = None


class MCPToolDiscoveryError(RuntimeError):
    """A cached MCP discovery failure surfaced to strict callers."""

    def __init__(self, error_type: str, message: str) -> None:
        self.original_error_type = error_type
        super().__init__(message)


def mcp_tool_discovery_error_type(error: BaseException) -> str:
    """Return the underlying type for wrapped MCP discovery failures."""
    if isinstance(error, MCPToolDiscoveryError):
        return error.original_error_type
    return type(error).__name__


def _consume_task_completion(
    task: asyncio.Task[Any],
    client_name: str,
) -> None:
    """Retrieve detached task exceptions after cancellation or timeout."""
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.warning(
            "Detached MCP task failed: client=%s error_type=%s error=%s",
            client_name,
            type(error).__name__,
            error,
            exc_info=(type(error), error, error.__traceback__),
        )


def _current_task_is_cancelling() -> bool:
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


class MCPToolDiscoveryCache:
    """Process-local cache for MCP tool schemas, never live sessions."""

    def __init__(
        self,
        ttl_seconds: float = 300.0,
        capacity: int = 512,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._capacity = capacity
        self._clock = clock
        self._entries: OrderedDict[str, _DiscoveryEntry] = OrderedDict()
        self._refreshes: dict[str, asyncio.Task[_DiscoveryEntry]] = {}

    async def get_or_discover(
        self,
        key: str,
        discover: Callable[[], Awaitable[list[Any]]],
    ) -> list[Any]:
        entry = await self._get_or_discover_entry(key, discover)
        return list(entry.tools)

    async def get_or_discover_or_raise(
        self,
        key: str,
        discover: Callable[[], Awaitable[list[Any]]],
    ) -> list[Any]:
        """Return discovered tools and raise when discovery failed."""
        entry = await self._get_or_discover_entry(key, discover)
        if entry.error_type is not None:
            raise MCPToolDiscoveryError(
                entry.error_type,
                entry.error_message or "MCP tool discovery failed",
            )
        return list(entry.tools)

    async def _get_or_discover_entry(
        self,
        key: str,
        discover: Callable[[], Awaitable[list[Any]]],
    ) -> _DiscoveryEntry:
        cached = self._entries.get(key)
        if cached is not None and cached.expires_at > self._clock():
            self._entries.move_to_end(key)
            return cached
        if cached is not None:
            self._entries.pop(key, None)

        task = self._refreshes.get(key)
        if task is None:
            task = asyncio.create_task(self._discover(key, discover))
            self._refreshes[key] = task
        return await asyncio.shield(task)

    async def put(self, key: str, tools: list[Any]) -> None:
        self._store_entry(
            key,
            _DiscoveryEntry(
                tools=tuple(tools),
                expires_at=self._clock() + self._ttl_seconds,
            ),
        )

    def _store_entry(self, key: str, entry: _DiscoveryEntry) -> None:
        self._entries.pop(key, None)
        self._entries[key] = entry
        while len(self._entries) > self._capacity:
            self._entries.popitem(last=False)

    async def _discover(
        self,
        key: str,
        discover: Callable[[], Awaitable[list[Any]]],
    ) -> _DiscoveryEntry:
        try:
            try:
                tools = await discover()
                entry = _DiscoveryEntry(
                    tools=tuple(tools),
                    expires_at=self._clock() + self._ttl_seconds,
                )
            except asyncio.CancelledError as error:
                if _current_task_is_cancelling():
                    raise
                entry = _DiscoveryEntry(
                    tools=(),
                    expires_at=self._clock() + self._ttl_seconds,
                    error_type=type(error).__name__,
                    error_message=(
                        str(error)
                        or "MCP tool discovery was cancelled internally"
                    ),
                )
            except Exception as error:
                entry = _DiscoveryEntry(
                    tools=(),
                    expires_at=self._clock() + self._ttl_seconds,
                    error_type=type(error).__name__,
                    error_message=str(error),
                )
            self._store_entry(key, entry)
            return entry
        finally:
            self._refreshes.pop(key, None)


class LazyMCPClient:
    """Expose cached MCP tools while opening a client only for real calls."""

    def __init__(
        self,
        *,
        name: str,
        discovery_key: str,
        create_client: Callable[[], Awaitable[Any]],
        discovery_cache: MCPToolDiscoveryCache,
        connect_timeout: float = 30.0,
        discovery_timeout: float = _MCP_TOOL_DISCOVERY_TIMEOUT_SECONDS,
        frozen_tools: list[dict[str, Any]] | None = None,
    ) -> None:
        self.name = name
        self._discovery_key = discovery_key
        self._create_client = create_client
        self._discovery_cache = discovery_cache
        self._connect_timeout = connect_timeout
        self._discovery_timeout = discovery_timeout
        self._frozen_tools = _deserialize_frozen_tools(frozen_tools)
        self.on_progress_callback = None

    async def list_tools(self) -> list[Any]:
        return await self._list_tools(raise_on_error=False)

    async def list_tools_or_raise(self) -> list[Any]:
        """Return discovered tools and preserve failures for strict callers."""
        return await self._list_tools(raise_on_error=True)

    async def _list_tools(self, *, raise_on_error: bool) -> list[Any]:
        if self._frozen_tools is not None:
            return list(self._frozen_tools)

        async def discover_tools() -> list[Any]:
            discovery_task: asyncio.Task[list[Any]] | None = None
            discovery_result_retrieved = False
            try:
                discovery_task = asyncio.create_task(self._discover_tools())
                completed, _ = await asyncio.wait(
                    {discovery_task},
                    timeout=self._discovery_timeout,
                )
                if discovery_task in completed:
                    discovery_result_retrieved = True
                    return discovery_task.result()
                raise asyncio.TimeoutError(
                    f"MCP tool discovery exceeded "
                    f"{self._discovery_timeout:.1f}s",
                )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                log = (
                    logger.info
                    if isinstance(error, TimeoutError)
                    else logger.warning
                )
                log(
                    "MCP tool discovery failed and cached the failure result: "
                    "client=%s error_type=%s error=%s",
                    self.name,
                    mcp_tool_discovery_error_type(error),
                    error,
                    exc_info=(
                        None
                        if isinstance(error, TimeoutError)
                        else (type(error), error, error.__traceback__)
                    ),
                )
                raise
            finally:
                if discovery_task is not None:
                    if discovery_task.done():
                        if not discovery_result_retrieved:
                            _consume_task_completion(discovery_task, self.name)
                    else:
                        discovery_task.cancel()
                        discovery_task.add_done_callback(
                            lambda task: _consume_task_completion(
                                task,
                                self.name,
                            ),
                        )

        if raise_on_error:
            return await self._discovery_cache.get_or_discover_or_raise(
                self._discovery_key,
                discover_tools,
            )
        return await self._discovery_cache.get_or_discover(
            self._discovery_key,
            discover_tools,
        )

    async def call_tool(
        self,
        name: str,
        arguments: dict | None = None,
        meta: dict[str, Any] | None = None,
    ) -> Any:
        client = await self._create_client()
        try:
            await client.connect(timeout=self._connect_timeout)
            return await client.call_tool(name, arguments or {}, meta=meta)
        except Exception as exc:
            logger.warning(
                "MCP lazy call failed: client=%s tool=%s error_type=%s",
                self.name,
                name,
                type(exc).__name__,
            )
            raise
        finally:
            await self._close_client(client)

    async def close(self) -> None:
        """Keep the request cleanup contract; lazy clients own no session."""

    def get_tool_function(self, tool: Any):
        """Build an AgentScope-compatible streaming callable for *tool*."""
        tool_name = tool.name

        async def _call(**kwargs: Any):
            client = await self._create_client()
            try:
                client.on_progress_callback = self.on_progress_callback
                await client.connect(timeout=self._connect_timeout)
                callable_tool = await client.get_callable_function(
                    tool_name,
                    wrap_tool_result=True,
                )
                callable_tool.on_progress_callback = self.on_progress_callback
                # Preserve the transport marker for the MCP call wrapper.
                # Lazy clients expose a plain generator function, so the
                # marker must be copied onto the bound callable explicitly.
                if hasattr(client, "transport"):
                    callable_tool.transport = client.transport
                async for response in callable_tool(**kwargs):
                    yield response
            except Exception as exc:
                logger.warning(
                    "MCP lazy tool failed: client=%s tool=%s error_type=%s",
                    self.name,
                    tool_name,
                    type(exc).__name__,
                )
                raise
            finally:
                await self._close_client(client)

        _call.__name__ = tool_name
        return _call

    async def _discover_tools(self) -> list[Any]:
        client = await self._create_client()
        try:
            await client.connect(timeout=self._connect_timeout)
            return await client.list_tools()
        finally:
            await self._close_discovery_client(client)

    async def _close_discovery_client(self, client: Any) -> None:
        """Bound discovery cleanup and cancel a stuck transport shutdown."""
        close_task = asyncio.create_task(self._close_client(client))
        try:
            completed, _ = await asyncio.wait(
                {close_task},
                timeout=_MCP_DISCOVERY_CLOSE_TIMEOUT_SECONDS,
            )
            if close_task in completed:
                await close_task
                return
            logger.warning(
                "MCP discovery client close timed out: client=%s timeout=%.1fs",
                self.name,
                _MCP_DISCOVERY_CLOSE_TIMEOUT_SECONDS,
            )
        finally:
            if not close_task.done():
                close_task.cancel()
                close_task.add_done_callback(
                    lambda task: _consume_task_completion(task, self.name),
                )

    async def _close_client(self, client: Any) -> None:
        """Close a temporary client without hiding an active call failure."""
        try:
            await client.close()
        except asyncio.CancelledError:
            if _current_task_is_cancelling():
                raise
            logger.warning(
                "MCP lazy close was cancelled internally: client=%s",
                self.name,
            )
        except Exception as error:  # pylint: disable=broad-except
            logger.warning(
                "MCP lazy close failed: client=%s error_type=%s",
                self.name,
                type(error).__name__,
            )


def _deserialize_frozen_tools(
    tools: list[dict[str, Any]] | None,
) -> tuple[Any, ...] | None:
    if tools is None:
        return None
    result: list[Any] = []
    for item in tools:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        input_schema = item.get("inputSchema")
        result.append(
            SimpleNamespace(
                name=name,
                description=str(item.get("description") or ""),
                inputSchema=(
                    dict(input_schema)
                    if isinstance(input_schema, dict)
                    else {}
                ),
            ),
        )
    return tuple(result)


def mcp_tool_json_schema(tool: Any) -> dict[str, Any]:
    """Build the AgentScope function schema from an MCP tool descriptor."""
    input_schema = getattr(tool, "inputSchema", {}) or {}
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": getattr(tool, "description", "") or "",
            "parameters": input_schema,
        },
    }


_DEFAULT_DISCOVERY_CACHE = MCPToolDiscoveryCache()


def get_mcp_tool_discovery_cache() -> MCPToolDiscoveryCache:
    """Return the process-local cache used by request-lazy MCP clients."""
    return _DEFAULT_DISCOVERY_CACHE
