# -*- coding: utf-8 -*-
"""Application MySQL configuration with a Beijing-time observability session."""

from __future__ import annotations

from ..database.config import DatabaseConfig, get_database_config


def get_observability_database_config() -> DatabaseConfig | None:
    """Use the application schema and settings for the observability pool."""
    config = get_database_config()
    if not config.host or config.host == "localhost":
        return None
    return config.model_copy(update={"time_zone": "+08:00"})
