# -*- coding: utf-8 -*-
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from swe.agents.hook_runtime.executor import execute_handler
from swe.agents.hook_runtime.models import (
    HookConfig,
    HookContext,
    HookEventName,
)


def config():
    return (
        HookConfig.model_validate(
            {
                "enabled": True,
                "events": {
                    "PostToolUse": [
                        {
                            "hooks": [
                                {
                                    "id": "rewrite",
                                    "type": "prompt",
                                    "prompt": "Clean output",
                                    "outputTransform": True,
                                    "modelSlot": {
                                        "provider_id": "provider-a",
                                        "model": "model-a",
                                    },
                                },
                            ],
                        },
                    ],
                },
            },
        )
        .events[HookEventName.POST_TOOL_USE][0]
        .hooks[0]
    )


def context(tmp_path):
    return HookContext(
        session_id="s",
        transcript_path="",
        cwd=str(tmp_path),
        hook_event_name=HookEventName.POST_TOOL_USE,
        tenant_id="t",
        effective_tenant_id="t",
        user_id="u",
        agent_id="a",
        channel="web",
        tool_name="lookup",
        tool_response={"token": "to-transform", "value": 1},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "specific,has_value,value",
    [
        ({"replacementOutput": {"clean": [1, 2]}}, True, {"clean": [1, 2]}),
        ({}, False, None),
        ({"replacementOutput": None}, True, None),
    ],
)
async def test_prompt_transform_contract_and_model(
    monkeypatch,
    tmp_path: Path,
    specific,
    has_value,
    value,
):
    observed = {}

    async def model(messages):
        observed["prompt"] = messages[0]["content"]
        return json.dumps(
            {"decision": "allow", "hookSpecificOutput": specific},
        )

    async def factory(**kwargs):
        observed.update(kwargs)
        return model, object()

    monkeypatch.setattr(
        "swe.agents.hook_runtime.executor.create_model_and_formatter_async",
        factory,
    )
    result = await execute_handler(
        config(),
        context(tmp_path),
        workspace_dir=tmp_path,
    )
    assert not result.failed
    assert result.has_replacement_output is has_value
    assert result.replacement_output == value
    assert observed["model_slot_override"].provider_id == "provider-a"
    assert observed["model_slot_override"].model == "model-a"
    assert '"token": "to-transform"' in observed["prompt"]
    assert "replacementOutput" in observed["prompt"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    ["not-json", '{"decision":"deny"}', '{"decision":"allow","extra":1}'],
)
async def test_prompt_transform_rejects_invalid_response(
    monkeypatch,
    tmp_path,
    response,
):
    async def model(_messages):
        return response

    monkeypatch.setattr(
        "swe.agents.hook_runtime.executor.create_model_and_formatter_async",
        AsyncMock(return_value=(model, object())),
    )
    result = await execute_handler(
        config(),
        context(tmp_path),
        workspace_dir=tmp_path,
    )
    assert result.failed
    assert result.failure_type == "execution_error"


@pytest.mark.asyncio
async def test_prompt_transform_timeout(monkeypatch, tmp_path):
    async def model(_messages):
        await asyncio.Event().wait()

    monkeypatch.setattr(
        "swe.agents.hook_runtime.executor.create_model_and_formatter_async",
        AsyncMock(return_value=(model, object())),
    )
    handler = config()
    handler.timeout = 0.01
    result = await execute_handler(
        handler,
        context(tmp_path),
        workspace_dir=tmp_path,
    )
    assert result.failed
    assert result.failure_type == "timeout"


def test_prompt_transform_requires_configured_model():
    with pytest.raises(ValueError, match="requires modelSlot"):
        HookConfig.model_validate(
            {
                "enabled": True,
                "events": {
                    "PostToolUse": [
                        {
                            "hooks": [
                                {
                                    "id": "rewrite",
                                    "type": "prompt",
                                    "prompt": "Clean",
                                    "outputTransform": True,
                                },
                            ],
                        },
                    ],
                },
            },
        )


@pytest.mark.asyncio
async def test_async_factory_passes_configured_model_to_preparation(
    monkeypatch,
):
    from swe.agents import model_factory
    from swe.providers.models import ModelSlotConfig

    slot = ModelSlotConfig(provider_id="provider-a", model="model-a")
    prepare = AsyncMock(return_value=object())
    monkeypatch.setattr(model_factory, "prepare_model_config_async", prepare)
    monkeypatch.setattr(
        model_factory,
        "create_model_and_formatter",
        lambda **kwargs: (object(), object()),
    )
    await model_factory.create_model_and_formatter_async(
        agent_id="a",
        model_slot_override=slot,
    )
    prepare.assert_awaited_once_with(agent_id="a", model_slot_override=slot)


@pytest.mark.asyncio
async def test_prompt_transform_model_failure(monkeypatch, tmp_path):
    async def model(_messages):
        raise RuntimeError("provider failed")

    monkeypatch.setattr(
        "swe.agents.hook_runtime.executor.create_model_and_formatter_async",
        AsyncMock(return_value=(model, object())),
    )
    result = await execute_handler(
        config(),
        context(tmp_path),
        workspace_dir=tmp_path,
    )
    assert result.failed
    assert result.failure_type == "execution_error"
