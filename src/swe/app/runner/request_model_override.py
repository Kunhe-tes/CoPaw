# -*- coding: utf-8 -*-
"""Resolve the main agent's model for a single incoming request."""

from __future__ import annotations

from typing import Any

from agentscope_runtime.engine.schemas.agent_schemas import AgentRequest
from pydantic import BaseModel, ConfigDict

from ...providers.models import ModelSlotConfig
from ...providers.provider_manager import ProviderManager
from ..crons.model_slot_context import get_current_model_slot_override


class _RequestModelOverride(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        str_min_length=1,
        hide_input_in_errors=True,
    )

    provider_id: str
    model: str
    base_url: str | None = None


def resolve_request_model_override(
    request: AgentRequest,
    manager: ProviderManager,
) -> dict[str, Any]:
    """Return model factory arguments without mutating the tenant provider."""
    meta = getattr(request, "channel_meta", None) or {}
    if "model_override" not in meta:
        return {}
    if get_current_model_slot_override() is not None:
        raise ValueError("model_override conflicts with the cron model")

    override = _RequestModelOverride.model_validate(meta["model_override"])
    provider = manager.get_provider(override.provider_id)
    if provider is None:
        raise ValueError(f"Provider '{override.provider_id}' not found")
    if not provider.has_model(override.model):
        raise ValueError(
            f"Model '{override.model}' not found in provider '{provider.id}'",
        )

    model_slot = ModelSlotConfig(
        provider_id=provider.id,
        model=override.model,
    )
    if "base_url" not in override.model_fields_set:
        return {"model_slot_override": model_slot}
    if override.base_url is None:
        raise ValueError("model_override.base_url must be nonempty when provided")
    if not provider.is_custom or provider.chat_model != "OpenAIChatModel":
        raise ValueError(
            "model_override with base_url requires a custom OpenAIChatModel",
        )

    # The SDK requires a key. Never forward a stored credential to a
    # request-supplied endpoint. The model factory deep-copies this snapshot.
    return {
        "model_slot_override": model_slot,
        "model_provider_override": provider.model_copy(
            update={"base_url": override.base_url, "api_key": "not-used"},
        ),
    }
