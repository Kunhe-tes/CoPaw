# -*- coding: utf-8 -*-
"""新版批次失败预览和人工重试，与旧 Intent 操作完全隔离。"""

import logging
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
)

from .managed_cron import caller_identity
from .managed_cron_management import (
    management_database,
    require_managed_runtime,
)
from ..services.cron.managed.batch_pause import (
    SkipRemainingConflict,
    preview_skip_remaining,
    set_batch_paused,
    skip_remaining,
)
from ..services.cron.managed.batch_retry import (
    BatchRetryConflict,
    BatchRetryService,
    ManagedBatchRetryRequest,
)
from ..services.cron.managed.contracts import (
    BatchFollowRequest,
    BatchWorkerRatioRequest,
)
from ..services.cron.managed.executions import incoming_b3_trace_id
from ..services.cron.managed.identity import CallerIdentity
from ..services.cron.managed.worker_cleanup import (
    WorkerCleanupTargets,
    cleanup_workers,
    worker_cleanup_targets,
)
from ..services.cron.managed.worker_policies import (
    PolicyConflict,
    WorkerPolicyUpdate,
    WorkerStrategyCreate,
    WorkerStrategyUpdate,
    create_worker_strategy,
    delete_worker_strategy,
    list_worker_strategies,
    read_worker_policy,
    read_worker_strategy,
    save_worker_policy,
    update_worker_strategy,
)
from ..services.cron.scheduling_service import (
    WorkerScope,
    get_cron_scheduling_service,
)

router = APIRouter(
    prefix="/scheduler/cron/managed-dispatch/batches",
    tags=["managed-batch-operations"],
)
logger = logging.getLogger(__name__)
worker_router = APIRouter(
    prefix="/scheduler/cron/managed-dispatch/workers",
    tags=["managed-batch-operations"],
)


def worker_policy_scope(
    provider_id: str = Query(min_length=1, max_length=128),
    model_id: str = Query(min_length=1, max_length=128),
    caller: CallerIdentity = Depends(caller_identity),
) -> WorkerScope:
    if not caller.is_manager:
        raise HTTPException(403, "cron_batch_manager_required")
    if provider_id != provider_id.strip() or model_id != model_id.strip():
        raise HTTPException(422, "worker_policy_invalid_scope")
    return WorkerScope(
        source_id=caller.source_id,
        provider_id=provider_id,
        model_id=model_id,
    )


def _is_worker_admin(request: Request) -> bool:
    return request.headers.get("x-user-role", "").strip().lower() == "admin"


def _can_edit_worker_policy(request: Request, scope: WorkerScope) -> bool:
    return scope.source_id != "default" or _is_worker_admin(request)


@worker_router.get("/policy", summary="查看模型策略与当前生效参数")
async def worker_policy_details(
    request: Request,
    scope: WorkerScope = Depends(worker_policy_scope),
    db=Depends(management_database),
    runtime=Depends(get_cron_scheduling_service),
):
    try:
        settings = await read_worker_policy(db, scope)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    now = datetime.now(timezone.utc)
    strategy = await runtime._resolve_worker_strategy(scope, now)
    return {
        **settings,
        "active_strategy": strategy.model_dump(),
        "checked_at": now,
        "editable": _can_edit_worker_policy(request, scope),
    }


@worker_router.post(
    "/strategies",
    status_code=201,
    summary="添加全局 Worker 策略",
)
async def add_worker_strategy(
    body: WorkerStrategyCreate,
    request: Request,
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    # 全局策略的维护权限已从超级管理员下放到任务管理者（经理）。
    if not caller.is_manager:
        raise HTTPException(403, "cron_batch_manager_required")
    try:
        return await create_worker_strategy(db, body)
    except PolicyConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@worker_router.get("/strategies", summary="查看全局 Worker 策略")
async def worker_strategy_catalog(
    request: Request,
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    if not caller.is_manager:
        raise HTTPException(403, "cron_batch_manager_required")
    # 该接口本身已要求 manager 身份，因此调用方均具备维护权限。
    return {
        "editable": True,
        "items": await list_worker_strategies(db),
    }


@worker_router.put("/strategies", summary="修改全局 Worker 策略")
async def edit_worker_strategy(
    body: WorkerStrategyUpdate,
    request: Request,
    strategy_id: str = Query(min_length=1, max_length=64),
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    # 全局策略的维护权限已从超级管理员下放到任务管理者（经理）。
    if not caller.is_manager:
        raise HTTPException(403, "cron_batch_manager_required")
    if strategy_id != body.strategy_id:
        raise HTTPException(422, "worker_strategy_id_mismatch")
    try:
        return await update_worker_strategy(db, body)
    except PolicyConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@worker_router.delete(
    "/strategies",
    status_code=204,
    summary="删除未被引用的 Worker 策略",
)
async def remove_worker_strategy(
    request: Request,
    strategy_id: str = Query(min_length=1, max_length=64),
    revision: str = Query(pattern=r"^[0-9a-f]{64}$"),
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    # 全局策略的维护权限已从超级管理员下放到任务管理者（经理）。
    if not caller.is_manager:
        raise HTTPException(403, "cron_batch_manager_required")
    try:
        await delete_worker_strategy(db, strategy_id, revision)
    except PolicyConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(status_code=204)


@worker_router.get("/strategies/detail", summary="查看可选 Worker 策略详情")
async def worker_strategy_details(
    strategy_id: str = Query(min_length=1, max_length=64),
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    if not caller.is_manager:
        raise HTTPException(403, "cron_batch_manager_required")
    try:
        return await read_worker_strategy(db, strategy_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@worker_router.put(
    "/policy",
    status_code=204,
    summary="保存模型策略的每日应用时段",
)
async def update_worker_policy(
    request: Request,
    body: WorkerPolicyUpdate,
    scope: WorkerScope = Depends(worker_policy_scope),
    db=Depends(management_database),
):
    if not _can_edit_worker_policy(request, scope):
        raise HTTPException(403, "worker_policy_global_admin_required")
    try:
        await save_worker_policy(db, scope, body)
    except PolicyConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(status_code=204)


def batch_service(request: Request, db=Depends(management_database)):
    worker = getattr(request.app.state, "managed_cron_worker", None)
    return BatchRetryService(
        db,
        retry_overrides=getattr(worker, "retry_overrides", None),
    )


def batch_error(exc):
    if isinstance(exc, SkipRemainingConflict):
        return HTTPException(409, str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(403, "cron_batch_manager_required")
    if isinstance(exc, LookupError):
        return HTTPException(404, "cron_batch_or_member_not_found")
    if isinstance(exc, BatchRetryConflict):
        return HTTPException(409, "cron_retry_request_content_conflict")
    if isinstance(exc, ValueError):
        return HTTPException(400, "invalid_cron_batch_request")
    return HTTPException(503, "cron_batch_storage_unavailable")


@worker_router.get("/cleanup", summary="预览要清理的当前 Worker 占用")
async def preview_worker_cleanup(
    provider_id: str | None = Query(default=None, max_length=128),
    model_id: str | None = Query(default=None, max_length=128),
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    try:
        return await worker_cleanup_targets(db, caller, provider_id, model_id)
    except Exception as exc:
        raise batch_error(exc) from exc


@worker_router.post("/cleanup", summary="清理已确认的 Worker 占用")
async def confirm_worker_cleanup(
    body: WorkerCleanupTargets,
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    try:
        return await cleanup_workers(db, caller, body)
    except Exception as exc:
        raise batch_error(exc) from exc


@router.get("/{batch_id}/failures", summary="查看新版批次当前失败成员及分类")
async def failures(
    batch_id: str,
    types: list[str] = Query(default=[]),
    offset: int = Query(default=0, ge=0),
    caller: CallerIdentity = Depends(caller_identity),
    service=Depends(batch_service),
):
    """仅可信 manager/admin 查询本来源；统计整批，按偏移量预览匹配成员。"""
    try:
        return await service.preview(caller, batch_id, types, offset=offset)
    except Exception as exc:
        raise batch_error(exc) from exc


@router.post(
    "/{batch_id}/retry",
    summary="人工重试新版批次失败成员",
    dependencies=[Depends(require_managed_runtime)],
)
async def retry(
    batch_id: str,
    body: ManagedBatchRetryRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    caller: CallerIdentity = Depends(caller_identity),
    service=Depends(batch_service),
):
    """共库事务受理、审计并返回；响应丢失重提原 Body。"""
    try:
        result = await service.retry(
            caller,
            batch_id,
            body,
            b3_trace_id=incoming_b3_trace_id(request.headers),
        )
        worker = getattr(request.app.state, "managed_cron_worker", None)
        if worker is not None:
            background_tasks.add_task(
                _dispatch_urgent,
                service.db,
                worker.dispatcher,
                result["results"],
            )
        return result
    except Exception as exc:
        raise batch_error(exc) from exc


async def _dispatch_urgent(db, dispatcher, results):
    """响应已提交后立即尝试加急领取；失败仍保留持久队列供原后台恢复。"""
    from ..services.cron.managed.diagnostics import format_management_error

    for item in results:
        if item["status"] != "queued":
            continue
        identifier = item["execution_id"]
        try:
            row = await db.fetch_one(
                "SELECT dispatch_lane FROM swe_cron_execution_runs WHERE execution_id=%s",
                (identifier,),
            )
            if row and row["dispatch_lane"] == "urgent":
                await dispatcher.dispatch_registered(identifier)
        except Exception as error:
            logger.error(
                "加急重跑首次派发未确认 execution_id=%s\n%s",
                identifier,
                format_management_error(error),
            )


class BatchPauseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paused: bool = Field(strict=True)


@router.put(
    "/{batch_id}/follow",
    dependencies=[Depends(require_managed_runtime)],
)
async def follow_batch_task(
    batch_id: str,
    body: BatchFollowRequest,
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    from ..services.cron.managed.batch_follow import set_batch_follow_level

    try:
        return await set_batch_follow_level(db, caller, batch_id, body.level)
    except Exception as exc:
        raise batch_error(exc) from exc


@router.put(
    "/{batch_id}/worker-ratio",
    summary="通过批次设置父任务的 Worker 比例",
    dependencies=[Depends(require_managed_runtime)],
)
async def set_batch_worker_ratio(
    batch_id: str,
    body: BatchWorkerRatioRequest,
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    """根据已受理批次定位父任务，并更新同一父任务下所有批次的配置。"""
    from ..services.cron.managed.batch_worker_ratio import set_worker_ratio

    try:
        ratio = await set_worker_ratio(
            db,
            caller,
            body.ratio,
            batch_id=batch_id,
        )
        return {"batch_id": batch_id, "batch_worker_ratio": ratio}
    except Exception as exc:
        raise batch_error(exc) from exc


@router.put(
    "/{batch_id}/pause",
    dependencies=[Depends(require_managed_runtime)],
)
async def pause_batch(
    batch_id: str,
    body: BatchPauseRequest,
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    try:
        return await set_batch_paused(db, caller, batch_id, body.paused)
    except Exception as exc:
        raise batch_error(exc) from exc


class SkipRemainingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_count: int = Field(strict=True, gt=0)


@router.get(
    "/{batch_id}/skip-remaining",
    dependencies=[Depends(require_managed_runtime)],
)
async def preview_batch_skip(
    batch_id: str,
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    try:
        return await preview_skip_remaining(db, caller, batch_id)
    except Exception as exc:
        raise batch_error(exc) from exc


@router.post(
    "/{batch_id}/skip-remaining",
    dependencies=[Depends(require_managed_runtime)],
)
async def skip_batch_remaining(
    batch_id: str,
    body: SkipRemainingRequest,
    caller: CallerIdentity = Depends(caller_identity),
    db=Depends(management_database),
):
    try:
        return await skip_remaining(db, caller, batch_id, body.expected_count)
    except Exception as exc:
        raise batch_error(exc) from exc
