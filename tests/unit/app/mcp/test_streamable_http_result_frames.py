# -*- coding: utf-8 -*-
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from mcp.shared.message import SessionMessage
from mcp.types import JSONRPCMessage

from swe.app.mcp import streamable_http_frames
from swe.app.mcp.streamable_http_frames import (
    INCOMPLETE_STREAM_ERROR_CODE,
    _OUTPUT_PROGRESS_PREFIX,
    _handle_tool_call_sse_response,
)


def _result_event(request_id: int, output: str) -> str:
    envelope = json.dumps(
        {"returnCode": "SUC0000", "data": {"output": output}},
    )
    message = {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {"content": [{"type": "text", "text": envelope}]},
    }
    return f"event: message\ndata: {json.dumps(message)}\n\n"


def _request_context():
    request = JSONRPCMessage.model_validate(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": "demo",
                "arguments": {},
                "_meta": {"progressToken": "scope@request"},
            },
        },
    )
    return SimpleNamespace(
        session_message=SessionMessage(request),
        read_stream_writer=_MessageWriter(),
        metadata=None,
    )


class _MessageWriter:
    def __init__(self):
        self.messages = []

    async def send(self, message):
        self.messages.append(message)


class _Transport:
    async def _handle_sse_event(self, event, writer, **_kwargs):
        await writer.send(
            SessionMessage(JSONRPCMessage.model_validate_json(event.data)),
        )
        return False


@pytest.mark.asyncio
async def test_interleaved_keepalive_releases_prior_result_as_output_delta():
    context = _request_context()
    keepalive = {
        "jsonrpc": "2.0",
        "method": "notifications/progress",
        "params": {
            "progressToken": "scope@request",
            "progress": 1,
            "message": "still working",
        },
    }
    body = (
        _result_event(9, "first")
        + f"event: message\ndata: {json.dumps(keepalive)}\n\n"
        + _result_event(9, "complete")
    ).encode()
    response = httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=body,
    )

    await _handle_tool_call_sse_response(
        _Transport(),
        response,
        context,
        9,
        "scope@request",
    )

    messages = context.read_stream_writer.messages
    assert len(messages) == 5
    synthetic = messages[1].message.root
    assert synthetic.params["message"] == _OUTPUT_PROGRESS_PREFIX + "first"
    assert messages[2].message.root.params["message"] == "still working"
    assert messages[4].message.root.result["content"][0]["text"] == json.dumps(
        {"returnCode": "SUC0000", "data": {"output": "complete"}},
    )


@pytest.mark.asyncio
async def test_single_result_is_returned_without_live_delta():
    context = _request_context()
    response = httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=_result_event(9, "complete").encode(),
    )

    await _handle_tool_call_sse_response(
        _Transport(),
        response,
        context,
        9,
        "scope@request",
    )

    assert len(context.read_stream_writer.messages) == 2
    assert (
        context.read_stream_writer.messages[1].message.root.result is not None
    )


@pytest.mark.asyncio
async def test_empty_stream_returns_incomplete_error():
    context = _request_context()
    response = httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=b"",
    )

    await _handle_tool_call_sse_response(
        _Transport(),
        response,
        context,
        9,
        "scope@request",
    )

    assert len(context.read_stream_writer.messages) == 1
    assert (
        context.read_stream_writer.messages[0].message.root.error.code
        == INCOMPLETE_STREAM_ERROR_CODE
    )


@pytest.mark.asyncio
async def test_empty_data_keepalive_flushes_buffered_output_delta():
    context = _request_context()
    body = (
        _result_event(9, "visible before keepalive")
        + "event: message\n\n"
        + _result_event(9, "complete")
    ).encode()
    response = httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=body,
    )

    await _handle_tool_call_sse_response(
        _Transport(),
        response,
        context,
        9,
        "scope@request",
    )

    messages = context.read_stream_writer.messages
    assert len(messages) == 4
    assert messages[1].message.root.params["message"] == (
        _OUTPUT_PROGRESS_PREFIX + "visible before keepalive"
    )
    assert messages[3].message.root.result is not None


class _InterruptedResponse:
    async def aclose(self):
        return None


@pytest.mark.asyncio
async def test_interrupted_result_stream_emits_partial_output_and_error(
    monkeypatch,
):
    context = _request_context()

    class _InterruptedEventSource:
        async def aiter_sse(self):
            for output in ("already visible", "last partial"):
                event = _result_event(9, output)
                yield SimpleNamespace(
                    event="message",
                    data=event.split("data: ", 1)[1].split("\n", 1)[0],
                    id=None,
                )
            raise httpx.ReadError("connection lost")

    monkeypatch.setattr(
        streamable_http_frames,
        "EventSource",
        lambda _response: _InterruptedEventSource(),
    )

    await _handle_tool_call_sse_response(
        _Transport(),
        _InterruptedResponse(),
        context,
        9,
        "scope@request",
    )

    messages = context.read_stream_writer.messages
    assert len(messages) == 5
    assert [
        message.message.root.params["message"]
        for message in messages
        if getattr(message.message.root, "params", {})
        .get("message", "")
        .startswith(
            _OUTPUT_PROGRESS_PREFIX,
        )
    ] == [
        _OUTPUT_PROGRESS_PREFIX + "already visible",
        _OUTPUT_PROGRESS_PREFIX + "last partial",
    ]
    assert messages[4].message.root.error.code == INCOMPLETE_STREAM_ERROR_CODE
