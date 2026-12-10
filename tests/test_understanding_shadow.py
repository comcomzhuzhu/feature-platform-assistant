"""B2/B3 shadow：默认关闭、五种 fallback、主链路隔离与结算字段一致。"""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from ai_service import metrics
from tests.support.legacy_app import build_driver
from ai_service.contracts.agent import (
    AgentRequest,
    EventAck,
    PrincipalContext,
    ReplyType,
    RequestScope,
    TaskIntent,
)
from ai_service.contracts.claims import render_outcome
from ai_service.runtime.driver import AgentDriver
from ai_service.runtime.intent import RuleBasedIntentClassifier
from ai_service.runtime.tools import StaticSearchKnowledgeAdapter, ToolRegistry
from ai_service.runtime.understanding import (
    ConversationUnderstanding,
    ShadowFallbackReason,
    ShadowResult,
    UnderstandingShadow,
)
from ai_service.runtime.workflows import build_default_registry
from ai_service.settings import AIServiceSettings
from ai_service.utils import utcnow
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow as session_utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import AnswerClaim as AnswerClaimRow
from feature_assistant.models.models import Citation, Message, Run
from feature_assistant.schemas.agent_runtime import (
    AgentOutcome,
    AnswerClaim,
    AnswerDraft,
    ClaimKind,
    Evidence,
    EvidenceKind,
    IntentResult,
)
from feature_assistant.services.run_service import ClaimedRun, RunService


def _understanding(**updates) -> ConversationUnderstanding:
    payload = {
        "task_intent": "feature_consultation",
        "aspects": ["definition"],
        "feature_mentions": [
            {"text": "user_gender", "resolved_name": "user_gender", "source": "current"}
        ],
        "resolved_query": "user_gender 的口径是什么？",
        "confidence": 0.9,
        "provenance": "llm",
    }
    payload.update(updates)
    return ConversationUnderstanding.model_validate(payload)


def _success_content(**updates) -> str:
    payload = {
        "task_intent": "feature_consultation",
        "aspects": ["definition"],
        "feature_mentions": [
            {"text": "user_gender", "resolved_name": "user_gender", "source": "current"}
        ],
        "resolved_query": "user_gender 的口径是什么？",
        "sop_scenario": None,
        "multi_intent": False,
        "out_of_scope": False,
        "needs_clarification": False,
        "clarification_reason": None,
        "confidence": 0.9,
        "provenance": "llm",
    }
    payload.update(updates)
    return json.dumps(payload, ensure_ascii=False)


def _shadow(handler) -> tuple[UnderstandingShadow, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    shadow = UnderstandingShadow(
        base_url="http://model.invalid/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=1.0,
        max_tokens=128,
        client=client,
    )
    return shadow, client


async def test_business_query_with_definition_cue_is_normalized() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": _success_content(
                                task_intent="business_query"
                            )
                        }
                    }
                ]
            },
        )

    shadow, client = _shadow(handler)
    try:
        result = await shadow.understand("我想了解下近7天退款金额")
    finally:
        await client.aclose()
    assert result.understanding is not None
    assert result.understanding.task_intent is TaskIntent.FEATURE_CONSULTATION


async def test_calculation_definition_cue_is_normalized() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": _success_content(
                                task_intent="business_query"
                            )
                        }
                    }
                ]
            },
        )

    shadow, client = _shadow(handler)
    try:
        result = await shadow.understand("用户近7天活跃天数是怎么算的？")
    finally:
        await client.aclose()
    assert result.understanding is not None
    assert result.understanding.task_intent is TaskIntent.FEATURE_CONSULTATION


async def test_explicit_value_query_keeps_business_query() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": _success_content(
                                task_intent="business_query"
                            )
                        }
                    }
                ]
            },
        )

    shadow, client = _shadow(handler)
    try:
        result = await shadow.understand("帮我查一下近7天退款金额是多少")
    finally:
        await client.aclose()
    assert result.understanding is not None
    assert result.understanding.task_intent is TaskIntent.BUSINESS_QUERY


async def test_shadow_success_records_metrics_and_usage() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": _success_content()}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    shadow, client = _shadow(handler)
    try:
        result = await shadow.understand("user_gender 的口径是什么？")
    finally:
        await client.aclose()
    assert result.ok and result.prompt_tokens == 10 and result.completion_tokens == 5

    metrics.reset()
    shadow.record(result, run_id="run1", turn_id="turn1")
    rendered = metrics.render_prometheus()
    assert "understanding_shadow_calls_total" in rendered
    assert "understanding_shadow_seconds_count" in rendered
    assert 'direction="input"' in rendered
    assert 'direction="output"' in rendered


@pytest.mark.parametrize(
    ("handler", "reason"),
    [
        (
            lambda _: (_ for _ in ()).throw(httpx.TimeoutException("timeout")),
            ShadowFallbackReason.TIMEOUT,
        ),
        (lambda _: httpx.Response(500, json={}), ShadowFallbackReason.HTTP_ERROR),
        (
            lambda _: httpx.Response(
                200, json={"choices": [{"message": {"content": "not json"}}]}
            ),
            ShadowFallbackReason.INVALID_JSON,
        ),
        (
            lambda _: httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": _success_content(task_intent="bad")}}
                    ]
                },
            ),
            ShadowFallbackReason.SCHEMA_INVALID,
        ),
        (
            lambda _: httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": _success_content(
                                    resolved_query="user_gender 不存在"
                                )
                            }
                        }
                    ]
                },
            ),
            ShadowFallbackReason.FORBIDDEN_CONTENT,
        ),
    ],
)
async def test_shadow_failures_are_fallback(handler, reason) -> None:
    shadow, client = _shadow(handler)
    try:
        result = await shadow.understand("user_gender 的口径是什么？")
    finally:
        await client.aclose()
    assert result.understanding is None
    assert result.fallback_reason is reason


class _FakeShadow:
    def __init__(self, result: ShadowResult) -> None:
        self.result = result
        self.calls = 0
        self.records = 0

    async def understand(self, question, history=()):
        self.calls += 1
        return self.result

    def record(self, result, *, run_id, turn_id) -> None:
        self.records += 1


class _Sink:
    def __init__(self) -> None:
        self.events = []

    async def emit(self, event) -> EventAck:
        self.events.append(event)
        return EventAck(
            event_id=event.event_id,
            accepted=True,
            turn_id=event.turn_id,
            run_id=event.run_id,
            client_seq=event.client_seq,
            seq=len(self.events),
            persisted_at=event.occurred_at,
        )


class _Draft:
    async def build(self, *, request, intent, evidence):
        item = evidence[0]
        return AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text=item.snippet or item.title,
                    evidence_ids=[item.evidence_id],
                )
            ]
        )


def _settings() -> AIServiceSettings:
    return AIServiceSettings(
        model_api_key="test-key",
        agent_search_knowledge_enabled=True,
        rag_base_url="http://rag.invalid/v1",
        agent_run_budget_seconds=30,
        agent_max_tool_calls=3,
    )


def _request() -> AgentRequest:
    return AgentRequest(
        request_id="run_shadow",
        trace_id="trace_shadow",
        turn_id="turn_shadow",
        run_id="run_shadow",
        attempt_no=1,
        conversation_id="conv_shadow",
        question="user_gender 的口径是什么？",
        principal=PrincipalContext(principal_id="u1", principal_type="user"),
        scope=RequestScope(),
        deadline_at=utcnow() + timedelta(seconds=30),
        cancellation_ref="run:shadow",
    )


def _evidence() -> Evidence:
    return Evidence(
        evidence_id="ev_shadow",
        kind=EvidenceKind.RAG_CHUNK,
        source_id="doc_1",
        source_version="v1",
        title="特征文档",
        snippet="user_gender 表示用户性别。",
        source_type="FEISHU_DOC",
        visibility="INTERNAL",
        observed_at=utcnow(),
        trust="trusted",
    )


def _driver(settings: AIServiceSettings, shadow=None) -> AgentDriver:
    registry = ToolRegistry()
    registry.register(StaticSearchKnowledgeAdapter([_evidence()]))
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    return AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=_Draft(),
        classifier=RuleBasedIntentClassifier(),
        understanding_shadow=shadow,
    )


def _snapshot(outcome: AgentOutcome) -> dict:
    return {
        "outcome_type": outcome.outcome_type,
        "intent": outcome.intent.model_dump(mode="json"),
        "claims": [
            {"kind": claim.kind, "text": claim.text}
            for claim in (outcome.draft.claims if outcome.draft else [])
        ],
        "evidence": [
            {
                "kind": item.kind,
                "source_id": item.source_id,
                "source_version": item.source_version,
                "title": item.title,
            }
            for item in outcome.evidence
        ],
        "rendered": render_outcome(outcome).text,
    }


async def test_shadow_off_is_default_and_no_extra_calls() -> None:
    settings = _settings()
    disabled = build_driver(settings=settings)
    assert disabled._understanding_shadow is None

    enabled_settings = settings.model_copy(
        update={"agent_understand_shadow_enabled": True}
    )
    enabled = build_driver(settings=enabled_settings)
    assert enabled._understanding_shadow is not None


async def test_shadow_on_does_not_change_main_chain() -> None:
    settings = _settings()
    off = await _driver(settings).run(_request(), _Sink())

    fake = _FakeShadow(
        ShadowResult(
            understanding=_understanding(),
            fallback_reason=None,
            latency_ms=1,
            prompt_tokens=10,
            completion_tokens=5,
            model="test-model",
        )
    )
    on = await _driver(settings, fake).run(_request(), _Sink())

    assert _snapshot(on) == _snapshot(off)
    assert fake.calls == 1 and fake.records == 1


async def test_shadow_fallback_does_not_change_main_chain() -> None:
    settings = _settings()
    off = await _driver(settings).run(_request(), _Sink())
    fake = _FakeShadow(
        ShadowResult(
            understanding=None,
            fallback_reason=ShadowFallbackReason.SCHEMA_INVALID,
            latency_ms=2,
            prompt_tokens=None,
            completion_tokens=None,
            model="test-model",
        )
    )
    on = await _driver(settings, fake).run(_request(), _Sink())

    assert _snapshot(on) == _snapshot(off)
    assert fake.calls == 1 and fake.records == 1
    assert on.outcome_type is ReplyType.ANSWER


# ---------------------------------------------------------------- B3 结算字段


async def _claim() -> ClaimedRun:
    async with SessionFactory() as session:
        claimed = await RunService(session, get_settings()).claim_next()
    assert claimed is not None and claimed.lease_token
    return claimed


async def _finish(claimed: ClaimedRun, outcome: AgentOutcome):
    async with SessionFactory() as session:
        return await RunService(session, get_settings()).finish_attempt(
            run_id=claimed.run_id,
            attempt_no=claimed.attempt_no,
            lease_token=claimed.lease_token or "",
            outcome=outcome,
        )


def _session_outcome(evidence_id: str) -> AgentOutcome:
    return AgentOutcome(
        outcome_type=ReplyType.ANSWER,
        intent=IntentResult(
            task_intent="feature_consultation",
            feature_route="existing",
            confidence=0.8,
            provenance="rule",
        ),
        draft=AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text="user_gender 表示用户性别。",
                    evidence_ids=[evidence_id],
                )
            ]
        ),
        evidence=[
            Evidence(
                evidence_id=evidence_id,
                kind=EvidenceKind.RAG_CHUNK,
                source_id=f"doc_{evidence_id}",
                source_version="v1",
                title="特征文档",
                snippet="user_gender 表示用户性别。",
                source_type="FEISHU_DOC",
                visibility="INTERNAL",
                observed_at=session_utcnow(),
                trust="trusted",
            )
        ],
    )


async def test_finish_attempt_persists_same_shape_with_equivalent_outcomes(
    client, ask
) -> None:
    await ask("user_gender 的定义？")
    first = await _claim()
    result1 = await _finish(first, _session_outcome("ev_b3_first"))
    assert result1.run_status == "SUCCEEDED"

    await ask("user_gender 的定义？")
    second = await _claim()
    result2 = await _finish(second, _session_outcome("ev_b3_second"))
    assert result2.run_status == "SUCCEEDED"

    async with SessionFactory() as session:
        run1 = await session.get(Run, first.run_id)
        run2 = await session.get(Run, second.run_id)
        message1 = await session.get(Message, run1.answer_message_id)
        message2 = await session.get(Message, run2.answer_message_id)
        claims = (await session.scalars(select(AnswerClaimRow))).all()
        citations = (await session.scalars(select(Citation))).all()

    assert run1.outcome_type == run2.outcome_type == "ANSWER"
    assert message1.content == message2.content
    assert run1.diagnostics == run2.diagnostics
    assert len(claims) == 2
    assert len(citations) == 2
