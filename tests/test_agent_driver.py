"""Phase Driver：主流程、降级、澄清、取消与事件顺序。"""

from datetime import timedelta

import pytest

from feature_assistant.schemas.agent_runtime import (
    AgentRequest,
    AnswerClaim,
    AnswerDraft,
    ClaimKind,
    EventAck,
    Evidence,
    EvidenceKind,
    FeatureRoute,
    IntentResult,
    PrincipalContext,
    ReplyType,
    RequestScope,
    TaskIntent,
)
from ai_service.retrieval import RetrievalCitation
from ai_service.contracts.claims import (
    CATALOG_UNAVAILABLE_TEXT,
    DISCOVERY_CLOSING,
    render_outcome,
)
from ai_service.runtime.driver import (
    AgentCancelledError,
    AgentDriver,
    DraftBuildError,
    EventSinkFailure,
)
from ai_service.runtime.intent import RuleBasedIntentClassifier
from ai_service.runtime.tools import (
    StaticSearchKnowledgeAdapter,
    ToolRegistry,
    build_default_tool_registry,
)
from ai_service.runtime.workflows import build_default_registry
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow

NOW = utcnow()


def _settings():
    return get_settings().model_copy(
        update={
            "agent_search_knowledge_enabled": True,
            "agent_run_budget_seconds": 30,
            "agent_max_model_calls": 2,
            "agent_max_tool_calls": 2,
            "agent_max_repairs": 1,
        }
    )


def _request(
    question: str = "user_gender 这个特征的定义和单位是什么？",
    *,
    permissions: list[str] | None = None,
    source_types: list[str] | None = None,
    domains: list[str] | None = None,
    resources: list[str] | None = None,
) -> AgentRequest:
    return AgentRequest(
        request_id="run_1",
        trace_id="turn_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        conversation_id="conv_1",
        question=question,
        principal=PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=permissions or [],
        ),
        scope=RequestScope(
            feature_domains=domains or [],
            resource_ids=resources or [],
            allowed_source_types=source_types or [],
        ),
        deadline_at=NOW + timedelta(seconds=60),
        cancellation_ref="run:run_1",
    )


def _evidence() -> Evidence:
    return Evidence(
        evidence_id="ev1",
        kind=EvidenceKind.RAG_CHUNK,
        source_id="doc_1",
        source_version="v1",
        title="特征文档",
        snippet="user_gender 表示用户性别。",
        observed_at=NOW,
        trust="trusted",
    )


class RecordingSink:
    def __init__(self, *, fail: bool = False) -> None:
        self.events = []
        self.fail = fail

    async def emit(self, event) -> EventAck:
        if self.fail:
            raise RuntimeError("db down")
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


class GoodDraftBuilder:
    async def build(self, *, request, intent, evidence):
        return AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text=evidence[0].snippet or evidence[0].title,
                    evidence_ids=[evidence[0].evidence_id],
                )
            ]
        )


class NoneDraftBuilder:
    """模拟模型合法返回空草稿，不依赖已删除的 placeholder provider。"""

    async def build(self, *, request, intent, evidence):
        return None


class BadDraftBuilder:
    def __init__(self) -> None:
        self.calls = 0

    async def build(self, *, request, intent, evidence):
        self.calls += 1
        return AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text="伪造证据",
                    evidence_ids=["missing"],
                )
            ]
        )


class RepairDraftBuilder(BadDraftBuilder):
    async def build(self, *, request, intent, evidence):
        self.calls += 1
        if self.calls == 1:
            return AnswerDraft(
                claims=[
                    AnswerClaim(
                        claim_id="c1",
                        kind=ClaimKind.DEFINITION,
                        text="伪造证据",
                        evidence_ids=["missing"],
                    )
                ]
            )
        return AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text=evidence[0].snippet or evidence[0].title,
                    evidence_ids=[evidence[0].evidence_id],
                )
            ]
        )


class ClarifyClassifier:
    def classify(self, question: str) -> IntentResult:
        return IntentResult(
            task_intent=TaskIntent.FEATURE_CONSULTATION,
            feature_route=FeatureRoute.UNSURE,
            confidence=0.5,
            provenance="rule",
            needs_clarification=True,
            clarification_question="请提供具体特征名。",
        )


class Cancelled:
    async def is_cancelled(self, cancellation_ref: str) -> bool:
        return True


_DEFAULT = object()


def _driver(
    *, items=None, draft_builder=_DEFAULT, classifier=None, catalog_available=False
) -> AgentDriver:
    settings = _settings()
    if catalog_available:
        settings = settings.model_copy(
            update={
                "agent_query_feature_enabled": True,
                "catalog_base_url": "http://catalog",
            }
        )
    registry = ToolRegistry()
    registry.register(StaticSearchKnowledgeAdapter(items or []))
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    return AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=GoodDraftBuilder() if draft_builder is _DEFAULT else draft_builder,
        classifier=classifier or RuleBasedIntentClassifier(),
    )


async def test_answer_flow_emits_ordered_events() -> None:
    sink = RecordingSink()
    outcome = await _driver(items=[_evidence()]).run(_request(), sink)

    assert outcome.outcome_type is ReplyType.ANSWER
    assert outcome.draft is not None
    event_types = [event.event_type.value for event in sink.events]
    assert "TOOL_STARTED" in event_types and "TOOL_FINISHED" in event_types
    assert "CLAIM_VERIFIED" in event_types
    assert event_types[-2] == "EXECUTION_FINISHED"
    assert [event.client_seq for event in sink.events] == list(
        range(1, len(sink.events) + 1)
    )
    phases = [
        event.payload["to_phase"]
        for event in sink.events
        if event.event_type.value == "PHASE_CHANGED"
    ]
    assert phases[0] == "UNDERSTAND"
    assert phases[-1] == "DONE"


async def test_empty_evidence_degrades_without_claiming_absence() -> None:
    outcome = await _driver(items=[]).run(_request(), RecordingSink())
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "NO_EVIDENCE"
    assert "不存在" not in outcome.diagnostics["message"]


async def test_vague_existence_uses_discovery_with_fixed_disclaimer() -> None:
    """类目/描述型存在性问题：列候选定义 + 固定声明，不产生存在性结论。"""
    outcome = await _driver(items=[_evidence()]).run(
        _request("有没有用户点击特征"), RecordingSink()
    )
    assert outcome.outcome_type is ReplyType.ANSWER
    assert outcome.draft is not None
    assert all(claim.kind is not ClaimKind.EXISTENCE for claim in outcome.draft.claims)
    assert outcome.draft.closing == DISCOVERY_CLOSING
    rendered = render_outcome(outcome)
    assert DISCOVERY_CLOSING in rendered.text


async def test_concrete_existence_without_catalog_degrades_with_fixed_text() -> None:
    """具体字段名 + 目录不可用：固定“无法核验”提示，不转人工。"""
    outcome = await _driver(items=[_evidence()]).run(
        _request("order_cnt_1d 存在吗？"), RecordingSink()
    )
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "CATALOG_UNAVAILABLE"
    assert render_outcome(outcome).text == CATALOG_UNAVAILABLE_TEXT


async def test_no_structured_draft_degrades() -> None:
    sink = RecordingSink()
    outcome = await _driver(
        items=[_evidence()], draft_builder=NoneDraftBuilder()
    ).run(_request(), sink)
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "NO_STRUCTURED_DRAFT"


async def test_verification_failure_repairs_once_then_degrades() -> None:
    builder = BadDraftBuilder()
    outcome = await _driver(items=[_evidence()], draft_builder=builder).run(
        _request(), RecordingSink()
    )
    assert builder.calls == 2
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "EVIDENCE_NOT_FOUND"


class MetadataDraftBuilder(GoodDraftBuilder):
    async def build_with_metadata(self, *, request, intent, evidence):
        draft = await super().build(request=request, intent=intent, evidence=evidence)
        from ai_service.telemetry import ModelCallMetadata

        return draft, ModelCallMetadata(
            model="real-test-model", input_tokens=12, output_tokens=5
        )


class InvalidOnceDraftBuilder(GoodDraftBuilder):
    def __init__(self) -> None:
        self.calls = 0

    async def build(self, *, request, intent, evidence):
        self.calls += 1
        if self.calls == 1:
            raise DraftBuildError("MODEL_INVALID_OUTPUT")
        return await super().build(request=request, intent=intent, evidence=evidence)


async def test_failed_model_call_is_recorded_before_repair() -> None:
    sink = RecordingSink()
    outcome = await _driver(items=[_evidence()], draft_builder=InvalidOnceDraftBuilder()).run(
        _request(), sink
    )
    assert outcome.outcome_type is ReplyType.ANSWER
    events = [
        event.payload
        for event in sink.events
        if event.event_type.value == "MODEL_CALL_FINISHED"
    ]
    assert [item["status"] for item in events] == ["INVALID_OUTPUT", "OK"]
    assert [item["call_index"] for item in events] == [1, 2]
    assert events[0]["error_code"] == "MODEL_INVALID_OUTPUT"
    assert events[0]["repair_index"] == 0
    assert events[1]["repair_index"] == 1


async def test_model_call_events_include_usage_and_failure() -> None:
    sink = RecordingSink()
    await _driver(items=[_evidence()], draft_builder=MetadataDraftBuilder()).run(
        _request(), sink
    )
    model_events = [
        event.payload
        for event in sink.events
        if event.event_type.value == "MODEL_CALL_FINISHED"
    ]
    assert len(model_events) == 1
    assert model_events[0]["status"] == "OK"
    assert model_events[0]["model"] == "real-test-model"
    assert model_events[0]["input_tokens"] == 12
    assert model_events[0]["output_tokens"] == 5
    assert model_events[0]["call_index"] == 1
    assert model_events[0]["repair_index"] == 0
    assert model_events[0]["attempt_no"] == 1
    assert model_events[0]["contract_version"]
    assert model_events[0]["duration_ms"] >= 0

    failing_sink = RecordingSink()
    outcome = await _driver(
        items=[_evidence()], draft_builder=NoneDraftBuilder()
    ).run(_request(), failing_sink)
    assert outcome.outcome_type is ReplyType.DEGRADED
    null_call = [
        event.payload
        for event in failing_sink.events
        if event.event_type.value == "MODEL_CALL_FINISHED"
    ]
    assert len(null_call) == 1
    assert null_call[0]["status"] == "OK"
    assert null_call[0]["input_tokens"] is None
    assert null_call[0]["output_tokens"] is None


async def test_validation_failures_and_successful_repair_are_ordered() -> None:
    sink = RecordingSink()
    outcome = await _driver(items=[_evidence()], draft_builder=RepairDraftBuilder()).run(
        _request(), sink
    )
    assert outcome.outcome_type is ReplyType.ANSWER
    events = [
        event.payload
        for event in sink.events
        if event.event_type.value == "VALIDATION_FINISHED"
    ]
    assert [(item["result"], item["error_code"]) for item in events] == [
        ("FAIL", "EVIDENCE_NOT_FOUND"),
        ("REPAIRED", "NONE"),
    ]
    assert events[0]["claim_id"] == "c1"
    assert events[0]["evidence_ids"] == ["missing"]
    assert events[0]["repair_index"] == 0
    assert events[1]["repair_index"] == 1
    assert all(item["attempt_no"] == 1 for item in events)
    assert all(item["duration_ms"] >= 0 for item in events)


async def test_second_validation_failure_is_degraded_not_repaired() -> None:
    sink = RecordingSink()
    outcome = await _driver(items=[_evidence()], draft_builder=BadDraftBuilder()).run(
        _request(), sink
    )
    assert outcome.outcome_type is ReplyType.DEGRADED
    events = [
        event.payload
        for event in sink.events
        if event.event_type.value == "VALIDATION_FINISHED"
    ]
    assert [(item["result"], item["error_code"]) for item in events] == [
        ("FAIL", "EVIDENCE_NOT_FOUND"),
        ("DEGRADED", "EVIDENCE_NOT_FOUND"),
    ]
    assert events[-1]["repair_index"] == 1


async def test_no_repair_budget_emits_degraded_without_second_call() -> None:
    settings = _settings().model_copy(update={"agent_max_repairs": 0})
    registry = ToolRegistry()
    registry.register(StaticSearchKnowledgeAdapter([_evidence()]))
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    builder = BadDraftBuilder()
    driver = AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=builder,
    )
    sink = RecordingSink()
    outcome = await driver.run(_request(), sink)
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert builder.calls == 1
    events = [
        event.payload
        for event in sink.events
        if event.event_type.value == "VALIDATION_FINISHED"
    ]
    assert len(events) == 1
    assert events[0]["result"] == "DEGRADED"
    assert events[0]["error_code"] == "EVIDENCE_NOT_FOUND"
    assert events[0]["repair_index"] == 0


async def test_model_repair_budget_exhausted_does_not_emit_repaired() -> None:
    settings = _settings().model_copy(update={"agent_max_model_calls": 1})
    registry = ToolRegistry()
    registry.register(StaticSearchKnowledgeAdapter([_evidence()]))
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    driver = AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=InvalidOnceDraftBuilder(),
    )
    sink = RecordingSink()
    outcome = await driver.run(_request(), sink)
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "NO_STRUCTURED_DRAFT"
    events = [
        event.payload
        for event in sink.events
        if event.event_type.value == "VALIDATION_FINISHED"
    ]
    assert [item["result"] for item in events] == ["FAIL", "DEGRADED"]
    assert all(item["result"] != "REPAIRED" for item in events)


class LongEvidenceIdBuilder:
    async def build(self, *, request, intent, evidence):
        return AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text="伪造证据",
                    evidence_ids=["x" * 70_000],
                )
            ]
        )


async def test_oversized_evidence_id_is_bounded_before_event_sink() -> None:
    settings = _settings().model_copy(update={"agent_max_repairs": 0})
    registry = ToolRegistry()
    registry.register(StaticSearchKnowledgeAdapter([_evidence()]))
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    driver = AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=LongEvidenceIdBuilder(),
    )
    sink = RecordingSink()
    outcome = await driver.run(_request(), sink)
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "EVIDENCE_NOT_FOUND"
    assert sink.events
    for event in sink.events:
        assert len(event.model_dump_json().encode("utf-8")) < 64 * 1024
    validation = next(
        event.payload
        for event in sink.events
        if event.event_type.value == "VALIDATION_FINISHED"
    )
    assert validation["payload_truncated"] is True
    assert all(len(item) <= 256 for item in validation["evidence_ids"])


class MediumEvidenceIdBuilder(LongEvidenceIdBuilder):
    async def build(self, *, request, intent, evidence):
        draft = await super().build(request=request, intent=intent, evidence=evidence)
        assert draft is not None
        draft.claims[0].evidence_ids = ["x" * 1000]
        return draft


async def test_medium_evidence_id_is_normalized_before_session_validation() -> None:
    from feature_assistant.services.run_event_service import validate_event_payload

    settings = _settings().model_copy(update={"agent_max_repairs": 0})
    registry = ToolRegistry()
    registry.register(StaticSearchKnowledgeAdapter([_evidence()]))
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    driver = AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=MediumEvidenceIdBuilder(),
    )
    sink = RecordingSink()
    await driver.run(_request(), sink)
    validation = next(
        event.payload
        for event in sink.events
        if event.event_type.value == "VALIDATION_FINISHED"
    )
    assert len(validation["evidence_ids"][0]) == 256
    assert validation["payload_truncated"] is True
    assert validate_event_payload("VALIDATION_FINISHED", validation) is None


async def test_smalltalk_answers_without_tool() -> None:
    sink = RecordingSink()
    outcome = await _driver(items=[_evidence()]).run(_request("你好"), sink)
    assert outcome.outcome_type is ReplyType.ANSWER
    event_types = [event.event_type.value for event in sink.events]
    assert "TOOL_STARTED" not in event_types


async def test_business_query_declines() -> None:
    outcome = await _driver(items=[_evidence()]).run(
        _request("现在有多少特征在线"), RecordingSink()
    )
    assert outcome.outcome_type is ReplyType.DECLINE


async def test_clarification_short_circuits() -> None:
    outcome = await _driver(
        classifier=ClarifyClassifier(), catalog_available=True
    ).run(_request(), RecordingSink())
    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["clarification_question"] == "请提供具体特征名。"


async def test_cancelled_attempt_stops_before_model_or_tool() -> None:
    with pytest.raises(AgentCancelledError):
        await _driver(items=[_evidence()]).run(
            _request(), RecordingSink(), cancellation=Cancelled()
        )


async def test_event_sink_failure_stops_execution() -> None:
    with pytest.raises(EventSinkFailure):
        await _driver(items=[_evidence()]).run(_request(), RecordingSink(fail=True))


class _StaticRetrieval:
    def __init__(self, items: list[RetrievalCitation]) -> None:
        self.items = items
        self.calls: list[dict] = []

    async def search(
        self,
        *,
        question: str,
        top_k: int = 5,
        filters: dict | None = None,
        deadline_at=None,
    ) -> list[RetrievalCitation]:
        self.calls.append(dict(filters or {}))
        return list(self.items)


def _citation(
    source_type: str, source_id: str, *, domain: str, resource_id: str
) -> RetrievalCitation:
    return RetrievalCitation(
        source_type=source_type,
        source_id=source_id,
        title=f"{source_type} 文档",
        doc_version="v1",
        snippet="user_gender 表示用户性别。",
        domain=domain,
        resource_id=resource_id,
        trust="trusted",
    )


async def test_source_scope_is_enforced_server_side() -> None:
    settings = _settings()
    driver = AgentDriver(
        settings,
        tools=build_default_tool_registry(
            settings,
            retrieval=_StaticRetrieval(
                [
                    _citation(
                        "FEISHU_DOC", "doc_1", domain="user_profile", resource_id="doc_1"
                    ),
                    _citation(
                        "TICKET", "ticket_1", domain="user_profile", resource_id="ticket_1"
                    ),
                ]
            ),
        ),
        draft_builder=GoodDraftBuilder(),
    )
    outcome = await driver.run(
        _request(permissions=["knowledge:read"], source_types=["FEISHU_DOC"]),
        RecordingSink(),
    )
    assert outcome.outcome_type is ReplyType.ANSWER
    assert {item.source_type for item in outcome.evidence} == {"FEISHU_DOC"}


async def test_domain_and_resource_scope_are_injected_and_enforced() -> None:
    settings = _settings()
    retrieval = _StaticRetrieval(
        [
            _citation("FEISHU_DOC", "doc_1", domain="user_profile", resource_id="doc_1"),
            _citation("FEISHU_DOC", "doc_2", domain="order", resource_id="doc_2"),
            _citation("FEISHU_DOC", "doc_3", domain="other", resource_id="doc_3"),
        ]
    )
    driver = AgentDriver(
        settings,
        tools=build_default_tool_registry(settings, retrieval=retrieval),
        draft_builder=GoodDraftBuilder(),
    )
    outcome = await driver.run(
        _request(
            permissions=["knowledge:read"],
            source_types=["FEISHU_DOC"],
            domains=["user_profile"],
            resources=["doc_1"],
        ),
        RecordingSink(),
    )
    assert outcome.outcome_type is ReplyType.ANSWER
    assert [item.source_id for item in outcome.evidence] == ["doc_1"]
    assert retrieval.calls[0]["feature_domains"] == ["user_profile"]
    assert retrieval.calls[0]["resource_ids"] == ["doc_1"]


class _CancelAtCheck:
    """前 ``allowed_checks`` 次检查返回有效，随后模拟 active=false。"""

    reason = "LEASE_INVALID"

    def __init__(self, allowed_checks: int) -> None:
        self.allowed_checks = allowed_checks
        self.calls = 0

    async def is_cancelled(self, cancellation_ref: str) -> bool:
        self.calls += 1
        return self.calls > self.allowed_checks


async def test_cancelled_attempt_emits_execution_failed_diagnostic() -> None:
    sink = RecordingSink()
    with pytest.raises(AgentCancelledError):
        await _driver(items=[_evidence()]).run(
            _request(), sink, cancellation=Cancelled()
        )
    assert [event.event_type.value for event in sink.events] == ["EXECUTION_FAILED"]
    assert sink.events[0].payload == {"error_code": "LEASE_INVALID", "retryable": True}


async def test_lease_check_unavailable_uses_diagnostic_code() -> None:
    class _Unavailable:
        reason = "LEASE_CHECK_UNAVAILABLE"

        async def is_cancelled(self, cancellation_ref: str) -> bool:
            return True

    sink = RecordingSink()
    with pytest.raises(AgentCancelledError):
        await _driver(items=[_evidence()]).run(
            _request(), sink, cancellation=_Unavailable()
        )
    assert sink.events[0].payload["error_code"] == "LEASE_CHECK_UNAVAILABLE"


async def test_lease_invalid_stops_before_tool_and_draft() -> None:
    sink = RecordingSink()
    checker = _CancelAtCheck(allowed_checks=2)
    with pytest.raises(AgentCancelledError):
        await _driver(items=[_evidence()]).run(
            _request(), sink, cancellation=checker
        )
    event_types = [event.event_type.value for event in sink.events]
    assert "TOOL_STARTED" not in event_types
    assert "CLAIM_VERIFIED" not in event_types
    assert event_types[-1] == "EXECUTION_FAILED"
