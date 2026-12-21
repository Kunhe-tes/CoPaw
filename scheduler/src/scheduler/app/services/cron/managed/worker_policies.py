# -*- coding: utf-8 -*-
"""Read and edit the time assignments of an existing model worker policy."""

import hashlib
import json
import math
from typing import Annotated, Literal

from mysql.connector.errors import IntegrityError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from ..dispatch_intent_service import (
    _clock_minutes,
    _parse_json,
    _resolved_worker_strategy,
)
from .storage import transaction

POLICIES = "swe_cron_dispatch_model_worker_policy"
STRATEGIES = "swe_cron_dispatch_worker_strategy"
DEFAULT_STRATEGY_ID = "default"
STRATEGY_COLUMNS = (
    "strategy_id",
    "description",
    "min_workers",
    "baseline_workers",
    "max_workers",
    "adjust_interval_seconds",
    "feedback_window_seconds",
    "stale_execution_seconds",
    "error_rate_rules",
)
STRATEGY_KEY = "strategy_id COLLATE utf8mb4_bin=%s"
POLICY_KEY = (
    "source_id COLLATE utf8mb4_bin=%s AND provider_id COLLATE utf8mb4_bin=%s "
    "AND model_id COLLATE utf8mb4_bin=%s"
)
CLOCK = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
MAX_SQL_INT = 2_147_483_647
PositiveSqlInt = Annotated[int, Field(strict=True, ge=1, le=MAX_SQL_INT)]
FailureRate = Annotated[float, Field(ge=0, le=1)]


class PolicyConflict(Exception):
    pass


class WorkerPolicyWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_time: str = Field(pattern=CLOCK)
    end_time: str = Field(pattern=CLOCK)
    strategy_id: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def different_times(self):
        if self.start_time == self.end_time:
            raise ValueError("worker_policy_empty_window")
        return self


class WorkerPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    default_strategy_id: str = Field(min_length=1, max_length=64)
    strategy_schedule: list[WorkerPolicyWindow] = Field(max_length=1440)


class WorkerStrategyRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_error_rate: FailureRate
    max_error_rate: FailureRate | None = None
    operation: Literal["hold", "add", "subtract", "multiply", "divide", "set"]
    value: float = Field(default=0.0, ge=0, le=MAX_SQL_INT)
    reason: str = Field(default="", max_length=255)

    @model_validator(mode="after")
    def validate_adjustment(self):
        if (
            self.max_error_rate is not None
            and self.min_error_rate > self.max_error_rate
        ):
            raise ValueError("worker_strategy_rule_range_invalid")
        if (
            self.operation in {"add", "subtract", "set"}
            and not self.value.is_integer()
        ):
            raise ValueError("worker_strategy_rule_requires_integer")
        if self.operation in {"multiply", "divide"} and self.value == 0:
            raise ValueError("worker_strategy_rule_factor_invalid")
        if self.operation == "divide" and not math.isfinite(
            MAX_SQL_INT / self.value
        ):
            raise ValueError("worker_strategy_rule_factor_invalid")
        return self


class WorkerStrategyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_id: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=64),
    ]
    description: str = Field(default="", max_length=255)
    min_workers: PositiveSqlInt
    baseline_workers: PositiveSqlInt
    max_workers: PositiveSqlInt
    adjust_interval_seconds: PositiveSqlInt
    feedback_window_seconds: PositiveSqlInt
    stale_execution_seconds: PositiveSqlInt
    error_rate_rules: list[WorkerStrategyRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_worker_limits(self):
        if not self.strategy_id.isprintable():
            raise ValueError("worker_strategy_invalid_id")
        if not self.min_workers <= self.baseline_workers <= self.max_workers:
            raise ValueError("worker_strategy_worker_limits_invalid")
        return self


class WorkerStrategyUpdate(WorkerStrategyCreate):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


def _strategy_values(strategy):
    values = strategy.model_dump()
    values["error_rate_rules"] = json.dumps(values["error_rate_rules"])
    return tuple(values[name] for name in STRATEGY_COLUMNS)


def _strategy_record(row):
    strategy = _resolved_worker_strategy(row, row["strategy_id"], {})
    strategy.update(
        description=row["description"], enabled=bool(row["enabled"])
    )
    if not isinstance(strategy["error_rate_rules"], list):
        strategy["error_rate_rules"] = []
    return {**strategy, "revision": _digest(strategy)}


async def list_worker_strategies(db):
    rows = await db.fetch_all(
        f"SELECT {','.join(STRATEGY_COLUMNS)},enabled FROM {STRATEGIES} ORDER BY strategy_id",
    )
    return [_strategy_record(row) for row in rows]


async def _lock_strategy(tx, strategy_id, revision):
    row = await tx.fetch_one(
        f"SELECT {','.join(STRATEGY_COLUMNS)},enabled FROM {STRATEGIES} "
        f"WHERE {STRATEGY_KEY} FOR UPDATE",
        (strategy_id,),
    )
    if row is None:
        raise LookupError("worker_strategy_not_found")
    if _strategy_record(row)["revision"] != revision:
        raise PolicyConflict("worker_strategy_revision_conflict")


async def create_worker_strategy(db, strategy: WorkerStrategyCreate):
    if strategy.strategy_id.casefold() == DEFAULT_STRATEGY_ID:
        raise PolicyConflict("worker_strategy_reserved_id")
    try:
        async with transaction(db) as tx:
            await tx.execute(
                f"INSERT INTO {STRATEGIES} ({','.join(STRATEGY_COLUMNS)},enabled) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,1)",
                _strategy_values(strategy),
            )
            # 按调度查询实际使用的列排序规则检查新记录是否会成为隐式默认策略。
            default = await tx.fetch_one(
                f"SELECT strategy_id FROM {STRATEGIES} WHERE strategy_id=%s",
                (DEFAULT_STRATEGY_ID,),
            )
            if default and default["strategy_id"] == strategy.strategy_id:
                raise PolicyConflict("worker_strategy_reserved_id")
    except IntegrityError as exc:
        if exc.errno != 1062:
            raise
        raise PolicyConflict("worker_strategy_already_exists") from exc
    return {
        "strategy_id": strategy.strategy_id,
        "description": strategy.description,
    }


async def update_worker_strategy(db, update):
    async with transaction(db) as tx:
        await _lock_strategy(tx, update.strategy_id, update.revision)
        assignments = ",".join(f"{name}=%s" for name in STRATEGY_COLUMNS[1:])
        await tx.execute(
            f"UPDATE {STRATEGIES} SET {assignments} WHERE {STRATEGY_KEY}",
            (*_strategy_values(update)[1:], update.strategy_id),
        )
        row = await tx.fetch_one(
            f"SELECT {','.join(STRATEGY_COLUMNS)},enabled FROM {STRATEGIES} "
            f"WHERE {STRATEGY_KEY}",
            (update.strategy_id,),
        )
        return _strategy_record(row)


async def delete_worker_strategy(db, strategy_id, revision):
    async with transaction(db) as tx:
        await _lock_strategy(tx, strategy_id, revision)
        # Holding the strategy lock prevents a concurrent policy save from binding it.
        policies = await tx.fetch_all(
            f"SELECT default_strategy_id,strategy_schedule FROM {POLICIES} "
            "WHERE default_strategy_id=%s OR strategy_schedule IS NOT NULL",
            (strategy_id,),
        )
        references = {DEFAULT_STRATEGY_ID}
        for policy in policies:
            references.add(policy["default_strategy_id"])
            windows = _valid_windows(_parse_json(policy["strategy_schedule"]))
            references.update(window["strategy_id"] for window in windows)
        # Match references with the same column collation used by runtime lookup.
        marks = ",".join(["%s"] * len(references))
        referenced = await tx.fetch_one(
            f"SELECT strategy_id FROM {STRATEGIES} WHERE {STRATEGY_KEY} "
            f"AND strategy_id IN ({marks})",
            (strategy_id, *sorted(references)),
        )
        if referenced:
            raise PolicyConflict("worker_strategy_in_use")
        await tx.execute(
            f"DELETE FROM {STRATEGIES} WHERE {STRATEGY_KEY}", (strategy_id,)
        )


def _key(scope):
    return scope.source_id, scope.provider_id, scope.model_id


async def _policy(db, scope, *, lock=False):
    row = await db.fetch_one(
        f"SELECT enabled,default_strategy_id,strategy_schedule FROM {POLICIES} "
        f"WHERE {POLICY_KEY}" + (" FOR UPDATE" if lock else ""),
        _key(scope),
    )
    if row is None:
        raise LookupError("worker_policy_not_found")
    return row


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True).encode()
    ).hexdigest()


def _revision(row, schedule):
    return _digest(
        [row["enabled"], row["default_strategy_id"], schedule],
    )


def _valid_windows(schedule):
    if not isinstance(schedule, list):
        return []
    windows = []
    for item in schedule:
        if not isinstance(item, dict):
            continue
        start = _clock_minutes(item.get("start_time"))
        end = _clock_minutes(item.get("end_time"))
        strategy = str(item.get("strategy_id") or "").strip()
        if start is None or end is None or start == end or not strategy:
            continue
        windows.append(
            {
                "start_time": f"{start // 60:02}:{start % 60:02}",
                "end_time": f"{end // 60:02}:{end % 60:02}",
                "strategy_id": strategy,
            }
        )
    return windows


async def read_worker_policy(db, scope):
    row = await _policy(db, scope)
    schedule = _parse_json(row["strategy_schedule"])
    strategies = await db.fetch_all(
        f"SELECT strategy_id,description FROM {STRATEGIES} WHERE enabled=1 ORDER BY strategy_id",
    )
    return {
        "enabled": bool(row["enabled"]),
        "default_strategy_id": row["default_strategy_id"],
        "strategy_schedule": _valid_windows(schedule),
        "revision": _revision(row, schedule),
        "strategies": strategies,
    }


async def read_worker_strategy(db, strategy_id):
    row = await db.fetch_one(
        "SELECT strategy_id,min_workers,baseline_workers,max_workers,"
        "adjust_interval_seconds,feedback_window_seconds,stale_execution_seconds,"
        f"error_rate_rules FROM {STRATEGIES} "
        "WHERE strategy_id COLLATE utf8mb4_bin=%s AND enabled=1",
        (strategy_id,),
    )
    if row is None:
        raise LookupError("worker_strategy_not_found")
    return _resolved_worker_strategy(row, strategy_id, {})


async def save_worker_policy(db, scope, update):
    async with transaction(db) as tx:
        row = await _policy(tx, scope, lock=True)
        if update.revision != _revision(
            row, _parse_json(row["strategy_schedule"])
        ):
            raise PolicyConflict("worker_policy_revision_conflict")
        ids = sorted(
            {
                update.default_strategy_id,
                *(item.strategy_id for item in update.strategy_schedule),
            },
        )
        placeholders = ",".join(["%s"] * len(ids))
        strategies = await tx.fetch_all(
            f"SELECT strategy_id FROM {STRATEGIES} WHERE enabled=1 "
            f"AND strategy_id IN ({placeholders}) FOR UPDATE",
            tuple(ids),
        )
        if {item["strategy_id"] for item in strategies} != set(ids):
            raise ValueError("worker_policy_invalid_strategy")
        schedule = [item.model_dump() for item in update.strategy_schedule]
        await tx.execute(
            f"UPDATE {POLICIES} SET default_strategy_id=%s,strategy_schedule=%s WHERE {POLICY_KEY}",
            (update.default_strategy_id, json.dumps(schedule), *_key(scope)),
        )
