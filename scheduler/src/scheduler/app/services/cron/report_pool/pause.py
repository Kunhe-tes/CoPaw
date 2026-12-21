# -*- coding: utf-8 -*-
"""个人报告池技能维度的暂停控制；* 表示当前渠道下全部技能。"""

from __future__ import annotations

from datetime import datetime

from ..managed.storage import transaction

PAUSE_TABLE = "swe_cron_report_pool_skill_pauses"
ALL_SKILLS = "*"


async def paused_skills(db, source_id: str) -> tuple[str, ...]:
    rows = await db.fetch_all(
        f"SELECT skill_id FROM {PAUSE_TABLE} WHERE source_id=%s",
        (source_id,),
    )
    return tuple(row["skill_id"] for row in rows)


async def read_pause_status(
    db,
    source_id: str,
    *,
    skill_id: str | None = None,
):
    paused = await paused_skills(db, source_id)
    all_paused = ALL_SKILLS in paused
    if skill_id is None:
        return {
            "source_id": source_id,
            "all_paused": all_paused,
            "skill_paused": None,
            "paused": all_paused,
        }
    skill_paused = skill_id in paused
    return {
        "source_id": source_id,
        "all_paused": all_paused,
        "skill_paused": skill_paused,
        "paused": all_paused or skill_paused,
    }


async def set_pause(
    db,
    source_id: str,
    *,
    paused: bool,
    skill_id: str | None = None,
    actor_id: str = "",
):
    target = ALL_SKILLS if skill_id is None else skill_id
    async with transaction(db) as tx:
        # 与领取共用渠道租约行锁。首次暂停可早于首轮领取，不修改租约持有人。
        await tx.execute(
            "INSERT INTO swe_cron_dispatch_scope_leases "
            "(source_id,provider_id,model_id) VALUES (%s,'report_pool','default') "
            "ON DUPLICATE KEY UPDATE lock_owner=lock_owner",
            (source_id,),
        )
        if paused:
            await tx.execute(
                f"REPLACE INTO {PAUSE_TABLE} "
                "(source_id, skill_id, paused_by, paused_at) "
                "VALUES (%s,%s,%s,%s)",
                (source_id, target, actor_id or "", datetime.now()),
            )
        else:
            await tx.execute(
                f"DELETE FROM {PAUSE_TABLE} "
                "WHERE source_id=%s AND skill_id=%s",
                (source_id, target),
            )
    return await read_pause_status(db, source_id, skill_id=skill_id)
