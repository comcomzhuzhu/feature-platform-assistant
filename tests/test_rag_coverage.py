"""RAG coverage 三态归一化：空结果不能被解释为“特征不存在”。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from ai_service.contracts.agent import (
    AgentRequest,
    Aspect,
    EventAck,
    IntentResult,
    PrincipalContext,
    ReplyType,
    RequestScope,
    SearchKnowledgeInput,
    ToolContext,
)
from ai_service.runtime.driver import AgentDriver
from ai_service.runtime.tools import (
    SearchKnowledgeAdapter,
    ToolRegistry,
    normalize_rag_coverage,
)
from ai_service.runtime.workflows import build_default_registry
from ai_service.retrieval import RetrievalBatch
from ai_service.settings import AIServiceSettings
from ai_service.utils import utcnow


@pytest.mark.parametrize(
    ("raw", "state", "complete"),
    [
        (None, "NOT_REPORTED", False),
        ({}, "NOT_REPORTED", False),
        ({"complete": True, "missing_partitions": []}, "COMPLETE", True),
        ({"complete": False, "missing_partitions": []}, "INCOMPLETE", False),
        (
            {"complete": True, "missing_partitions": ["domain:order"]},
            "INCOMPLETE",
            False,
        ),
        (
            {"complete": True, "partial_failure": True, "missing_partitions": []},
            "INCOMPLETE",
            False,
        ),
        (
            {"complete": True, "degraded_reasons": ["one shard timeout"]},
            "INCOMPLETE",
            False,
        ),
        ({"complete": "yes"}, "INCOMPLETE", False),
        ({"complete": True, "missing_partitions": {"bad": 1}}, "INCOMPLETE", False),
        (["bad"], "INCOMPLETE", False),
    ],
)
def test_normalize_rag_coverage(raw, state: str, complete: bool) -> None:
    result = normalize_rag_coverage(raw)
    assert result["state"] == state
    assert result["complete"] is complete


class _EmptyRetrieval:
    def __init__(self, coverage) -> None:
        self._coverage = coverage

    async def search(self, **_kwargs):
        return RetrievalBatch(citations=[], coverage=self._coverage)


def _context() -> ToolContext:
    return ToolContext(
        request_id="run_cov",
        trace_id="trace_cov",
        turn_id="turn_cov",
        run_id="run_cov",
        attempt_no=1,
        principal=PrincipalContext(principal_id="u1", principal_type="user"),
        cancellation_ref="run:cov",
        deadline_at=utcnow() + timedelta(seconds=30),
    )


async def test_adapter_exposes_incomplete_coverage_and_error_code() -> None:
    adapter = SearchKnowledgeAdapter(
        _EmptyRetrieval({"complete": True, "missing_partitions": ["domain:order"]}),
        enabled=True,
    )
    result = await adapter.execute(SearchKnowledgeInput(query="user_gender"), _context())

    assert result.coverage is not None
    assert result.coverage.complete is False
    assert result.coverage.missing_partitions == ["domain:order"]
    assert result.coverage.queried_scope["coverage_state"] == "INCOMPLETE"
    assert result.error_code == "INSUFFICIENT_COVERAGE"
    assert result.diagnostics["coverage"]["state"] == "INCOMPLETE"


async def test_adapter_complete_empty_is_not_an_absence_claim() -> None:
    adapter = SearchKnowledgeAdapter(
        _EmptyRetrieval({"complete": True, "missing_partitions": []}), enabled=True
    )
    result = await adapter.execute(SearchKnowledgeInput(query="unknown_term"), _context())

    assert result.status.value == "EMPTY"
    assert result.coverage is not None and result.coverage.complete is True
    assert result.error_code is None
    assert not result.evidence


class _Sink:
    async def emit(self, event) -> EventAck:
        return EventAck(
            event_id=event.event_id,
            accepted=True,
            turn_id=event.turn_id,
            run_id=event.run_id,
            client_seq=event.client_seq,
            seq=1,
            persisted_at=event.occurred_at,
        )


class _NoModel:
    async def build(self, **_kwargs):
        raise AssertionError("空结果不应调用模型")


class _EmptyDriver(AgentDriver):
    def __init__(self, coverage) -> None:
        self.coverage = coverage
        settings = AIServiceSettings(
            model_api_key="test-key", agent_search_knowledge_enabled=True
        )
        registry = ToolRegistry()
        registry.register(SearchKnowledgeAdapter(_EmptyRetrieval(coverage), enabled=True))
        registry.register_policy("kb_read_v1", lambda _ctx: True)
        super().__init__(
            settings,
            workflows=build_default_registry(settings),
            tools=registry,
            draft_builder=_NoModel(),
            classifier=_ExistenceFreeClassifier(),
        )


class _ExistenceFreeClassifier:
    def classify(self, _question: str) -> IntentResult:
        return IntentResult(
            task_intent="feature_consultation",
            feature_route="existing",
            feature_ref="user_gender",
            normalized_feature_ref="user_gender",
            aspects=[Aspect.DEFINITION],
            confidence=0.9,
            provenance="rule",
        )


def _request() -> AgentRequest:
    return AgentRequest(
        request_id="run_cov_driver",
        trace_id="trace_cov_driver",
        turn_id="turn_cov_driver",
        run_id="run_cov_driver",
        attempt_no=1,
        conversation_id="conv_cov",
        question="user_gender 的口径是什么？",
        principal=PrincipalContext(principal_id="u1", principal_type="user"),
        scope=RequestScope(),
        deadline_at=utcnow() + timedelta(seconds=30),
        cancellation_ref="run:cov_driver",
    )


@pytest.mark.parametrize(
    ("coverage", "expected_code"),
    [
        ({"complete": False, "missing_partitions": []}, "INSUFFICIENT_COVERAGE"),
        ({"complete": True, "missing_partitions": ["domain:order"]}, "INSUFFICIENT_COVERAGE"),
        ({}, "NO_EVIDENCE"),
    ],
)
async def test_driver_distinguishes_insufficient_coverage(coverage, expected_code) -> None:
    outcome = await _EmptyDriver(coverage).run(_request(), _Sink())

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == expected_code
    assert outcome.draft is None
