"""R6 运行时端到端：happy path、降级、预算、租约与事件失败。"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
import pytest

from ai_service.cancellation import LeaseSnapshot
from ai_service.contracts.event import EventType
from ai_service.contracts.outcome import OutcomeType
from ai_service.contracts.request import PrincipalContext, Request
from ai_service.execution import ClaimGenerator, ExecutionEngine
from ai_service.observability import EventEmitter, EventSinkFailure, InMemoryEventSink, metrics
from ai_service.policy import PolicyEngine
from ai_service.render import AnswerRenderer
from ai_service.runtime.agent_runtime import (
    AgentRuntime,
    RunState,
    RuntimeBudget,
    StaticSignalProvider,
    count_clarification_failures,
)
from ai_service.tools import RagTool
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


def _model_response(content: str, *, finish_reason: str | None = None) -> httpx.Response:
    choice: dict = {"message": {"content": content}}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return httpx.Response(
        200,
        json={
            "choices": [choice],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )


def _rag_response(*, trust: str = "trusted") -> httpx.Response:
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
                    "trust": trust,
                }
            ],
            "coverage": {"complete": True},
        },
    )


def _request(*, deadline_at: datetime | None = None) -> Request:
    return Request(
        request_id="req_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        conversation_id="conv_1",
        question="user_gender 的定义是什么？",
        principal=PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        deadline_at=deadline_at or utcnow() + timedelta(seconds=20),
        cancellation_ref="run:run_1",
    )


class _LeaseChecker:
    def __init__(self, sequence: list[LeaseSnapshot] | None = None) -> None:
        self._sequence = sequence or [
            LeaseSnapshot(True, True, "LEASE_INVALID")
        ]
        self.calls = 0

    async def get_lease(self, run_id: str) -> LeaseSnapshot:
        index = min(self.calls, len(self._sequence) - 1)
        self.calls += 1
        return self._sequence[index]


@dataclass
class _Chain:
    runtime: AgentRuntime
    understanding_client: httpx.AsyncClient
    generation_client: httpx.AsyncClient
    rag_client: httpx.AsyncClient
    understanding_calls: list[int]
    generation_calls: list[int]
    rag_calls: list[int]

    async def aclose(self) -> None:
        await self.understanding_client.aclose()
        await self.generation_client.aclose()
        await self.rag_client.aclose()


def _build_chain(
    *,
    understanding_handler=None,
    generation_handler=None,
    rag_handler=None,
    catalog_available: bool = False,
    retrieval_available: bool = True,
    max_tool_calls: int = 2,
    precondition_gate=None,
) -> _Chain:
    understanding_calls: list[int] = []
    generation_calls: list[int] = []
    rag_calls: list[int] = []

    def default_understanding(_: httpx.Request) -> httpx.Response:
        return _model_response(_understanding_content())

    def default_generation(_: httpx.Request) -> httpx.Response:
        return _model_response(_draft_content())

    def default_rag(_: httpx.Request) -> httpx.Response:
        return _rag_response()

    understanding_calls_proxy = understanding_calls
    generation_calls_proxy = generation_calls
    rag_calls_proxy = rag_calls

    def wrap(call_list, handler):
        def inner(request: httpx.Request) -> httpx.Response:
            call_list.append(1)
            return handler(request)

        return inner

    understanding_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            wrap(understanding_calls_proxy, understanding_handler or default_understanding)
        )
    )
    generation_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            wrap(generation_calls_proxy, generation_handler or default_generation)
        )
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.MockTransport(wrap(rag_calls_proxy, rag_handler or default_rag))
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
        policy=PolicyEngine(),
        execution=ExecutionEngine(
            rag=RagTool(
                base_url="http://rag.invalid",
                timeout_seconds=1.0,
                connect_timeout_seconds=0.5,
                client=rag_client,
            )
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
            catalog_available=catalog_available,
            retrieval_available=retrieval_available,
            precondition_gate=precondition_gate,
        ),
        budget=RuntimeBudget(max_tool_calls=max_tool_calls),
    )
    return _Chain(
        runtime=runtime,
        understanding_client=understanding_client,
        generation_client=generation_client,
        rag_client=rag_client,
        understanding_calls=understanding_calls,
        generation_calls=generation_calls,
        rag_calls=rag_calls,
    )


@pytest.fixture(autouse=True)
def _reset_metrics():
    metrics.reset()
    yield


async def test_happy_path_full_chain_and_six_stage_events() -> None:
    chain = _build_chain()
    sink = InMemoryEventSink()
    request = _request()
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=_LeaseChecker(),
        )
    finally:
        await chain.aclose()

    assert result.state is RunState.SETTLED
    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.ANSWER
    assert result.rendered is not None
    assert "user_gender 表示用户性别。" in result.rendered.text
    assert result.rendered.citations[0].marker == "[S1]"
    assert chain.understanding_calls == [1]
    assert chain.rag_calls == [1]
    assert chain.generation_calls == [1]

    event_types = [event.event_type for event in sink.events]
    for expected in (
        EventType.UNDERSTANDING_FINISHED,
        EventType.PLAN_CREATED,
        EventType.TOOL_STARTED,
        EventType.TOOL_FINISHED,
        EventType.MODEL_CALL_FINISHED,
        EventType.VERIFICATION_FINISHED,
        EventType.RENDER_FINISHED,
        EventType.RUN_SETTLED,
    ):
        assert expected in event_types

    rendered_metrics = metrics.render_prometheus()
    assert 'agent_outcome_total{outcome_type="ANSWER"}' in rendered_metrics
    assert "agent_stage_seconds_bucket" in rendered_metrics


async def test_unverified_evidence_only_degrades_without_generation() -> None:
    chain = _build_chain(rag_handler=lambda _: _rag_response(trust="unverified"))
    sink = InMemoryEventSink()
    request = _request()
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=_LeaseChecker(),
        )
    finally:
        await chain.aclose()

    assert result.state is RunState.SETTLED
    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == "NO_EVIDENCE"
    assert chain.generation_calls == []


async def test_generation_failure_detail_is_emitted_in_model_call_event() -> None:
    chain = _build_chain(
        generation_handler=lambda _: _model_response("这不是 JSON", finish_reason="length"),
    )
    sink = InMemoryEventSink()
    request = _request()
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=_LeaseChecker(),
        )
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    payload = next(
        event.payload
        for event in sink.events
        if event.event_type is EventType.MODEL_CALL_FINISHED
    )
    assert payload["error_code"] == "MODEL_INVALID_OUTPUT"
    assert payload["error_detail"] == "json_object_not_found"
    assert payload["error_preview"] == "这不是 JSON"
    assert payload["error_finish_reason"] == "length"


async def test_tool_failure_degrades_without_generation() -> None:
    chain = _build_chain(
        rag_handler=lambda _: httpx.Response(500, json={}),
    )
    sink = InMemoryEventSink()
    request = _request()
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=_LeaseChecker(),
        )
    finally:
        await chain.aclose()

    assert result.state is RunState.SETTLED
    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == "RAG_UPSTREAM_UNAVAILABLE"
    assert result.rendered is not None
    assert "知识检索暂不可用" in result.rendered.text
    assert chain.generation_calls == []


async def test_generation_failure_degrades_with_model_code() -> None:
    chain = _build_chain(
        generation_handler=lambda _: _model_response("not json"),
    )
    sink = InMemoryEventSink()
    request = _request()
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=_LeaseChecker(),
        )
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == "MODEL_INVALID_OUTPUT"
    assert chain.generation_calls == [1, 1]


async def test_degraded_outcome_metric_carries_error_code() -> None:
    # RESTRICTED / UNVERIFIED 证据在生成前就被过滤，校验层的 UNTRUSTED_EVIDENCE
    # 覆盖在 test_verification_target；这里用可达的生成失败验证指标标签透传。
    chain = _build_chain(
        generation_handler=lambda _: _model_response("这不是 JSON"),
    )
    sink = InMemoryEventSink()
    request = _request()
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=_LeaseChecker(),
        )
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == "MODEL_INVALID_OUTPUT"
    rendered_metrics = metrics.render_prometheus()
    assert 'error_code="MODEL_INVALID_OUTPUT"' in rendered_metrics


async def test_sop_not_found_degrades_with_fixed_template() -> None:
    chain = _build_chain(
        understanding_handler=lambda _: _model_response(
            _understanding_content(
                task_intent="knowledge_qa",
                aspects=[],
                feature_mentions=[],
                resolved_query="",
                sop_scenario="oncall",
            )
        ),
        rag_handler=lambda _: httpx.Response(
            200, json={"hits": [], "coverage": {"complete": True}}
        ),
    )
    sink = InMemoryEventSink()
    request = _request()
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=_LeaseChecker(),
        )
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == "SOP_NOT_FOUND"
    assert result.rendered is not None
    assert "暂无流程记录" in result.rendered.text
    assert 'error_code="SOP_NOT_FOUND"' in metrics.render_prometheus()


async def test_deadline_budget_exhaustion_degrades_before_models() -> None:
    chain = _build_chain()
    sink = InMemoryEventSink()
    request = _request(deadline_at=utcnow() - timedelta(seconds=1))
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=_LeaseChecker(),
        )
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == "DEADLINE_EXCEEDED"
    assert chain.understanding_calls == []
    assert chain.rag_calls == []
    assert chain.generation_calls == []


async def test_lease_unavailable_before_understanding_stops() -> None:
    chain = _build_chain()
    sink = InMemoryEventSink()
    request = _request()
    checker = _LeaseChecker(
        [LeaseSnapshot(False, False, "LEASE_CHECK_UNAVAILABLE")]
    )
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=checker,
        )
    finally:
        await chain.aclose()

    assert result.state is RunState.CANCELLED
    assert result.failure_code == "LEASE_CHECK_UNAVAILABLE"
    assert chain.understanding_calls == []
    assert chain.rag_calls == []
    assert chain.generation_calls == []


async def test_lease_unavailable_before_tools_stops_after_understanding() -> None:
    chain = _build_chain()
    sink = InMemoryEventSink()
    request = _request()
    checker = _LeaseChecker(
        [
            LeaseSnapshot(True, True, "LEASE_INVALID"),
            LeaseSnapshot(False, False, "LEASE_CHECK_UNAVAILABLE"),
        ]
    )
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=checker,
        )
    finally:
        await chain.aclose()

    assert result.state is RunState.CANCELLED
    assert result.failure_code == "LEASE_CHECK_UNAVAILABLE"
    assert chain.understanding_calls == [1]
    assert chain.rag_calls == []
    assert chain.generation_calls == []


class _FailingSink:
    async def emit(self, event):
        raise RuntimeError("sink down")


async def test_event_sink_failure_terminates_execution() -> None:
    chain = _build_chain()
    request = _request()
    try:
        with pytest.raises(EventSinkFailure):
            await chain.runtime.run(
                request,
                events=EventEmitter(_FailingSink(), request),
                lease_checker=_LeaseChecker(),
            )
    finally:
        await chain.aclose()

    assert chain.understanding_calls == [1]
    assert chain.rag_calls == []
    assert chain.generation_calls == []


async def test_missing_subject_clarify_lists_retrieved_candidates() -> None:
    chain = _build_chain(
        understanding_handler=lambda _: _model_response(
            _understanding_content(
                task_intent="clarification",
                aspects=[],
                feature_mentions=[],
                resolved_query="用户搜索词序列是什么？按什么排序？",
                needs_clarification=True,
                clarification_reason="missing_subject",
            )
        ),
        rag_handler=lambda _: httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "source_type": "FEISHU_DOC",
                        "source_id": "doc_search_kw",
                        "doc_version": "v1",
                        "title": "用户搜索词序列",
                        "snippet": (
                            "特征名：search_kw_list\n"
                            "中文名：用户搜索词序列\n"
                            "口径：用户搜索词的序列。"
                        ),
                        "visibility": "INTERNAL",
                        "trust": "trusted",
                    }
                ],
                "coverage": {"complete": True},
            },
        ),
    )
    sink = InMemoryEventSink()
    request = _request()
    try:
        result = await chain.runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=_LeaseChecker(),
        )
    finally:
        await chain.aclose()

    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.CLARIFY
    assert result.outcome.diagnostics["candidate_features"] == [
        "search_kw_list（用户搜索词序列）"
    ]
    assert result.rendered is not None
    assert "可能相关的特征：" in result.rendered.text
    assert "search_kw_list" in result.rendered.text

    payload = next(
        event.payload
        for event in sink.events
        if event.event_type is EventType.UNDERSTANDING_FINISHED
    )
    assert payload["clarify_reason"] == "missing_subject"
    assert payload["needs_clarification"] is True

    candidate_events = [
        event
        for event in sink.events
        if event.event_type is EventType.TOOL_FINISHED
        and event.payload.get("purpose") == "clarify_candidates"
    ]
    assert len(candidate_events) == 1


def test_budget_requires_at_least_two_tool_calls() -> None:
    with pytest.raises(ValueError):
        RuntimeBudget(max_tool_calls=1)


def test_clarification_failures_are_counted_from_fixed_questions() -> None:
    from ai_service.contracts.plan import ClarificationQuestion
    from ai_service.contracts.request import HistoryMessage

    history = [
        HistoryMessage(
            role="assistant",
            content=ClarificationQuestion.MISSING_SUBJECT.value,
        ),
        HistoryMessage(role="user", content="还是这个"),
        HistoryMessage(
            role="assistant",
            content=ClarificationQuestion.MULTIPLE_NAMES.value,
        ),
    ]
    assert count_clarification_failures(history) == 2
