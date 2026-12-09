"""独立 AI-Service FastAPI 入口。"""

from __future__ import annotations

import hmac
import logging
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response

from ai_service import metrics as ai_metrics
from ai_service.attempt_registry import AttemptAlreadyExecuting, AttemptRegistry
from ai_service.cancellation import HttpLeaseChecker
from ai_service.catalog import HttpCatalogClient
from ai_service.contracts.agent import (
    AgentEvent,
    AgentEventType,
    AgentExecutionResult,
    AgentRequest,
    ExecutionFailure,
)
from ai_service.event_sink import HttpEventSink
from ai_service.http_clients import SharedHttpClients
from ai_service.runtime.driver import (
    AgentCancelledError,
    AgentDriver,
    AgentExecutionError,
    DraftBuilder,
    EventSinkFailure,
)
from ai_service.runtime.model_builder import OpenAICompatibleStructuredDraftBuilder
from ai_service.runtime.tools import build_default_tool_registry
from ai_service.runtime.understanding import UnderstandingShadow
from ai_service.retrieval import HttpRagRetrieval
from ai_service.settings import (
    AIServiceSettings,
    get_ai_settings,
    validate_production_settings,
)
from ai_service.utils import new_id, utcnow

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    logging.basicConfig(
        level=getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )
    settings = get_ai_settings()
    validate_production_settings(settings)
    shared_clients = SharedHttpClients(settings)
    app.state.http_clients = shared_clients
    logger.info(
        "[启动] app_env=%s model=%s model_base_url=%s "
        "search_enabled=%s rag_base_url=%s rag_token_configured=%s "
        "catalog_enabled=%s run_budget_s=%s model_timeout_s=%s "
        "understand_routing=%s",
        settings.app_env,
        settings.model_name,
        settings.model_base_url,
        settings.agent_search_knowledge_enabled,
        settings.rag_base_url,
        bool(settings.rag_retrieval_token),
        settings.agent_query_feature_enabled,
        settings.agent_run_budget_seconds,
        settings.ai_model_timeout_seconds,
        settings.agent_understand_routing_enabled,
    )
    yield
    await shared_clients.close()


app = FastAPI(
    title="dewu-agent-ai-service", version="0.1.0", lifespan=lifespan
)
_attempts = AttemptRegistry()


def build_event_sink(
    settings: AIServiceSettings = Depends(get_ai_settings),
    request: Request = None,  # type: ignore[assignment]
) -> HttpEventSink:
    clients = getattr(request.app.state, "http_clients", None) if request else None
    return HttpEventSink(settings, client=clients.internal if clients else None)


def build_lease_checker(
    settings: AIServiceSettings = Depends(get_ai_settings),
    request: Request = None,  # type: ignore[assignment]
) -> HttpLeaseChecker:
    clients = getattr(request.app.state, "http_clients", None) if request else None
    return HttpLeaseChecker(settings, client=clients.internal if clients else None)


def build_draft_builder(
    settings: AIServiceSettings,
    *,
    client: httpx.AsyncClient | None = None,
) -> DraftBuilder:
    """创建唯一的 OpenAI 兼容结构化 DraftBuilder。"""
    validate_production_settings(settings)
    return OpenAICompatibleStructuredDraftBuilder.from_settings(settings, client=client)


def build_driver(
    settings: AIServiceSettings = Depends(get_ai_settings),
    request: Request = None,  # type: ignore[assignment]
) -> AgentDriver:
    validate_production_settings(settings)
    clients = getattr(request.app.state, "http_clients", None) if request else None
    retrieval = None
    catalog = None
    if clients is not None and settings.agent_search_knowledge_enabled:
        retrieval = HttpRagRetrieval.from_settings(settings, client=clients.rag)
    if clients is not None and settings.agent_query_feature_enabled:
        catalog = HttpCatalogClient.from_settings(settings, client=clients.catalog)
    shadow = None
    if (
        settings.agent_understand_shadow_enabled
        or settings.agent_understand_routing_enabled
    ):
        shadow = UnderstandingShadow.from_settings(
            settings, client=clients.model if clients else None
        )
    return AgentDriver(
        settings,
        tools=build_default_tool_registry(
            settings, retrieval=retrieval, catalog=catalog
        ),
        draft_builder=build_draft_builder(
            settings, client=clients.model if clients else None
        ),
        understanding_shadow=shadow,
    )


def require_internal_token(
    request: Request,
    settings: AIServiceSettings = Depends(get_ai_settings),
) -> None:
    authorization = request.headers.get("authorization", "")
    expected = f"Bearer {settings.internal_service_token}"
    if not settings.internal_service_token or not hmac.compare_digest(
        authorization, expected
    ):
        raise HTTPException(status_code=401, detail={"error_code": "UNAUTHORIZED"})


async def _emit_lease_failure(
    request: AgentRequest, sink: HttpEventSink, code: str
) -> None:
    """事件通道可用时发非权威 EXECUTION_FAILED；失败不掩盖租约结论。"""
    try:
        await sink.emit(
            AgentEvent(
                event_id=new_id("evt"),
                request_id=request.request_id,
                trace_id=request.trace_id,
                turn_id=request.turn_id,
                run_id=request.run_id,
                attempt_no=request.attempt_no,
                client_seq=1,
                event_type=AgentEventType.EXECUTION_FAILED,
                occurred_at=utcnow(),
                payload={"error_code": code, "retryable": True},
            )
        )
    except Exception:  # noqa: BLE001 - 诊断事件失败不得改变租约收敛
        logger.warning("租约预检诊断事件上报失败：run=%s", request.run_id)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics", dependencies=[Depends(require_internal_token)])
async def prometheus_metrics() -> Response:
    """Prometheus text exposition 导出，供时序库抓取；需内部 token。"""
    return Response(
        content=ai_metrics.render_prometheus(),
        media_type=ai_metrics.PROMETHEUS_CONTENT_TYPE,
    )


@app.post(
    "/v1/agent/execute",
    response_model=AgentExecutionResult,
    dependencies=[Depends(require_internal_token)],
)
async def execute_agent(
    request: AgentRequest,
    sink: HttpEventSink = Depends(build_event_sink),
    checker: HttpLeaseChecker = Depends(build_lease_checker),
    driver: AgentDriver = Depends(build_driver),
) -> AgentExecutionResult:
    try:
        await _attempts.acquire(request.run_id)
    except AttemptAlreadyExecuting:
        raise HTTPException(
            status_code=409, detail={"error_code": "ATTEMPT_ALREADY_EXECUTING"}
        ) from None

    try:
        lease = await checker.get_lease(request.run_id)
        if not lease.available:
            await _emit_lease_failure(request, sink, "LEASE_CHECK_UNAVAILABLE")
            return AgentExecutionResult(
                failure=ExecutionFailure(
                    code="LEASE_CHECK_UNAVAILABLE",
                    message="租约端点不可用，无法确认 attempt 是否有效",
                    retryable=True,
                )
            )
        if not lease.active:
            await _emit_lease_failure(request, sink, "LEASE_INVALID")
            return AgentExecutionResult(
                failure=ExecutionFailure(
                    code="LEASE_INVALID",
                    message="attempt 已取消或租约已过期",
                    retryable=True,
                )
            )
        if (
            lease.run_id != request.run_id
            or lease.turn_id != request.turn_id
            or lease.conversation_id != request.conversation_id
            or lease.attempt_no != request.attempt_no
        ):
            raise HTTPException(
                status_code=422,
                detail={"error_code": "REQUEST_IDENTITY_MISMATCH"},
            )

        try:
            outcome = await driver.run(request, sink, cancellation=checker)
        except AgentCancelledError:
            return AgentExecutionResult(
                failure=ExecutionFailure(
                    code=checker.reason,
                    message="attempt 已取消或租约无法确认",
                    retryable=True,
                )
            )
        except EventSinkFailure as exc:
            return AgentExecutionResult(
                failure=ExecutionFailure(
                    code="EVENT_SINK_UNAVAILABLE",
                    message=str(exc)[:2000],
                    retryable=True,
                )
            )
        except AgentExecutionError as exc:
            return AgentExecutionResult(
                failure=ExecutionFailure(
                    code=exc.code,
                    message=exc.message[:2000],
                    retryable=exc.retryable,
                )
            )
        except Exception as exc:  # noqa: BLE001 - 执行故障必须结构化返回
            logger.exception("Agent 执行未预期失败：run=%s", request.run_id)
            return AgentExecutionResult(
                failure=ExecutionFailure(
                    code="AGENT_INTERNAL_ERROR",
                    message=f"{type(exc).__name__}: {exc}"[:2000],
                    retryable=True,
                )
            )
        return AgentExecutionResult(outcome=outcome)
    finally:
        await _attempts.release(request.run_id)
