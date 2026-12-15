# -*- coding: utf-8 -*-
"""Database repository binding for cron authentication state."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .auth_repository import CronAuthRepository

logger = logging.getLogger(__name__)
DATABASE_CONNECT_TIMEOUT_SECONDS = 3.0
_repository: CronAuthRepository | None = None


def set_cron_auth_repository(repository: CronAuthRepository | None) -> None:
    global _repository
    _repository = repository


def get_cron_auth_repository() -> CronAuthRepository:
    if _repository is None:
        from .auth_repository import CronAuthRepositoryUnavailable

        raise CronAuthRepositoryUnavailable("cron_auth_database_unavailable")
    return _repository


def configure_cron_auth_repository(db) -> None:
    """Bind the service's existing connection, or clear it during teardown."""
    from .auth_repository import CronAuthRepository

    set_cron_auth_repository(
        CronAuthRepository(db) if db is not None else None,
    )


@asynccontextmanager
async def cli_cron_auth_repository():
    """Own one database connection for a CLI cron-auth operation."""
    from ...database import DatabaseConnection, get_database_config

    connection = None
    try:
        configured = any(
            os.environ.get(name)
            for name in (
                "SWE_DB_HOST",
                "SWE_DB_PORT",
                "SWE_DB_USER",
                "SWE_DB_ACCESS",
                "SWE_DB_NAME",
            )
        )
        if not configured:
            from .auth_repository import CronAuthRepositoryUnavailable

            raise CronAuthRepositoryUnavailable(
                "cron auth database is not configured",
            )
        try:
            connection = DatabaseConnection(get_database_config())
            await asyncio.wait_for(
                connection.connect(),
                DATABASE_CONNECT_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            from .auth_repository import CronAuthRepositoryUnavailable

            logger.warning(
                "Cron auth database connection failed error=%s",
                type(exc).__name__,
            )
            raise CronAuthRepositoryUnavailable(
                "cron_auth_database_unavailable",
            ) from None
        configure_cron_auth_repository(connection)
        yield
    finally:
        set_cron_auth_repository(None)
        if connection is not None:
            try:
                await connection.close()
            except Exception as exc:
                logger.warning(
                    "Cron auth database close failed error=%s",
                    type(exc).__name__,
                )
