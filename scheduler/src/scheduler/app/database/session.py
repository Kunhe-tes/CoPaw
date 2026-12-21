# -*- coding: utf-8 -*-
"""Parameterized SQL operations bound to a single Scheduler connection."""

from mysql.connector.aio import MySQLConnection


class DatabaseSession:
    is_connected = True

    def __init__(self, connection: MySQLConnection) -> None:
        self.connection = connection

    async def execute(self, query: str, params: tuple | None = None) -> int:
        async with await self.connection.cursor(buffered=True) as cursor:
            await cursor.execute(query, params)
            return cursor.rowcount

    async def execute_with_lastrowid(
        self,
        query: str,
        params: tuple | None = None,
    ) -> int | None:
        async with await self.connection.cursor(buffered=True) as cursor:
            await cursor.execute(query, params)
            return cursor.lastrowid

    async def execute_many(self, query: str, params_list: list[tuple]) -> int:
        if not params_list:
            return 0
        async with await self.connection.cursor(buffered=True) as cursor:
            await cursor.executemany(query, params_list)
            return cursor.rowcount

    async def fetch_one(
        self,
        query: str,
        params: tuple | None = None,
    ) -> dict | None:
        async with await self.connection.cursor(
            buffered=True,
            dictionary=True,
        ) as cursor:
            await cursor.execute(query, params)
            return await cursor.fetchone()

    async def fetch_all(
        self,
        query: str,
        params: tuple | None = None,
    ) -> list[dict]:
        async with await self.connection.cursor(
            buffered=True,
            dictionary=True,
        ) as cursor:
            await cursor.execute(query, params)
            return await cursor.fetchall()
