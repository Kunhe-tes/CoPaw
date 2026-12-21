# -*- coding: utf-8 -*-
"""Async database connection facade for the standalone Scheduler service."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from scheduler.config.constant import (
    SchedulerDatabaseConfig,
    get_scheduler_database_config,
)

from .pool import ConnectionPool
from .session import DatabaseSession


class DatabaseConnection:
    def __init__(self, config: SchedulerDatabaseConfig) -> None:
        self.config = config
        self._pool: ConnectionPool | None = None
        self._lifecycle_lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        return self._pool is not None

    async def connect(self) -> None:
        async with self._lifecycle_lock:
            if self._pool is not None:
                return
            pool = ConnectionPool(self.config)
            await pool.initialize()
            self._pool = pool

    async def close(self) -> None:
        async with self._lifecycle_lock:
            pool, self._pool = self._pool, None
            if pool is not None:
                await pool.close()

    @asynccontextmanager
    async def acquire(self):
        pool = self._pool
        if pool is None:
            raise RuntimeError("Scheduler database is not connected")
        async with pool.acquire() as connection:
            yield connection

    async def execute(self, query: str, params: tuple | None = None) -> int:
        async with self.acquire() as connection:
            return await DatabaseSession(connection).execute(query, params)

    async def execute_many(self, query: str, params_list: list[tuple]) -> int:
        if not params_list:
            return 0
        async with self.acquire() as connection:
            return await DatabaseSession(connection).execute_many(
                query,
                params_list,
            )

    async def fetch_one(
        self,
        query: str,
        params: tuple | None = None,
    ) -> dict | None:
        async with self.acquire() as connection:
            return await DatabaseSession(connection).fetch_one(query, params)

    async def fetch_all(
        self,
        query: str,
        params: tuple | None = None,
    ) -> list[dict]:
        async with self.acquire() as connection:
            return await DatabaseSession(connection).fetch_all(query, params)


_db_connection: DatabaseConnection | None = None


def get_db_connection() -> DatabaseConnection:
    if _db_connection is None:
        raise RuntimeError(
            "Scheduler database connection not initialized. "
            "Call init_db_connection() first.",
        )
    return _db_connection


async def init_db_connection(
    config: SchedulerDatabaseConfig | None = None,
) -> DatabaseConnection:
    global _db_connection

    connection = DatabaseConnection(config or get_scheduler_database_config())
    await connection.connect()
    _db_connection = connection
    return connection


async def close_db_connection() -> None:
    global _db_connection

    if _db_connection is not None:
        await _db_connection.close()
        _db_connection = None
