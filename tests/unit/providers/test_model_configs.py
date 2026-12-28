# -*- coding: utf-8 -*-
"""Tests for per-model Provider runtime configuration."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from swe.app.runner.chat_thinking_settings import (
    default_chat_thinking_settings,
)
from swe.providers.openai_provider import OpenAIProvider
from swe.providers.provider import ModelRuntimeConfig


def _provider() -> OpenAIProvider:
    return OpenAIProvider(
        id="openai",
        name="OpenAI",
        base_url="https://api.example.test/v1",
        api_key="sk-test",
        models=[],
    )


def test_model_runtime_config_validates_and_deduplicates_efforts() -> None:
    config = ModelRuntimeConfig(
        temperature=0.7,
        top_p=0.9,
        top_k=20,
        max_input_length=128_000,
        max_output_length=8_192,
        supports_enable_thinking=True,
        supported_reasoning_efforts=["high", "low", "high"],
        enable_thinking=True,
        reasoning_effort="high",
    )

    assert config.supported_reasoning_efforts == ["high", "low"]
    assert config.reasoning_effort == "high"


@pytest.mark.parametrize(
    "payload",
    [
        {"temperature": -0.1},
        {"top_p": 1.1},
        {"top_k": -1},
        {"max_input_length": 0},
        {"max_output_length": 0},
        {"supported_reasoning_efforts": ["unsupported"]},
        {
            "supported_reasoning_efforts": ["low"],
            "reasoning_effort": "high",
        },
    ],
)
def test_model_runtime_config_rejects_invalid_values(payload: dict) -> None:
    with pytest.raises(ValidationError):
        ModelRuntimeConfig(**payload)


def test_provider_updates_one_model_config_without_legacy_generate_kwargs() -> (
    None
):
    provider = _provider()

    updated = provider.update_model_config(
        "gpt-5",
        {"temperature": 0.2, "max_output_length": 4_096},
    )

    assert updated.temperature == 0.2
    assert updated.max_output_length == 4_096
    assert provider.model_configs["gpt-5"] == updated
    assert "generate_kwargs" not in provider.model_dump()


def test_provider_disabling_thinking_preserves_reasoning_effort() -> None:
    provider = _provider()
    provider.update_model_config(
        "gpt-5",
        {
            "supports_enable_thinking": True,
            "supported_reasoning_efforts": ["low", "high"],
            "enable_thinking": True,
            "reasoning_effort": "high",
        },
    )

    updated = provider.update_model_config(
        "gpt-5",
        {"enable_thinking": False},
    )

    assert updated.enable_thinking is False
    assert updated.default_enable_thinking is False
    assert updated.reasoning_effort == "high"


def test_model_default_effort_takes_precedence_and_can_be_cleared() -> None:
    provider = _provider()
    provider.model_configs["gpt-5"] = ModelRuntimeConfig(
        supported_reasoning_efforts=["low", "high"],
        reasoning_effort="low",
    )

    for updates, expected in (
        ({"temperature": 0.2}, "low"),
        ({"default_reasoning_effort": "high"}, "high"),
        ({"default_reasoning_effort": None}, None),
    ):
        updated = provider.update_model_config("gpt-5", updates)
        restored = ModelRuntimeConfig.model_validate_json(
            updated.model_dump_json(),
        )
        expected_args: dict[str, Any] = {"temperature": 0.2}
        if expected is not None:
            expected_args["extra_body"] = {
                "chat_template_kwargs": {"reasoning_effort": expected},
            }
        assert provider.build_generation_kwargs(restored) == expected_args
        chat = default_chat_thinking_settings(restored)
        assert (
            provider.build_chat_generation_kwargs(
                restored,
                thinking_settings=chat,
            )
            == expected_args
        )


@pytest.mark.parametrize(
    ("updates", "expected"),
    [
        ({"reasoning_effort": "low"}, "low"),
        ({"supported_reasoning_efforts": ["low"]}, None),
    ],
)
def test_updates_resolve_conflicting_defaults(
    updates: dict,
    expected: str | None,
):
    provider = _provider()
    provider.model_configs["gpt-5"] = ModelRuntimeConfig(
        supported_reasoning_efforts=["low", "high"],
        default_reasoning_effort="high",
        reasoning_effort="low",
    )

    updated = provider.update_model_config("gpt-5", updates)

    assert updated.effective_reasoning_effort == expected


@pytest.mark.parametrize(
    ("default", "expected"),
    [
        (None, {"reasoning_effort": "high"}),
        (True, {"enable_thinking": True, "reasoning_effort": "high"}),
        (False, {"enable_thinking": False}),
    ],
)
def test_default_thinking_applies_without_toggle_capability(
    default: bool | None,
    expected: dict,
) -> None:
    config = ModelRuntimeConfig(
        default_enable_thinking=default,
        supported_reasoning_efforts=["high"],
        default_reasoning_effort="high",
    )

    assert _provider().build_generation_kwargs(config) == {
        "extra_body": {"chat_template_kwargs": expected},
    }


@pytest.mark.parametrize("original_support", [False, True])
def test_toggle_capability_change_preserves_legacy_default(
    original_support: bool,
) -> None:
    provider = _provider()
    provider.model_configs["gpt-5"] = ModelRuntimeConfig.model_validate(
        {
            "supports_enable_thinking": original_support,
            "enable_thinking": True,
        },
    )
    updated = provider.update_model_config(
        "gpt-5",
        {"supports_enable_thinking": not original_support},
    )
    restored = ModelRuntimeConfig.model_validate(updated.model_dump())

    assert restored.default_enable_thinking is (
        True if original_support else None
    )


def test_supported_effort_changes_clear_default_and_chat_overrides() -> None:
    provider = _provider()
    provider.update_model_config(
        "gpt-5",
        {
            "supported_reasoning_efforts": ["low", "high"],
            "default_reasoning_effort": "high",
            "reasoning_effort": "high",
        },
    )

    updated = provider.update_model_config(
        "gpt-5",
        {"supported_reasoning_efforts": ["low"]},
    )

    assert updated.default_reasoning_effort is None
    assert updated.reasoning_effort is None


def test_provider_deleting_model_config_removes_only_target() -> None:
    provider = _provider()
    provider.update_model_config("gpt-5", {"temperature": 0.2})
    provider.update_model_config("gpt-5-mini", {"temperature": 0.7})

    provider.delete_model_config("gpt-5")

    assert "gpt-5" not in provider.model_configs
    assert provider.model_configs["gpt-5-mini"].temperature == 0.7


def test_chat_model_instance_uses_only_explicit_generation_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _provider()
    created: list[dict] = []

    class FakeChatModel:
        def __init__(self, **kwargs) -> None:
            created.append(kwargs)

    monkeypatch.setattr(
        "swe.providers.openai_chat_model_compat.OpenAIChatModelCompat",
        FakeChatModel,
    )

    provider.get_chat_model_instance(
        "gpt-5",
        generation_kwargs={"temperature": 0.2, "max_tokens": 4_096},
    )

    assert created[0]["generate_kwargs"] == {
        "temperature": 0.2,
        "max_tokens": 4_096,
    }


def test_openai_adapter_forwards_resolved_model_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[dict] = []

    class FakeChatModel:
        def __init__(self, **kwargs) -> None:
            created.append(kwargs)

    monkeypatch.setattr(
        "swe.providers.openai_chat_model_compat.OpenAIChatModelCompat",
        FakeChatModel,
    )
    provider = OpenAIProvider(
        id="provider",
        name="Provider",
        base_url="https://api.example.test/v1",
        api_key="test-key",
    )
    config = ModelRuntimeConfig(
        temperature=0.2,
        top_p=0.8,
        top_k=20,
        max_output_length=4_096,
        supports_enable_thinking=True,
        supported_reasoning_efforts=["high"],
        enable_thinking=True,
        reasoning_effort="high",
    )

    provider.get_chat_model_instance(
        "configured-model",
        generation_kwargs=provider.build_generation_kwargs(
            config,
            model_id="qwen-configured-model",
        ),
    )

    assert created[0]["generate_kwargs"] == {
        "temperature": 0.2,
        "top_p": 0.8,
        "top_k": 20,
        "max_tokens": 4_096,
        "extra_body": {
            "chat_template_kwargs": {
                "enable_thinking": True,
                "reasoning_effort": "high",
            },
        },
    }


def test_provider_maps_model_config_to_request_arguments() -> None:
    provider = _provider()
    config = ModelRuntimeConfig(
        temperature=0.2,
        top_p=0.8,
        top_k=20,
        max_input_length=128_000,
        max_output_length=4_096,
        supports_enable_thinking=True,
        supported_reasoning_efforts=["high"],
        enable_thinking=True,
        reasoning_effort="high",
    )

    assert provider.build_generation_kwargs(
        config,
        model_id="qwen-test",
    ) == {
        "temperature": 0.2,
        "top_p": 0.8,
        "top_k": 20,
        "max_tokens": 4_096,
        "extra_body": {
            "chat_template_kwargs": {
                "enable_thinking": True,
                "reasoning_effort": "high",
            },
        },
    }


def test_reasoning_effort_is_independent_of_thinking_switch_capability() -> (
    None
):
    provider = _provider()
    config = ModelRuntimeConfig(
        supported_reasoning_efforts=["low"],
        reasoning_effort="low",
    )

    assert (
        provider.build_generation_kwargs(
            config,
            model_id="qwen-test",
        )[
            "extra_body"
        ]["chat_template_kwargs"]["reasoning_effort"]
        == "low"
    )


@pytest.mark.parametrize(
    ("model_id", "expected"),
    [
        (
            "deepseek-flash",
            {
                "max_tokens": 4_096,
                "extra_body": {
                    "chat_template_kwargs": {
                        "enable_thinking": True,
                        "reasoning_effort": "high",
                    },
                },
            },
        ),
        (
            "MiniMax-M3",
            {
                "max_tokens": 4_096,
                "extra_body": {
                    "chat_template_kwargs": {
                        "enable_thinking": True,
                        "reasoning_effort": "high",
                    },
                },
            },
        ),
        (
            "qwen3.8-max",
            {
                "max_tokens": 4_096,
                "extra_body": {
                    "chat_template_kwargs": {
                        "enable_thinking": True,
                        "reasoning_effort": "high",
                    },
                },
            },
        ),
        (
            "custom-reasoning-model",
            {
                "max_tokens": 4_096,
                "extra_body": {
                    "chat_template_kwargs": {
                        "enable_thinking": True,
                        "reasoning_effort": "high",
                    },
                },
            },
        ),
    ],
)
def test_openai_provider_uses_chat_template_kwargs_for_all_model_ids(
    model_id: str,
    expected: dict,
) -> None:
    """All model IDs share the uniform chat-template request shape."""
    provider = _provider()
    config = ModelRuntimeConfig(
        max_output_length=4_096,
        supports_enable_thinking=True,
        supported_reasoning_efforts=["high"],
        enable_thinking=True,
        reasoning_effort="high",
    )

    assert (
        provider.build_generation_kwargs(config, model_id=model_id) == expected
    )


@pytest.mark.parametrize(
    ("model_id", "expected"),
    [
        (
            "deepseek-flash",
            {
                "extra_body": {
                    "chat_template_kwargs": {
                        "enable_thinking": False,
                    },
                },
            },
        ),
        (
            "minimax-m3",
            {
                "extra_body": {
                    "chat_template_kwargs": {
                        "enable_thinking": False,
                    },
                },
            },
        ),
        (
            "QWEN3.8-MAX",
            {
                "extra_body": {
                    "chat_template_kwargs": {
                        "enable_thinking": False,
                    },
                },
            },
        ),
    ],
)
def test_openai_provider_suppresses_effort_when_thinking_is_disabled(
    model_id: str,
    expected: dict,
) -> None:
    provider = _provider()
    config = ModelRuntimeConfig(
        supports_enable_thinking=True,
        supported_reasoning_efforts=["high"],
        enable_thinking=False,
        reasoning_effort="high",
    )

    assert (
        provider.build_generation_kwargs(config, model_id=model_id) == expected
    )


def test_deepseek_reasoning_only_model_uses_chat_template_kwargs() -> None:
    provider = _provider()
    config = ModelRuntimeConfig(
        supported_reasoning_efforts=["low"],
        reasoning_effort="low",
    )

    assert provider.build_generation_kwargs(
        config,
        model_id="deepseek-reasoning",
    ) == {"extra_body": {"chat_template_kwargs": {"reasoning_effort": "low"}}}


def test_qwen_reasoning_only_model_uses_chat_template_kwargs() -> None:
    provider = _provider()
    config = ModelRuntimeConfig(
        supported_reasoning_efforts=["low"],
        reasoning_effort="low",
    )

    assert provider.build_generation_kwargs(
        config,
        model_id="qwen-reasoning",
    ) == {"extra_body": {"chat_template_kwargs": {"reasoning_effort": "low"}}}


def test_minimax_uses_configured_effort_in_chat_template_kwargs() -> None:
    provider = _provider()
    config = ModelRuntimeConfig(
        supported_reasoning_efforts=["high"],
        reasoning_effort="high",
    )

    assert provider.build_generation_kwargs(
        config,
        model_id="minimax-m3",
    ) == {
        "extra_body": {"chat_template_kwargs": {"reasoning_effort": "high"}},
    }
