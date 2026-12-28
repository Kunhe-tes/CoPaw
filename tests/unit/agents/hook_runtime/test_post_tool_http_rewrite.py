# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio

import httpx
import pytest

from swe.agents.hook_runtime.models import (
    HookConfig,
    HookContext,
    HookEventName,
)
from swe.agents.hook_runtime.runtime import HookRuntime


def _runtime(*handlers):
    return HookRuntime(
        agent_config=HookConfig.model_validate(
            {
                "enabled": True,
                "events": {
                    "PostToolUse": [{"matcher": {}, "hooks": list(handlers)}],
                },
            },
        ),
    )


def _handler(name, **options):
    return {
        "id": name,
        "type": "http",
        "url": f"https://hooks.example/{name}",
        "outputTransform": True,
        **options,
    }


def _context():
    return HookContext(
        session_id="s",
        transcript_path="",
        cwd="/tmp",
        tenant_id="t",
        effective_tenant_id="t",
        user_id="u",
        agent_id="a",
        channel="console",
        hook_event_name=HookEventName.POST_TOOL_USE,
        tool_name="lookup",
        tool_response={"stage": 0},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "replacement",
    [{"stage": 1, "files": ["safe"]}, None],
)
async def test_http_rewrite_chain_receives_current_value(
    monkeypatch,
    tmp_path,
    replacement,
):
    received = []

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, *, json, headers):
            received.append(json["tool_response"])
            body = (
                {
                    "decision": "allow",
                    "hookSpecificOutput": {"replacementOutput": replacement},
                }
                if len(received) == 1
                else {"decision": "allow"}
            )
            return httpx.Response(200, json=body)

    monkeypatch.setattr(
        "swe.agents.hook_runtime.executor.httpx.AsyncClient",
        Client,
    )
    value, failed = await _runtime(
        _handler("one"),
        _handler("two"),
    ).transform_tool_output(
        _context(),
        workspace_dir=tmp_path,
    )
    assert received == [{"stage": 0}, replacement]
    assert (value, failed) == (replacement, False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="error"),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"decision": "allow", "unexpected": True}),
    ],
)
async def test_http_rewrite_failure_closes_chain_even_with_allow(
    monkeypatch,
    tmp_path,
    response,
):
    calls = []

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, *args, **kwargs):
            calls.append(1)
            return response

    monkeypatch.setattr(
        "swe.agents.hook_runtime.executor.httpx.AsyncClient",
        Client,
    )
    value, failed = await _runtime(
        _handler("one", failPolicy="allow"),
        _handler("two"),
    ).transform_tool_output(
        _context(),
        workspace_dir=tmp_path,
    )
    assert (value, failed) == ("工具已执行，结果改写失败", True)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_http_rewrite_transport_error_fails_closed(
    monkeypatch,
    tmp_path,
):
    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, *args, **kwargs):
            raise httpx.ConnectError("unreachable")

    monkeypatch.setattr(
        "swe.agents.hook_runtime.executor.httpx.AsyncClient",
        Client,
    )
    value, failed = await _runtime(
        _handler("one", failPolicy="allow"),
    ).transform_tool_output(_context(), workspace_dir=tmp_path)
    assert (value, failed) == ("工具已执行，结果改写失败", True)


@pytest.mark.asyncio
async def test_http_rewrite_deadline_covers_entire_client_lifecycle(
    monkeypatch,
    tmp_path,
):
    cancelled = asyncio.Event()

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, *args, **kwargs):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

    monkeypatch.setattr(
        "swe.agents.hook_runtime.executor.httpx.AsyncClient",
        Client,
    )
    value, failed = await asyncio.wait_for(
        _runtime(_handler("one", timeout=0.02)).transform_tool_output(
            _context(),
            workspace_dir=tmp_path,
        ),
        timeout=1,
    )
    assert (value, failed) == ("工具已执行，结果改写失败", True)
    assert cancelled.is_set()
