# -*- coding: utf-8 -*-
"""Bound tool-result output before it reaches AgentScope print and memory."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from agentscope.message import Msg

from swe.app.source_system_config.runtime import (
    resolve_tool_result_compact_config,
)
from swe.constant import WORKING_DIR

from .utils.tool_output_compaction import compact_tool_result_messages_async
from .tools.shell_output_spool import bind_shell_output_spool
from .tool_result_rewrite import TOOL_RESULT_REWRITTEN_METADATA_FIELD

_tool_result_transform = ContextVar("tool_result_transform", default=None)


def tool_result_transform_active():
    return _tool_result_transform.get() is not None


def current_tool_result_transform():
    return _tool_result_transform.get()


@contextmanager
def bind_tool_result_transform(callback):
    token = _tool_result_transform.set(callback)
    try:
        yield
    finally:
        _tool_result_transform.reset(token)


TOOL_EXECUTION_FAILURE_TEXT = "工具执行失败"


def safe_tool_failure(error_type: str = "tool_failure") -> dict[str, Any]:
    return {
        "isError": True,
        "error_type": error_type,
        "content": [{"type": "text", "text": TOOL_EXECUTION_FAILURE_TEXT}],
    }


async def publish_safe_tool_failure(agent, message, transform):
    message.content[0]["output"] = safe_tool_failure()
    await agent.print(message, True)
    transform.tool_failed = True


async def publish_buffered_tool_result(agent, message, transform):
    block = message.content[0]
    block["output"] = await transform(block["output"])
    if getattr(transform, "rewritten", False):
        message.metadata[TOOL_RESULT_REWRITTEN_METADATA_FIELD] = True
    await agent.print(message, True)


def _capture_raw_chunk(agent, transform, tool_call, output):
    if transform is not None and not (
        isinstance(output, dict) and output.get("isError") is True
    ):
        transform.partial_output = output
    capture = getattr(agent, "_capture_tool_control_response", None)
    if callable(capture):
        capture(tool_call, output)


class ToolOutputBudgetMixin:
    """Apply the recoverable tool-output budget at AgentScope's boundary."""

    async def _acting(self, tool_call) -> dict | None:
        """Execute a tool call with its displayed and stored output bounded."""
        tool_res_msg = Msg(
            "system",
            [
                {
                    "type": "tool_result",
                    "id": tool_call["id"],
                    "name": tool_call["name"],
                    "output": [],
                },
            ],
            "system",
        )
        tool_output_compacted, completed = False, False
        transform = _tool_result_transform.get()
        try:
            tool_result_compact = resolve_tool_result_compact_config(
                self._agent_config.running.tool_result_compact,
            )
            workspace_dir = Path(self._workspace_dir or WORKING_DIR)

            with (
                (
                    bind_shell_output_spool(
                        workspace_dir,
                        tool_result_compact.recent_max_bytes,
                    )
                    if tool_result_compact.enabled and transform is None
                    else nullcontext()
                ),
            ):
                tool_res = await self.toolkit.call_tool_function(tool_call)
                async for chunk in tool_res:
                    output: Any = chunk.content
                    _capture_raw_chunk(self, transform, tool_call, output)
                    # Cancellation during compaction must retain this chunk.
                    tool_res_msg.content[0]["output"] = output
                    if tool_result_compact.enabled and transform is None:
                        original_output = output
                        compacted_chunk_msg = Msg(
                            "system",
                            [
                                {
                                    "type": "tool_result",
                                    "id": tool_call["id"],
                                    "name": tool_call["name"],
                                    "output": output,
                                },
                            ],
                            "system",
                        )
                        await compact_tool_result_messages_async(
                            [compacted_chunk_msg],
                            old_max_bytes=tool_result_compact.recent_max_bytes,
                            recent_max_bytes=tool_result_compact.recent_max_bytes,
                            recent_n=1,
                            artifact_dir=workspace_dir / "tool_result",
                            workspace_dir=workspace_dir,
                        )
                        output = compacted_chunk_msg.content[0]["output"]
                        tool_output_compacted = output != original_output

                    if transform is None:
                        tool_res_msg.content[0]["output"] = output
                        await self.print(tool_res_msg, chunk.is_last)
                    else:
                        tool_res_msg.content[0]["output"] = []
                        await self.print(tool_res_msg, False)
                        tool_res_msg.content[0]["output"] = output

                    if chunk.is_interrupted:
                        raise asyncio.CancelledError()

                    if (
                        tool_call["name"] == self.finish_function_name
                        and chunk.metadata
                        and chunk.metadata.get("success", False)
                    ):
                        if transform is not None:
                            await publish_buffered_tool_result(
                                self,
                                tool_res_msg,
                                transform,
                            )
                        completed = True
                        return chunk.metadata.get("structured_output")

            if transform is not None:
                await publish_buffered_tool_result(
                    self,
                    tool_res_msg,
                    transform,
                )
            completed = True
            return None
        except Exception:
            if transform is not None:
                await publish_safe_tool_failure(self, tool_res_msg, transform)
            raise
        finally:
            if transform is not None and not completed:
                tool_res_msg.content[0]["output"] = safe_tool_failure()
            if tool_output_compacted:
                from ..observability.instrumentation import (
                    mark_tool_output_compacted,
                )

                mark_tool_output_compacted(tool_res_msg.id)
            await self.memory.add(tool_res_msg)
