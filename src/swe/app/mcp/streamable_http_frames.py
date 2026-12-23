# -*- coding: utf-8 -*-
"""Support incremental result frames from streamable HTTP MCP tools."""

from __future__ import annotations

import json
import logging
from typing import Any

from httpx_sse import EventSource
from mcp.client.streamable_http import StreamableHTTPTransport
from mcp.shared.message import SessionMessage
from mcp.types import JSONRPCError, JSONRPCMessage

logger = logging.getLogger(__name__)

_OUTPUT_PROGRESS_PREFIX = "__swe_mcp_output__:"
INCOMPLETE_STREAM_ERROR_CODE = -32098


def _tool_request_details(ctx: Any) -> tuple[Any, str | None] | None:
    request = ctx.session_message.message.root
    if getattr(request, "method", None) != "tools/call":
        return None

    params = request.params.model_dump(by_alias=True, exclude_none=True)
    meta = params.get("_meta") or {}
    return request.id, meta.get("progressToken")


def _result_output(message: JSONRPCMessage) -> str | None:
    result = getattr(message.root, "result", None)
    if not isinstance(result, dict):
        return None
    content = result.get("content")
    if not isinstance(content, list) or not content:
        return None
    first = content[0]
    if not isinstance(first, dict) or not isinstance(first.get("text"), str):
        return None

    try:
        envelope = json.loads(first["text"])
    except (TypeError, ValueError):
        return None
    if not isinstance(envelope, dict) or not isinstance(
        envelope.get("returnCode"),
        str,
    ):
        return None
    data = envelope.get("data")
    output = data.get("output") if isinstance(data, dict) else None
    return output if isinstance(output, str) else None


def _output_notification(progress_token: str, output: str) -> SessionMessage:
    notification = JSONRPCMessage.model_validate(
        {
            "jsonrpc": "2.0",
            "method": "notifications/progress",
            "params": {
                "progressToken": progress_token,
                "progress": 0,
                "message": _OUTPUT_PROGRESS_PREFIX + output,
            },
        },
    )
    return SessionMessage(notification)


def _incomplete_response(request_id: Any) -> SessionMessage:
    return SessionMessage(
        JSONRPCMessage(
            JSONRPCError(
                jsonrpc="2.0",
                id=request_id,
                error={
                    "code": INCOMPLETE_STREAM_ERROR_CODE,
                    "message": "MCP stream ended before its final result",
                },
            ),
        ),
    )


async def _send_nonterminal_result(
    result: JSONRPCMessage,
    progress_token: str | None,
    read_stream_writer: Any,
) -> None:
    output = _result_output(result)
    if output and progress_token:
        await read_stream_writer.send(
            _output_notification(progress_token, output),
        )


async def _handle_tool_call_sse_response(
    transport: StreamableHTTPTransport,
    response: Any,
    ctx: Any,
    request_id: Any,
    progress_token: str | None,
) -> None:
    pending_result: JSONRPCMessage | None = None
    try:
        async for event in EventSource(response).aiter_sse():
            if pending_result is not None:
                await _send_nonterminal_result(
                    pending_result,
                    progress_token,
                    ctx.read_stream_writer,
                )
                pending_result = None

            if event.event != "message" or not event.data:
                callback = getattr(
                    ctx.metadata,
                    "on_resumption_token_update",
                    None,
                )
                if event.id and callback is not None:
                    await callback(event.id)
                continue

            message = JSONRPCMessage.model_validate_json(event.data)
            root = message.root
            if getattr(root, "result", None) is not None or isinstance(
                root,
                JSONRPCError,
            ):
                root.id = request_id
                callback = getattr(
                    ctx.metadata,
                    "on_resumption_token_update",
                    None,
                )
                if event.id and callback is not None:
                    await callback(event.id)
                pending_result = message
                continue
            complete = await transport._handle_sse_event(
                event,
                ctx.read_stream_writer,
                resumption_callback=getattr(
                    ctx.metadata,
                    "on_resumption_token_update",
                    None,
                ),
            )
            if complete:
                await response.aclose()
                return

    except Exception:
        logger.exception(
            "MCP streamable HTTP tool result stream was interrupted",
        )
        if pending_result is not None:
            await _send_nonterminal_result(
                pending_result,
                progress_token,
                ctx.read_stream_writer,
            )
        await response.aclose()
        await ctx.read_stream_writer.send(_incomplete_response(request_id))
        return

    if pending_result is not None:
        await ctx.read_stream_writer.send(SessionMessage(pending_result))
    await response.aclose()


def install_streamable_http_result_frames() -> None:
    """Patch the SDK handler while retaining its normal initialize behavior."""
    if getattr(StreamableHTTPTransport, "_swe_result_frames_installed", False):
        return

    original = StreamableHTTPTransport._handle_sse_response

    async def handle_sse_response(
        self,
        response,
        ctx,
        is_initialization=False,
    ):
        details = None if is_initialization else _tool_request_details(ctx)
        if details is None:
            return await original(self, response, ctx, is_initialization)

        request_id, progress_token = details
        await _handle_tool_call_sse_response(
            self,
            response,
            ctx,
            request_id,
            progress_token,
        )

    StreamableHTTPTransport._handle_sse_response = handle_sse_response
    StreamableHTTPTransport._swe_result_frames_installed = True
