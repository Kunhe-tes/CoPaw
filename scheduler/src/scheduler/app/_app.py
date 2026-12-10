# -*- coding: utf-8 -*-
"""Cron Scheduler FastAPI app."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .database import (
    close_db_connection,
    init_db_connection,
)

from ..__version__ import __version__
from ..logging import configure_logging
from ..config.constant import (
    DB_HOST,
    DOCS_ENABLED,
    ENV_NAME,
    get_scheduler_database_config,
)
from .routers import api_router
from .services.cron.scheduling_service import get_cron_scheduling_service
from .services.cron.managed.runtime import (
    managed_lifespan,
    prepare_managed_runtime,
)
from .services.cron.system.runtime import system_lifespan
from .services.cron.batch_status_report.runtime import report_lifespan
from .services.cron.swe_routing import validate_swe_source_routes

configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    """Scheduler application lifecycle."""
    logger.info("Cron Scheduler service starting up")
    logger.info("Environment: %s", ENV_NAME)
    validate_swe_source_routes()

    db_initialized = False
    if DB_HOST:
        try:
            await init_db_connection(get_scheduler_database_config())
            db_initialized = True
            logger.info("Scheduler database initialized successfully")
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("Scheduler database initialization failed: %s", exc)
    else:
        logger.info(
            "Database not configured " "(SCHEDULER_DB_HOST not set)",
        )

    # 容量循环启动前必须已绑定新版执行反馈。
    await prepare_managed_runtime(fastapi_app)

    scheduler_stop_event: asyncio.Event | None = None
    scheduler_task: asyncio.Task | None = None
    if (
        db_initialized
        and getattr(
            fastapi_app.state,
            "managed_cron_worker",
            None,
        )
        is not None
    ):
        scheduler_stop_event = asyncio.Event()
        scheduler_task = asyncio.create_task(
            get_cron_scheduling_service().run_loop(
                stop_event=scheduler_stop_event,
            ),
            name="cron-capacity-service",
        )
        fastapi_app.state.scheduler_task = scheduler_task
        fastapi_app.state.scheduler_stop_event = scheduler_stop_event
        logger.info("新版模型池容量调整循环已启动")
    else:
        logger.info("新版模型池容量调整循环未启动")

    try:
        yield
    finally:
        if scheduler_task is not None:
            try:
                if scheduler_stop_event is not None:
                    scheduler_stop_event.set()
                await asyncio.wait_for(scheduler_task, timeout=10)
                logger.info("模型池容量调整循环已停止")
            except asyncio.TimeoutError:
                scheduler_task.cancel()
                await asyncio.gather(scheduler_task, return_exceptions=True)
                logger.warning("模型池容量调整循环已取消")
            except asyncio.CancelledError:
                logger.info("容量调整循环此前已取消，继续关闭共库连接")
            except Exception as exc:  # pylint: disable=broad-except
                logger.warning(
                    "容量调整循环停止未确认 error_type=%s",
                    type(exc).__name__,
                )

        await _close_database()


async def _close_database():
    """关闭共库连接，与后台收尾分开，异常不暴露连接信息。"""
    if not DB_HOST:
        return
    try:
        await close_db_connection()
        logger.info("Scheduler 数据库连接已关闭")
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning(
            "Scheduler 数据库关闭未确认 error_type=%s",
            type(exc).__name__,
        )


@asynccontextmanager
async def application_lifespan(fastapi_app: FastAPI):
    """共用数据库生命周期，先停止派发和容量调整，再关闭连接池。"""
    async with lifespan(fastapi_app):
        async with managed_lifespan(fastapi_app):
            async with system_lifespan(fastapi_app):
                async with report_lifespan(fastapi_app):
                    yield


app = FastAPI(
    title="Cron Scheduler",
    description="Dispatch-managed scheduled run scheduler",
    version=__version__,
    lifespan=application_lifespan,
    docs_url="/docs" if DOCS_ENABLED else None,
    redoc_url="/redoc" if DOCS_ENABLED else None,
    openapi_url="/openapi.json" if DOCS_ENABLED else None,
)

app.include_router(api_router, prefix="/api")
