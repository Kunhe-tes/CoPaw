# -*- coding: utf-8 -*-
"""MCP 版本管理 API 路由（与 skill_versions.py 对称）."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request

from ..deps import decode_user_name, require_source_id
from ...utils.logging_utils import log_params
from ...marketplace.fs import get_mcp_dir, load_index, save_index
from ...marketplace.mcp_version_service import MCPVersionService
from ...marketplace.version_models import (
    VersionCompareRequest,
    VersionCompareResult,
)

router = APIRouter()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def _acquire_mcp_market_lock(db, source_id: str):
    """Translate a disconnect while acquiring the shared lock into HTTP 503."""
    try:
        async with db.named_lock(f"market-source:{source_id}"):
            yield
    except Exception as exc:
        if not db.is_connected:
            raise HTTPException(
                status_code=503,
                detail="Database unavailable",
            ) from exc
        raise


def _require_manager(x_manager: Optional[str]) -> None:
    if x_manager != "true":
        raise HTTPException(status_code=403, detail="Manager access required")


def _get_service(request: Request) -> MCPVersionService:
    marketplace = request.app.state.marketplace
    return MCPVersionService(marketplace.marketplace_root)


def _validate_item_exists(
    svc: MCPVersionService,
    source_id: str,
    item_id: str,
) -> None:
    items = load_index(svc.marketplace_root, source_id)
    found = any(i.item_id == item_id and i.item_type == "mcp" for i in items)
    if not found:
        raise HTTPException(
            status_code=404,
            detail=f"MCP item {item_id} not found",
        )


async def _get_current_mcp_metadata(db, source_id: str, item_id: str) -> dict:
    if not db.is_connected:
        raise HTTPException(status_code=503, detail="Database unavailable")
    metadata = await db.fetch_one(
        """
        SELECT version, updator_id, updator_name
        FROM swe_marketplace_mcps
        WHERE source_id = %s AND item_id = %s AND status = 'active'
        """,
        (source_id, item_id),
    )
    if metadata is None:
        raise HTTPException(status_code=404, detail="MCP metadata not found")
    return metadata


def _update_mcp_index_for_version(
    svc,
    source_id: str,
    item_id: str,
    version_id: str,
) -> None:
    items = load_index(svc.marketplace_root, source_id)
    item = next((entry for entry in items if entry.item_id == item_id), None)
    if item is None:
        raise RuntimeError(f"MCP item {item_id} disappeared during switch")

    item.version = version_id
    item.updated_at = datetime.now(timezone.utc).isoformat()
    manifest = svc._load_manifest(source_id, item_id)
    target = next(
        (
            version
            for version in manifest.versions
            if version.version_id == version_id
        ),
        None,
    )
    if target is not None:
        if target.source_user_id:
            item.creator_id = target.source_user_id
            item.creator_name = (
                target.source_user_name or target.source_user_id
            )
        elif target.created_by:
            item.creator_id = target.created_by
            item.creator_name = target.created_by_name or target.created_by
    save_index(svc.marketplace_root, source_id, items)


async def _update_mcp_database_version(
    db,
    source_id: str,
    item_id: str,
    version_id: str,
    metadata: dict,
    user_id: Optional[str],
    user_name: Optional[str],
) -> None:
    await db.execute(
        """
        UPDATE swe_marketplace_mcps
        SET version = %s, updator_id = %s, updator_name = %s,
            updated_at = CURRENT_TIMESTAMP
        WHERE source_id = %s AND item_id = %s
        """,
        (
            version_id,
            user_id or metadata.get("updator_id") or "",
            decode_user_name(user_name) or metadata.get("updator_name") or "",
            source_id,
            item_id,
        ),
    )


def _compensate_mcp_version_switch(
    svc,
    source_id: str,
    item_id: str,
    mcp_dir,
    previous_version: Optional[str],
    items_before,
) -> None:
    if previous_version:
        svc.switch_version(source_id, item_id, previous_version, mcp_dir)
    save_index(svc.marketplace_root, source_id, items_before)


@router.get("/market/mcp/{item_id}/versions")
async def list_mcp_versions(
    item_id: str,
    request: Request,
    x_source_id: Optional[str] = Header(default=None, alias="X-Source-Id"),
):
    """列出某 MCP 条目的所有版本（按时间倒序）."""
    source_id = require_source_id(x_source_id)

    log_params(logger, request.method, request.url.path, item_id=item_id)

    svc = _get_service(request)
    _validate_item_exists(svc, source_id, item_id)
    return svc.list_versions(source_id, item_id)


@router.post("/market/mcp/{item_id}/versions/{version_id}/switch")
async def switch_mcp_version(
    item_id: str,
    version_id: str,
    request: Request,
    x_source_id: Optional[str] = Header(default=None, alias="X-Source-Id"),
    x_manager: Optional[str] = Header(default=None, alias="X-Manager"),
    x_user_id: Optional[str] = Header(default=None, alias="X-User-Id"),
    x_user_name: Optional[str] = Header(default=None, alias="X-User-Name"),
):
    """切换 MCP 当前版本（管理员）；R8：同步更新 MarketItem.creator."""
    source_id = require_source_id(x_source_id)
    _require_manager(x_manager)

    log_params(
        logger,
        request.method,
        request.url.path,
        item_id=item_id,
        version_id=version_id,
    )

    svc = _get_service(request)
    marketplace = request.app.state.marketplace
    db = marketplace.db
    if not db.is_connected:
        raise HTTPException(status_code=503, detail="Database unavailable")
    async with _acquire_mcp_market_lock(db, source_id):
        _validate_item_exists(svc, source_id, item_id)
        metadata = await _get_current_mcp_metadata(db, source_id, item_id)

        items_before = load_index(svc.marketplace_root, source_id)
        mcp_dir = get_mcp_dir(svc.marketplace_root, source_id, item_id)
        result = svc.switch_version(source_id, item_id, version_id, mcp_dir)
        if not result["success"]:
            raise HTTPException(
                status_code=400,
                detail=result.get("message", "switch failed"),
            )

        try:
            # R8: keep selected snapshot provenance in NAS; TDSQL updater fields
            # identify the operator performing this switch.
            _update_mcp_index_for_version(svc, source_id, item_id, version_id)
            # The market list is served from TDSQL, so keep its current version
            # and updater aligned with the selected snapshot.
            await _update_mcp_database_version(
                db,
                source_id,
                item_id,
                version_id,
                metadata,
                x_user_id,
                x_user_name,
            )
        except Exception as exc:
            previous_version = (
                result.get("previous_version") or metadata["version"]
            )
            try:
                _compensate_mcp_version_switch(
                    svc,
                    source_id,
                    item_id,
                    mcp_dir,
                    previous_version,
                    items_before,
                )
            except Exception:
                logger.exception(
                    "Failed to compensate MCP version switch after synchronization failure: item_id=%s",
                    item_id,
                )
            logger.exception(
                "Failed to synchronize MCP version switch: item_id=%s",
                item_id,
            )
            raise HTTPException(
                status_code=503,
                detail="Failed to synchronize MCP version with market database",
            ) from exc

        return result


@router.post(
    "/market/mcp/{item_id}/versions/compare",
    response_model=VersionCompareResult,
)
async def compare_mcp_versions(
    item_id: str,
    compare_request: VersionCompareRequest,
    request: Request,
    x_source_id: Optional[str] = Header(default=None, alias="X-Source-Id"),
):
    """比对两个 MCP 版本（仅 mcp.json，与 skill_versions.compare_versions 对称）."""
    source_id = require_source_id(x_source_id)

    log_params(
        logger,
        request.method,
        request.url.path,
        item_id=item_id,
        base_version_id=compare_request.base_version_id,
        target_version_id=compare_request.target_version_id,
    )

    svc = _get_service(request)
    _validate_item_exists(svc, source_id, item_id)

    try:
        return svc.compare_versions(
            source_id,
            item_id,
            compare_request.base_version_id,
            compare_request.target_version_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.delete("/market/mcp/{item_id}/versions/{version_id}")
async def delete_mcp_version(
    item_id: str,
    version_id: str,
    request: Request,
    x_source_id: Optional[str] = Header(default=None, alias="X-Source-Id"),
    x_manager: Optional[str] = Header(default=None, alias="X-Manager"),
):
    """删除某个 MCP 版本快照（管理员；拒删 current/initial）."""
    source_id = require_source_id(x_source_id)
    _require_manager(x_manager)

    log_params(
        logger,
        request.method,
        request.url.path,
        item_id=item_id,
        version_id=version_id,
    )

    svc = _get_service(request)
    _validate_item_exists(svc, source_id, item_id)

    result = svc.delete_version(source_id, item_id, version_id)
    if not result["success"]:
        raise HTTPException(
            status_code=400,
            detail=result.get("message", "delete failed"),
        )
    return result
