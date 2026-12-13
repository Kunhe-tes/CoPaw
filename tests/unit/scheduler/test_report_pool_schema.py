# -*- coding: utf-8 -*-
import pytest
from aiomysql import OperationalError


class FakeDb:
    def __init__(self):
        self.statements = []

    async def execute(self, sql):
        self.statements.append(sql)
        if sql.startswith("ALTER TABLE"):
            raise OperationalError(1060, "Duplicate column name")


@pytest.mark.asyncio
async def test_report_pool_migration_is_repeatable_for_existing_table():
    from scheduler.app.database.schema import apply_report_pool_schema

    db = FakeDb()
    await apply_report_pool_schema(db)
    assert "swe_cron_report_pool_enqueues" in db.statements[0]
    assert "swe_cron_report_pool_tasks" in db.statements[1]
    assert "worker_feedback_used" in db.statements[2]
    assert "dispatch_token" in db.statements[3]
    assert "report_pool" in db.statements[4]
    assert "INSERT IGNORE" in db.statements[4]
    assert "swe_cron_report_pool_enqueues" in db.statements[5]
