"""AI-Service 指标：模型调用埋点、渲染与 ``/metrics`` 鉴权。"""

import json
from datetime import timedelta

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from ai_service import metrics as ai_metrics
from ai_service.app import app as ai_app
from ai_service.contracts.agent import (
    AgentRequest,
    Evidence,
    EvidenceKind,
    HistoryMessage,
    PrincipalContext,
)
from ai_service.runtime.intent import RuleBasedIntentClassifier
from ai_service.runtime.model_builder import (
    DraftBuildError,
    OpenAICompatibleStructuredDraftBuilder,
)
from ai_service.telemetry import PROMPT_VERSION
from feature_assistant.common.utils import utcnow

_AUTH = {"Authorization": "Bearer test-internal-token"}
_DRAFT = {
    "claims": [
        {
            "claim_id": "c1",
            "kind": "DEFINITION",
            "text": "user_gender 表示用户性别。",
            "evidence_ids": ["ev1"],
        }
    ],
    "closing": None,
}


def _request() -> AgentRequest:
    return AgentRequest(
        request_id="run_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        conversation_id="conv_1",
        question="user_gender 的定义？",
        history=[HistoryMessage(role="user", content="上一轮问题")],
        inputs=[],
        principal=PrincipalContext(principal_id="u1", principal_type="user"),
        deadline_at=utcnow() + timedelta(seconds=30),
        cancellation_ref="run:run_1",
    )


def _evidence(snippet: str = "user_gender 表示用户性别。") -> Evidence:
    return Evidence(
        evidence_id="ev1",
        kind=EvidenceKind.RAG_CHUNK,
        source_id="doc_1",
        source_version="v1",
        title="口径文档",
        snippet=snippet,
        observed_at=utcnow(),
        trust="trusted",
    )


def _builder(handler) -> OpenAICompatibleStructuredDraftBuilder:
    return OpenAICompatibleStructuredDraftBuilder(
        base_url="http://model.test/v1/",
        api_key="test-model-secret",
        model_name="test-model",
        transport=httpx.MockTransport(handler),
    )


async def _build(builder: OpenAICompatibleStructuredDraftBuilder, evidence=None):
    request = _request()
    return await builder.build_with_metadata(
        request=request,
        intent=RuleBasedIntentClassifier().classify(request.question),
        evidence=[_evidence()] if evidence is None else evidence,
    )


async def test_successful_model_call_records_calls_seconds_and_tokens() -> None:
    ai_metrics.reset()

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "test-model-from-response",
                "choices": [
                    {"message": {"role": "assistant", "content": json.dumps(_DRAFT)}}
                ],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7},
            },
        )

    draft, metadata = await _build(_builder(handler))

    assert draft is not None
    assert metadata.input_tokens == 11
    text = ai_metrics.render_prometheus()
    labels = f'model="test-model-from-response",prompt_version="{PROMPT_VERSION}"'
    assert f'model_calls_total{{{labels},result="ok"}} 1' in text
    assert f'model_call_seconds_count{{{labels},result="ok"}} 1' in text
    assert (
        f'model_tokens_total{{direction="input",{labels}}} 11' in text
    )
    assert (
        f'model_tokens_total{{direction="output",{labels}}} 7' in text
    )


async def test_version_claim_is_normalized_to_evidence_version() -> None:
    ai_metrics.reset()
    payload = {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "VERSION",
                "text": "资料版本为 v1，当前有效",
                "evidence_ids": ["ev1"],
            }
        ],
        "closing": None,
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "test-model-from-response",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(payload),
                        }
                    }
                ],
            },
        )

    draft, _ = await _build(_builder(handler))
    assert draft is not None
    assert draft.claims[0].text == "资料版本为 v1"


async def test_missing_data_type_claim_is_added_from_evidence() -> None:
    ai_metrics.reset()
    payload = {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "DEFINITION",
                "text": "近1天支付订单数为统计日成功支付订单数量。",
                "evidence_ids": ["ev1"],
            }
        ],
        "closing": None,
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "test-model-from-response",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(payload),
                        }
                    }
                ],
            },
        )

    draft, _ = await _build(
        _builder(handler),
        evidence=[_evidence(snippet="近1天支付订单数 数据类型：BIGINT")],
    )
    assert draft is not None
    assert len(draft.claims) == 2
    assert any("BIGINT" in claim.text for claim in draft.claims)


async def test_existing_data_type_claim_is_not_duplicated() -> None:
    ai_metrics.reset()
    payload = {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "DEFINITION",
                "text": "近1天支付订单数 数据类型为 BIGINT。",
                "evidence_ids": ["ev1"],
            }
        ],
        "closing": None,
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "test-model-from-response",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(payload),
                        }
                    }
                ],
            },
        )

    draft, _ = await _build(
        _builder(handler),
        evidence=[_evidence(snippet="近1天支付订单数 数据类型：BIGINT")],
    )
    assert draft is not None
    assert len(draft.claims) == 1


async def test_failed_model_call_records_error_result() -> None:
    ai_metrics.reset()

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "upstream"})

    with pytest.raises(DraftBuildError):
        await _build(_builder(handler))

    text = ai_metrics.render_prometheus()
    labels = f'model="test-model",prompt_version="{PROMPT_VERSION}",result="error"'
    assert f"model_calls_total{{{labels}}} 1" in text
    assert f"model_call_seconds_count{{{labels}}} 1" in text
    assert "model_tokens_total" not in text


async def test_no_evidence_records_nothing() -> None:
    ai_metrics.reset()

    def handler(_: httpx.Request) -> httpx.Response:  # pragma: no cover - 不应被调用
        raise AssertionError("无证据时不得发起模型调用")

    draft, metadata = await _build(_builder(handler), evidence=[])

    assert draft is None
    assert metadata.input_tokens is None
    assert ai_metrics.render_prometheus() == ""


async def test_ai_service_metrics_endpoint_requires_internal_token() -> None:
    ai_metrics.reset()
    transport = ASGITransport(app=ai_app)
    async with AsyncClient(transport=transport, base_url="http://ai-test") as client:
        assert (await client.get("/metrics")).status_code == 401

        ai_metrics.incr(
            "model_calls",
            model="test-model",
            prompt_version=PROMPT_VERSION,
            result="ok",
        )
        response = await client.get("/metrics", headers=_AUTH)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert (
        f'model_calls_total{{model="test-model",prompt_version="{PROMPT_VERSION}",'
        'result="ok"} 1' in response.text
    )
