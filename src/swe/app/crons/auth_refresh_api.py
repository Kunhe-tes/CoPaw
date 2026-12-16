# -*- coding: utf-8 -*-
"""Internal trigger for a scheduled sweep of stored cron authorization."""

import asyncio
import logging
import os
from contextvars import Context
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from time import monotonic

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..tenant_context import bind_tenant_context
from .auth_repository import CronAuthRepository
from .auth_state import _issue_token_for_state, _raise_if_user_info_expired

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal/cron/auth", tags=["internal-cron-auth"])
_PAGE_SIZE = 200
_LOCK_NAME = "cron_auth_refresh_all"
_MIN_QPS = 0.1
_MAX_QPS = 10


class RefreshRequest(BaseModel):
    expires_within_minutes: int = Field(ge=0, le=7 * 24 * 60)
    qps: float = Field(ge=_MIN_QPS, le=_MAX_QPS, allow_inf_nan=False)


class RefreshSummary(BaseModel):
    scanned: int = 0
    refreshed: int = 0
    skipped: int = 0
    conflicted: int = 0
    failed: int = 0


class _IssueRateLimiter:
    def __init__(self, qps: float):
        self.interval = 1 / qps
        self.last_started = 0.0

    async def wait(self) -> None:
        now = monotonic()
        delay = self.last_started + self.interval - now
        if delay > 0:
            await asyncio.sleep(delay)
        self.last_started = monotonic()


async def _refresh_row(
    repository: CronAuthRepository,
    scope_id: bytes,
    summary: RefreshSummary,
    rate_limiter: _IssueRateLimiter,
) -> None:
    summary.scanned += 1
    try:
        row = await repository.get(scope_id)
        if row is None:
            summary.skipped += 1
            return
        state = repository.state_from_row(row)
        if not state.user_info:
            logger.info(
                "Cron auth cache miss scope_id=%s reason=user_info_missing",
                scope_id.decode("utf-8", errors="replace"),
            )
            summary.skipped += 1
            return
        try:
            _raise_if_user_info_expired(state)
        except ValueError:
            logger.info(
                "Cron auth cache miss scope_id=%s reason=user_info_expired",
                scope_id.decode("utf-8", errors="replace"),
            )
            summary.skipped += 1
            return
        logger.info(
            "Cron auth cache hit scope_id=%s cache=user_info",
            scope_id.decode("utf-8", errors="replace"),
        )
        # Historical rows may only have an exact storage key.
        with bind_tenant_context(
            tenant_id=row["tenant_id"] or row["storage_scope_id"],
            source_id=row["source_id"],
        ):
            await rate_limiter.wait()
            issuance = asyncio.create_task(_issue_token_for_state(state))
            try:
                resolved = await asyncio.shield(issuance)
            except asyncio.CancelledError:
                # The private synchronous issuer can still be running in a thread.
                # Keep the sweep lock until it exits.
                await asyncio.gather(issuance, return_exceptions=True)
                raise
        if not resolved.token or not resolved.cookie_header:
            summary.failed += 1
        elif await repository.update_issued_token(scope_id, row, state):
            summary.refreshed += 1
        else:
            summary.conflicted += 1
    except Exception as exc:
        # Private issuer and driver exceptions may contain credentials.
        logger.warning(
            "Cron auth batch row failed error=%s",
            type(exc).__name__,
        )
        summary.failed += 1


async def _sweep(
    db,
    summary: RefreshSummary,
    expires_within_minutes: int,
    qps: float,
) -> None:
    repository = CronAuthRepository(db)
    rate_limiter = _IssueRateLimiter(qps)
    expires_before = (
        datetime.now(timezone.utc) + timedelta(minutes=expires_within_minutes)
    ).replace(tzinfo=None)
    after = None
    async with db.named_lock(_LOCK_NAME, timeout=0):
        while True:
            scope_ids = await repository.list_refresh_scope_ids(
                after,
                _PAGE_SIZE,
                expires_before,
            )
            for scope_id in scope_ids:
                await _refresh_row(
                    repository,
                    scope_id,
                    summary,
                    rate_limiter,
                )
            if len(scope_ids) < _PAGE_SIZE:
                return
            after = scope_ids[-1]


async def _run_sweep(
    db,
    expires_within_minutes: int,
    qps: float,
) -> None:
    summary = RefreshSummary()
    started = monotonic()
    outcome = "completed"
    try:
        await _sweep(db, summary, expires_within_minutes, qps)
    except asyncio.CancelledError:
        outcome = "cancelled"
        raise
    except Exception as exc:
        if isinstance(exc, TimeoutError) and str(exc) == (
            f"Failed to acquire database lock: {_LOCK_NAME}"
        ):
            outcome = "already_running"
        else:
            outcome = "error"
            logger.warning(
                "Cron auth batch interrupted error=%s",
                type(exc).__name__,
            )
    finally:
        logger.info(
            "Cron auth batch outcome=%s scanned=%d refreshed=%d skipped=%d "
            "conflicted=%d failed=%d duration_ms=%d",
            outcome,
            summary.scanned,
            summary.refreshed,
            summary.skipped,
            summary.conflicted,
            summary.failed,
            round((monotonic() - started) * 1000),
        )


def _is_direct_scheduler_request(request: Request) -> bool:
    # An uncredentialed trigger belongs on a direct, private listener.
    # Never admit browser or forwarded requests based on their claimed IP.
    if request.client is None or any(
        name in request.headers
        for name in (
            "origin",
            "forwarded",
            "x-forwarded-for",
            "x-forwarded-host",
            "x-forwarded-proto",
        )
    ):
        return False
    try:
        address = ip_address(request.client.host)
        configured = os.getenv("SWE_CRON_AUTH_REFRESH_ALLOWED_IPS", "")
        allowed = {
            ip_address(ip.strip())
            for ip in configured.split(",")
            if ip.strip()
        }
    except ValueError:
        return False
    return address.is_loopback or address in allowed


@router.post("/refresh-tokens", status_code=202)
async def refresh_tokens(
    request: Request,
    payload: RefreshRequest,
) -> dict[str, str]:
    """Accept one background sweep from a direct scheduler connection."""
    if not _is_direct_scheduler_request(request):
        raise HTTPException(403, "cron_auth_scheduler_access_denied")
    db = getattr(request.app.state, "db_connection", None)
    if db is None or not db.is_connected:
        raise HTTPException(503, "cron_auth_database_unavailable")

    task = getattr(request.app.state, "cron_auth_refresh_task", None)
    if task is not None and not task.done():
        raise HTTPException(409, "cron_auth_refresh_already_running")
    request.app.state.cron_auth_refresh_task = asyncio.create_task(
        _run_sweep(db, payload.expires_within_minutes, payload.qps),
        context=Context(),
        name="cron-auth-refresh",
    )
    return {"status": "accepted"}
