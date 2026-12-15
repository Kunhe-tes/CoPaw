# -*- coding: utf-8 -*-
"""Resolve display names within the current source."""


async def get_skill_names(db, source_id, skill_ids):
    ids = tuple(dict.fromkeys(skill_id for skill_id in skill_ids if skill_id))
    if not ids:
        return {}
    placeholders = ",".join(["%s"] * len(ids))
    rows = await db.fetch_all(
        "SELECT skill_id, COALESCE(MIN(NULLIF(TRIM(cn_name), '')), "
        "MIN(NULLIF(TRIM(skill_name), ''))) AS skill_name "
        "FROM swe_marketplace_skills "
        f"WHERE source_id=%s AND skill_id IN ({placeholders}) GROUP BY skill_id",
        (source_id, *ids),
    )
    return {
        row["skill_id"]: row["skill_name"] for row in rows if row["skill_name"]
    }
