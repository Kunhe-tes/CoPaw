# -*- coding: utf-8 -*-
"""Query and publish Workflow bindings independently of task management."""

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from .workflow.config_store import WorkflowConfigStore
from .workflow.models import WorkflowConfig

router = APIRouter(prefix="/cron", tags=["cron"])


def _workflow_store(request: Request) -> WorkflowConfigStore:
    store = getattr(request.app.state, "workflow_config_store", None)
    if store is None:
        raise HTTPException(
            status_code=503,
            detail="workflow configuration storage unavailable",
        )
    return store


@router.get(
    "/workflow-bindings/{skill_id}",
    response_model=WorkflowConfig,
)
async def get_workflow_binding(
    skill_id: str,
    request: Request,
) -> WorkflowConfig:
    from ..source_system_config.router import _require_manager

    _require_manager(request)
    source_id = getattr(request.state, "source_id", None)
    if not source_id:
        raise HTTPException(status_code=400, detail="source_id is required")
    try:
        return await _workflow_store(request).resolve_first_skill(
            source_id,
            skill_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put(
    "/workflow-bindings/{skill_id}",
    response_model=WorkflowConfig,
)
async def publish_workflow_binding(
    skill_id: str,
    definition: dict[str, Any],
    request: Request,
) -> WorkflowConfig:
    from pydantic import ValidationError

    from ..source_system_config.router import _require_manager

    _require_manager(request)
    source_id = getattr(request.state, "source_id", None)
    if not source_id:
        raise HTTPException(status_code=400, detail="source_id is required")
    try:
        return await _workflow_store(request).publish(
            source_id=source_id,
            skill_id=skill_id,
            definition=definition,
        )
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
