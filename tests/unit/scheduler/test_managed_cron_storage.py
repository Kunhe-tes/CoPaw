# -*- coding: utf-8 -*-
"""验证两种数据库封装的事务绑定与取消回滚契约。"""

import asyncio
from contextlib import asynccontextmanager

import pytest


@pytest.mark.asyncio
async def test_existing_db_transaction_keeps_its_wrapper_not_raw_connection():
    from scheduler.app.services.cron.managed.storage import transaction

    class ExistingDatabase:
        @asynccontextmanager
        async def transaction(self):
            yield object()

    db = ExistingDatabase()
    async with transaction(db) as bound:
        assert bound is db


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_scheduler_pool_transaction_commits_or_rolls_back_on_cancel(
    cancel,
):
    from scheduler.app.services.cron.managed.storage import transaction

    events = []

    class Connection:
        async def start_transaction(self):
            events.append("begin")

        async def commit(self):
            events.append("commit")

        async def rollback(self):
            events.append("rollback")

    class Database:
        @asynccontextmanager
        async def acquire(self):
            yield Connection()

    if cancel:
        with pytest.raises(asyncio.CancelledError):
            async with transaction(Database()):
                raise asyncio.CancelledError()
        assert events == ["begin", "rollback"]
    else:
        async with transaction(Database()):
            pass
        assert events == ["begin", "commit"]


@pytest.mark.asyncio
async def test_failed_commit_surfaces_original_error_without_retry():
    from mysql.connector.errors import OperationalError
    from scheduler.app.services.cron.managed.storage import transaction

    events = []
    lost = OperationalError(
        msg="Connection lost waiting for commit",
        errno=2013,
    )

    class Connection:
        async def start_transaction(self):
            events.append("begin")

        async def commit(self):
            events.append("commit")
            raise lost

    class Database:
        @asynccontextmanager
        async def acquire(self):
            yield Connection()

    with pytest.raises(OperationalError) as error:
        async with transaction(Database()):
            events.append("work")

    assert error.value is lost
    assert events == ["begin", "work", "commit"]
