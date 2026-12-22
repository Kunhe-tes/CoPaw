# -*- coding: utf-8 -*-
"""将托管任务的数据库操作绑定到同一个事务连接。"""

import asyncio
import logging
from contextlib import asynccontextmanager

from ....database.pool import CLEANUP_TIMEOUT
from ....database.session import DatabaseSession

logger = logging.getLogger(__name__)


@asynccontextmanager
async def transaction(db, *, read_snapshot=False):
    """保证同一事务的语句使用同一连接，并在取消时回滚。"""
    existing = getattr(db, "transaction", None)
    if existing is not None:
        async with existing():
            yield db
        return
    async with db.acquire() as connection:
        if read_snapshot:
            await connection.start_transaction(
                consistent_snapshot=True,
                isolation_level="REPEATABLE READ",
                readonly=True,
            )
        else:
            await connection.start_transaction()
        try:
            yield DatabaseSession(connection)
        except BaseException:
            try:
                await asyncio.wait_for(connection.rollback(), CLEANUP_TIMEOUT)
            except Exception as error:
                logger.warning(
                    "Scheduler 事务回滚未确认 error_type=%s",
                    type(error).__name__,
                )
            raise
        await connection.commit()


TABLES = {
    "swe_cron_temp_queue_requests",
    "swe_cron_temp_queue_request_items",
    "swe_cron_recheck_tasks",
    "swe_cron_failure_retry_calls",
    "swe_cron_system_jobs",
    "swe_cron_system_executions",
    "swe_cron_jobs_v2",
    "swe_cron_job_states",
    "swe_cron_jobs",
    "swe_cron_registration_journal",
    "swe_cron_execution_runs",
    "swe_cron_managed_broadcast_tasks",
    "swe_cron_managed_broadcast_items",
    "swe_cron_managed_dispatch_controls",
    "swe_cron_managed_mode_items",
    "swe_cron_managed_trigger_receipts",
    "swe_cron_managed_batch_members",
    "swe_cron_batch_dependencies",
    "swe_cron_managed_dispatch_events",
}


def _columns(table, values):
    if table not in TABLES or any(
        not key.replace("_", "").isalnum() for key in values
    ):
        raise ValueError("invalid_internal_cron_columns")


async def insert(db, table, values):
    _columns(table, values)
    names = ", ".join(f"`{key}`" for key in values)
    marks = ", ".join("%s" for _ in values)
    await db.execute(
        f"INSERT INTO `{table}` ({names}) VALUES ({marks})",
        tuple(values.values()),
    )


async def update(db, table, values, where, params):
    _columns(table, values)
    setters = ", ".join(f"`{key}` = %s" for key in values)
    return await db.execute(
        f"UPDATE `{table}` SET {setters} WHERE {where}",
        (*values.values(), *params),
    )
