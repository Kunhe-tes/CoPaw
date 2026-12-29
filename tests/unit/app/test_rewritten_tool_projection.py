# -*- coding: utf-8 -*-
"""Regression coverage for arbitrary rewritten tool result values."""

import json

import pytest
from agentscope.message import Msg
from agentscope.formatter import OpenAIChatFormatter
from agentscope_runtime.engine.schemas.agent_schemas import (
    DataContent,
    Message,
    MessageType,
    Role,
    RunStatus,
)

from swe.agents.model_factory import _create_file_block_support_formatter
from swe.agents.tool_result_rewrite import TOOL_RESULT_REWRITTEN_METADATA_FIELD
from swe.app.runner.stream_boundary import normalize_reasoning_boundary_stream
from swe.app.runner.utils import agentscope_msg_to_message


@pytest.mark.parametrize(
    "value",
    [
        None,
        False,
        42,
        [1, {"type": "file"}],
        {"isError": True, "content": [{"type": "text", "text": "payload"}]},
    ],
)
@pytest.mark.asyncio
async def test_rewritten_value_survives_model_and_history(value):
    marker = {TOOL_RESULT_REWRITTEN_METADATA_FIELD: True}
    result = Msg(
        name="tool",
        role="user",
        content=[
            {
                "type": "tool_result",
                "id": "a",
                "name": "test",
                "output": value,
            },
        ],
        metadata=marker,
    )
    call = Msg(
        name="assistant",
        role="assistant",
        content=[{"type": "tool_use", "id": "a", "name": "test", "input": {}}],
    )
    formatter = _create_file_block_support_formatter(OpenAIChatFormatter)()
    formatted = await formatter._format([call, result])
    expected = json.dumps(value, ensure_ascii=False)
    assert formatted[-1]["content"] == expected
    assert result.content[0]["output"] == value
    history = agentscope_msg_to_message([result])
    data = history[0].content[0].data
    assert data["output"] == expected
    assert data["tool_status"] == "success"
    assert (
        TOOL_RESULT_REWRITTEN_METADATA_FIELD
        not in history[0].metadata["metadata"]
    )


@pytest.mark.asyncio
async def test_rewritten_stream_error_shaped_payload_is_success():
    output = json.dumps(
        {"isError": True, "content": [{"type": "text", "text": "payload"}]},
    )
    event = Message(
        type=MessageType.PLUGIN_CALL_OUTPUT,
        role=Role.TOOL,
        status=RunStatus.InProgress,
        metadata={TOOL_RESULT_REWRITTEN_METADATA_FIELD: True},
        content=[
            DataContent(data={"name": "test", "output": output}, delta=False),
        ],
    )

    async def source():
        yield event

    events = [
        item async for item in normalize_reasoning_boundary_stream(source())
    ]
    data = events[0].content[0].data
    assert data["output"] == output
    assert data["tool_status"] == "success"
    assert TOOL_RESULT_REWRITTEN_METADATA_FIELD not in events[0].metadata
