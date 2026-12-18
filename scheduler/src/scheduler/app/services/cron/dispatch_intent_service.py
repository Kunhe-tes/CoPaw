# -*- coding: utf-8 -*-
"""Scheduler-owned cron dispatch intent queue service."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional


from scheduler.app.database import get_db_connection
from .batch_priority import priority_key
from .capacity_claim import write_capacity

_BEIJING_TZ = timezone(timedelta(hours=8))
DEFAULT_DISPATCHED_STALE_SECONDS = 7200

# Correlate with the current attempt, including the runtime job and tenant.
VIEWER_HEAT_LOOKBACK_DAYS = 30
VIEWER_FAST_READ_BUCKET_SECONDS = (
    2 * 60 * 60,
    3 * 60 * 60,
    4 * 60 * 60,
    5 * 60 * 60,
)
MAX_VIEWER_HEAT_SCORE = Decimal("9999.0000")
DEFAULT_PROVIDER_ID = "default"
DEFAULT_MODEL_ID = "default"


def compute_batch_dispatch_order(
    rows: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Return stable child dispatch order without waiting-time aging."""
    ordered = [dict(row) for row in rows]
    ordered.sort(
        key=lambda row: (
            *priority_key(row),
            -float(row.get("viewer_heat_score") or 0),
            str(row.get("due_at") or ""),
            str(row.get("tenant_id") or ""),
            str(row.get("job_id") or ""),
        ),
    )
    for index, row in enumerate(ordered):
        row["dispatch_order"] = index
    return ordered


def _viewer_fast_read_select_clause() -> str:
    return ",\n            ".join(
        [
            (
                "SUM(\n"
                "                CASE\n"
                "                    WHEN TIMESTAMPDIFF(\n"
                "                        SECOND,\n"
                "                        COALESCE(e.end_time, e.actual_time, e.created_at),\n"
                "                        e.read_at\n"
                "                    ) BETWEEN 0 AND %s\n"
                "                    THEN 1 ELSE 0\n"
                "                END\n"
                f"            ) AS fast_read_{hour}_hour_count"
            )
            for hour in (2, 3, 4, 5)
        ],
    )


def _viewer_heat_score_from_row(row: Mapping[str, Any]) -> Decimal:
    read_count = Decimal(str(row.get("read_count") or 0))
    fast_read_count = sum(
        Decimal(str(row.get(f"fast_read_{hour}_hour_count") or 0))
        for hour in (2, 3, 4, 5)
    )
    return min(read_count + fast_read_count, MAX_VIEWER_HEAT_SCORE)


class CronDispatchIntentService:
    """Durable queue service for cron dispatch intents."""


    async def acquire_scope_lease(
        self,
        *,
        source_id: str,
        provider_id: str,
        model_id: str,
        worker_id: str,
        now_utc: datetime,
        lease_seconds: int,
    ) -> bool:
        db = get_db_connection()
        normalized_source_id = str(source_id or "")
        normalized_provider_id = _normalized_provider_id(provider_id)
        normalized_model_id = _normalized_model_id(model_id)
        normalized_worker_id = str(worker_id or "")
        normalized_now = _to_beijing_naive(now_utc)
        lease_expires_at = normalized_now + timedelta(
            seconds=max(1, int(lease_seconds or 1)),
        )
        await db.execute(
            """
            INSERT IGNORE INTO swe_cron_dispatch_scope_leases (
                source_id, provider_id, model_id, lock_owner,
                locked_at, lease_expires_at, heartbeat_at
            )
            VALUES (%s, %s, %s, '', NULL, NULL, NULL)
            """,
            (
                normalized_source_id,
                normalized_provider_id,
                normalized_model_id,
            ),
        )
        result = await db.execute(
            """
            UPDATE swe_cron_dispatch_scope_leases
            SET lock_owner = %s,
                locked_at = CASE
                    WHEN lock_owner = %s THEN locked_at ELSE %s
                END,
                lease_expires_at = %s,
                heartbeat_at = %s
            WHERE source_id = %s
              AND provider_id = %s
              AND model_id = %s
              AND (
                  lock_owner = ''
                  OR lock_owner = %s
                  OR lease_expires_at IS NULL
                  OR lease_expires_at < %s
              )
            """,
            (
                normalized_worker_id,
                normalized_worker_id,
                normalized_now,
                lease_expires_at,
                normalized_now,
                normalized_source_id,
                normalized_provider_id,
                normalized_model_id,
                normalized_worker_id,
                normalized_now,
            ),
        )
        return _rowcount(result) > 0

    async def resolve_worker_strategy(
        self,
        *,
        scope: Mapping[str, Any],
        now_utc: datetime,
        fallback: Mapping[str, Any],
    ) -> dict[str, Any]:
        db = get_db_connection()
        source_id = str(scope.get("source_id") or "")
        provider_id = _normalized_provider_id(scope.get("provider_id"))
        model_id = _normalized_model_id(scope.get("model_id"))
        rows = await db.fetch_all(
            """
            SELECT source_id, provider_id, model_id, default_strategy_id,
                   strategy_schedule
            FROM swe_cron_dispatch_model_worker_policy
            WHERE (source_id, provider_id, model_id) IN (
                (%s, %s, %s),
                (%s, %s, %s),
                (%s, %s, %s),
                ('default', %s, %s),
                ('default', 'default', %s),
                ('default', %s, 'default'),
                ('default', 'default', 'default')
            )
              AND enabled = 1
            """,
            _worker_policy_query_params(source_id, provider_id, model_id),
        )
        policy = _select_worker_policy(rows, source_id, provider_id, model_id)
        strategy_id = _worker_strategy_id(policy, fallback, now_utc)
        row = await db.fetch_one(
            """
            SELECT strategy_id, min_workers, baseline_workers, max_workers,
                   adjust_interval_seconds, feedback_window_seconds,
                   stale_execution_seconds, error_rate_rules
            FROM swe_cron_dispatch_worker_strategy
            WHERE strategy_id = %s
              AND enabled = 1
            LIMIT 1
            """,
            (strategy_id,),
        )
        return _resolved_worker_strategy(row, strategy_id, fallback)

    async def get_latest_worker_capacity(
        self,
        *,
        scope: Mapping[str, Any],
        strategy_id: str = "",
        worker_id: str = "",
    ) -> dict[str, Any] | None:
        db = get_db_connection()
        source_id = str(scope.get("source_id") or "")
        provider_id = _normalized_provider_id(scope.get("provider_id"))
        model_id = _normalized_model_id(scope.get("model_id"))
        normalized_strategy_id = str(strategy_id or "")
        row = await db.fetch_one(
            """
            SELECT effective_workers, created_at, strategy_id, decision_reason
            FROM swe_cron_dispatch_worker_capacity
            WHERE source_id = %s
              AND provider_id = %s
              AND model_id = %s
              AND (%s = '' OR strategy_id = %s)
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """,
            (
                source_id,
                provider_id,
                model_id,
                normalized_strategy_id,
                normalized_strategy_id,
            ),
        )
        return dict(row) if row else None

    async def list_worker_scopes(self):
        """只从每个模型池一条的租约表枚举已知模型池。"""
        db = get_db_connection()
        return await db.fetch_all(
            "SELECT source_id,provider_id,model_id "
            "FROM swe_cron_dispatch_scope_leases",
        )

    async def record_worker_capacity(
        self,
        *,
        worker_id: str,
        source_id: str = "",
        provider_id: str = DEFAULT_PROVIDER_ID,
        model_id: str = DEFAULT_MODEL_ID,
        strategy_id: str = "",
        previous_workers: int = 0,
        baseline_workers: int = 1,
        min_workers: int = 1,
        max_workers: int = 1,
        effective_workers: int = 1,
        pending_count: int = 0,
        claimed_count: int = 0,
        running_count: int = 0,
        success_count: int = 0,
        failure_count: int = 0,
        subtask_success_count: int | None = None,
        subtask_failure_count: int | None = None,
        error_rate: float = 0,
        matched_rule: dict[str, Any] | None = None,
        avg_latency_ms: int = 0,
        decision_reason: str = "",
        recorded_at: datetime | None = None,
        feedback_samples: dict[str, list] | None = None,
    ) -> None:
        db = get_db_connection()
        await write_capacity(
            db,
            """
            INSERT INTO swe_cron_dispatch_worker_capacity (
                worker_id, source_id, provider_id, model_id, strategy_id,
                previous_workers, baseline_workers, min_workers,
                max_workers, effective_workers, pending_count, claimed_count,
                running_count, success_count, failure_count, error_rate,
                subtask_success_count, subtask_failure_count,
                matched_rule, avg_latency_ms, decision_reason, created_at
            ) VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s,
                %s, %s, %s, %s
            )
            """,
            (
                worker_id,
                source_id or "",
                _normalized_provider_id(provider_id),
                _normalized_model_id(model_id),
                strategy_id or "",
                previous_workers,
                baseline_workers,
                min_workers,
                max_workers,
                effective_workers,
                pending_count,
                claimed_count,
                running_count,
                success_count,
                failure_count,
                error_rate,
                subtask_success_count,
                subtask_failure_count,
                _json_or_none(matched_rule),
                avg_latency_ms,
                (decision_reason or "")[:255],
                _to_beijing_naive(recorded_at or datetime.now(timezone.utc)),
            ),
            feedback_samples=feedback_samples,
        )


def _to_beijing_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(_BEIJING_TZ).replace(tzinfo=None)


def _json_or_none(value: dict[str, Any] | None) -> str | None:
    if not value:
        return None
    return json.dumps(value, ensure_ascii=False)


def _worker_policy_query_params(
    source_id: str,
    provider_id: str,
    model_id: str,
) -> tuple[str, ...]:
    return (
        source_id,
        provider_id,
        model_id,
        source_id,
        DEFAULT_PROVIDER_ID,
        model_id,
        source_id,
        provider_id,
        DEFAULT_MODEL_ID,
        provider_id,
        model_id,
        model_id,
        provider_id,
    )


def _worker_policy_keys(
    source_id: str,
    provider_id: str,
    model_id: str,
) -> tuple[tuple[str, str, str], ...]:
    return (
        (source_id, provider_id, model_id),
        (source_id, DEFAULT_PROVIDER_ID, model_id),
        (source_id, provider_id, DEFAULT_MODEL_ID),
        ("default", provider_id, model_id),
        ("default", DEFAULT_PROVIDER_ID, model_id),
        ("default", provider_id, DEFAULT_MODEL_ID),
        ("default", DEFAULT_PROVIDER_ID, DEFAULT_MODEL_ID),
    )


def _select_worker_policy(
    rows: Iterable[Mapping[str, Any]],
    source_id: str,
    provider_id: str,
    model_id: str,
) -> Mapping[str, Any] | None:
    policy_by_key = {
        (
            str(row.get("source_id") or ""),
            _normalized_provider_id(row.get("provider_id")),
            _normalized_model_id(row.get("model_id")),
        ): row
        for row in rows
    }
    return next(
        (
            policy_by_key[key]
            for key in _worker_policy_keys(source_id, provider_id, model_id)
            if key in policy_by_key
        ),
        None,
    )


def _worker_strategy_id(
    policy: Mapping[str, Any] | None,
    fallback: Mapping[str, Any],
    now_utc: datetime,
) -> str:
    fallback_id = str((fallback or {}).get("strategy_id") or "default")
    if not policy:
        return fallback_id
    scheduled_strategy = _select_scheduled_strategy_id(
        _parse_json(policy.get("strategy_schedule")),
        now_utc,
    )
    return scheduled_strategy or str(
        policy.get("default_strategy_id") or fallback_id,
    )


def _resolved_worker_strategy(
    row: Mapping[str, Any] | None,
    strategy_id: str,
    fallback: Mapping[str, Any],
) -> dict[str, Any]:
    if not row:
        return dict(fallback)
    return {
        "strategy_id": str(row.get("strategy_id") or strategy_id),
        "min_workers": int(row.get("min_workers") or 1),
        "baseline_workers": int(row.get("baseline_workers") or 1),
        "max_workers": int(row.get("max_workers") or 1),
        "adjust_interval_seconds": int(
            row.get("adjust_interval_seconds") or 300,
        ),
        "feedback_window_seconds": int(
            row.get("feedback_window_seconds") or 300,
        ),
        "stale_execution_seconds": int(
            row.get("stale_execution_seconds")
            or DEFAULT_DISPATCHED_STALE_SECONDS,
        ),
        "error_rate_rules": _parse_json(row.get("error_rate_rules")) or [],
    }


def _rowcount(result: Any) -> int:
    if result is None:
        return 0
    if isinstance(result, int):
        return result
    return int(getattr(result, "rowcount", 0) or 0)


def _normalized_provider_id(value: Any) -> str:
    text = str(value or "").strip()
    return text or DEFAULT_PROVIDER_ID


def _normalized_model_id(value: Any) -> str:
    text = str(value or "").strip()
    return text or DEFAULT_MODEL_ID


def _parse_json(value: Any) -> Any:
    if value is None or value == "":
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (TypeError, json.JSONDecodeError):
        return None


def _select_scheduled_strategy_id(
    schedule: Any,
    now_utc: datetime,
) -> str:
    if not isinstance(schedule, list):
        return ""
    current_minutes = now_utc.hour * 60 + now_utc.minute
    for item in schedule:
        if not isinstance(item, Mapping):
            continue
        strategy_id = str(item.get("strategy_id") or "").strip()
        if not strategy_id:
            continue
        start = _clock_minutes(item.get("start_time"))
        end = _clock_minutes(item.get("end_time"))
        if start is None or end is None:
            continue
        if start <= end:
            matched = start <= current_minutes < end
        else:
            matched = current_minutes >= start or current_minutes < end
        if matched:
            return strategy_id
    return ""


def _clock_minutes(value: Any) -> int | None:
    if value is None:
        return None
    parts = str(value).strip().split(":")
    if len(parts) < 2:
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError:
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


_dispatch_intent_service: Optional[CronDispatchIntentService] = None


def get_cron_dispatch_intent_service() -> CronDispatchIntentService:
    """Return the cron dispatch intent service singleton."""
    global _dispatch_intent_service
    if _dispatch_intent_service is None:
        _dispatch_intent_service = CronDispatchIntentService()
    return _dispatch_intent_service
