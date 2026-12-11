"""S9 T3：S7 回归在 runtime 层的锁定。

生成层拒绝模型自造引用标记；合法引用仍只由 renderer 生成。
其余 S7 回归（绕过生成层的 renderer 剥离、Evidence.title 双路径、
agent_sop_inconsistent 指标）已由 ``tests/test_hard_constraints_and_contract.py`` 锁定。
"""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest

from ai_service.cancellation import LeaseSnapshot
from ai_service.contracts.outcome import OutcomeType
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
from ai_service.tools import RagTool
from ai_service.understanding import UnderstandingService
from ai_service.utils import utcnow
from ai_service.verification import ClaimVerifier


def _understanding_content() -> str:
    return json.dumps(
        {
            "task_intent": "feature_consultation",
            "aspects": ["definition"],
            "feature_mentions": [
                {
                    "text": "user_gender",
                    "resolved_name": "user_gender",
                    "source": "current",
                }
            ],
            "resolved_query": "user_gender 的定义",
            "sop_scenario": None,
            "multi_intent": False,
            "out_of_scope": False,
            "needs_clarification": False,
            "clarification_reason": None,
            "confidence": 0.9,
            "provenance": "llm",
        },
        ensure_ascii=False,
    )


def _claim_text(text: str) -> str:
    return json.dumps(
        {
            "claims": [
                {
                    "claim_id": "c1",
                    "kind": "definition",
                    "text": text,
                    "evidence_ids": ["ev_rag_1"],
                }
            ]
        },
        ensure_ascii=False,
    )


def _model_response(content: str) -> httpx.Response:
    return httpx.Response(
        200, json={"choices": [{"message": {"content": content}}]}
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


def _request() -> Request:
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
        deadline_at=utcnow() + timedelta(seconds=20),
        cancellation_ref="run:run_1",
    )


class _LeaseChecker:
    async def get_lease(self, run_id: str) -> LeaseSnapshot:
        return LeaseSnapshot(True, True, "LEASE_INVALID")


async def _run(generation_handler):
    understanding_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: _model_response(_understanding_content())
        )
    )
    generation_calls: list[int] = []

    def generation(request: httpx.Request) -> httpx.Response:
        generation_calls.append(1)
        return generation_handler(request)

    generation_client = httpx.AsyncClient(
        transport=httpx.MockTransport(generation)
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: _rag_response())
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
            catalog_available=False,
            retrieval_available=True,
        ),
        budget=RuntimeBudget(max_tool_calls=2),
    )
    request = _request()
    sink = InMemoryEventSink()
    try:
        result = await runtime.run(
            request,
            events=EventEmitter(sink, request),
            lease_checker=_LeaseChecker(),
        )
    finally:
        await understanding_client.aclose()
        await generation_client.aclose()
        await rag_client.aclose()
    return result, sink, generation_calls


@pytest.fixture(autouse=True)
def _reset_metrics():
    metrics.reset()
    yield


async def test_runtime_rejects_model_authored_citation_marker() -> None:
    result, _, generation_calls = await _run(
        lambda _: _model_response(_claim_text("user_gender 表示用户性别[S9]。"))
    )

    assert result.state is RunState.SETTLED
    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.DEGRADED
    assert result.outcome.diagnostics["error_code"] == "MODEL_INVALID_OUTPUT"
    assert result.rendered is not None
    assert "[S9]" not in result.rendered.text
    assert "[S1]" not in result.rendered.text
    # 非法输出 repair 1 次后仍失败：生成层恰好调用 2 次。
    assert len(generation_calls) == 2


async def test_runtime_renders_only_renderer_generated_markers() -> None:
    result, _, generation_calls = await _run(
        lambda _: _model_response(_claim_text("user_gender 表示用户性别。"))
    )

    assert result.state is RunState.SETTLED
    assert result.outcome is not None
    assert result.outcome.outcome_type is OutcomeType.ANSWER
    assert result.rendered is not None
    assert result.rendered.text == (
        "user_gender 表示用户性别。 [S1]\n\n"
        "【目录核验】无法核验（目录未配置）"
    )
    assert result.rendered.text.count("[S") == 1
    assert result.rendered.citations[0].marker == "[S1]"
    assert len(generation_calls) == 1
