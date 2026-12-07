"""真实 HTTP Adapter + 模型 Builder + AgentDriver 的离线端到端 AI 流程。"""

import json
import time
from datetime import timedelta

import httpx

from ai_service.app import build_driver
from ai_service.contracts.agent import (
    AgentEvent,
    AgentRequest,
    EventAck,
    EvidenceKind,
    PrincipalContext,
    ReplyType,
    RequestScope,
)
from ai_service.contracts.claims import render_outcome
from ai_service.retrieval import HttpRagRetrieval
from ai_service.runtime.driver import AgentDriver, NullDraftBuilder
from ai_service.runtime.model_builder import OpenAICompatibleStructuredDraftBuilder
from ai_service.runtime.tools import build_default_tool_registry
from ai_service.settings import AIServiceSettings
from ai_service.utils import utcnow

NOW = utcnow()


class _Sink:
    def __init__(self) -> None:
        self.events: list[AgentEvent] = []

    async def emit(self, event: AgentEvent) -> EventAck:
        self.events.append(event)
        return EventAck(
            event_id=event.event_id,
            accepted=True,
            duplicate=False,
            turn_id=event.turn_id,
            run_id=event.run_id,
            client_seq=event.client_seq,
            seq=len(self.events),
            persisted_at=event.occurred_at,
        )


def _settings(**updates) -> AIServiceSettings:
    values = {
        "agent_search_knowledge_enabled": True,
        "rag_base_url": "http://rag.test",
        "rag_retrieval_token": "rag-token",
        "agent_run_budget_seconds": 30,
        "agent_max_model_calls": 2,
        "agent_max_tool_calls": 2,
        "agent_max_repairs": 1,
    }
    values.update(updates)
    return AIServiceSettings(**values)


def _request(**updates) -> AgentRequest:
    values = {
        "request_id": "run_e2e",
        "trace_id": "trace_e2e",
        "turn_id": "turn_e2e",
        "run_id": "run_e2e",
        "attempt_no": 1,
        "conversation_id": "conv_e2e",
        "question": "user_gender 这个特征的定义是什么？",
        "history": [],
        "principal": PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        "scope": RequestScope(
            allowed_source_types=["FEISHU_DOC"],
            feature_domains=["user_profile"],
            resource_ids=["doc_1"],
            as_of="2026-12-01T00:00:00",
        ),
        "deadline_at": NOW + timedelta(seconds=60),
        "cancellation_ref": "run:run_e2e",
    }
    values.update(updates)
    return AgentRequest(**values)


def _hit(**overrides) -> dict:
    value = {
        "source_type": "FEISHU_DOC",
        "source_id": "doc_1",
        "doc_version": "v1",
        "title": "user_gender 口径",
        "snippet": "user_gender 表示用户性别。",
        "url": "https://example.test/doc_1",
        "domain": "user_profile",
        "resource_id": "doc_1",
        "visibility": "INTERNAL",
        "trust": "trusted",
    }
    value.update(overrides)
    return value


def _model_json(evidence_id: str, *, unknown: bool = False) -> dict:
    return {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "DEFINITION",
                "text": "user_gender 表示用户性别。详见 https://model-forbidden.test [S9]",
                "evidence_ids": ["missing-evidence"] if unknown else [evidence_id],
            }
        ],
        "closing": None,
    }


def _completion(payload: dict) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": json.dumps(payload)}}]}


def _driver(handler, *, model_payload=None, model_status=200, settings=None) -> AgentDriver:
    settings = settings or _settings()

    def router(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/retrieve"):
            return handler(request)
        if model_status != 200:
            return httpx.Response(model_status, text="model failure")
        payload = model_payload
        if callable(payload):
            payload = payload(request)
        return httpx.Response(200, json=_completion(payload))

    transport = httpx.MockTransport(router)
    retrieval = HttpRagRetrieval.from_settings(settings, transport=transport)
    builder = OpenAICompatibleStructuredDraftBuilder(
        base_url="http://model.test/v1",
        api_key="test-model-key",
        model_name="test-model",
        transport=transport,
    )
    return AgentDriver(
        settings,
        tools=build_default_tool_registry(settings, retrieval=retrieval),
        draft_builder=builder,
    )


async def test_retrieve_generate_verify_render_answer_path() -> None:
    rag_requests: list[dict] = []

    def rag_handler(request: httpx.Request) -> httpx.Response:
        rag_requests.append(json.loads(request.content))
        return httpx.Response(200, json={"hits": [_hit()], "coverage": {"complete": False}})

    def model_payload(request: httpx.Request) -> dict:
        body = json.loads(request.content)
        prompt = json.loads(body["messages"][1]["content"])
        return _model_json(prompt["evidence"][0]["evidence_id"])

    driver = _driver(rag_handler, model_payload=model_payload)
    sink = _Sink()
    outcome = await driver.run(_request(), sink)

    assert outcome.outcome_type is ReplyType.ANSWER
    assert outcome.draft is not None
    assert outcome.evidence and outcome.evidence[0].kind is EvidenceKind.RAG_CHUNK
    rendered = render_outcome(outcome)
    assert "user_gender 表示用户性别" in rendered.text
    assert "[S1]" in rendered.text
    assert "[S9]" not in rendered.text
    assert "https://" not in rendered.text
    assert len(rendered.cited_evidence) == 1
    assert rendered.cited_evidence[0].source_id == "doc_1"
    assert rag_requests[0]["feature_ref"] == "user_gender"
    assert rag_requests[0]["feature_domains"] == ["user_profile"]
    assert rag_requests[0]["resource_ids"] == ["doc_1"]
    assert rag_requests[0]["as_of"] == "2026-12-01T00:00:00"
    assert any(event.event_type.value == "CLAIM_VERIFIED" for event in sink.events)
    assert [event.event_type.value for event in sink.events][-2:] == [
        "EXECUTION_FINISHED",
        "PHASE_CHANGED",
    ]


async def test_rag_failure_degrades_without_model_call_or_fabricated_answer() -> None:
    model_calls = 0

    def rag_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "upstream"})

    driver = _driver(rag_handler, model_payload=lambda _: _unexpected_model_call())
    original_builder = driver._draft_builder

    async def counting_build(**kwargs):
        nonlocal model_calls
        model_calls += 1
        return await original_builder.build(**kwargs)

    driver._draft_builder.build = counting_build
    outcome = await driver.run(_request(), _Sink())
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "RAG_UPSTREAM_UNAVAILABLE"
    assert outcome.diagnostics["retryable"] is True
    assert outcome.draft is None and outcome.evidence == []
    assert model_calls == 0
    assert "不存在" not in render_outcome(outcome).text


def _unexpected_model_call() -> dict:
    raise AssertionError("RAG 失败后不应调用模型")


async def test_model_failure_degrades_without_unverified_answer() -> None:
    def rag_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": [_hit()], "coverage": {}})

    outcome = await _driver(rag_handler, model_status=500).run(_request(), _Sink())
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "MODEL_UPSTREAM_UNAVAILABLE"
    assert outcome.diagnostics["retryable"] is True
    assert outcome.draft is None and outcome.evidence == []
    assert "user_gender" not in render_outcome(outcome).text


async def test_invalid_model_output_degrades() -> None:
    def rag_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": [_hit()], "coverage": {}})

    def invalid_model(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "not-json"}}]})

    settings = _settings()
    transport = httpx.MockTransport(
        lambda request: (
            httpx.Response(200, json={"hits": [_hit()], "coverage": {}})
            if request.url.path.endswith("/retrieve")
            else invalid_model(request)
        )
    )
    driver = AgentDriver(
        settings,
        tools=build_default_tool_registry(
            settings, retrieval=HttpRagRetrieval.from_settings(settings, transport=transport)
        ),
        draft_builder=OpenAICompatibleStructuredDraftBuilder(
            base_url="http://model.test",
            api_key="key",
            model_name="model",
            transport=transport,
        ),
    )
    outcome = await driver.run(_request(), _Sink())
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "MODEL_INVALID_OUTPUT"
    assert outcome.draft is None


async def test_unknown_evidence_id_repairs_once_then_degrades() -> None:
    model_calls = 0

    def rag_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": [_hit()], "coverage": {}})

    def payload(_: httpx.Request) -> dict:
        nonlocal model_calls
        model_calls += 1
        return _model_json("ev1", unknown=True)

    outcome = await _driver(rag_handler, model_payload=payload).run(_request(), _Sink())
    assert model_calls == 2
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "EVIDENCE_NOT_FOUND"
    assert outcome.draft is None


async def test_repair_skipped_when_deadline_budget_is_low() -> None:
    model_calls = 0

    def rag_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": [_hit()], "coverage": {}})

    def payload(_: httpx.Request) -> dict:
        nonlocal model_calls
        model_calls += 1
        # 首次模型返回后消耗预算，使 VERIFY 后的 repair 剩余不足 1 秒。
        time.sleep(0.35)
        return _model_json("ev1", unknown=True)

    driver = _driver(rag_handler, model_payload=payload)
    request = _request().model_copy(
        update={"deadline_at": utcnow() + timedelta(seconds=1.25)}
    )
    outcome = await driver.run(request, _Sink())
    assert model_calls == 1
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "EVIDENCE_NOT_FOUND"


async def test_scope_mismatch_is_empty_not_absence_claim_and_skips_model() -> None:
    def rag_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"hits": [_hit(domain="other", resource_id="other")], "coverage": {}},
        )

    outcome = await _driver(rag_handler, model_payload=lambda _: _unexpected_model_call()).run(
        _request(), _Sink()
    )
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "NO_EVIDENCE"
    assert "不存在" not in render_outcome(outcome).text


def test_build_driver_uses_null_by_default_and_real_builder_when_configured() -> None:
    assert isinstance(build_driver(AIServiceSettings())._draft_builder, NullDraftBuilder)
    settings = AIServiceSettings(
        model_provider="openai_compatible", model_api_key="test-key"
    )
    assert isinstance(
        build_driver(settings)._draft_builder, OpenAICompatibleStructuredDraftBuilder
    )
