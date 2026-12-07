"""FastAPI 应用装配。

注意：CORSMiddleware 必须显式导入并注册；异常统一由 AppError 转换，
不需要在每个路由里重复 try/except。
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from feature_assistant import __version__
from feature_assistant.channels.feishu.longconn import start_long_connection
from feature_assistant.common.errors import AppError
from feature_assistant.common.settings import (
    get_settings,
    validate_production_settings,
)
from feature_assistant.infrastructure.db import dispose_db, init_db
from feature_assistant.routers import (
    auth,
    channels,
    chat,
    health,
    internal_agent,
    internal_feishu,
    tickets,
)
from feature_assistant.worker.run_worker import build_run_worker

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )
    validate_production_settings(settings)
    if settings.auth_mode == "jwt" and not settings.jwt_secret:
        logger.warning("AUTH_MODE=jwt 但未配置 JWT_SECRET，身份令牌将无法签发/校验")
    logger.info(
        "[启动] 版本=%s app_env=%s log_level=%s 飞书事件入口=%s bot_open_id=%s "
        "worker=%s ai_service_url=%s search_enabled=%s run_budget_s=%s",
        __version__,
        settings.app_env,
        settings.log_level.upper(),
        "long_connection" if settings.feishu_long_connection_enabled else "webhook",
        "已配置" if settings.feishu_bot_open_id else "未配置",
        "on" if settings.worker_enabled else "off",
        settings.ai_service_url,
        settings.agent_search_knowledge_enabled,
        settings.agent_run_budget_seconds,
    )
    if settings.auth_mode == "dev_header":
        logger.warning("AUTH_MODE=dev_header：X-User-Id 可伪造，公网必须置于鉴权网关后")
    elif settings.auth_mode == "jwt":
        logger.info(
            "AUTH_MODE=jwt：使用 Bearer JWT（HS256）识别身份，签发=%s",
            "on" if settings.jwt_issue_enabled else "off",
        )
    if (
        settings.feishu_app_id
        and not settings.feishu_verification_token
        and not settings.feishu_long_connection_enabled
    ):
        logger.warning(
            "HTTP 飞书回调未配置 FEISHU_VERIFICATION_TOKEN，无法校验事件来源"
        )

    await init_db()

    if settings.feishu_long_connection_enabled:
        thread = start_long_connection(settings, asyncio.get_running_loop())
        if thread is None:
            logger.warning("长连接未启动：缺少应用凭证或开关未生效")
        else:
            logger.info("长连接线程已启动：name=%s", thread.name)
    else:
        logger.info("FEISHU_LONG_CONNECTION_ENABLED=false，使用 HTTP 事件回调")

    worker = None
    worker_task: asyncio.Task[None] | None = None
    if settings.worker_enabled:
        worker = build_run_worker(settings)
        worker_task = asyncio.create_task(worker.run_forever(), name="run-worker")
    else:
        logger.info("WORKER_ENABLED=false，未启动运行 worker")

    try:
        yield
    finally:
        if worker is not None and worker_task is not None:
            worker.request_stop()
            try:
                await asyncio.wait_for(worker_task, timeout=5)
            except asyncio.TimeoutError:
                logger.warning("运行 worker 未在 5 秒内退出，强制取消")
                worker_task.cancel()
            except Exception:
                logger.exception("运行 worker 退出时异常")
        await dispose_db()


async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=__version__,
        description="特征平台的咨询与工单处理服务（数据模型 v2；AI 与检索为占位实现）",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.add_exception_handler(AppError, app_error_handler)

    application.include_router(health.router)
    application.include_router(auth.router)
    application.include_router(chat.router)
    application.include_router(tickets.router)
    application.include_router(channels.router)
    application.include_router(internal_feishu.router)
    application.include_router(internal_agent.router)
    return application


app = create_app()
