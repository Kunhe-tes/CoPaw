# -*- coding: utf-8 -*-
"""Persistent per-user Answer Closure Assessment preference."""

import logging
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict

from swe.config.context import (
    is_valid_identity_value,
    resolve_request_effective_tenant_id,
    resolve_runtime_identity,
)

from .source_system_config.models import SOURCE_ID_MAX_LENGTH
from .source_system_config.runtime import is_answer_closure_assessment_enabled

Preference = Literal["inherit", "on", "off"]
logger = logging.getLogger(__name__)


class PersonalConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer_closure_assessment: Preference


def identity(
    source_id: object,
    tenant_id: object,
    user_id: object,
) -> tuple[str, str, str]:
    """Return the validated logical identity tuple used for persistence."""
    if not all(
        isinstance(value, str) for value in (source_id, tenant_id, user_id)
    ):
        raise ValueError("Invalid personal config identity")
    assert isinstance(source_id, str)
    assert isinstance(tenant_id, str)
    assert isinstance(user_id, str)
    if len(source_id) > SOURCE_ID_MAX_LENGTH:
        raise ValueError("Invalid personal config identity")
    try:
        logical_tenant, logical_source, _ = resolve_runtime_identity(
            tenant_id,
            source_id,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid personal config identity") from exc
    if (
        not isinstance(logical_tenant, str)
        or not isinstance(logical_source, str)
        or not is_valid_identity_value(logical_tenant)
        or not is_valid_identity_value(logical_source)
        or not is_valid_identity_value(user_id)
    ):
        raise ValueError("Invalid personal config identity")
    if logical_tenant == resolve_request_effective_tenant_id(
        "default",
        logical_source,
    ):
        logical_tenant = "default"
    return logical_source, logical_tenant, user_id


def _storage_identity(key: tuple[str, str, str]) -> tuple[bytes, bytes, bytes]:
    """Encode validated identity components for exact binary SQL matching."""
    source_id, tenant_id, user_id = key
    return (
        source_id.encode("utf-8"),
        tenant_id.encode("utf-8"),
        user_id.encode("utf-8"),
    )


def _legacy_tenant_id(source_id: str, tenant_id: str) -> bytes:
    """Reproduce the tenant key written before raw identity storage."""
    runtime_id = resolve_request_effective_tenant_id(tenant_id, source_id)
    assert runtime_id is not None
    return runtime_id.encode("utf-8")


def request_identity(request: Request) -> tuple[str, str, str]:
    try:
        return identity(
            getattr(request.state, "source_id", None),
            getattr(request.state, "effective_tenant_id", None)
            or getattr(request.state, "tenant_id", None),
            getattr(request.state, "user_id", None),
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "Personal config identity required") from exc


class PersonalConfigStore:
    def __init__(self, db):
        self.db = db

    def _database(self):
        if self.db is None or not getattr(self.db, "is_connected", False):
            raise RuntimeError("Personal config storage unavailable")
        return self.db

    async def _fetch_one(self, query, params):
        try:
            return await self._database().fetch_one(query, params)
        except Exception as exc:
            raise RuntimeError("Personal config storage unavailable") from exc

    async def _execute(self, query, params):
        try:
            return await self._database().execute(query, params)
        except Exception as exc:
            raise RuntimeError("Personal config storage unavailable") from exc

    async def get_preference(
        self,
        source_id,
        tenant_id,
        user_id,
    ) -> Preference:
        logical_key = identity(source_id, tenant_id, user_id)
        source, tenant, user = _storage_identity(logical_key)
        legacy_tenant = _legacy_tenant_id(logical_key[0], logical_key[1])
        row = await self._fetch_one(
            "SELECT preference FROM swe_personal_answer_closure_config "
            "WHERE source_id = %s AND tenant_id IN (%s, %s) AND user_id = %s "
            "ORDER BY tenant_id = %s DESC LIMIT 1",
            (source, tenant, legacy_tenant, user, tenant),
        )
        if row is None:
            return "inherit"
        value = row["preference"]
        if value not in ("on", "off"):
            raise ValueError("Invalid personal config data")
        return value

    async def set_preference(self, source_id, tenant_id, user_id, preference):
        logical_key = identity(source_id, tenant_id, user_id)
        key = _storage_identity(logical_key)
        if preference == "inherit":
            source, tenant, user = key
            legacy_tenant = _legacy_tenant_id(logical_key[0], logical_key[1])
            await self._execute(
                "DELETE FROM swe_personal_answer_closure_config "
                "WHERE source_id = %s AND tenant_id IN (%s, %s) AND user_id = %s",
                (source, tenant, legacy_tenant, user),
            )
        else:
            await self._execute(
                "INSERT INTO swe_personal_answer_closure_config "
                "(source_id, tenant_id, user_id, preference) VALUES (%s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE preference = VALUES(preference)",
                (*key, preference),
            )


def effective(preference: Preference, source_default: bool) -> bool:
    return source_default if preference == "inherit" else preference == "on"


async def response(request: Request, preference: Preference):
    source_id, _, _ = request_identity(request)
    service = getattr(request.app.state, "source_system_config_service", None)
    if service is None:
        raise HTTPException(503, "Source system config unavailable")
    config = await service.resolve_config(source_id)
    source_default = is_answer_closure_assessment_enabled(config)
    return {
        "answer_closure_assessment": {
            "preference": preference,
            "source_default": source_default,
            "effective": effective(preference, source_default),
        },
    }


async def resolve_turn_preference(
    workspace,
    request_context: dict,
    source_default: bool,
) -> bool:
    """Resolve once for a new Answer Turn, failing open on storage errors."""
    source_service = getattr(workspace, "_source_system_config_service", None)
    service = getattr(source_service, "personal_answer_closure_store", None)
    if service is None:
        return source_default
    context = request_context if isinstance(request_context, dict) else {}
    try:
        preference = await service.get_preference(
            context.get("source_id"),
            context.get("tenant_id"),
            context.get("user_id"),
        )
    except (
        Exception
    ) as exc:  # fail open so a preference outage cannot fail a turn
        logger.warning(
            "Personal Answer Closure preference unavailable error_type=%s",
            type(exc).__name__,
        )
        preference = "inherit"
    return effective(preference, source_default)
