"""目标态契约（R1）单测：枚举封闭、必填、禁止项、类型与长度边界。"""

from datetime import datetime

import pytest
from pydantic import ValidationError

import ai_service.contracts as contracts
from ai_service.contracts import (
    AnswerDraft,
    Aspect,
    CatalogStep,
    CatalogStepInput,
    Claim,
    ClaimKind,
    ClarificationQuestion,
    ClarificationReason,
    DenyReason,
    Event,
    EventAck,
    EventType,
    Evidence,
    EvidenceKind,
    ExecutionPlan,
    FeatureMention,
    FilteredAspect,
    FilterReason,
    HandoffReason,
    HistoryMessage,
    MentionSource,
    Outcome,
    OutcomeType,
    PlanTemplate,
    PrincipalContext,
    RagStep,
    RagStepInput,
    Request,
    RiskTier,
    SopScenario,
    SourceType,
    TaskIntent,
    Trust,
    Understanding,
    Visibility,
)


def _request(**overrides) -> Request:
    payload = {
        "request_id": "req_1",
        "trace_id": "trace_1",
        "turn_id": "turn_1",
        "run_id": "run_1",
        "attempt_no": 1,
        "conversation_id": "conv_1",
        "question": "user_gender 的单位是什么？",
        "principal": PrincipalContext(principal_id="u1", principal_type="user"),
        "deadline_at": "2026-12-10T10:00:00",
        "cancellation_ref": "run:run_1",
    }
    payload.update(overrides)
    return Request(**payload)


def _understanding(**overrides) -> Understanding:
    payload = {
        "task_intent": TaskIntent.FEATURE_CONSULTATION,
        "aspects": [Aspect.DEFINITION],
        "resolved_query": "user_gender 的定义",
        "confidence": 0.8,
    }
    payload.update(overrides)
    return Understanding(**payload)


def _evidence(**overrides) -> Evidence:
    payload = {
        "evidence_id": "ev_1",
        "kind": EvidenceKind.RAG_CHUNK,
        "source_type": SourceType.FEISHU_DOC,
        "source_id": "doc_1",
        "source_version": "v1",
        "visibility": Visibility.INTERNAL,
        "trust": Trust.TRUSTED,
        "observed_at": datetime(2026, 12, 10, 8, 0),
        "snippet": "用户点击特征的口径说明。",
    }
    payload.update(overrides)
    return Evidence(**payload)


def _claim(**overrides) -> Claim:
    payload = {
        "claim_id": "c1",
        "kind": ClaimKind.DEFINITION,
        "text": "user_gender 表示用户性别。",
        "evidence_ids": ["ev_1"],
    }
    payload.update(overrides)
    return Claim(**payload)


def _plan(template: PlanTemplate, steps=None, **overrides) -> ExecutionPlan:
    payload = {
        "template": template,
        "steps": [] if steps is None else steps,
        "risk_tier": RiskTier.MEDIUM,
    }
    payload.update(overrides)
    return ExecutionPlan(**payload)


def _catalog_step(feature_ref: str = "user_gender") -> CatalogStep:
    return CatalogStep(inputs=CatalogStepInput(feature_ref=feature_ref))


def _rag_step(
    query: str = "user_gender 的定义", source_types=None
) -> RagStep:
    return RagStep(
        inputs=RagStepInput(
            query=query,
            source_types=source_types or [SourceType.FEISHU_DOC],
        )
    )


def test_enums_are_closed() -> None:
    assert {item.value for item in TaskIntent} == {
        "feature_consultation",
        "feature_requirement",
        "knowledge_qa",
        "business_query",
        "smalltalk",
        "clarification",
        "unsupported",
    }
    assert {item.value for item in Aspect} == {
        "definition",
        "unit",
        "source",
        "version",
        "lookup",
        "usage",
        "lineage",
        "quality",
        "existence",
    }
    assert {item.value for item in MentionSource} == {"current", "history"}
    assert {item.value for item in SopScenario} == {
        "register_feature",
        "change_definition",
        "request_permission",
        "oncall",
        "other",
    }
    assert {item.value for item in ClarificationReason} == {
        "missing_subject",
        "multiple_names",
        "mixed_aspects",
        "ambiguous_ref",
        "other",
    }
    assert {item.value for item in PlanTemplate} == {
        "EXISTENCE",
        "CONSULTATION",
        "SOP",
        "CLARIFY",
        "DECLINE",
        "HANDOFF",
        "SMALLTALK",
    }
    assert {item.value for item in RiskTier} == {"high", "medium", "low"}
    assert {item.value for item in DenyReason} == {
        "OUT_OF_SCOPE",
        "UNSUPPORTED",
        "BUSINESS_QUERY_DISABLED",
        "PERMISSION_DENIED",
        "SCOPE_EMPTY",
    }
    assert {item.value for item in FilterReason} == {
        "not_allowed_for_template",
        "scope_restricted",
        "low_confidence",
    }
    assert {item.value for item in HandoffReason} == {
        "EXPLICIT_REQUEST",
        "HIGH_RISK_UNAVAILABLE",
        "CLARIFICATION_FAILED",
        "PRECONDITION_BLOCKED",
    }
    assert {item.value for item in EvidenceKind} == {
        "RAG_CHUNK",
        "CATALOG_RECORD",
        "CATALOG_COVERAGE",
        "SOP_RECORD",
        "USER_INPUT",
    }
    assert {item.value for item in SourceType} == {
        "FEISHU_DOC",
        "TICKET",
        "CODE",
        "SQL",
        "MANUAL",
        "PLATFORM_API",
        "SOP",
    }
    assert {item.value for item in Visibility} == {"PUBLIC", "INTERNAL", "RESTRICTED"}
    assert {item.value for item in Trust} == {
        "authoritative",
        "trusted",
        "unverified",
    }
    assert {item.value for item in ClaimKind} == {
        "definition",
        "unit",
        "source",
        "version",
        "usage",
        "lineage",
        "quality",
        "lookup",
        "existence",
        "user_requirement",
    }
    assert {item.value for item in OutcomeType} == {
        "ANSWER",
        "CLARIFY",
        "DECLINE",
        "HANDOFF",
        "DEGRADED",
    }
    assert {item.value for item in EventType} == {
        "UNDERSTANDING_FINISHED",
        "PLAN_CREATED",
        "TOOL_STARTED",
        "TOOL_FINISHED",
        "RETRIEVAL_FINISHED",
        "MODEL_CALL_FINISHED",
        "VERIFICATION_FINISHED",
        "RENDER_FINISHED",
        "RUN_SETTLED",
    }
    assert len(ClarificationQuestion) == 4


def test_public_exports_are_stable() -> None:
    for name in (
        "Request",
        "Understanding",
        "ExecutionPlan",
        "Evidence",
        "Claim",
        "Outcome",
        "Event",
        "EventAck",
    ):
        assert getattr(contracts, name) is not None
    assert contracts.CONTRACT_VERSION == "2026-12-10"


def test_request_required_fields_and_bounds() -> None:
    request = _request()
    assert request.attempt_no == 1
    assert request.locale == "zh-CN"

    with pytest.raises(ValidationError):
        _request(question="")
    with pytest.raises(ValidationError):
        _request(question="x" * 4001)
    with pytest.raises(ValidationError):
        _request(attempt_no=0)
    with pytest.raises(ValidationError):
        _request(history=[HistoryMessage(role="user", content="x")] * 21)
    with pytest.raises(ValidationError):
        _request(unexpected="x")


def test_request_normalizes_deadline_to_naive_utc() -> None:
    request = _request(deadline_at="2026-12-10T18:00:00+08:00")
    assert request.deadline_at == datetime(2026, 12, 10, 10, 0)
    assert request.deadline_at.tzinfo is None


def test_understanding_required_fields_and_bounds() -> None:
    understanding = _understanding()
    assert understanding.provenance == "llm"

    with pytest.raises(ValidationError):
        Understanding(task_intent=TaskIntent.SMALLTALK)
    with pytest.raises(ValidationError):
        _understanding(confidence=1.01)
    with pytest.raises(ValidationError):
        _understanding(confidence=-0.01)
    with pytest.raises(ValidationError):
        _understanding(aspects=[Aspect.DEFINITION, Aspect.DEFINITION])
    with pytest.raises(ValidationError):
        _understanding(resolved_query="x" * 2001)
    with pytest.raises(ValidationError):
        _understanding(provenance="rule")
    with pytest.raises(ValidationError):
        _understanding(needs_clarification=True)
    with pytest.raises(ValidationError):
        _understanding(clarification_reason=ClarificationReason.MISSING_SUBJECT)


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com/feature",
        "select * from feature_table",
        "请调用 query_feature 查一下",
        "catalog 里有什么",
        "permission:feature.read",
        "该特征不存在",
    ],
)
def test_understanding_rejects_forbidden_resolved_query(value: str) -> None:
    with pytest.raises(ValidationError):
        _understanding(resolved_query=value)


def test_understanding_rejects_forbidden_feature_mention() -> None:
    with pytest.raises(ValidationError):
        FeatureMention(text="https://example.com/feature")
    with pytest.raises(ValidationError):
        FeatureMention(text="用户点击特征", resolved_name="rag")
    with pytest.raises(ValidationError):
        FeatureMention(text="用户点击特征", source="past")


def test_plan_existence_template_steps_and_risk() -> None:
    plan = _plan(
        PlanTemplate.EXISTENCE,
        [_catalog_step()],
        risk_tier=RiskTier.HIGH,
    )
    assert plan.steps[0].tool == "catalog"

    with pytest.raises(ValidationError):
        _plan(PlanTemplate.EXISTENCE, [_rag_step()], risk_tier=RiskTier.HIGH)
    with pytest.raises(ValidationError):
        _plan(
            PlanTemplate.EXISTENCE,
            [_catalog_step(), _rag_step()],
            risk_tier=RiskTier.HIGH,
        )
    with pytest.raises(ValidationError):
        _plan(PlanTemplate.EXISTENCE, [_catalog_step()], risk_tier=RiskTier.MEDIUM)


def test_plan_consultation_step_whitelist() -> None:
    assert _plan(PlanTemplate.CONSULTATION, [_rag_step()]).steps[0].tool == "rag"
    assert [
        step.tool
        for step in _plan(PlanTemplate.CONSULTATION, [_catalog_step(), _rag_step()]).steps
    ] == ["catalog", "rag"]

    with pytest.raises(ValidationError):
        _plan(PlanTemplate.CONSULTATION, [_rag_step(), _catalog_step()])
    with pytest.raises(ValidationError):
        _plan(PlanTemplate.CONSULTATION, [_catalog_step()])
    with pytest.raises(ValidationError):
        _plan(
            PlanTemplate.CONSULTATION,
            [_catalog_step(), _rag_step(), _rag_step()],
        )


def test_plan_sop_is_rag_with_sop_source_only() -> None:
    plan = _plan(
        PlanTemplate.SOP,
        [_rag_step(query="注册特征SOP", source_types=[SourceType.SOP])],
    )
    assert plan.steps[0].inputs.source_types == [SourceType.SOP]

    with pytest.raises(ValidationError):
        _plan(PlanTemplate.SOP, [_rag_step()])
    with pytest.raises(ValidationError):
        _plan(PlanTemplate.SOP, [])
    with pytest.raises(ValidationError):
        _plan(
            PlanTemplate.SOP,
            [
                {
                    "tool": "sop",
                    "inputs": {"query": "注册特征SOP"},
                }
            ],
        )


def test_plan_non_tool_templates_and_decision_channels() -> None:
    clarify = _plan(
        PlanTemplate.CLARIFY,
        clarification_question=ClarificationQuestion.MISSING_SUBJECT,
    )
    assert clarify.clarification_question is ClarificationQuestion.MISSING_SUBJECT
    with pytest.raises(ValidationError):
        _plan(PlanTemplate.CLARIFY)
    with pytest.raises(ValidationError):
        _plan(
            PlanTemplate.CLARIFY,
            [_rag_step()],
            clarification_question=ClarificationQuestion.MISSING_SUBJECT,
        )

    decline = _plan(PlanTemplate.DECLINE, deny_reason=DenyReason.OUT_OF_SCOPE)
    assert decline.deny_reason is DenyReason.OUT_OF_SCOPE
    with pytest.raises(ValidationError):
        _plan(PlanTemplate.DECLINE)
    with pytest.raises(ValidationError):
        _plan(PlanTemplate.CONSULTATION, [_rag_step()], deny_reason=DenyReason.OUT_OF_SCOPE)

    handoff = _plan(
        PlanTemplate.HANDOFF,
        handoff=True,
        handoff_reason=HandoffReason.EXPLICIT_REQUEST,
    )
    assert handoff.handoff is True
    with pytest.raises(ValidationError):
        _plan(PlanTemplate.HANDOFF)
    with pytest.raises(ValidationError):
        _plan(PlanTemplate.HANDOFF, handoff=True)

    assert _plan(PlanTemplate.SMALLTALK, risk_tier=RiskTier.LOW).steps == []
    with pytest.raises(ValidationError):
        _plan(PlanTemplate.SMALLTALK, [_rag_step()], risk_tier=RiskTier.LOW)


def test_plan_filtered_aspects_are_traceable_and_disjoint() -> None:
    plan = _plan(
        PlanTemplate.CONSULTATION,
        [_rag_step()],
        aspects=[Aspect.DEFINITION],
        filtered_aspects=[
            FilteredAspect(
                aspect=Aspect.UNIT,
                reason=FilterReason.NOT_ALLOWED_FOR_TEMPLATE,
            )
        ],
    )
    assert plan.aspects == [Aspect.DEFINITION]

    with pytest.raises(ValidationError):
        _plan(
            PlanTemplate.CONSULTATION,
            [_rag_step()],
            aspects=[Aspect.DEFINITION],
            filtered_aspects=[
                FilteredAspect(
                    aspect=Aspect.DEFINITION,
                    reason=FilterReason.NOT_ALLOWED_FOR_TEMPLATE,
                )
            ],
        )
    with pytest.raises(ValidationError):
        _plan(
            PlanTemplate.CONSULTATION,
            [_rag_step()],
            filtered_aspects=[
                FilteredAspect(
                    aspect=Aspect.UNIT,
                    reason=FilterReason.LOW_CONFIDENCE,
                )
            ]
            * 2,
        )


def test_evidence_catalog_and_sop_source_matrix() -> None:
    catalog = _evidence(
        kind=EvidenceKind.CATALOG_RECORD,
        source_type=SourceType.PLATFORM_API,
        trust=Trust.AUTHORITATIVE,
        source_id="feature:user_gender",
    )
    assert catalog.trust is Trust.AUTHORITATIVE

    with pytest.raises(ValidationError):
        _evidence(
            kind=EvidenceKind.CATALOG_COVERAGE,
            source_type=SourceType.MANUAL,
            trust=Trust.AUTHORITATIVE,
        )
    with pytest.raises(ValidationError):
        _evidence(
            kind=EvidenceKind.CATALOG_RECORD,
            source_type=SourceType.PLATFORM_API,
            trust=Trust.TRUSTED,
        )
    with pytest.raises(ValidationError):
        _evidence(
            kind=EvidenceKind.RAG_CHUNK,
            source_type=SourceType.PLATFORM_API,
        )
    with pytest.raises(ValidationError):
        _evidence(
            kind=EvidenceKind.SOP_RECORD,
            source_type=SourceType.FEISHU_DOC,
        )
    assert (
        _evidence(
            kind=EvidenceKind.SOP_RECORD,
            source_type=SourceType.SOP,
        ).source_type
        is SourceType.SOP
    )


def test_evidence_bounds_and_time_normalization() -> None:
    evidence = _evidence(observed_at="2026-12-10T16:00:00+08:00")
    assert evidence.observed_at == datetime(2026, 12, 10, 8, 0)
    assert evidence.observed_at.tzinfo is None

    with pytest.raises(ValidationError):
        _evidence(source_id="")
    with pytest.raises(ValidationError):
        _evidence(source_version="")
    with pytest.raises(ValidationError):
        _evidence(snippet="")
    with pytest.raises(ValidationError):
        _evidence(snippet="x" * 12001)
    with pytest.raises(ValidationError):
        _evidence(trust="high")
    with pytest.raises(ValidationError):
        _evidence(visibility="PRIVATE")


def test_claim_and_draft_bounds() -> None:
    assert _claim().evidence_ids == ["ev_1"]

    with pytest.raises(ValidationError):
        _claim(evidence_ids=[])
    with pytest.raises(ValidationError):
        _claim(evidence_ids=["ev_1", "ev_1"])
    with pytest.raises(ValidationError):
        _claim(text="x" * 4001)
    with pytest.raises(ValidationError):
        _claim(kind="unknown_kind")
    with pytest.raises(ValidationError):
        AnswerDraft(claims=[])
    with pytest.raises(ValidationError):
        AnswerDraft(claims=[_claim(), _claim()])


def test_outcome_factual_and_non_factual_shapes() -> None:
    answer = Outcome(
        outcome_type=OutcomeType.ANSWER,
        draft=AnswerDraft(claims=[_claim()]),
        evidence=[_evidence()],
    )
    assert answer.draft is not None

    with pytest.raises(ValidationError):
        Outcome(outcome_type=OutcomeType.ANSWER, evidence=[_evidence()])
    with pytest.raises(ValidationError):
        Outcome(
            outcome_type=OutcomeType.ANSWER,
            draft=AnswerDraft(claims=[_claim()]),
        )
    with pytest.raises(ValidationError):
        Outcome(
            outcome_type=OutcomeType.ANSWER,
            draft=AnswerDraft(claims=[_claim(evidence_ids=["ev_missing"])]),
            evidence=[_evidence()],
        )
    with pytest.raises(ValidationError):
        Outcome(
            outcome_type=OutcomeType.CLARIFY,
            draft=AnswerDraft(claims=[_claim()]),
        )
    with pytest.raises(ValidationError):
        Outcome(outcome_type=OutcomeType.DEGRADED, evidence=[_evidence()])
    with pytest.raises(ValidationError):
        Outcome(outcome_type=OutcomeType.HANDOFF)
    with pytest.raises(ValidationError):
        Outcome(
            outcome_type=OutcomeType.ANSWER,
            draft=AnswerDraft(claims=[_claim()]),
            evidence=[_evidence()],
            handoff_reason=HandoffReason.EXPLICIT_REQUEST,
        )

    handoff = Outcome(
        outcome_type=OutcomeType.HANDOFF,
        handoff_reason=HandoffReason.EXPLICIT_REQUEST,
    )
    assert handoff.draft is None and handoff.evidence == []
    assert Outcome(outcome_type=OutcomeType.DEGRADED).diagnostics == {}


def test_event_and_ack_contract() -> None:
    event = Event(
        event_id="evt_1",
        request_id="req_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        client_seq=1,
        event_type=EventType.UNDERSTANDING_FINISHED,
        occurred_at="2026-12-10T16:00:00+08:00",
    )
    assert event.occurred_at == datetime(2026, 12, 10, 8, 0)
    assert event.occurred_at.tzinfo is None

    with pytest.raises(ValidationError):
        Event(
            event_id="evt_1",
            request_id="req_1",
            trace_id="trace_1",
            turn_id="turn_1",
            run_id="run_1",
            attempt_no=0,
            client_seq=1,
            event_type=EventType.RUN_SETTLED,
            occurred_at="2026-12-10T10:00:00",
        )
    with pytest.raises(ValidationError):
        Event(
            event_id="evt_1",
            request_id="req_1",
            trace_id="trace_1",
            turn_id="turn_1",
            run_id="run_1",
            attempt_no=1,
            client_seq=0,
            event_type=EventType.RUN_SETTLED,
            occurred_at="2026-12-10T10:00:00",
        )
    with pytest.raises(ValidationError):
        Event(
            event_id="evt_1",
            request_id="req_1",
            trace_id="trace_1",
            turn_id="turn_1",
            run_id="run_1",
            attempt_no=1,
            client_seq=1,
            event_type="RUN_STARTED",
            occurred_at="2026-12-10T10:00:00",
        )

    ack = EventAck(
        event_id="evt_1",
        accepted=True,
        turn_id="turn_1",
        run_id="run_1",
        client_seq=1,
        seq=1,
        persisted_at="2026-12-10T10:00:00",
    )
    assert ack.duplicate is False
    with pytest.raises(ValidationError):
        EventAck(
            event_id="evt_1",
            accepted=True,
            turn_id="turn_1",
            run_id="run_1",
            client_seq=1,
            seq=0,
            persisted_at="2026-12-10T10:00:00",
        )
