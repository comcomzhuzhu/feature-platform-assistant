"""S9 T2：runtime 理解/工具降级、§13.3 resolved_query 边界与预算。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
import pytest

from ai_service.cancellation import LeaseSnapshot
from ai_service.contracts.event import EventType
from ai_service.contracts.evidence import SourceType
from ai_service.contracts.outcome import OutcomeType
from ai_service.contracts.plan import (
    CatalogStep,
    CatalogStepInput,
    ExecutionPlan,
    PlanTemplate,
    RagStep,
    RagStepInput,
    RiskTier,
)
from ai_service.contracts.request import PrincipalContext, Request
from ai_service.execution import ClaimGenerator, ExecutionEngine
from ai_service.observability import EventEmitter, InMemoryEventSink, metrics
from ai_service.policy import PolicyEngine
from ai_service.render import AnswerRenderer
from ai_service.runtime.agent_runtime import (
    AgentRuntime,
    RunState,
    RuntimeBudget,
    StaticSignalProvider,
)
from ai_service.tools import CatalogTool, RagTool
from ai_service.understanding import UnderstandingService
from ai_service.utils import utcnow
from ai_service.verification import ClaimVerifier


def _understanding_content(**overrides) -> str:
    payload = {
        "task_intent": "feature_consultation",
        "aspects": ["definition"],
        "feature_mentions": [
            {"text": "user_gender", "resolved_name": "user_gender", "source": "current"}
        ],
        "resolved_query": "user_gender 的定义",
        "sop_scenario": None,
        "multi_intent": False,
        "out_of_scope": False,
        "needs_clarification": False,
        "clarification_reason": None,
        "confidence": 0.9,
        "provenance": "llm",
    }
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False)


def _draft_content() -> str:
    return json.dumps(
        {
            "claims": [
                {
                    "claim_id": "c1",
                    "kind": "definition",
                    "text": "user_gender 表示用户性别。",
                    "evidence_ids": ["ev_rag_1"],
                }
            ]
        },
        ensure_ascii=False,
    )


def _model_response(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )


def _rag_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "hits": [
                {
                    "source_type": "FEISHU_DOC",
                    "source_id": "doc_1",
                    "doc_version": "v1",
                    "title": "用户性别口径",
                    "snippet": "user_gender 表示用户性别。",
                    "visibility": "INTERNAL",
                    "trust": "trusted",
                }
            ],
            "coverage": {"complete": True},
        },
    )


def _catalog_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "resolved": [
                {
                    "feature_id": "f_user_gender",
                    "feature_name": "user_gender",
                    "status": "ACTIVE",
                }
            ],
            "coverage": {"complete": True, "snapshot_version": "snap_1"},
        },
    )


def _candidate_rag_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "hits": [
                {
                    "source_type": "MANUAL",
                    "source_id": "TABLE:14_user_sequence_features.csv:user_content_click_cnt_1d",
                    "doc_version": "dataset-20261205",
                    "title": "用户内容点击次数",
                    "snippet": (
                        "特征名：user_content_click_cnt_1d\n"
                        "中文名：用户内容点击次数\n"
                        "特征含义：用户近1天内容点击次数。"
                    ),
                    "visibility": "INTERNAL",
                    "trust": "trusted",
                },
                {
                    "source_type": "MANUAL",
                    "source_id": "TABLE:14_user_sequence_features.csv:user_content_click_list",
                    "doc_version": "dataset-20261205",
                    "title": "用户内容点击列表",
                    "snippet": (
                        "特征名：user_content_click_list\n"
                        "中文名：用户内容点击列表\n"
                        "特征含义：用户近期点击的内容列表。"
                    ),
                    "visibility": "INTERNAL",
                    "trust": "trusted",
                },
            ],
            "coverage": {"complete": True},
        },
    )


def _clarify_understanding() -> str:
    return _understanding_content(
        needs_clarification=True,
        clarification_reason="multiple_names",
    )


def _request(
    *,
    question: str = "user_gender 的定义是什么？",
    deadline_at: datetime | None = None,
) -> Request:
    return Request(
        request_id="req_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        conversation_id="conv_1",
        question=question,
        principal=PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        deadline_at=deadline_at or utcnow() + timedelta(seconds=20),
        cancellation_ref="run:run_1",
    )


class _LeaseChecker:
    def __init__(self, snapshot: LeaseSnapshot | None = None) -> None:
        self._snapshot = snapshot or LeaseSnapshot(True, True, "LEASE_INVALID")

    async def get_lease(self, run_id: str) -> LeaseSnapshot:
        return self._snapshot


class _FixedPolicy:
    """固定计划的策略替身，用于验证 runtime 预算边界。"""

    def __init__(self, plan: ExecutionPlan) -> None:
        self._plan = plan

    def decide(self, understanding, request, *, signals):  # noqa: ANN001
        return self._plan


@dataclass
class _Chain:
    runtime: AgentRuntime
    understanding_client: httpx.AsyncClient
    generation_client: httpx.AsyncClient
    rag_client: httpx.AsyncClient
    catalog_client: httpx.AsyncClient | None
    understanding_calls: list[int]
    generation_calls: list[int]
    rag_calls: list[int]
    catalog_calls: list[int]
    rag_requests: list[httpx.Request]
    generation_requests: list[httpx.Request]

    async def aclose(self) -> None:
        await self.understanding_client.aclose()
        await self.generation_client.aclose()
        await self.rag_client.aclose()
        if self.catalog_client is not None:
            await self.catalog_client.aclose()


def _build_chain(
    *,
    understanding_handler=None,
    generation_handler=None,
    rag_handler=None,
    catalog_handler=None,
    max_tool_calls: int = 2,
    policy=None,
) -> _Chain:
    understanding_calls: list[int] = []
    generation_calls: list[int] = []
    rag_calls: list[int] = []
    catalog_calls: list[int] = []
    rag_requests: list[httpx.Request] = []
    generation_requests: list[httpx.Request] = []

    def wrap(call_list, handler, captured=None):
        def inner(request: httpx.Request) -> httpx.Response:
            call_list.append(1)
            if captured is not None:
                captured.append(request)
            return handler(request)

        return inner

    understanding_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            wrap(
                understanding_calls,
                understanding_handler
                or (lambda _: _model_response(_understanding_content())),
            )
        )
    )
    generation_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            wrap(
                generation_calls,
                generation_handler or (lambda _: _model_response(_draft_content())),
                generation_requests,
            )
        )
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            wrap(rag_calls, rag_handler or (lambda _: _rag_response()), rag_requests)
        )
    )
    catalog_client: httpx.AsyncClient | None = None
    catalog = None
    if catalog_handler is not None:
        catalog_client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                wrap(catalog_calls, catalog_handler, None)
            )
        )
        catalog = CatalogTool(
            base_url="http://catalog.invalid",
            timeout_seconds=1.0,
            connect_timeout_seconds=0.5,
            client=catalog_client,
        )
    runtime = AgentRuntime(
        understanding=UnderstandingService(
            base_url="http://model.invalid/v1",
            api_key="test-key",
            model="test-model",
            timeout_seconds=1.0,
            max_tokens=128,
            client=understanding_client,
        ),
        policy=policy or PolicyEngine(),
        execution=ExecutionEngine(
            catalog=catalog,
            rag=RagTool(
                base_url="http://rag.invalid",
                timeout_seconds=1.0,
                connect_timeout_seconds=0.5,
                client=rag_client,
            ),
        ),
        generator=ClaimGenerator(
            base_url="http://model.invalid/v1",
            api_key="test-key",
            model="test-model",
            timeout_seconds=1.0,
            max_tokens=128,
            client=generation_client,
        ),
        verifier=ClaimVerifier(),
        renderer=AnswerRenderer(),
        signals=StaticSignalProvider(
            catalog_available=catalog is not None,
            retrieval_available=True,
        ),
        budget=RuntimeBudget(max_tool_calls=max_tool_calls),
    )
    return _Chain(
        runtime=runtime,
        understanding_client=understanding_client,
        generation_client=generation_client,
        rag_client=rag_client,
        catalog_client=catalog_client,
        understanding_calls=understanding_calls,
        generation_calls=generation_calls,
        rag_calls=rag_calls,
        catalog_calls=catalog_calls,
        rag_requests=rag_requests,
        generation_requests=generation_requests,
    )


@pytest.fixture(autouse=True)
def _reset_metrics():
    metrics.reset()
    yield


async def _run(chain: _Chain, request: Request, checker=None):
    sink = InMemoryEventSink()
    result = await chain.runtime.run(
        request,
        events=EventEmitter(sink, request),
        lease_checker=checker or _LeaseChecker(),
    )
    return result, sink


# ---------------------------------------------------------------- 理解层降级


@pytest.mark.parametrize(
    "handler",
    [
        lambda _: (_ for _ in ()).throw(httpx.TimeoutException("timeout")),
        lambda _: _model_response("not json"),
        lambda _: _model_response(
            _understanding_content(resolved_query="user_gender 不存在")
        ),
    ],
    ids=["timeout", "invalid_json", "forbidden_content"],
)
async def test_understanding_failure_degrades_without_half_trusted_answer(handler) -> None:
    chain = _build_chain(understanding_handler=handler)
    request = _request()
    try:
        result, sink = await _run(chain, request)
    finally:
        await chain.aclose()

    assert result.state is RunState.SETTLED
    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == "UNDERSTANDING_UNAVAILABLE"
    assert result.outcome.draft is None
    assert result.outcome.evidence == []
    assert result.rendered is not None
    assert "UNDERSTANDING_UNAVAILABLE" not in result.rendered.text
    assert chain.rag_calls == []
    assert chain.generation_calls == []

    event_types = [event.event_type for event in sink.events]
    assert EventType.UNDERSTANDING_FINISHED in event_types
    assert EventType.RUN_SETTLED in event_types
    assert EventType.PLAN_CREATED not in event_types


# ---------------------------------------------------------------- 工具失败降级


@pytest.mark.parametrize(
    ("handler", "error_code"),
    [
        (lambda _: httpx.Response(500, json={}), "RAG_UPSTREAM_UNAVAILABLE"),
        (lambda _: httpx.Response(403, json={}), "RAG_DENIED"),
        (
            lambda _: (_ for _ in ()).throw(httpx.TimeoutException("timeout")),
            "RAG_TIMEOUT",
        ),
    ],
    ids=["failed", "denied", "timeout"],
)
async def test_tool_failure_paths_degrade_without_generation(handler, error_code) -> None:
    chain = _build_chain(rag_handler=handler)
    request = _request()
    try:
        result, _ = await _run(chain, request)
    finally:
        await chain.aclose()

    assert result.state is RunState.SETTLED
    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == error_code
    assert result.outcome.draft is None
    assert result.rendered is not None
    assert chain.generation_calls == []


# ---------------------------------------------------------------- §13.3


async def test_resolved_query_only_affects_retrieval_query() -> None:
    question = "这个字段是什么意思？"
    resolved_query = "user_gender 的口径"
    chain = _build_chain(
        understanding_handler=lambda _: _model_response(
            _understanding_content(resolved_query=resolved_query)
        ),
    )
    request = _request(question=question)
    try:
        result, _ = await _run(chain, request)
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.ANSWER

    rag_payload = json.loads(chain.rag_requests[0].content)
    assert rag_payload["query"] == resolved_query
    assert question not in rag_payload["query"]

    generation_messages = json.loads(chain.generation_requests[0].content)["messages"]
    generation_user = generation_messages[1]["content"]
    assert f"当前问题：{question}" in generation_user
    assert resolved_query not in generation_user

    # 原始输入快照不被理解层改写。
    assert request.question == question


# ---------------------------------------------------------------- 预算


async def test_generation_repair_cap_is_one_at_runtime() -> None:
    chain = _build_chain(generation_handler=lambda _: _model_response("not json"))
    request = _request()
    try:
        result, sink = await _run(chain, request)
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == "MODEL_INVALID_OUTPUT"
    assert chain.generation_calls == [1, 1]

    model_events = [
        event for event in sink.events
        if event.event_type is EventType.MODEL_CALL_FINISHED
    ]
    assert len(model_events) == 1
    assert model_events[0].payload["attempts"] == 2
    assert model_events[0].payload["repairs"] == 1


async def test_tool_budget_allows_two_step_plan_and_rejects_below_two() -> None:
    plan = ExecutionPlan(
        template=PlanTemplate.CONSULTATION,
        steps=[
            CatalogStep(inputs=CatalogStepInput(feature_ref="user_gender")),
            RagStep(
                inputs=RagStepInput(
                    query="user_gender 的定义",
                    source_types=[SourceType.FEISHU_DOC],
                )
            ),
        ],
        risk_tier=RiskTier.MEDIUM,
    )
    chain = _build_chain(
        catalog_handler=lambda _: _catalog_response(),
        policy=_FixedPolicy(plan),
    )
    request = _request()
    try:
        result, _ = await _run(chain, request)
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.ANSWER
    assert chain.catalog_calls == [1]
    assert chain.rag_calls == [1]

    with pytest.raises(ValueError):
        RuntimeBudget(max_tool_calls=1)


# ---------------------------------------------------------------- deadline


async def test_deadline_exhausted_mid_run_degrades_before_generation(monkeypatch) -> None:
    chain = _build_chain()
    base = utcnow()
    request = _request(deadline_at=base + timedelta(seconds=30))
    times = iter(
        [base, base, base + timedelta(seconds=60), base + timedelta(seconds=60)]
    )
    monkeypatch.setattr(
        "ai_service.runtime.agent_runtime.utcnow", lambda: next(times)
    )

    try:
        result, sink = await _run(chain, request)
    finally:
        await chain.aclose()

    assert result.state is RunState.SETTLED
    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == "DEADLINE_EXCEEDED"
    assert chain.understanding_calls == [1]
    assert chain.rag_calls == [1]
    assert chain.generation_calls == []
    event_types = [event.event_type for event in sink.events]
    assert EventType.MODEL_CALL_FINISHED not in event_types


# ---------------------------------------------------------------- 模糊澄清候选


async def test_clarify_multiple_names_lists_rag_candidates() -> None:
    chain = _build_chain(
        understanding_handler=lambda _: _model_response(_clarify_understanding()),
        rag_handler=lambda _: _candidate_rag_response(),
    )
    request = _request(question="社区内容点击特征的口径是什么？")
    try:
        result, _ = await _run(chain, request)
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.CLARIFY
    assert result.rendered is not None
    assert "一次请只查询一个特征" in result.rendered.text
    assert "可能相关的特征：" in result.rendered.text
    assert "user_content_click_cnt_1d（用户内容点击次数）" in result.rendered.text
    assert "user_content_click_list（用户内容点击列表）" in result.rendered.text
    assert "请回复其中一个字段名继续。" in result.rendered.text
    assert chain.rag_calls == [1]


async def test_clarify_candidate_lookup_failure_keeps_fixed_question() -> None:
    chain = _build_chain(
        understanding_handler=lambda _: _model_response(_clarify_understanding()),
        rag_handler=lambda _: httpx.Response(500, json={}),
    )
    request = _request(question="社区内容点击特征的口径是什么？")
    try:
        result, _ = await _run(chain, request)
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.CLARIFY
    assert result.rendered is not None
    assert "一次请只查询一个特征" in result.rendered.text
    assert "可能相关的特征" not in result.rendered.text
    assert chain.rag_calls == [1]


async def test_clarify_candidate_lookup_is_reported_in_events() -> None:
    """计划外的候选检索必须与计划内工具一样上报事件，否则轨迹里查不到这次调用。"""

    chain = _build_chain(
        understanding_handler=lambda _: _model_response(_clarify_understanding()),
        rag_handler=lambda _: _candidate_rag_response(),
    )
    request = _request(question="社区内容点击特征的口径是什么？")
    try:
        _, sink = await _run(chain, request)
    finally:
        await chain.aclose()

    tool_events = [
        event
        for event in sink.events
        if event.event_type in (EventType.TOOL_STARTED, EventType.TOOL_FINISHED)
    ]
    assert [event.event_type for event in tool_events] == [
        EventType.TOOL_STARTED,
        EventType.TOOL_FINISHED,
    ]
    assert tool_events[0].payload["purpose"] == "clarify_candidates"
    assert tool_events[0].payload["tool_calls"] == 1
    assert tool_events[1].payload["status"] == "OK"
    assert tool_events[1].payload["purpose"] == "clarify_candidates"
