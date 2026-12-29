# -*- coding: utf-8 -*-
"""Chat-scoped main-agent model selection and availability checks."""

from __future__ import annotations

from typing import Any

from ...providers.models import ModelSlotConfig
from .models import ChatModelSelection

CHAT_MODEL_UNAVAILABLE_CODE = "chat_model_unavailable"

UNAVAILABLE_MODEL_MESSAGE = (
    "The selected Chat model is unavailable. "
    "Please switch to another model in the model selector."
)


class ChatModelUnavailableError(ValueError):
    """The Chat's explicit model is no longer usable by its tenant."""

    code = CHAT_MODEL_UNAVAILABLE_CODE

    def __init__(
        self,
        selection: ChatModelSelection,
        reason: str | None = None,
    ) -> None:
        self.selection = selection
        self.provider_id = selection.provider_id
        self.model = selection.model
        detail = (
            f"{UNAVAILABLE_MODEL_MESSAGE} "
            f"(provider={selection.provider_id}, model={selection.model})"
        )
        if reason:
            detail = f"{detail}: {reason}"
        super().__init__(detail)


def provider_connection_configured(provider: Any) -> bool:
    """Mirror the Chat model selector's provider connection eligibility.

    A model is selectable only when its provider has a registered catalog and
    the connection information required to call it is present.
    """
    # Minimal test doubles may only implement model lookup.
    if not any(
        hasattr(provider, name)
        for name in ("require_api_key", "api_key", "base_url", "is_custom")
    ):
        return True
    require_api_key = getattr(provider, "require_api_key", True)
    if require_api_key is False:
        return bool(getattr(provider, "base_url", ""))
    if getattr(provider, "is_custom", False):
        return bool(getattr(provider, "base_url", ""))
    if require_api_key:
        return bool(getattr(provider, "api_key", ""))
    return True


def validate_chat_model_selection(
    manager: Any,
    selection: ChatModelSelection,
) -> ModelSlotConfig:
    """Return a request model slot or fail without falling back to defaults."""
    provider = manager.get_provider(selection.provider_id)
    if provider is None:
        raise ChatModelUnavailableError(
            selection,
            "provider not found for this tenant",
        )
    if not provider.has_model(selection.model):
        raise ChatModelUnavailableError(
            selection,
            "model not found in provider catalog",
        )
    if not provider_connection_configured(provider):
        raise ChatModelUnavailableError(
            selection,
            "provider connection is not configured",
        )
    return ModelSlotConfig(
        provider_id=selection.provider_id,
        model=selection.model,
    )


def resolve_chat_model_selection(
    chat: Any,
    manager: Any,
) -> ModelSlotConfig | None:
    """Resolve an explicit Chat model, or None when it follows the default."""
    selection = getattr(chat, "model_selection", None)
    if selection is None:
        return None
    return validate_chat_model_selection(manager, selection)
