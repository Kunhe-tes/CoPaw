# -*- coding: utf-8 -*-
"""Chat-scoped thinking settings resolution and default initialization."""

from __future__ import annotations

from typing import Any

from .models import (
    ChatModelThinkingSettings,
    ChatModelThinkingSettingsEntry,
)


def default_chat_thinking_settings(
    model_config: Any | None,
) -> ChatModelThinkingSettings:
    """Derive first-use Chat thinking values from one tenant model config."""
    if model_config is None:
        return ChatModelThinkingSettings()
    supports_switch = bool(
        getattr(model_config, "supports_enable_thinking", False),
    )
    enable_thinking = (
        bool(getattr(model_config, "enable_thinking", False))
        if supports_switch
        else None
    )
    effort = getattr(model_config, "default_reasoning_effort", None)
    if effort is None:
        # Older tenant model configs stored this value under the active
        # reasoning_effort field before Chat-scoped snapshots existed.
        effort = getattr(model_config, "reasoning_effort", None)
    supported = list(
        getattr(model_config, "supported_reasoning_efforts", None) or [],
    )
    if effort is not None and effort not in supported:
        effort = None
    return ChatModelThinkingSettings(
        enable_thinking=enable_thinking,
        reasoning_effort=effort,
    )


def find_chat_thinking_settings(
    chat: Any,
    provider_id: str,
    model: str,
) -> ChatModelThinkingSettingsEntry | None:
    """Return the saved Chat+model thinking entry when present."""
    for entry in getattr(chat, "model_thinking_settings", None) or []:
        if entry.provider_id == provider_id and entry.model == model:
            return entry
    return None


def settings_from_entry(
    entry: ChatModelThinkingSettingsEntry | None,
) -> ChatModelThinkingSettings | None:
    if entry is None:
        return None
    return ChatModelThinkingSettings(
        enable_thinking=entry.enable_thinking,
        reasoning_effort=entry.reasoning_effort,
    )


def entry_from_settings(
    provider_id: str,
    model: str,
    settings: ChatModelThinkingSettings,
) -> ChatModelThinkingSettingsEntry:
    return ChatModelThinkingSettingsEntry(
        provider_id=provider_id,
        model=model,
        enable_thinking=settings.enable_thinking,
        reasoning_effort=settings.reasoning_effort,
    )


def merge_chat_thinking_settings(
    base: ChatModelThinkingSettings,
    updates: dict[str, Any],
) -> ChatModelThinkingSettings:
    """Apply only provided thinking fields to an existing/base value."""
    values = base.model_dump()
    for field in ("enable_thinking", "reasoning_effort"):
        if field in updates:
            values[field] = updates[field]
    return ChatModelThinkingSettings.model_validate(values)


def upsert_chat_thinking_settings_entry(
    entries: list[ChatModelThinkingSettingsEntry] | None,
    provider_id: str,
    model: str,
    settings: ChatModelThinkingSettings,
) -> list[ChatModelThinkingSettingsEntry]:
    """Replace one Chat+model entry or append it, preserving other models."""
    updated = [
        entry.model_copy(deep=True)
        for entry in (entries or [])
        if not (entry.provider_id == provider_id and entry.model == model)
    ]
    updated.append(entry_from_settings(provider_id, model, settings))
    return updated


async def resolve_chat_thinking_settings(
    chat: Any,
    *,
    provider_id: str,
    model: str,
    model_config: Any | None,
    chat_manager: Any | None = None,
) -> ChatModelThinkingSettings:
    """Resolve one main-agent request's Chat thinking values.

    A Chat without saved values for this model initializes them from the
    tenant model defaults once and keeps that snapshot for later requests.
    """
    saved = settings_from_entry(
        find_chat_thinking_settings(chat, provider_id, model),
    )
    if saved is not None:
        return saved
    defaults = default_chat_thinking_settings(model_config)
    chat_id = getattr(chat, "id", None)
    if chat_manager is not None and isinstance(chat_id, str) and chat_id:
        try:
            stored = await chat_manager.ensure_chat_model_thinking_settings(
                chat_id,
                provider_id,
                model,
                defaults,
            )
        except KeyError:
            return defaults
        if stored is not None:
            return ChatModelThinkingSettings(
                enable_thinking=stored.enable_thinking,
                reasoning_effort=stored.reasoning_effort,
            )
    return defaults
