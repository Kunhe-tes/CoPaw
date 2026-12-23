# -*- coding: utf-8 -*-
"""Capacity controller for Scheduler-managed runs."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Mapping, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator

from scheduler.config.constant import (
    DEFAULT_CAPACITY_CHECK_INTERVAL_SECONDS,
    DISPATCHED_STALE_SECONDS_ENV,
)

from .dispatch_intent_service import (
    CronDispatchIntentService,
    DEFAULT_DISPATCHED_STALE_SECONDS,
    get_cron_dispatch_intent_service,
)

if TYPE_CHECKING:
    from .managed.feedback import ManagedCapacityFeedback

logger = logging.getLogger(__name__)

DEFAULT_CAPACITY_ADJUST_INTERVAL_SECONDS = 300
IDLE_WORKER_RESET = timedelta(hours=2)
BASELINE_DECISIONS = {"initial_capacity", "idle_reset", "baseline_start"}
DEFAULT_PROVIDER_ID = "default"
DEFAULT_MODEL_ID = "default"
_BEIJING_TZ = timezone(timedelta(hours=8))


class WorkerScope(BaseModel):
    """Worker capacity scope."""

    source_id: str = ""
    provider_id: str = DEFAULT_PROVIDER_ID
    model_id: str = DEFAULT_MODEL_ID

    @field_validator("provider_id", "model_id", mode="before")
    @classmethod
    def _default_blank(cls, value: Any) -> str:
        text = str(value or "").strip()
        return text or DEFAULT_PROVIDER_ID


class WorkerStrategy(BaseModel):
    """DB-configured worker adjustment strategy."""

    strategy_id: str = "default"
    min_workers: int = 1
    baseline_workers: int = 1
    max_workers: int = 1
    adjust_interval_seconds: int = DEFAULT_CAPACITY_ADJUST_INTERVAL_SECONDS
    feedback_window_seconds: int = DEFAULT_CAPACITY_ADJUST_INTERVAL_SECONDS
    stale_execution_seconds: int = DEFAULT_DISPATCHED_STALE_SECONDS
    error_rate_rules: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator(
        "min_workers",
        "baseline_workers",
        "max_workers",
        "adjust_interval_seconds",
        "feedback_window_seconds",
        "stale_execution_seconds",
        mode="before",
    )
    @classmethod
    def _positive_int(cls, value: Any) -> int:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return 1
        return max(1, parsed)


class CronSchedulingService:
    """Dispatch queued cron intents and adjust worker capacity separately."""

    def __init__(
        self,
        *,
        dispatch_store: CronDispatchIntentService | None = None,
        worker_id: str | None = None,
        baseline_workers: int = 1,
        max_workers: int = 1,
        effective_workers: int = 1,
        dispatched_stale_seconds: int = DEFAULT_DISPATCHED_STALE_SECONDS,
        capacity_adjust_interval_seconds: int = (
            DEFAULT_CAPACITY_ADJUST_INTERVAL_SECONDS
        ),
    ) -> None:
        self._dispatch_store = (
            dispatch_store or get_cron_dispatch_intent_service()
        )
        self._managed_feedback: ManagedCapacityFeedback | None = None
        self._worker_id = worker_id or _default_worker_id()
        self._paused_pool_checks: dict[tuple[str, str, str], datetime] = {}
        self._fallback_strategy = WorkerStrategy(
            strategy_id="default",
            min_workers=1,
            baseline_workers=max(1, baseline_workers),
            max_workers=max(1, baseline_workers, max_workers),
            adjust_interval_seconds=max(1, capacity_adjust_interval_seconds),
            feedback_window_seconds=max(1, capacity_adjust_interval_seconds),
            stale_execution_seconds=max(60, dispatched_stale_seconds),
            error_rate_rules=[
                {
                    "min_error_rate": 0.000001,
                    "operation": "multiply",
                    "value": 0.5,
                    "reason": "terminal_errors",
                },
                {
                    "min_error_rate": 0,
                    "max_error_rate": 0,
                    "operation": "add",
                    "value": 1,
                    "reason": "stable_success",
                },
            ],
        )
        self._last_effective_workers = _clamp(
            effective_workers,
            self._fallback_strategy.min_workers,
            self._fallback_strategy.max_workers,
        )

    @property
    def effective_workers(self) -> int:
        return self._last_effective_workers

    def bind_managed_feedback(self, feedback: ManagedCapacityFeedback) -> None:
        """新结构只读校验完成后接入共库反馈，仍只使用本容量调整器。"""
        self._managed_feedback = feedback
        logger.info("新版执行反馈已接入模型池容量调整器")

    async def _managed_capacity_call(self, name: str, **kwargs: Any) -> Any:
        try:
            return await getattr(self._managed_feedback, name)(**kwargs)
        except Exception as exc:
            logger.warning(
                "新执行容量反馈未确认，保留已有容量 operation=%s error_type=%s",
                name,
                type(exc).__name__,
            )
            raise RuntimeError("cron_managed_feedback_unavailable") from None

    async def _capacity_scopes(
        self,
        now: datetime,
        *,
        pending_only: set[tuple[str, str, str]] | None = None,
    ) -> list[WorkerScope]:
        raw = await self._managed_capacity_call("scopes", now_utc=now)
        scopes = []
        for item in raw:
            scope = WorkerScope.model_validate(item)
            scopes.append(scope)
            if pending_only is not None and item.get("pending_only"):
                pending_only.add(
                    (scope.source_id, scope.provider_id, scope.model_id),
                )
        return scopes

    async def _capacity_feedback(
        self,
        since: datetime,
        now: datetime,
        scope: WorkerScope,
        *,
        unused_only: bool = False,
    ) -> dict[str, Any]:
        return await self._managed_capacity_call(
            "summarize",
            since=since,
            now_utc=now,
            scope=scope.model_dump(),
            unused_only=unused_only,
        )

    async def run_loop(
        self,
        *,
        stop_event: asyncio.Event,
        capacity_interval_seconds: int = DEFAULT_CAPACITY_CHECK_INTERVAL_SECONDS,
    ) -> None:
        await self._run_capacity_loop(
            stop_event=stop_event,
            interval_seconds=capacity_interval_seconds,
        )

    async def _run_capacity_loop(
        self,
        *,
        stop_event: asyncio.Event,
        interval_seconds: int,
    ) -> None:
        interval = max(1, interval_seconds)
        while not stop_event.is_set():
            try:
                await self.adjust_worker_capacity_if_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "Cron capacity loop tick failed",
                    exc_info=True,
                )
            await _wait_for_next_loop_tick(stop_event, interval)

    async def adjust_worker_capacity_if_due(
        self,
        *,
        now_utc: datetime | None = None,
    ) -> bool:
        """Adjust worker capacity when each scope's strategy interval elapsed."""
        if self._managed_feedback is None:
            return False
        now = _ensure_aware_utc(now_utc or datetime.now(timezone.utc))
        # 结算及自动重试由恢复巡检统一处理，调容只读取已提交的结果。
        pending_only = set()
        scopes = await self._capacity_scopes(now, pending_only=pending_only)
        self._paused_pool_checks = {
            key: until
            for key, until in self._paused_pool_checks.items()
            if key in pending_only and until > now
        }
        adjusted = await self._reset_idle_worker_scopes(scopes, now)
        for scope in scopes:
            key = (scope.source_id, scope.provider_id, scope.model_id)
            if key in self._paused_pool_checks:
                continue
            if await self._adjust_worker_scope(
                scope,
                now,
                pending_only=key in pending_only,
            ):
                adjusted = True
        return adjusted

    async def _adjust_worker_scope(self, scope, now, *, pending_only=False):
        strategy = await self._resolve_worker_strategy(scope, now)
        latest = await self._worker_capacity(scope, strategy)
        if (latest or {}).get("decision_reason") == "idle_reset":
            return False
        idle_since = now - IDLE_WORKER_RESET
        if not _capacity_adjustment_is_due(latest, strategy, now) and not (
            pending_only and _idle_reset_candidate(latest, idle_since)
        ):
            return False
        if not await self._acquire_scope_lease(scope, strategy, now):
            return False
        latest = await self._worker_capacity(scope, strategy)
        if (latest or {}).get("decision_reason") == "idle_reset":
            return False
        due = _capacity_adjustment_is_due(latest, strategy, now)
        if not due and not (
            pending_only and _idle_reset_candidate(latest, idle_since)
        ):
            return False
        if pending_only and not await self._managed_capacity_call(
            "has_unpaused_pending",
            scope=scope.model_dump(),
            now_utc=now,
        ):
            # 暂停池不会写入调容记录。同一租约持有者按策略周期再检查。
            key = (scope.source_id, scope.provider_id, scope.model_id)
            reset = await self._reset_idle_if_quiet(
                scope,
                strategy,
                idle_since,
                now,
            )
            self._paused_pool_checks[key] = now + timedelta(
                seconds=strategy.adjust_interval_seconds,
            )
            return reset
        if not due:
            return False
        return await self._adjust_active_pool(scope, strategy, latest, now)

    async def _adjust_active_pool(self, scope, strategy, latest, now):
        """持有租约并确认调容到期后，按反馈计算并记录容量。"""
        previous = _capacity_effective_workers(latest, strategy)
        since = now - timedelta(seconds=strategy.feedback_window_seconds)
        feedback = await self._capacity_feedback(
            since,
            now,
            scope,
            unused_only=True,
        )
        success_count = _worker_count(feedback, "success_count")
        failure_count = _worker_count(feedback, "failure_count")
        terminal_count = success_count + failure_count
        error_rate = failure_count / max(1, terminal_count)
        if terminal_count == 0:
            if (latest or {}).get("decision_reason") in BASELINE_DECISIONS:
                return False
            next_workers = previous
            reason = "no_terminal_feedback"
            matched_rule: dict[str, Any] = {}
        else:
            matched_rule = _match_error_rate_rule(
                strategy.error_rate_rules,
                error_rate,
            )
            next_workers, reason = _apply_worker_rule(
                previous,
                matched_rule,
                strategy,
            )
        logger.info(
            "scheduler_worker_adjustment source_id=%s provider_id=%s "
            "model_id=%s strategy_id=%s previous=%s next=%s "
            "error_rate=%.4f reason=%s",
            scope.source_id,
            scope.provider_id,
            scope.model_id,
            strategy.strategy_id,
            previous,
            next_workers,
            error_rate,
            reason,
        )
        await self._dispatch_store.record_worker_capacity(
            worker_id=self._worker_id,
            source_id=scope.source_id,
            provider_id=scope.provider_id,
            model_id=scope.model_id,
            strategy_id=strategy.strategy_id,
            previous_workers=previous,
            baseline_workers=strategy.baseline_workers,
            min_workers=strategy.min_workers,
            max_workers=strategy.max_workers,
            effective_workers=next_workers,
            pending_count=_worker_count(feedback, "pending_count"),
            claimed_count=_worker_count(feedback, "claimed_count"),
            running_count=_worker_count(feedback, "running_count"),
            success_count=success_count,
            failure_count=failure_count,
            subtask_success_count=_worker_count(
                feedback,
                "subtask_success_count",
            ),
            subtask_failure_count=_worker_count(
                feedback,
                "subtask_failure_count",
            ),
            error_rate=error_rate,
            matched_rule=matched_rule,
            avg_latency_ms=_worker_count(feedback, "latency_p95_ms"),
            decision_reason=reason,
            recorded_at=now,
            feedback_samples=feedback.get("feedback_samples"),
        )
        self._last_effective_workers = next_workers
        return True

    async def _reset_idle_worker_scopes(self, active, now):
        list_scopes = getattr(self._dispatch_store, "list_worker_scopes", None)
        if list_scopes is None:
            return False
        since = now - IDLE_WORKER_RESET
        adjusted = False
        for raw in await list_scopes():
            scope = WorkerScope.model_validate(raw)
            if scope not in active and await self._reset_idle_pool(
                scope,
                since,
                now,
            ):
                adjusted = True
        return adjusted

    async def _reset_idle_pool(self, scope, since, now):
        read = self._dispatch_store.get_latest_worker_capacity
        latest = await read(scope=scope.model_dump())
        if not _idle_reset_candidate(latest, since):
            return False
        strategy = await self._resolve_worker_strategy(scope, now)
        if not await self._acquire_scope_lease(scope, strategy, now):
            return False
        return await self._reset_idle_if_quiet(scope, strategy, since, now)

    async def _reset_idle_if_quiet(self, scope, strategy, since, now):
        """调用者已持有模型池租约，写入前复核最近容量和完整空闲窗口。"""
        latest = await self._dispatch_store.get_latest_worker_capacity(
            scope=scope.model_dump(),
        )
        if not _idle_reset_candidate(latest, since):
            return False
        feedback = await self._capacity_feedback(since, now, scope)
        if any(
            feedback.get(key)
            for key in (
                "pending_count",
                "claimed_count",
                "running_count",
                "success_count",
                "failure_count",
            )
        ):
            return False
        await self._record_baseline(
            scope,
            strategy,
            now,
            _capacity_effective_workers(latest, strategy),
            strategy.baseline_workers,
            "idle_reset",
        )
        return True

    async def _resolve_worker_strategy(
        self,
        scope: WorkerScope,
        now_utc: datetime,
    ) -> WorkerStrategy:
        if not hasattr(self._dispatch_store, "resolve_worker_strategy"):
            return self._fallback_strategy
        raw = await self._dispatch_store.resolve_worker_strategy(
            scope=scope.model_dump(),
            now_utc=now_utc,
            fallback=self._fallback_strategy.model_dump(),
        )
        strategy = WorkerStrategy.model_validate(
            raw or self._fallback_strategy,
        )
        strategy.min_workers = max(1, strategy.min_workers)
        strategy.baseline_workers = _clamp(
            strategy.baseline_workers,
            strategy.min_workers,
            max(strategy.min_workers, strategy.max_workers),
        )
        strategy.max_workers = max(
            strategy.baseline_workers,
            strategy.max_workers,
        )
        return strategy

    async def _effective_workers_for_scope(
        self,
        scope: WorkerScope,
        strategy: WorkerStrategy,
        now_utc: datetime,
    ) -> int:
        latest = await self._worker_capacity(scope, strategy)
        if latest:
            effective = _capacity_effective_workers(latest, strategy)
            if latest.get("decision_reason") in BASELINE_DECISIONS:
                workers = max(effective, strategy.baseline_workers)
                if (
                    workers != effective
                    or latest.get("decision_reason") == "idle_reset"
                    or latest.get("strategy_id") != strategy.strategy_id
                ):
                    await self._record_baseline(
                        scope,
                        strategy,
                        now_utc,
                        effective,
                        workers,
                        "baseline_start",
                    )
                effective = workers
            self._last_effective_workers = effective
            return effective
        effective = strategy.baseline_workers
        logger.info(
            "scheduler_worker_initial_capacity source_id=%s provider_id=%s "
            "model_id=%s strategy_id=%s workers=%s",
            scope.source_id,
            scope.provider_id,
            scope.model_id,
            strategy.strategy_id,
            effective,
        )
        await self._record_baseline(
            scope,
            strategy,
            now_utc,
            effective,
            effective,
            "initial_capacity",
        )
        return effective

    async def _worker_capacity(self, scope, strategy):
        read = self._dispatch_store.get_latest_worker_capacity
        latest = await read(scope=scope.model_dump())
        if (
            latest
            and latest.get("strategy_id") not in (None, strategy.strategy_id)
            and latest.get("decision_reason") not in BASELINE_DECISIONS
        ):
            return await read(
                scope=scope.model_dump(),
                strategy_id=strategy.strategy_id,
            )
        return latest

    async def _record_baseline(
        self,
        scope,
        strategy,
        now,
        previous,
        effective,
        reason,
    ):
        await self._dispatch_store.record_worker_capacity(
            worker_id=self._worker_id,
            source_id=scope.source_id,
            provider_id=scope.provider_id,
            model_id=scope.model_id,
            strategy_id=strategy.strategy_id,
            previous_workers=previous,
            baseline_workers=strategy.baseline_workers,
            min_workers=strategy.min_workers,
            max_workers=strategy.max_workers,
            effective_workers=effective,
            pending_count=0,
            claimed_count=0,
            running_count=0,
            success_count=0,
            failure_count=0,
            subtask_success_count=0,
            subtask_failure_count=0,
            error_rate=0,
            matched_rule={},
            avg_latency_ms=0,
            decision_reason=reason,
            recorded_at=now,
        )
        self._last_effective_workers = effective

    async def _acquire_scope_lease(
        self,
        scope: WorkerScope,
        strategy: WorkerStrategy,
        now_utc: datetime,
    ) -> bool:
        if not hasattr(self._dispatch_store, "acquire_scope_lease"):
            return True
        lease_seconds = max(
            strategy.adjust_interval_seconds,
            min(strategy.stale_execution_seconds, 300),
            60,
        )
        return bool(
            await self._dispatch_store.acquire_scope_lease(
                source_id=scope.source_id,
                provider_id=scope.provider_id,
                model_id=scope.model_id,
                worker_id=self._worker_id,
                now_utc=now_utc,
                lease_seconds=lease_seconds,
            ),
        )


def _parse_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _ensure_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, value))


def _capacity_effective_workers(
    latest: Mapping[str, Any] | None,
    strategy: WorkerStrategy,
) -> int:
    value: Any = (
        latest.get("effective_workers")
        if isinstance(latest, Mapping)
        else strategy.baseline_workers
    )
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = strategy.baseline_workers
    return _clamp(parsed, strategy.min_workers, strategy.max_workers)


def _capacity_adjustment_is_due(
    latest: Mapping[str, Any] | None,
    strategy: WorkerStrategy,
    now: datetime,
) -> bool:
    latest_at = _capacity_created_at(latest)
    return (
        latest_at is None
        or (now - latest_at).total_seconds()
        >= strategy.adjust_interval_seconds
    )


def _worker_count(feedback, key):
    return int(feedback.get(key) or 0)


def _idle_reset_candidate(latest, since):
    created = _capacity_created_at(latest)
    return (
        created is not None
        and created <= since
        and latest.get("decision_reason") != "idle_reset"
    )


async def _wait_for_next_loop_tick(
    stop_event: asyncio.Event,
    interval_seconds: int,
) -> None:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
    except asyncio.TimeoutError:
        return


def _capacity_created_at(latest: Mapping[str, Any] | None) -> datetime | None:
    if not isinstance(latest, Mapping):
        return None
    parsed = _parse_datetime(latest.get("created_at"))
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=_BEIJING_TZ).astimezone(timezone.utc)
    return parsed.astimezone(timezone.utc)


def _match_error_rate_rule(
    rules: list[dict[str, Any]],
    error_rate: float,
) -> dict[str, Any]:
    for rule in rules:
        min_rate = float(rule.get("min_error_rate", 0) or 0)
        raw_max = rule.get("max_error_rate")
        max_rate = None if raw_max is None else float(raw_max)
        # Equal bounds encode an exact match in existing strategies, including 0%.
        if max_rate == min_rate:
            if error_rate == min_rate:
                return dict(rule)
        elif error_rate >= min_rate and (
            max_rate is None or error_rate < max_rate
        ):
            return dict(rule)
    return {"operation": "hold", "value": 0, "reason": "no_matching_rule"}


def _apply_worker_rule(
    previous: int,
    rule: Mapping[str, Any],
    strategy: WorkerStrategy,
) -> tuple[int, str]:
    operation = str(rule.get("operation") or "hold").strip().lower()
    value = float(rule.get("value") or 0)
    if operation in {"add", "+"}:
        next_value = previous + int(value)
    elif operation in {"subtract", "sub", "-"}:
        next_value = previous - int(value)
    elif operation in {"multiply", "mul", "*"}:
        next_value = int(previous * value)
    elif operation in {"divide", "div", "/"}:
        next_value = previous if value == 0 else int(previous / value)
    elif operation == "set":
        next_value = int(value)
    else:
        next_value = previous
    reason = str(rule.get("reason") or operation or "hold")
    return (
        _clamp(next_value, strategy.min_workers, strategy.max_workers),
        reason,
    )


def _default_worker_id() -> str:
    return f"scheduler:{socket.gethostname()}:{os.getpid()}:{uuid4()}"


def configured_dispatched_stale_seconds() -> int:
    return _positive_int_env(
        DISPATCHED_STALE_SECONDS_ENV,
        DEFAULT_DISPATCHED_STALE_SECONDS,
    )


def _positive_int_env(
    name: str,
    default: int,
) -> int:
    raw = os.environ.get(name)
    try:
        value = int(str(raw or "").strip())
    except ValueError:
        return default
    return value if value > 0 else default


_scheduling_service: Optional[CronSchedulingService] = None


def get_cron_scheduling_service() -> CronSchedulingService:
    """Return the singleton cron scheduling service."""
    global _scheduling_service
    if _scheduling_service is None:
        _scheduling_service = CronSchedulingService(
            dispatched_stale_seconds=configured_dispatched_stale_seconds(),
        )
    return _scheduling_service
