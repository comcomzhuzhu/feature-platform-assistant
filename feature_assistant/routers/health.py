"""健康检查与轻量指标。"""

from fastapi import APIRouter, Depends, Response
from sqlalchemy import text

from feature_assistant import __version__
from feature_assistant.common import metrics
from feature_assistant.common.settings import get_settings
from feature_assistant.dependencies import SessionDep
from feature_assistant.routers.internal_agent import require_internal_token_dependency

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


@router.get(
    "/api/v1/metrics",
    dependencies=[Depends(require_internal_token_dependency)],
)
async def metrics_snapshot() -> dict[str, object]:
    """进程内计数、时延与比率快照；单实例、重启清零。

    与诊断接口同级保护：指标会暴露业务量与运行状况，不裸露在公网。
    """
    return metrics.snapshot()


@router.get("/metrics", dependencies=[Depends(require_internal_token_dependency)])
async def prometheus_metrics() -> Response:
    """Prometheus text exposition 导出，供时序库抓取。

    与 `/api/v1/metrics` 同源同鉴权：抓取端必须带内部 token，缺失或错误返回 401。
    """
    return Response(
        content=metrics.render_prometheus(),
        media_type=metrics.PROMETHEUS_CONTENT_TYPE,
    )
