"""目标态 AI-Service FastAPI 入口（R6）。

设计依据：``docs/agent-runtime-selection.md`` §2 / §9。

- ``POST /v1/agent/execute``：Bearer 鉴权 → attempt 防重 → 租约预检与身份四元组 →
  新链路（理解→策略→执行→生成→校验→渲染）→ 结构化响应；
- ``/healthz``：存活；``/metrics``：Prometheus text exposition（内部 token）；
- 事件通过新的 ``Event`` 契约 NDJSON 上报并等待 durable ack。
"""

from __future__ import annotations

import hmac
import logging
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import model_validator

from ai_service.attempt_registry import AttemptAlreadyExecuting, AttemptRegistry
from ai_service.cancellation import HttpLeaseChecker
from ai_service.contracts.common import ContractModel
from ai_service.contracts.outcome import Outcome
from ai_service.contracts.request import Request as AgentRequest
from ai_service.execution import ClaimGenerator, ExecutionEngine
from ai_service.http_clients import SharedHttpClients
from ai_service.observability import (
    EventEmitter,
    EventSinkFailure,
    HttpEventSink,
    metrics,
)
from ai_service.policy import PolicyEngine
from ai_service.render import AnswerRenderer
from ai_service.runtime.agent_runtime import (
    AgentRuntime,
    RuntimeBudget,
    StaticSignalProvider,
)
from ai_service.settings import (
    AIServiceSettings,
    get_ai_settings,
    validate_production_settings,
)
from ai_service.tools import CatalogTool, RagTool
from ai_service.understanding import UnderstandingService
from ai_service.verification import ClaimVerifier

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
        "[启动] app_env=%s model=%s rag_enabled=%s catalog_enabled=%s "
        "understand_timeout_s=%s generation_timeout_s=%s max_tool_calls=%s",
        settings.app_env,
        settings.model_name,
        settings.agent_search_knowledge_enabled,
        settings.agent_query_feature_enabled,
        settings.agent_understand_timeout_seconds,
        settings.agent_generation_timeout_seconds,
        settings.agent_max_tool_calls,
    )
    yield
    await shared_clients.close()


app = FastAPI(title="dewu-agent-ai-service", version="0.2.0", lifespan=lifespan)
_attempts = AttemptRegistry()


class Citation(ContractModel):
    marker: str
    evidence_id: str
    source_type: str
    source_id: str
    source_version: str


class AgentFailure(ContractModel):
    code: str
    message: str
    retryable: bool = True


class AgentExecuteResponse(ContractModel):
    outcome: Outcome | None = None
    answer_text: str = ""
    citations: list[Citation] = []
    failure: AgentFailure | None = None
    diagnostics: dict[str, Any] = {}

    @model_validator(mode="after")
    def check_exactly_one(self) -> "AgentExecuteResponse":
        if (self.outcome is None) == (self.failure is None):
            raise ValueError("outcome 与 failure 必须恰好一个非空")
        return self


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


def build_runtime(
    settings: AIServiceSettings = Depends(get_ai_settings),
    request: Request = None,  # type: ignore[assignment]
) -> AgentRuntime:
    validate_production_settings(settings)
    clients = getattr(request.app.state, "http_clients", None) if request else None
    catalog_available = bool(
        settings.agent_query_feature_enabled and (settings.catalog_base_url or "").strip()
    )
    retrieval_available = bool(
        settings.agent_search_knowledge_enabled and (settings.rag_base_url or "").strip()
    )
    catalog = (
        CatalogTool.from_settings(
            settings, client=clients.catalog if clients else None
        )
        if catalog_available
        else None
    )
    rag = (
        RagTool.from_settings(settings, client=clients.rag if clients else None)
        if retrieval_available
        else None
    )
    return AgentRuntime(
        understanding=UnderstandingService.from_settings(
            settings, client=clients.model if clients else None
        ),
        policy=PolicyEngine(),
        execution=ExecutionEngine(catalog=catalog, rag=rag),
        generator=ClaimGenerator.from_settings(
            settings, client=clients.model if clients else None
        ),
        verifier=ClaimVerifier(),
        renderer=AnswerRenderer(),
        signals=StaticSignalProvider(
            catalog_available=catalog_available,
            retrieval_available=retrieval_available,
        ),
        budget=RuntimeBudget(
            max_tool_calls=max(2, settings.agent_max_tool_calls)
        ),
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


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    settings = get_ai_settings()
    return {"status": "ok", "app_env": settings.app_env, "version": app.version}


@app.get("/metrics", dependencies=[Depends(require_internal_token)])
async def prometheus_metrics() -> Response:
    return Response(
        content=metrics.render_prometheus(),
        media_type=metrics.PROMETHEUS_CONTENT_TYPE,
    )


@app.post(
    "/v1/agent/execute",
    response_model=AgentExecuteResponse,
    dependencies=[Depends(require_internal_token)],
)
async def execute_agent(
    agent_request: AgentRequest,
    request: Request,
    sink: HttpEventSink = Depends(build_event_sink),
    checker: HttpLeaseChecker = Depends(build_lease_checker),
    runtime: AgentRuntime = Depends(build_runtime),
) -> AgentExecuteResponse:
    try:
        await _attempts.acquire(agent_request.run_id)
    except AttemptAlreadyExecuting:
        raise HTTPException(
            status_code=409, detail={"error_code": "ATTEMPT_ALREADY_EXECUTING"}
        ) from None

    try:
        lease = await checker.get_lease(agent_request.run_id)
        if not lease.available:
            return _failure("LEASE_CHECK_UNAVAILABLE", "租约端点不可用，无法确认 attempt 是否有效")
        if not lease.active:
            return _failure("LEASE_INVALID", "attempt 已取消或租约已过期")
        if (
            lease.run_id != agent_request.run_id
            or lease.turn_id != agent_request.turn_id
            or lease.conversation_id != agent_request.conversation_id
            or lease.attempt_no != agent_request.attempt_no
        ):
            raise HTTPException(
                status_code=422,
                detail={"error_code": "REQUEST_IDENTITY_MISMATCH"},
            )

        emitter = EventEmitter(sink, agent_request)
        result = await runtime.run(
            agent_request,
            events=emitter,
            lease_checker=checker,
        )
        if result.failure_code is not None:
            return _failure(result.failure_code, "attempt 已取消或租约无法确认")
        if result.outcome is None or result.rendered is None:
            return _failure("AGENT_INTERNAL_ERROR", "运行时未返回结算结果")
        return AgentExecuteResponse(
            outcome=result.outcome,
            answer_text=result.rendered.text,
            citations=[
                Citation(
                    marker=item.marker,
                    evidence_id=item.evidence_id,
                    source_type=item.source_type,
                    source_id=item.source_id,
                    source_version=item.source_version,
                )
                for item in result.rendered.citations
            ],
            diagnostics=result.diagnostics,
        )
    except EventSinkFailure:
        return _failure("EVENT_SINK_UNAVAILABLE", "事件通道不可用，已终止执行")
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 执行故障必须结构化返回
        logger.exception("Agent 执行未预期失败：run=%s", agent_request.run_id)
        return _failure(
            "AGENT_INTERNAL_ERROR",
            f"{type(exc).__name__}: {exc}"[:500],
        )
    finally:
        await _attempts.release(agent_request.run_id)


def _failure(code: str, message: str, *, retryable: bool = True) -> AgentExecuteResponse:
    return AgentExecuteResponse(
        failure=AgentFailure(code=code, message=message[:2000], retryable=retryable)
    )
