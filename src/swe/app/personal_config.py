# -*- coding: utf-8 -*-
"""Tenant-wide per-user Answer Closure Assessment preferences."""

import logging
import json
import hashlib
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict

from swe.config.context import (
    is_valid_identity_value,
    resolve_request_effective_tenant_id,
    resolve_runtime_identity,
    resolve_storage_tenant_id,
)
from swe.config.config import agent_config_file_lock
from swe.config.utils import load_config
from swe.constant import WORKING_DIR
from ..runtime_workers import run_runtime_state_work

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
    """Persist tenant-wide user preferences in the default agent.json."""

    def __init__(self, working_dir=None):
        self.working_dir = Path(working_dir or WORKING_DIR).expanduser()

    def _agent_config_path(self, source_id, tenant_id):
        logical_source, logical_tenant, _ = identity(
            source_id,
            tenant_id,
            "personal-config-path-user",
        )
        storage_tenant = resolve_storage_tenant_id(
            logical_tenant,
            logical_source,
        )
        if len(storage_tenant.encode("utf-8")) > 200:
            tenant_key = hashlib.sha256(
                f"{logical_source}\0{logical_tenant}".encode("utf-8"),
            ).hexdigest()
            tenant_dir = (
                self.working_dir / ".personal-config-scopes" / tenant_key
            )
        else:
            tenant_dir = self.working_dir / storage_tenant
        root_config_path = tenant_dir / "config.json"
        if root_config_path.is_file():
            root_config = load_config(root_config_path)
            agent_ref = root_config.agents.profiles.get("default")
            if agent_ref is None:
                raise RuntimeError("Default agent config is unavailable")
            workspace_dir = Path(agent_ref.workspace_dir).expanduser()
        else:
            workspace_dir = tenant_dir / "workspaces" / "default"
        return workspace_dir / "agent.json"

    @staticmethod
    def _read_preferences(agent_config_path):
        if not agent_config_path.is_file():
            return {}
        with open(agent_config_path, "r", encoding="utf-8") as config_file:
            data = json.load(config_file)
        preferences = data.get("personal_answer_closure_assessments", {})
        if not isinstance(preferences, dict):
            raise ValueError("Invalid personal config data")
        return preferences

    @staticmethod
    def _write_data(agent_config_path, data):
        agent_config_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = agent_config_path.with_suffix(".json.tmp")
        with open(temporary_path, "w", encoding="utf-8") as config_file:
            json.dump(data, config_file, ensure_ascii=False, indent=2)
        temporary_path.replace(agent_config_path)

    def _get_preference(self, source_id, tenant_id, user_id):
        agent_config_path = self._agent_config_path(source_id, tenant_id)
        with agent_config_file_lock(agent_config_path):
            value = self._read_preferences(agent_config_path).get(
                user_id,
                "inherit",
            )
        if value not in ("inherit", "on", "off"):
            raise ValueError("Invalid personal config data")
        return value

    def _set_preference(self, source_id, tenant_id, user_id, preference):
        agent_config_path = self._agent_config_path(source_id, tenant_id)
        with agent_config_file_lock(agent_config_path):
            data = {}
            if agent_config_path.is_file():
                with open(
                    agent_config_path, "r", encoding="utf-8",
                ) as config_file:
                    data = json.load(config_file)
            preferences = data.get("personal_answer_closure_assessments", {})
            if not isinstance(preferences, dict):
                raise ValueError("Invalid personal config data")
            if preference == "inherit":
                preferences.pop(user_id, None)
            else:
                preferences[user_id] = preference
            data["personal_answer_closure_assessments"] = preferences
            self._write_data(agent_config_path, data)

    async def get_preference(
        self,
        source_id,
        tenant_id,
        user_id,
    ) -> Preference:
        logical_source, logical_tenant, logical_user = identity(
            source_id,
            tenant_id,
            user_id,
        )
        try:
            return await run_runtime_state_work(
                self._get_preference,
                logical_source,
                logical_tenant,
                logical_user,
            )
        except OSError as exc:
            raise RuntimeError("Personal config storage unavailable") from exc

    async def set_preference(self, source_id, tenant_id, user_id, preference):
        logical_source, logical_tenant, logical_user = identity(
            source_id,
            tenant_id,
            user_id,
        )
        try:
            await run_runtime_state_work(
                self._set_preference,
                logical_source,
                logical_tenant,
                logical_user,
                preference,
            )
        except OSError as exc:
            raise RuntimeError("Personal config storage unavailable") from exc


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
