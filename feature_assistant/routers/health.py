"""健康检查与轻量指标。"""

from fastapi import APIRouter
from sqlalchemy import text

from feature_assistant import __version__
from feature_assistant.common import metrics
from feature_assistant.common.settings import get_settings
from feature_assistant.dependencies import SessionDep

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz(session: SessionDep) -> dict[str, object]:
    await session.execute(text("SELECT 1"))
    settings = get_settings()
    return {
        "status": "ok",
        "version": __version__,
        "feishu_event_mode": (
            "long_connection" if settings.feishu_long_connection_enabled else "webhook"
        ),
        "feishu_long_connection": settings.feishu_long_connection_enabled,
        "worker_enabled": settings.worker_enabled,
        "model_provider": settings.model_provider,
        "retrieval_provider": settings.retrieval_provider,
    }


@router.get("/api/v1/metrics")
async def metrics_snapshot() -> dict[str, object]:
    """进程内计数、时延与比率快照；单实例、重启清零。"""
    return metrics.snapshot()
