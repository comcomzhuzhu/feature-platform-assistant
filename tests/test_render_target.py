"""R5 渲染层：引用上限、固定模板、存在性/SOP 模板与不引入新事实。"""

from datetime import datetime

import pytest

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
from ai_service.contracts.understanding import Aspect
from ai_service.execution import ExecutionResult
from ai_service.render import AnswerRenderer
from ai_service.render.templates import (
    HANDOFF_TEXTS,
    SMALLTALK_TEXT,
    degraded_text,
    deny_text,
    handoff_text,
)
from ai_service.tools import ToolStatus
from ai_service.tools.base import CatalogCoverage, CoverageState, ToolResult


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


def _evidence(
    evidence_id: str,
    *,
    kind: EvidenceKind = EvidenceKind.RAG_CHUNK,
    source_type: SourceType = SourceType.FEISHU_DOC,
    trust: Trust = Trust.TRUSTED,
    snippet: str = "证据片段",
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=kind,
        source_type=source_type,
        source_id=f"src_{evidence_id}",
        source_version="v1",
        visibility=Visibility.INTERNAL,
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
        snippet="特征ID：f_user_gender\n特征名：user_gender\n状态：ACTIVE",
    )


def _catalog_coverage() -> Evidence:
    return _evidence(
        "ev_catalog_coverage",
        kind=EvidenceKind.CATALOG_COVERAGE,
        source_type=SourceType.PLATFORM_API,
        trust=Trust.AUTHORITATIVE,
        snippet="目录覆盖：完整",
    )


def _execution(plan: ExecutionPlan, **overrides) -> ExecutionResult:
    payload = {
        "plan": plan,
        "status": ToolStatus.OK,
        "evidence": (),
        "coverage": CoverageState.COMPLETE,
    }
    payload.update(overrides)
    return ExecutionResult(**payload)


def _answer_outcome(claims: list[Claim], evidence: list[Evidence]) -> Outcome:
    return Outcome(
        outcome_type=OutcomeType.ANSWER,
        draft=AnswerDraft(claims=claims),
        evidence=evidence,
    )


def test_consultation_claims_render_with_citation_cap_and_drops() -> None:
    evidence = [_evidence(f"ev_{index}") for index in range(1, 7)]
    claims = [
        Claim(
            claim_id=f"c{index}",
            kind=ClaimKind.DEFINITION,
            text=f"第{index}条事实。",
            evidence_ids=[f"ev_{index}"],
        )
        for index in range(1, 7)
    ]
    rendered = AnswerRenderer().render(
        _answer_outcome(claims, evidence),
        _execution(_consultation_plan()),
    )

    assert rendered.outcome_type is OutcomeType.ANSWER
    assert len(rendered.citations) == 5
    assert [item.marker for item in rendered.citations] == [
        "[S1]",
        "[S2]",
        "[S3]",
        "[S4]",
        "[S5]",
    ]
    assert rendered.truncated_citations == 1
    assert rendered.dropped_claims == 1
    assert "第1条事实。" in rendered.text
    assert "第5条事实。" in rendered.text
    assert "第6条事实。" not in rendered.text


def test_claim_with_multiple_evidence_renders_multiple_markers() -> None:
    evidence = [_evidence("ev_1"), _evidence("ev_2")]
    claims = [
        Claim(
            claim_id="c1",
            kind=ClaimKind.DEFINITION,
            text="合并事实。",
            evidence_ids=["ev_1", "ev_2"],
        )
    ]
    rendered = AnswerRenderer().render(
        _answer_outcome(claims, evidence),
        _execution(_consultation_plan()),
    )

    assert "合并事实。 [S1][S2]" in rendered.text
    assert len(rendered.citations) == 2
    assert rendered.truncated_citations == 0


def test_renderer_does_not_include_uncited_evidence_text() -> None:
    cited = _evidence("ev_1", snippet="被引用的内容")
    uncited = _evidence("ev_2", snippet="不应出现的秘密片段")
    claims = [
        Claim(
            claim_id="c1",
            kind=ClaimKind.DEFINITION,
            text="只有一条事实。",
            evidence_ids=["ev_1"],
        )
    ]
    rendered = AnswerRenderer().render(
        _answer_outcome(claims, [cited, uncited]),
        _execution(_consultation_plan()),
    )

    assert "被引用的内容" not in rendered.text
    assert "不应出现的秘密片段" not in rendered.text
    assert len(rendered.citations) == 1


@pytest.mark.parametrize(
    ("code", "needle"),
    [
        ("INSUFFICIENT_COVERAGE", "覆盖不完整"),
        ("CATALOG_MISSING_SNAPSHOT", "快照版本"),
        ("COVERAGE_NOT_REPORTED", "覆盖范围"),
        ("SCOPE_EMPTY", "知识范围"),
        ("CATALOG_SCOPE_DENIED", "无权访问"),
        ("RAG_DENIED", "拒绝"),
        ("MODEL_INVALID_OUTPUT", "校验"),
        ("MODEL_UNAVAILABLE", "暂不可用"),
        ("CATALOG_TIMEOUT", "超时"),
        ("RAG_UPSTREAM_UNAVAILABLE", "暂不可用"),
        ("UNKNOWN_CODE", "暂时无法"),
    ],
)
def test_degraded_codes_have_fixed_templates(code: str, needle: str) -> None:
    rendered = AnswerRenderer().render(
        Outcome(
            outcome_type=OutcomeType.DEGRADED,
            diagnostics={"template": "CONSULTATION", "error_code": code},
        ),
        _execution(_consultation_plan()),
    )

    assert code not in rendered.text
    assert needle in rendered.text


@pytest.mark.parametrize("reason", list(DenyReason))
def test_decline_templates_are_fixed(reason: DenyReason) -> None:
    plan = ExecutionPlan(
        template=PlanTemplate.DECLINE,
        risk_tier=RiskTier.LOW,
        deny_reason=reason,
    )
    rendered = AnswerRenderer().render(
        Outcome(
            outcome_type=OutcomeType.DECLINE,
            diagnostics={"deny_reason": reason.value},
        ),
        _execution(plan),
    )

    assert rendered.text == deny_text(reason)


@pytest.mark.parametrize("reason", list(HandoffReason))
def test_handoff_templates_are_fixed(reason: HandoffReason) -> None:
    plan = ExecutionPlan(
        template=PlanTemplate.HANDOFF,
        risk_tier=RiskTier.LOW,
        handoff=True,
        handoff_reason=reason,
    )
    rendered = AnswerRenderer().render(
        Outcome(
            outcome_type=OutcomeType.HANDOFF,
            handoff_reason=reason,
        ),
        _execution(plan),
    )

    assert rendered.text == HANDOFF_TEXTS[reason]
    assert rendered.text == handoff_text(reason)


def test_clarify_uses_fixed_server_question() -> None:
    plan = ExecutionPlan(
        template=PlanTemplate.CLARIFY,
        risk_tier=RiskTier.LOW,
        clarification_question=ClarificationQuestion.MISSING_SUBJECT,
    )
    rendered = AnswerRenderer().render(
        Outcome(
            outcome_type=OutcomeType.CLARIFY,
            diagnostics={
                "clarification_question": ClarificationQuestion.MISSING_SUBJECT.value
            },
        ),
        _execution(plan),
    )

    assert rendered.text == ClarificationQuestion.MISSING_SUBJECT.value
    assert rendered.citations == ()


def test_existence_positive_template_has_object_snapshot_scope_and_next_step() -> None:
    record = _catalog_record()
    coverage = _catalog_coverage()
    claims = [
        Claim(
            claim_id="c_existence",
            kind=ClaimKind.EXISTENCE,
            text="特征 user_gender 在权威特征目录中存在。",
            evidence_ids=["ev_catalog_1"],
        )
    ]
    execution = _execution(
        _existence_plan(),
        evidence=(record, coverage),
        short_circuit=True,
        catalog_coverage=CatalogCoverage(
            complete=True,
            snapshot_version="snap_1",
        ),
    )
    rendered = AnswerRenderer().render(
        _answer_outcome(claims, [record, coverage]),
        execution,
    )

    assert "【存在性核验】user_gender" in rendered.text
    assert "结论：特征 user_gender 在权威特征目录中存在。" in rendered.text
    assert "查询对象：user_gender" in rendered.text
    assert "快照版本：snap_1" in rendered.text
    assert "结论范围：" in rendered.text
    assert "下一步：" in rendered.text
    assert "依据：[S1]" in rendered.text
    assert rendered.citations[0].source_type == SourceType.PLATFORM_API.value


def test_existence_negative_template_is_bounded_scope() -> None:
    coverage = _catalog_coverage()
    claims = [
        Claim(
            claim_id="c_existence",
            kind=ClaimKind.EXISTENCE,
            text="特征 user_gender 不在权威特征目录的本次完整查询范围内。",
            evidence_ids=["ev_catalog_coverage"],
        )
    ]
    execution = _execution(
        _existence_plan(),
        status=ToolStatus.EMPTY,
        evidence=(coverage,),
        not_found=True,
        short_circuit=True,
        catalog_coverage=CatalogCoverage(
            complete=True,
            snapshot_version="snap_1",
        ),
    )
    rendered = AnswerRenderer().render(
        _answer_outcome(claims, [coverage]),
        execution,
    )

    assert "不在权威特征目录的本次完整查询范围内" in rendered.text
    assert "快照版本：snap_1" in rendered.text
    assert "不代表其他系统" in rendered.text
    assert "下一步：" in rendered.text


def test_sop_template_numbers_steps_and_cites_only_sop() -> None:
    sop = _evidence(
        "ev_sop_1",
        kind=EvidenceKind.SOP_RECORD,
        source_type=SourceType.SOP,
        snippet="打开特征平台\n填写注册表单\n提交审核",
    )
    claims = [
        Claim(
            claim_id="c_sop",
            kind=ClaimKind.USAGE,
            text=sop.snippet,
            evidence_ids=["ev_sop_1"],
        )
    ]
    rendered = AnswerRenderer().render(
        _answer_outcome(claims, [sop]),
        _execution(_sop_plan()),
    )

    assert "【流程说明】" in rendered.text
    assert "1. 打开特征平台" in rendered.text
    assert "2. 填写注册表单" in rendered.text
    assert "3. 提交审核" in rendered.text
    assert "依据：[S1]" in rendered.text
    assert len(rendered.citations) == 1
    assert rendered.citations[0].source_type == SourceType.SOP.value


def test_sop_without_record_uses_no_record_text() -> None:
    rendered = AnswerRenderer().render(
        Outcome(
            outcome_type=OutcomeType.DEGRADED,
            diagnostics={"error_code": "SOP_NOT_FOUND"},
        ),
        _execution(_sop_plan()),
    )

    assert "暂无流程记录" in rendered.text


def test_smalltalk_uses_fixed_greeting_without_citations() -> None:
    evidence = _evidence(
        "ev_user_input",
        kind=EvidenceKind.USER_INPUT,
        source_type=SourceType.MANUAL,
        snippet="你好",
    )
    claims = [
        Claim(
            claim_id="c_smalltalk",
            kind=ClaimKind.USER_REQUIREMENT,
            text="用户发来问候。",
            evidence_ids=["ev_user_input"],
        )
    ]
    plan = ExecutionPlan(template=PlanTemplate.SMALLTALK, risk_tier=RiskTier.LOW)
    rendered = AnswerRenderer().render(
        _answer_outcome(claims, [evidence]),
        _execution(plan),
    )

    assert rendered.text == SMALLTALK_TEXT
    assert rendered.citations == ()


def test_renderer_rejects_invalid_citation_limit() -> None:
    with pytest.raises(ValueError):
        AnswerRenderer(max_citations=0)


# ---------------------------------------------------------------- 目录核验段


def _catalog_tool(
    status: ToolStatus = ToolStatus.OK,
    *,
    evidence: tuple[Evidence, ...] = (),
    coverage: CoverageState = CoverageState.COMPLETE,
    catalog_coverage: CatalogCoverage | None = None,
    not_found: bool = False,
    error_code: str | None = None,
) -> ToolResult:
    return ToolResult(
        tool="catalog",
        status=status,
        evidence=evidence,
        coverage=coverage,
        catalog_coverage=catalog_coverage,
        not_found=not_found,
        error_code=error_code,
    )


def _claim_for(evidence: Evidence) -> list[Claim]:
    return [
        Claim(
            claim_id="c1",
            kind=ClaimKind.DEFINITION,
            text="user_gender 表示用户性别。",
            evidence_ids=[evidence.evidence_id],
        )
    ]


def test_consultation_renders_deterministic_catalog_hit_section() -> None:
    rag = _evidence("ev_1")
    record = _catalog_record()
    execution = _execution(
        _consultation_plan(),
        evidence=(rag, record),
        catalog_result=_catalog_tool(
            evidence=(record,),
            catalog_coverage=CatalogCoverage(
                complete=True,
                snapshot_version="snap_1",
            ),
        ),
    )
    rendered = AnswerRenderer().render(_answer_outcome(_claim_for(rag), [rag]), execution)

    assert "user_gender 表示用户性别。 [S1]" in rendered.text
    assert "【目录核验】权威目录命中（快照 snap_1） [S2]" in rendered.text
    assert rendered.diagnostics["catalog_check"] == "hit"
    assert [item.source_type for item in rendered.citations] == [
        SourceType.FEISHU_DOC.value,
        SourceType.PLATFORM_API.value,
    ]


def test_consultation_renders_not_found_as_out_of_catalog_scope() -> None:
    rag = _evidence("ev_1")
    coverage = _catalog_coverage()
    execution = _execution(
        _consultation_plan(),
        evidence=(rag, coverage),
        catalog_result=_catalog_tool(
            status=ToolStatus.EMPTY,
            evidence=(coverage,),
            catalog_coverage=CatalogCoverage(
                complete=True,
                snapshot_version="snap_1",
            ),
            not_found=True,
        ),
    )
    rendered = AnswerRenderer().render(_answer_outcome(_claim_for(rag), [rag]), execution)

    assert "user_gender 表示用户性别。 [S1]" in rendered.text
    assert "【目录核验】本次完整查询范围内未收录（快照 snap_1） [S2]" in rendered.text
    assert rendered.diagnostics["catalog_check"] == "not_found"


def test_consultation_catalog_unavailable_is_unverifiable_without_blocking() -> None:
    rag = _evidence("ev_1")
    execution = _execution(
        _consultation_plan(),
        evidence=(rag,),
        catalog_result=_catalog_tool(
            status=ToolStatus.NOT_CONFIGURED,
            coverage=CoverageState.NOT_REPORTED,
            error_code="TOOL_NOT_CONFIGURED",
        ),
    )
    rendered = AnswerRenderer().render(_answer_outcome(_claim_for(rag), [rag]), execution)

    assert "user_gender 表示用户性别。 [S1]" in rendered.text
    assert "【目录核验】无法核验（目录未配置）" in rendered.text
    assert rendered.diagnostics["catalog_check"] == "unverifiable"
    assert len(rendered.citations) == 1


def test_degraded_text_fallback_is_deterministic() -> None:
    assert degraded_text("SOMETHING_NEW") == degraded_text("ANOTHER_UNKNOWN")


def test_degraded_consultation_still_renders_catalog_hit_section() -> None:
    """RAG 降级不吞掉目录事实：目录命中仍以固定段输出。"""

    record = _catalog_record()
    execution = _execution(
        _consultation_plan(),
        evidence=(record,),
        catalog_result=_catalog_tool(
            evidence=(record,),
            catalog_coverage=CatalogCoverage(
                complete=True,
                snapshot_version="snap_1",
            ),
        ),
    )
    outcome = Outcome(
        outcome_type=OutcomeType.DEGRADED,
        diagnostics={"template": "CONSULTATION", "error_code": "NO_EVIDENCE"},
    )

    rendered = AnswerRenderer().render(outcome, execution)

    assert rendered.text.startswith(degraded_text("NO_EVIDENCE"))
    assert "【目录核验】权威目录命中（快照 snap_1） [S1]" in rendered.text
    assert rendered.outcome_type is OutcomeType.DEGRADED
    assert rendered.diagnostics["catalog_check"] == "hit"
    assert [item.evidence_id for item in rendered.citations] == ["ev_catalog_1"]


def test_degraded_consultation_renders_unverifiable_section() -> None:
    execution = _execution(
        _consultation_plan(),
        catalog_result=_catalog_tool(
            status=ToolStatus.TIMEOUT,
            coverage=CoverageState.NOT_REPORTED,
            error_code="CATALOG_TIMEOUT",
        ),
    )
    outcome = Outcome(
        outcome_type=OutcomeType.DEGRADED,
        diagnostics={"template": "CONSULTATION", "error_code": "MODEL_UNAVAILABLE"},
    )

    rendered = AnswerRenderer().render(outcome, execution)

    assert "【目录核验】无法核验（目录查询超时）" in rendered.text
    assert "不存在" not in rendered.text
    assert rendered.diagnostics["catalog_check"] == "unverifiable"
    assert rendered.citations == ()


def test_degraded_consultation_without_catalog_result_has_no_section() -> None:
    execution = _execution(_consultation_plan())
    outcome = Outcome(
        outcome_type=OutcomeType.DEGRADED,
        diagnostics={"template": "CONSULTATION", "error_code": "NO_EVIDENCE"},
    )

    rendered = AnswerRenderer().render(outcome, execution)

    assert rendered.text == degraded_text("NO_EVIDENCE")
    assert "【目录核验】" not in rendered.text


def test_degraded_existence_does_not_duplicate_catalog_section() -> None:
    """存在性模板的降级文案本身就是目录结论，不再追加第二段。"""

    coverage = _catalog_coverage()
    execution = _execution(
        _existence_plan(),
        status=ToolStatus.FAILED,
        evidence=(coverage,),
        catalog_result=_catalog_tool(
            status=ToolStatus.FAILED,
            evidence=(coverage,),
            coverage=CoverageState.INCOMPLETE,
            error_code="INSUFFICIENT_COVERAGE",
        ),
    )
    outcome = Outcome(
        outcome_type=OutcomeType.DEGRADED,
        diagnostics={"template": "EXISTENCE", "error_code": "INSUFFICIENT_COVERAGE"},
    )

    rendered = AnswerRenderer().render(outcome, execution)

    assert rendered.text == degraded_text("INSUFFICIENT_COVERAGE")
    assert "【目录核验】" not in rendered.text
