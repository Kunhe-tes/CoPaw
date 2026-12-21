# -*- coding: utf-8 -*-
"""Bounded asynchronous connection leases for the standalone Scheduler."""

import asyncio
import logging
from contextlib import asynccontextmanager

from mysql.connector.aio import MySQLConnection
from mysql.connector.errors import Error

from scheduler.config.constant import SchedulerDatabaseConfig

logger = logging.getLogger(__name__)
CLEANUP_TIMEOUT = 1


class ConnectionPool:
    def __init__(self, config: SchedulerDatabaseConfig) -> None:
        self.config = config
        self._idle: list[MySQLConnection] = []
        self._slots = asyncio.BoundedSemaphore(config.max_connections)
        self._leases = 0
        self._drained = asyncio.Event()
        self._drained.set()
        self._closed = False

    async def initialize(self) -> None:
        try:
            for _ in range(self.config.min_connections):
                self._idle.append(await self._open())
        except BaseException:
            await self.close()
            raise

    async def _open(self) -> MySQLConnection:
        config = self.config
        connection = MySQLConnection(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password,
            database=config.database,
            charset=config.charset,
            autocommit=True,
            ssl_disabled=config.ssl_ca is None,
            ssl_ca=config.ssl_ca,
            ssl_verify_cert=config.ssl_ca is not None,
            ssl_verify_identity=config.ssl_ca is not None,
            connection_timeout=config.connect_timeout,
            read_timeout=config.read_timeout,
            write_timeout=config.write_timeout,
        )
        try:
            await asyncio.wait_for(
                connection.connect(),
                config.connect_timeout,
            )
        except BaseException:
            await self.discard(connection)
            raise
        return connection

    @staticmethod
    async def discard(connection: MySQLConnection) -> None:
        try:
            await asyncio.wait_for(connection.shutdown(), CLEANUP_TIMEOUT)
        except Exception as error:
            logger.warning(
                "Scheduler database connection shutdown failed error_type=%s",
                type(error).__name__,
            )

    async def _checkout(self) -> MySQLConnection:
        if self._idle:
            connection = self._idle.pop()
            try:
                await asyncio.wait_for(
                    connection.ping(reconnect=False),
                    self.config.connect_timeout,
                )
                return connection
            except (Error, OSError, asyncio.TimeoutError):
                await self.discard(connection)
            except BaseException:
                await self.discard(connection)
                raise
        return await self._open()

    @asynccontextmanager
    async def acquire(self):
        self._require_open()
        await asyncio.wait_for(
            self._slots.acquire(),
            self.config.acquire_timeout,
        )
        self._leases += 1
        self._drained.clear()
        try:
            self._require_open()
            connection = await self._checkout()
            try:
                self._require_open()
                yield connection
            except BaseException:
                await self.discard(connection)
                raise
            if self._closed or connection.in_transaction:
                await self.discard(connection)
            else:
                self._idle.append(connection)
        finally:
            self._slots.release()
            self._leases -= 1
            if not self._leases:
                self._drained.set()

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("Scheduler database pool is closed")

    async def close(self) -> None:
        self._closed = True
        idle, self._idle = self._idle, []
        await asyncio.gather(
            *(self.discard(connection) for connection in idle),
        )
        try:
            await asyncio.wait_for(self._drained.wait(), CLEANUP_TIMEOUT)
        except asyncio.TimeoutError:
            logger.warning("Scheduler database leases still draining")
