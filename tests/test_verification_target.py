"""R5 校验层：EXISTENCE 绑定、证据门禁、状态语义与模板 Outcome。"""

from datetime import datetime

import pytest
from pydantic import ValidationError

from ai_service.contracts.claim import AnswerDraft, Claim, ClaimKind
from ai_service.contracts.evidence import (
    Evidence,
    EvidenceKind,
    SourceType,
    Trust,
    Visibility,
)
from ai_service.contracts.outcome import Outcome, OutcomeType
from ai_service.contracts.plan import (
    CatalogStep,
    CatalogStepInput,
    ClarificationQuestion,
    DenyReason,
    ExecutionPlan,
    HandoffReason,
    PlanTemplate,
    RagStep,
    RagStepInput,
    RiskTier,
)
from ai_service.contracts.request import PrincipalContext, Request
from ai_service.contracts.understanding import Aspect
from ai_service.execution import ExecutionResult, GenerationFailure, GenerationResult, SkipReason
from ai_service.settings import AIServiceSettings
from ai_service.tools import ToolStatus
from ai_service.tools.base import CatalogCoverage, CoverageState
from ai_service.verification import ClaimVerifier


def _request(**overrides) -> Request:
    payload = {
        "request_id": "req_1",
        "trace_id": "trace_1",
        "turn_id": "turn_1",
        "run_id": "run_1",
        "attempt_no": 1,
        "conversation_id": "conv_1",
        "question": "user_gender 的定义是什么？",
        "principal": PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        "deadline_at": datetime(2099, 1, 1, 0, 0),
        "cancellation_ref": "run:run_1",
    }
    payload.update(overrides)
    return Request(**payload)


def _consultation_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.CONSULTATION,
        steps=[
            RagStep(
                inputs=RagStepInput(
                    query="user_gender 的定义",
                    source_types=[SourceType.FEISHU_DOC],
                )
            )
        ],
        risk_tier=RiskTier.MEDIUM,
        aspects=[Aspect.DEFINITION],
    )


def _existence_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.EXISTENCE,
        steps=[CatalogStep(inputs=CatalogStepInput(feature_ref="user_gender"))],
        risk_tier=RiskTier.HIGH,
        aspects=[Aspect.EXISTENCE],
    )


def _sop_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.SOP,
        steps=[
            RagStep(
                inputs=RagStepInput(
                    query="注册特征SOP",
                    source_types=[SourceType.SOP],
                )
            )
        ],
        risk_tier=RiskTier.MEDIUM,
    )


def _clarify_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.CLARIFY,
        risk_tier=RiskTier.LOW,
        clarification_question=ClarificationQuestion.MISSING_SUBJECT,
    )


def _decline_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.DECLINE,
        risk_tier=RiskTier.LOW,
        deny_reason=DenyReason.OUT_OF_SCOPE,
    )


def _handoff_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.HANDOFF,
        risk_tier=RiskTier.LOW,
        handoff=True,
        handoff_reason=HandoffReason.EXPLICIT_REQUEST,
    )


def _smalltalk_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.SMALLTALK,
        risk_tier=RiskTier.LOW,
    )


def _evidence(
    evidence_id: str = "ev_rag_1",
    *,
    kind: EvidenceKind = EvidenceKind.RAG_CHUNK,
    source_type: SourceType = SourceType.FEISHU_DOC,
    trust: Trust = Trust.TRUSTED,
    visibility: Visibility = Visibility.INTERNAL,
    source_version: str = "v1",
    snippet: str = "user_gender 表示用户性别。",
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=kind,
        source_type=source_type,
        source_id=f"src_{evidence_id}",
        source_version=source_version,
        visibility=visibility,
        trust=trust,
        observed_at=datetime(2026, 12, 10, 8, 0),
        snippet=snippet,
    )


def _catalog_record() -> Evidence:
    return _evidence(
        "ev_catalog_1",
        kind=EvidenceKind.CATALOG_RECORD,
        source_type=SourceType.PLATFORM_API,
        trust=Trust.AUTHORITATIVE,
        source_version="snap_1",
        snippet="特征ID：f_user_gender\n特征名：user_gender\n状态：ACTIVE",
    )


def _catalog_coverage() -> Evidence:
    return _evidence(
        "ev_catalog_coverage",
        kind=EvidenceKind.CATALOG_COVERAGE,
        source_type=SourceType.PLATFORM_API,
        trust=Trust.AUTHORITATIVE,
        source_version="snap_1",
        snippet="目录覆盖：完整\n快照版本：snap_1",
    )


def _sop_evidence() -> Evidence:
    return _evidence(
        "ev_rag_1",
        kind=EvidenceKind.SOP_RECORD,
        source_type=SourceType.SOP,
        trust=Trust.TRUSTED,
        source_version="sop-v1",
        snippet="1. 打开特征平台\n2. 填写注册表单",
    )


def _execution(plan: ExecutionPlan, **overrides) -> ExecutionResult:
    payload = {
        "plan": plan,
        "status": ToolStatus.OK,
        "evidence": (_evidence(),),
        "coverage": CoverageState.COMPLETE,
    }
    payload.update(overrides)
    return ExecutionResult(**payload)


def _generation(
    draft: AnswerDraft | None = None,
    *,
    skipped: bool = False,
    skip_reason: SkipReason | None = None,
    failure: GenerationFailure | None = None,
) -> GenerationResult:
    return GenerationResult(
        draft=draft,
        skipped=skipped,
        skip_reason=skip_reason,
        failure=failure,
        attempts=0 if skipped else 1,
        repairs=0,
        latency_ms=1,
        prompt_tokens=None,
        completion_tokens=None,
        model="test-model",
    )


def _draft(
    text: str = "user_gender 表示用户性别。",
    *,
    evidence_ids: list[str] | None = None,
    kind: ClaimKind = ClaimKind.DEFINITION,
) -> AnswerDraft:
    return AnswerDraft(
        claims=[
            Claim(
                claim_id="c1",
                kind=kind,
                text=text,
                evidence_ids=evidence_ids or ["ev_rag_1"],
            )
        ]
    )


def test_consultation_answer_is_verified_with_cited_evidence() -> None:
    outcome = ClaimVerifier().verify(
        _execution(_consultation_plan()),
        _generation(_draft()),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.ANSWER
    assert outcome.draft is not None
    assert [item.evidence_id for item in outcome.evidence] == ["ev_rag_1"]
    assert outcome.diagnostics["verified"] is True


def test_existence_positive_binds_catalog_record() -> None:
    coverage = _catalog_coverage()
    execution = _execution(
        _existence_plan(),
        evidence=(_catalog_record(), coverage),
        short_circuit=True,
        catalog_coverage=CatalogCoverage(
            complete=True,
            snapshot_version="snap_1",
        ),
    )
    outcome = ClaimVerifier().verify(
        execution,
        _generation(skipped=True, skip_reason=SkipReason.EXISTENCE_SHORT_CIRCUIT),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.ANSWER
    assert outcome.draft is not None
    claim = outcome.draft.claims[0]
    assert claim.kind is ClaimKind.EXISTENCE
    assert claim.evidence_ids == ["ev_catalog_1"]
    assert {item.evidence_id for item in outcome.evidence} == {
        "ev_catalog_1",
        "ev_catalog_coverage",
    }
    assert outcome.diagnostics["not_found"] is False
    assert outcome.diagnostics["snapshot_version"] == "snap_1"


def test_existence_negative_binds_coverage_only() -> None:
    coverage = _catalog_coverage()
    execution = _execution(
        _existence_plan(),
        status=ToolStatus.EMPTY,
        evidence=(coverage,),
        not_found=True,
        short_circuit=True,
        catalog_coverage=CatalogCoverage(complete=True, snapshot_version="snap_1"),
    )
    outcome = ClaimVerifier().verify(
        execution,
        _generation(skipped=True, skip_reason=SkipReason.EXISTENCE_SHORT_CIRCUIT),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.ANSWER
    assert outcome.draft is not None
    claim = outcome.draft.claims[0]
    assert claim.kind is ClaimKind.EXISTENCE
    assert claim.evidence_ids == ["ev_catalog_coverage"]
    assert "不在" in claim.text
    assert outcome.diagnostics["not_found"] is True


@pytest.mark.parametrize(
    ("status", "error_code"),
    [
        (ToolStatus.FAILED, "INSUFFICIENT_COVERAGE"),
        (ToolStatus.FAILED, "CATALOG_MISSING_SNAPSHOT"),
        (ToolStatus.DENIED, "CATALOG_DENIED"),
        (ToolStatus.TIMEOUT, "CATALOG_TIMEOUT"),
    ],
)
def test_existence_failures_degrade_not_not_found(
    status: ToolStatus, error_code: str
) -> None:
    execution = _execution(
        _existence_plan(),
        status=status,
        evidence=(),
        error_code=error_code,
        short_circuit=True,
        catalog_coverage=CatalogCoverage(complete=False),
    )
    outcome = ClaimVerifier().verify(
        execution,
        _generation(skipped=True, skip_reason=SkipReason.EXISTENCE_SHORT_CIRCUIT),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.DEGRADED
    assert outcome.draft is None
    assert outcome.evidence == []
    assert outcome.diagnostics["error_code"] == error_code


def test_existence_with_only_rag_evidence_degrades_binding() -> None:
    execution = _execution(
        _existence_plan(),
        evidence=(_evidence(),),
        short_circuit=True,
        catalog_coverage=CatalogCoverage(complete=True, snapshot_version="snap_1"),
    )
    outcome = ClaimVerifier().verify(
        execution,
        _generation(skipped=True, skip_reason=SkipReason.EXISTENCE_SHORT_CIRCUIT),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.DEGRADED
    assert outcome.diagnostics["error_code"] == "EXISTENCE_BINDING"


def test_generation_failure_degrades_with_model_code() -> None:
    outcome = ClaimVerifier().verify(
        _execution(_consultation_plan()),
        _generation(failure=GenerationFailure.SCHEMA_INVALID),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.DEGRADED
    assert outcome.diagnostics["error_code"] == "MODEL_INVALID_OUTPUT"


def test_execution_failure_is_not_treated_as_empty() -> None:
    execution = _execution(
        _consultation_plan(),
        status=ToolStatus.FAILED,
        evidence=(),
        error_code="INSUFFICIENT_COVERAGE",
    )
    outcome = ClaimVerifier().verify(
        execution,
        _generation(skipped=True, skip_reason=SkipReason.EXECUTION_NOT_READY),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.DEGRADED
    assert outcome.diagnostics["error_code"] == "INSUFFICIENT_COVERAGE"


@pytest.mark.parametrize(
    ("evidence", "detail"),
    [
        (
            _evidence(visibility=Visibility.RESTRICTED),
            "RESTRICTED_EVIDENCE",
        ),
        (
            _evidence(trust=Trust.UNVERIFIED),
            "UNTRUSTED_EVIDENCE",
        ),
    ],
)
def test_evidence_visibility_and_trust_are_enforced(
    evidence: Evidence, detail: str
) -> None:
    execution = _execution(
        _consultation_plan(),
        evidence=(evidence,),
    )
    outcome = ClaimVerifier().verify(
        execution,
        _generation(_draft()),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.DEGRADED
    assert outcome.diagnostics["error_code"] == "CLAIM_VERIFICATION_FAILED"
    assert outcome.diagnostics["detail"] == detail


def test_unapproved_source_is_rejected() -> None:
    request = _request(
        principal=PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
            allowed_source_types=[SourceType.MANUAL],
        )
    )
    outcome = ClaimVerifier().verify(
        _execution(_consultation_plan()),
        _generation(_draft()),
        request,
    )

    assert outcome.outcome_type is OutcomeType.DEGRADED
    assert outcome.diagnostics["detail"] == "SOURCE_NOT_APPROVED"


def test_unknown_evidence_id_is_rejected() -> None:
    outcome = ClaimVerifier().verify(
        _execution(_consultation_plan()),
        _generation(_draft(evidence_ids=["ev_missing"])),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.DEGRADED
    assert outcome.diagnostics["detail"] == "EVIDENCE_SUBSET"


def test_non_existence_claim_with_existence_assertion_is_rejected() -> None:
    outcome = ClaimVerifier().verify(
        _execution(_consultation_plan()),
        _generation(_draft("user_gender 不存在。")),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.DEGRADED
    assert outcome.diagnostics["detail"] == "EXISTENCE_TEXT_ASSERTION"


def test_existence_text_gate_can_be_disabled() -> None:
    outcome = ClaimVerifier(existence_text_gate=False).verify(
        _execution(_consultation_plan()),
        _generation(_draft("user_gender 不存在。")),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.ANSWER
    assert outcome.diagnostics["verified"] is True
    assert outcome.draft is not None


def test_production_settings_disable_existence_text_gate() -> None:
    # 2026-12-11 用户裁定：非 EXISTENCE 的存在断言文本门禁默认关闭。
    assert AIServiceSettings().agent_existence_text_gate_enabled is False


def test_non_factual_templates_have_no_draft_or_evidence() -> None:
    verifier = ClaimVerifier()

    clarify = verifier.verify(
        _execution(_clarify_plan(), evidence=()),
        _generation(skipped=True, skip_reason=SkipReason.NON_GENERATIVE_TEMPLATE),
        _request(),
    )
    assert clarify.outcome_type is OutcomeType.CLARIFY
    assert clarify.draft is None and clarify.evidence == []
    assert clarify.diagnostics["clarification_question"] == (
        ClarificationQuestion.MISSING_SUBJECT.value
    )

    decline = verifier.verify(
        _execution(_decline_plan(), evidence=()),
        _generation(skipped=True, skip_reason=SkipReason.NON_GENERATIVE_TEMPLATE),
        _request(),
    )
    assert decline.outcome_type is OutcomeType.DECLINE
    assert decline.draft is None and decline.evidence == []
    assert decline.diagnostics["deny_reason"] == DenyReason.OUT_OF_SCOPE.value

    handoff = verifier.verify(
        _execution(_handoff_plan(), evidence=()),
        _generation(skipped=True, skip_reason=SkipReason.NON_GENERATIVE_TEMPLATE),
        _request(),
    )
    assert handoff.outcome_type is OutcomeType.HANDOFF
    assert handoff.handoff_reason is HandoffReason.EXPLICIT_REQUEST
    assert handoff.draft is None and handoff.evidence == []


def test_smalltalk_returns_deterministic_answer_shape() -> None:
    outcome = ClaimVerifier().verify(
        _execution(_smalltalk_plan(), evidence=()),
        _generation(skipped=True, skip_reason=SkipReason.NON_GENERATIVE_TEMPLATE),
        _request(),
    )

    assert outcome.outcome_type is OutcomeType.ANSWER
    assert outcome.draft is not None
    assert outcome.evidence[0].kind is EvidenceKind.USER_INPUT
    assert outcome.diagnostics["template"] == PlanTemplate.SMALLTALK.value


def test_sop_answer_and_empty_semantics() -> None:
    verifier = ClaimVerifier()
    answered = verifier.verify(
        _execution(_sop_plan(), evidence=(_sop_evidence(),)),
        _generation(skipped=True, skip_reason=SkipReason.SOP_TEMPLATE),
        _request(),
    )
    assert answered.outcome_type is OutcomeType.ANSWER
    assert answered.draft is not None

    empty = verifier.verify(
        _execution(
            _sop_plan(),
            status=ToolStatus.EMPTY,
            evidence=(),
            coverage=CoverageState.COMPLETE,
        ),
        _generation(skipped=True, skip_reason=SkipReason.SOP_TEMPLATE),
        _request(),
    )
    assert empty.outcome_type is OutcomeType.DEGRADED
    assert empty.diagnostics["error_code"] == "SOP_NOT_FOUND"


def test_forged_outcome_is_rejected_by_contract() -> None:
    with pytest.raises(ValidationError):
        Outcome(outcome_type=OutcomeType.ANSWER)
    with pytest.raises(ValidationError):
        Outcome(
            outcome_type=OutcomeType.CLARIFY,
            draft=_draft(),
        )
