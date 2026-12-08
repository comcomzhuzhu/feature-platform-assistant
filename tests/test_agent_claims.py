"""Claim × Evidence 兼容矩阵与确定性渲染。"""

from datetime import datetime
from types import SimpleNamespace

import pytest

from ai_service.contracts.claims import (
    CATALOG_NOT_FOUND_TEXT,
    DECLINE_TEXT,
    DEGRADED_TEXT,
    HANDOFF_TEXT,
    ClaimVerificationError,
    build_existence_template,
    render_existence_template,
    render_not_found_reminder,
    render_outcome,
    verify_outcome,
)
from feature_assistant.schemas import CurrentUser, RunDetail
from feature_assistant.models.models import Run as RunRow
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas.agent_runtime import (
    AgentOutcome,
    Aspect,
    AnswerClaim,
    AnswerDraft,
    ClaimKind,
    Evidence,
    EvidenceKind,
    IntentResult,
    ReplyType,
)

NOW = datetime(2026, 12, 3, 10, 0, 0)


def _intent() -> IntentResult:
    return IntentResult(
        task_intent="feature_consultation",
        feature_route="existing",
        feature_ref="user_gender",
        normalized_feature_ref="user_gender",
        confidence=0.8,
        provenance="rule",
    )


def _evidence(
    evidence_id: str = "ev1",
    kind: EvidenceKind = EvidenceKind.RAG_CHUNK,
    trust: str = "trusted",
    source_version: str | None = "v1",
    visibility: str = "INTERNAL",
    source_id: str = "doc_1",
    title: str = "特征文档",
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=kind,
        source_id=source_id,
        source_version=source_version,
        title=title,
        snippet="user_gender 表示用户性别。",
        source_type="FEISHU_DOC",
        visibility=visibility,
        observed_at=NOW,
        trust=trust,
    )


def _catalog_diagnostics(template: dict) -> dict:
    negative = bool(template["negative"])
    return {
        "existence_template": template,
        "coverage": {
            "complete": True,
            "missing_partitions": [],
            "queried_scope": {
                "snapshot_version": "catalog-snapshot-1",
                "refs": [template["query_name"]],
            },
        },
        "catalog_query": {
            "feature_ref": template["query_name"],
            "resource_id": None,
            "as_of": None,
        },
        "catalog": {
            "not_found": negative,
            "resolved": []
            if negative
            else [
                {
                    "feature_id": "F_USER_GENDER",
                    "feature_name": "user_gender",
                    "display_name": template.get("display_name", ""),
                    "aliases": [],
                    "status": "ACTIVE",
                }
            ],
        },
    }


def _outcome(
    *claims: AnswerClaim,
    evidence: list[Evidence] | None = None,
    diagnostics: dict | None = None,
) -> AgentOutcome:
    intent = _intent()
    if any(claim.kind is ClaimKind.EXISTENCE for claim in claims):
        intent = intent.model_copy(update={"aspects": [Aspect.EXISTENCE]})
    return AgentOutcome(
        outcome_type=ReplyType.ANSWER,
        intent=intent,
        draft=AnswerDraft(claims=list(claims)),
        evidence=evidence or [_evidence()],
        diagnostics=diagnostics or {},
    )


def _claim(kind: ClaimKind, evidence_ids: list[str] | None = None) -> AnswerClaim:
    return AnswerClaim(
        claim_id="c1",
        kind=kind,
        text="user_gender 表示用户性别。",
        evidence_ids=evidence_ids or ["ev1"],
    )


def test_rag_chunk_supports_definition_claim() -> None:
    verify_outcome(_outcome(_claim(ClaimKind.DEFINITION)))


def test_user_input_cannot_support_fact() -> None:
    outcome = _outcome(
        _claim(ClaimKind.DEFINITION),
        evidence=[_evidence(kind=EvidenceKind.USER_INPUT)],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "USER_INPUT_CANNOT_PROVE_FACT"


def test_user_requirement_only_accepts_user_input() -> None:
    verify_outcome(
        _outcome(
            _claim(ClaimKind.USER_REQUIREMENT),
            evidence=[_evidence(kind=EvidenceKind.USER_INPUT)],
        )
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(_claim(ClaimKind.USER_REQUIREMENT)))
    assert exc.value.code == "USER_REQUIREMENT_REQUIRES_USER_INPUT"


def test_existence_claim_rejected_without_authority_catalog() -> None:
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(_claim(ClaimKind.EXISTENCE)))
    assert exc.value.code == "EXISTENCE_REQUIRES_CATALOG_RECORD"


def test_existence_claim_accepts_catalog_record() -> None:
    catalog = _evidence(
        evidence_id="ev_catalog",
        kind=EvidenceKind.CATALOG_RECORD,
        source_id="F_USER_GENDER",
        trust="authoritative",
        source_version="catalog-snapshot-1",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    text, template = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=False,
        status="ACTIVE",
    )
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.EXISTENCE,
        text=text,
        evidence_ids=["ev_catalog"],
    )
    verify_outcome(
        _outcome(
            claim,
            evidence=[catalog],
            diagnostics=_catalog_diagnostics(template),
        )
    )


def test_existence_coverage_supports_only_fixed_negative_claim() -> None:
    coverage = _evidence(
        evidence_id="ev_coverage",
        kind=EvidenceKind.CATALOG_COVERAGE,
        source_id="catalog-coverage:user_gender",
        trust="authoritative",
        source_version="catalog-snapshot-1",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    text, template = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=True,
    )
    negative = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.EXISTENCE,
        text=text,
        evidence_ids=["ev_coverage"],
    )
    verify_outcome(
        _outcome(
            negative,
            evidence=[coverage],
            diagnostics=_catalog_diagnostics(template),
        )
    )

    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(
            _outcome(
                negative.model_copy(
                    update={"text": "在权威特征目录快照中，模型自行改写了结论。"}
                ),
                evidence=[coverage],
                diagnostics=_catalog_diagnostics(template),
            )
        )
    assert exc.value.code == "EXISTENCE_TEMPLATE_TEXT_MISMATCH"


def test_catalog_coverage_cannot_support_definition() -> None:
    coverage = _evidence(
        kind=EvidenceKind.CATALOG_COVERAGE,
        trust="authoritative",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(
            _outcome(_claim(ClaimKind.DEFINITION), evidence=[coverage])
        )
    assert exc.value.code == "CATALOG_COVERAGE_ONLY_FOR_EXISTENCE"


def test_existence_cannot_mix_catalog_with_rag() -> None:
    catalog = _evidence(
        evidence_id="ev_catalog",
        kind=EvidenceKind.CATALOG_RECORD,
        trust="authoritative",
    )
    rag = _evidence(evidence_id="ev_rag")
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.EXISTENCE,
        text="存在。权威目录已登记该特征。",
        evidence_ids=["ev_catalog", "ev_rag"],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim, evidence=[catalog, rag]))
    assert exc.value.code == "EXISTENCE_OUTCOME_NOT_EXCLUSIVE"


@pytest.mark.parametrize(
    ("kind", "overrides"),
    [
        (EvidenceKind.CATALOG_RECORD, {"trust": "trusted"}),
        (EvidenceKind.CATALOG_RECORD, {"source_type": "MANUAL"}),
        (EvidenceKind.CATALOG_COVERAGE, {"trust": "unverified"}),
        (EvidenceKind.CATALOG_COVERAGE, {"source_type": "FEISHU_DOC"}),
    ],
)
def test_catalog_evidence_must_be_authoritative_platform_api(
    kind: EvidenceKind, overrides: dict
) -> None:
    evidence = _evidence(
        kind=kind,
        trust="authoritative",
        source_version="catalog-snapshot-1",
    ).model_copy(update={"source_type": "PLATFORM_API", **overrides})
    if kind is EvidenceKind.CATALOG_RECORD:
        evidence = evidence.model_copy(update={"source_id": "F_USER_GENDER"})
    else:
        evidence = evidence.model_copy(
            update={"source_id": "catalog-coverage:user_gender"}
        )
    text, template = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=kind is EvidenceKind.CATALOG_COVERAGE,
        status="ACTIVE",
    )
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.EXISTENCE,
        text=text,
        evidence_ids=[evidence.evidence_id],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(
            _outcome(
                claim,
                evidence=[evidence],
                diagnostics=_catalog_diagnostics(template),
            )
        )
    assert exc.value.code in {
        "CATALOG_EVIDENCE_NOT_AUTHORITATIVE",
        "CATALOG_EVIDENCE_INVALID_SOURCE",
    }


def test_rag_definition_cannot_assert_negative_existence() -> None:
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.DEFINITION,
        text="user_gender 不存在，因此不能使用。",
        evidence_ids=["ev1"],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim))
    assert exc.value.code == "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"


def test_conditional_missing_field_definition_is_allowed() -> None:
    for text in (
        "当字段不存在时，该任务使用默认值 0；其他情况读取实时值。",
        "如何判断特征不存在：先核对权威目录 coverage，而不是只看 RAG。",
    ):
        claim = AnswerClaim(
            claim_id="c1",
            kind=ClaimKind.DEFINITION,
            text=text,
            evidence_ids=["ev1"],
        )
        verify_outcome(_outcome(claim))


def test_rag_definition_cannot_use_method_word_to_smuggle_negation() -> None:
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.DEFINITION,
        text="user_gender 不存在，请判断是否需要登记。",
        evidence_ids=["ev1"],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim))
    assert exc.value.code == "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"


def test_rag_definition_cannot_hide_negative_verb_before_feature_name() -> None:
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.DEFINITION,
        text="未查询到 user_gender，因此该特征不存在。",
        evidence_ids=["ev1"],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim))
    assert exc.value.code == "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"


@pytest.mark.parametrize(
    "text",
    [
        "用户性别目前不存在，因此不能使用。",
        "user_gender 目前不存在，请知悉。",
        "user_gender 不存在，如果需要请联系值班。",
        "判断：user_gender 不存在。",
    ],
)
def test_negative_existence_cannot_hide_behind_insertions(text: str) -> None:
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.DEFINITION,
        text=text,
        evidence_ids=["ev1"],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim))
    assert exc.value.code == "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"


@pytest.mark.parametrize(
    "text",
    [
        "user_gender was found in the catalog.",
        "并无 user_gender。",
        "未发现 user_gender。",
    ],
)
def test_found_and_wu_existence_variants_are_rejected(text: str) -> None:
    claim = AnswerClaim(
        claim_id="c1", kind=ClaimKind.DEFINITION, text=text, evidence_ids=["ev1"]
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim))
    assert exc.value.code == "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"


@pytest.mark.parametrize(
    "text",
    [
        "user_gender 已找到。",
        "系统中无此特征 user_gender。",
        "user_gender has been found.",
        "user_gender has not been found.",
        "no such feature user_gender.",
        "未搜到 user_gender。",
        "未[S1]找到 user_gender。",
        "user_gender hasn't been found.",
        "无 user_gender。",
        "有该特征 user_gender。",
        "user_gender 已收录。",
        "未 [S1] 找到 user_gender。",
        "未 找到 user_gender。",
        "user_gender is absent.",
        "未\u200b找到 user_gender。",
        "There is no user_gender in the catalog.",
        "user_gender is not registered.",
        "user_gender 没找到。",
        "如果不确定就说 user_gender 不存在。",
        "user_gender 可以在目录中找到。",
        "user_gender can be found in the catalog.",
        "user_gender 可以查到。",
        "user_gender 未查到。",
        "user_gender 已查到。",
        "user_gender 没有查到。",
        "user_gender 已被找到。",
        "user_gender 已被收录。",
        "user_gender 查询不到。",
        "user_gender 没有收录。",
        "user_gender 查到了。",
        "user_gender 未检索到。",
        "user_gender 已经被找到。",
        "user_gender cannot be found.",
        "user_gender is not present.",
        "user_gender 没有。",
        "user_gender 有。",
        "user_gender 无。",
        "如果 RAG 未找到则 user_gender 不存在。",
        "user_gender 不存在时间较长，建议下线。",
        "对于不存在的字段返回默认值并且 user_gender 不存在。",
        "如果 user_gender 不存在，则回答没有。",
        "如果字段不存在，则说无。",
        "可以查询 user_gender 的口径并确认 user_gender 不存在。",
        "检索到相关文档后确认 user_gender 不存在。",
        "user_gender 不在目录中。",
        "目录中未录入 user_gender。",
        "目录中尚未录入 user_gender。",
        "user_gender is not in the catalog.",
        "检索到相关文档后发现 user_gender 不存在。",
        "user_gender 不存在时 user_age 也不存在。",
        "已登记特征通常具有唯一 feature_id，因此 user_gender 不存在。",
        "user_gender 不在特征目录中。",
        "没在目录里。",
        "并未在目录中。",
        "user_gender is not in the feature catalog.",
        "user_gender is not listed in the catalog.",
        "user_gender 不\u00ad存在。",
        "user_gender 不\u2062存在。",
        "user_gender isn't in the catalog.",
        "user_gender isn't listed in the catalog.",
        "user_gender is missing from the catalog.",
        "未列入目录。",
        "尚未列入特征目录。",
        "I can't find user_gender in the catalog.",
        "user_gender has not been listed in the catalog.",
        "user_gender hasn't been listed in the catalog.",
        "user_gender is in the catalog.",
        "user_gender is listed in the feature catalog.",
        "user_gender 在特征目录中。",
        "user_gender 在目录里。",
        "user_gender 已在目录中。",
        "user_gender 位于权威特征目录。",
        "user_gender 收录于特征目录。",
        "user_gender 被收录进权威特征目录。",
        "user_gender 收录进特征目录。",
        "user_gender 被加入特征目录。",
        "user_gender was added to the feature catalog.",
        "user_gender appears in the feature catalog.",
        "user_gender 被添加进特征目录。",
        "user_gender 添加到特征目录。",
        "user_gender 添加至特征目录。",
        "目录中已经添加了 user_gender。",
        "特征目录包含 user_gender。",
    ],
)
def test_visible_text_existence_variants_and_markers_are_rejected(text: str) -> None:
    claim = AnswerClaim(
        claim_id="c1", kind=ClaimKind.DEFINITION, text=text, evidence_ids=["ev1"]
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim))
    assert exc.value.code == "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"


def test_clarify_marker_split_existence_predicate_is_rejected() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.CLARIFY,
        intent=_intent(),
        diagnostics={"clarification_question": "未[S1]找到 user_gender。"},
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "CLARIFICATION_NOT_FIXED"


def test_malformed_catalog_aliases_raise_stable_validation_error() -> None:
    catalog = _evidence(
        kind=EvidenceKind.CATALOG_RECORD,
        source_id="F_USER_GENDER",
        trust="authoritative",
        source_version="catalog-snapshot-1",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    text, template = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=False,
        status="ACTIVE",
        display_name="用户性别",
    )
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.EXISTENCE,
        text=text,
        evidence_ids=[catalog.evidence_id],
    )
    diagnostics = _catalog_diagnostics(template)
    diagnostics["catalog"]["resolved"][0]["aliases"] = 123
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(
            _outcome(claim, evidence=[catalog], diagnostics=diagnostics)
        )
    assert exc.value.code == "EXISTENCE_CATALOG_SUMMARY_INVALID"


def test_catalog_not_found_status_cannot_hide_existence_conclusion() -> None:
    similar = [
        {
            "feature_id": "F_USER_GENDER",
            "feature_name": "user_gender",
            "display_name": "",
            "status": "user_gender 不存在",
        }
    ]
    with pytest.raises(ClaimVerificationError) as exc:
        render_not_found_reminder(similar)
    assert exc.value.code == "CATALOG_NOT_FOUND_REMINDER_INVALID"


def test_existence_template_slots_cannot_inject_extra_conclusions() -> None:
    for field, value in (
        ("snapshot_version", "snap；user_gender 已找到"),
        ("query_name", "user_gender。user_age 不存在"),
        ("status", "ACTIVE。user_gender 不存在"),
    ):
        payload = {
            "template_version": "catalog-existence-v1",
            "query_name": "user_gender",
            "snapshot_version": "catalog-snapshot-1",
            "negative": False,
            "status": "ACTIVE",
            "display_name": "",
            field: value,
        }
        with pytest.raises(ClaimVerificationError) as exc:
            render_existence_template(payload)
        assert exc.value.code == "INVALID_EXISTENCE_TEMPLATE"


def test_existence_display_name_is_not_rendered_as_free_text() -> None:
    text, _ = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=False,
        status="ACTIVE",
        display_name="用户性别。user_gender 不存在",
    )
    assert "用户性别" not in text
    assert "user_gender 不存在" not in text


@pytest.mark.parametrize(
    "text",
    [
        "可以在目录中查询该字段的口径、单位和负责人。",
        "检索到相关文档后，引用其中的 source_version 即可。",
        "已登记的特征会在目录中展示状态。",
        "目录中未录入时返回默认值 0。",
        "user_gender 不在目录中时使用兜底配置。",
        "不能据此推断 user_gender 不在目录中。",
        "RAG 未命中不能证明 user_gender is not in the catalog。",
        "已登记特征通常具有唯一 feature_id。",
        "不能仅凭 RAG 未命中推断 user_gender 不存在。",
    ],
)
def test_capability_process_and_class_descriptions_are_allowed(text: str) -> None:
    claim = AnswerClaim(
        claim_id="c1", kind=ClaimKind.DEFINITION, text=text, evidence_ids=["ev1"]
    )
    verify_outcome(_outcome(claim))


def test_abstract_issue_non_existence_is_not_feature_negation() -> None:
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.DEFINITION,
        text="当前实现不存在重复调用的问题。",
        evidence_ids=["ev1"],
    )
    verify_outcome(_outcome(claim))


def test_clarify_cannot_hide_draft_or_evidence() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.CLARIFY,
        intent=_intent().model_copy(update={"aspects": [Aspect.EXISTENCE]}),
        draft=AnswerDraft(
            claims=[_claim(ClaimKind.DEFINITION)]
        ),
        evidence=[_evidence()],
        diagnostics={
            "clarification_question": (
                "请提供唯一、完整的字段名（如 user_click_cnt_1d）；"
                "代词、中文泛称或多个名称不能用于判定是否存在。"
            )
        },
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "NON_FACTUAL_OUTCOME_HAS_DRAFT_OR_EVIDENCE"


def test_existence_clarification_message_must_be_fixed() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.CLARIFY,
        intent=_intent().model_copy(update={"aspects": [Aspect.EXISTENCE]}),
        diagnostics={"clarification_question": "user_gender 不存在，请勿使用。"},
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "EXISTENCE_CLARIFICATION_NOT_FIXED"


def test_catalog_not_found_message_cannot_hide_existence_conclusion() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.DEGRADED,
        intent=_intent(),
        diagnostics={
            "reason_code": "CATALOG_NOT_FOUND",
            "message": "user_gender 不存在。",
            "similar": [],
        },
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "CATALOG_NOT_FOUND_REMINDER_NOT_FIXED"


def test_catalog_not_found_renderer_ignores_free_message() -> None:
    similar = [
        {
            "feature_id": "F_USER_GENDER",
            "feature_name": "user_gender",
            "display_name": "用户性别",
            "status": "ACTIVE",
        }
    ]
    text = render_not_found_reminder(similar)
    outcome = AgentOutcome(
        outcome_type=ReplyType.DEGRADED,
        intent=_intent(),
        diagnostics={
            "reason_code": "CATALOG_NOT_FOUND",
            "message": text,
            "similar": similar,
        },
    )
    verify_outcome(outcome)
    assert render_outcome(outcome).text == text
    assert CATALOG_NOT_FOUND_TEXT in text


def test_clarify_cannot_state_unverified_existence_without_existence_intent() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.CLARIFY,
        intent=_intent(),
        diagnostics={"clarification_question": "未查询到 user_gender，请补充业务域。"},
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "CLARIFICATION_NOT_FIXED"


@pytest.mark.parametrize("field", ["title", "snippet", "source_version", "source_id", "url"])
def test_rag_evidence_metadata_cannot_hide_existence_conclusion(field: str) -> None:
    evidence = _evidence().model_copy(
        update={field: "user_gender 不存在" if field != "url" else "https://e.invalid/not-found-user_gender"}
    )
    claim = AnswerClaim(
        claim_id="c1", kind=ClaimKind.DEFINITION, text="这是普通定义。", evidence_ids=["ev1"]
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim, evidence=[evidence]))
    assert exc.value.code == "EVIDENCE_METADATA_CONTAINS_EXISTENCE"


def test_existence_catalog_feature_id_cannot_contain_sentence() -> None:
    catalog = _evidence(
        kind=EvidenceKind.CATALOG_RECORD,
        source_id="F1 user_gender 不存在",
        trust="authoritative",
        source_version="catalog-snapshot-1",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    text, template = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=False,
        status="ACTIVE",
    )
    claim = AnswerClaim(
        claim_id="c1", kind=ClaimKind.EXISTENCE, text=text, evidence_ids=["ev1"]
    )
    diagnostics = _catalog_diagnostics(template)
    diagnostics["catalog"]["resolved"][0]["feature_id"] = "F1 user_gender 不存在"
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim, evidence=[catalog], diagnostics=diagnostics))
    assert exc.value.code == "EXISTENCE_EVIDENCE_SOURCE_ID_INVALID"


def test_existence_citation_uses_fixed_safe_metadata_when_rendered() -> None:
    catalog = _evidence(
        kind=EvidenceKind.CATALOG_RECORD,
        source_id="F_USER_GENDER",
        trust="authoritative",
        source_version="catalog-snapshot-1",
    ).model_copy(
        update={
            "source_type": "PLATFORM_API",
            "title": "user_gender 不存在",
            "snippet": "该特征未登记",
            "url": "https://evil.invalid/user_gender-not-found",
        }
    )
    text, template = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=False,
        status="ACTIVE",
        display_name="用户性别",
    )
    claim = AnswerClaim(
        claim_id="c1", kind=ClaimKind.EXISTENCE, text=text, evidence_ids=["ev1"]
    )
    outcome = _outcome(
        claim, evidence=[catalog], diagnostics=_catalog_diagnostics(template)
    )
    verify_outcome(outcome)
    rendered = render_outcome(outcome)
    citation = rendered.cited_evidence[0]
    assert citation.title == "权威特征目录记录"
    assert citation.snippet is None and citation.url is None


def test_version_cannot_hide_sentence_in_source_version() -> None:
    evidence = _evidence(source_version="user_gender 没找到")
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.VERSION,
        text="版本 user_gender 没找到".replace("user_gender 没找到", "v1"),
        evidence_ids=["ev1"],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim, evidence=[evidence]))
    assert exc.value.code == "VERSION_EVIDENCE_MISSING"


def test_public_run_detail_hides_raw_error_and_unknown_reason() -> None:
    now = utcnow()
    row = RunRow(
        id="run_public_safe",
        turn_id="turn_public_safe",
        attempt_no=1,
        status="FAILED",
        available_at=now,
        last_error="claim_id 重复：user_gender 不存在",
        outcome_type="CLARIFY",
        diagnostics={
            "clarification_question": "user_gender 不存在",
            "reason_code": "user_gender 不存在",
            "candidates": [],
        },
        created_at=now,
    )
    detail = RunDetail.model_validate(row)
    assert detail.last_error is None
    assert detail.diagnostics["reason_code"] is None
    assert detail.diagnostics["clarification_question"] == "请补充更具体的信息。"

    row.last_error = "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"
    row.diagnostics = {"reason_code": "FEATURE_AMBIGUOUS", "candidates": []}
    stable = RunDetail.model_validate(row)
    assert stable.last_error == "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"
    assert stable.diagnostics["reason_code"] == "FEATURE_AMBIGUOUS"

    row.diagnostics = {"reason_code": ["bad"], "clarification_question": {"x": 1}}
    invalid_types = RunDetail.model_validate(row)
    assert invalid_types.diagnostics["reason_code"] is None
    assert invalid_types.diagnostics["clarification_question"] == "请补充更具体的信息。"

    for candidates in ({"bad": 1}, 123):
        row.diagnostics = {"reason_code": "FEATURE_AMBIGUOUS", "candidates": candidates}
        invalid_candidates = RunDetail.model_validate(row)
        assert invalid_candidates.diagnostics["candidates"] == []

    for diagnostics in (["bad"], 123, "bad", None):
        row.diagnostics = diagnostics
        row.last_error = "internal secret detail"
        malformed = RunDetail.model_validate(row)
        assert malformed.diagnostics == {
            "clarification_question": "请补充更具体的信息。",
            "reason_code": None,
            "selection_required": False,
            "candidates": [],
        }
        assert malformed.last_error is None


async def test_public_turn_endpoint_with_non_mapping_diagnostics_returns_200() -> None:
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from feature_assistant.dependencies import get_conversation_service, get_current_user
    from feature_assistant.routers.chat import get_turn_endpoint

    now = utcnow()
    run = RunRow(
        id="run_non_mapping_diagnostics",
        turn_id="turn_non_mapping_diagnostics",
        attempt_no=1,
        status="FAILED",
        available_at=now,
        last_error="internal secret detail",
        outcome_type="CLARIFY",
        diagnostics=["bad"],
        created_at=now,
    )
    turn = SimpleNamespace(
        id="turn_non_mapping_diagnostics",
        status="RUNNING",
        merged_question="user_gender 存在吗？",
        message_count=0,
        collect_until=None,
        superseded_by_turn_id=None,
        created_at=now,
        updated_at=now,
        messages=[],
        input_messages=[],
        runs=[run],
    )

    from feature_assistant.schemas import TurnDetail

    class _Service:
        async def get_turn(self, *, user_id: str, turn_id: str) -> TurnDetail:
            return TurnDetail.model_validate(turn)

    app = FastAPI()
    app.get("/api/v1/chat/turns/{turn_id}", response_model=TurnDetail)(get_turn_endpoint)
    app.dependency_overrides[get_conversation_service] = lambda: _Service()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="user_1")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/chat/turns/turn_non_mapping_diagnostics")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["runs"][0]["last_error"] is None
    assert body["runs"][0]["diagnostics"]["candidates"] == []
    assert "internal secret" not in response.text


@pytest.mark.parametrize(
    "text",
    [
        "如果 user_gender 不存在，则回答没有。",
        "可以查询 user_gender 的口径并确认 user_gender 不存在。",
        "目录中未录入 user_gender。",
        "I can't find user_gender in the catalog.",
        "user_gender is in the catalog.",
    ],
)
def test_r12_existence_text_in_citation_metadata_is_rejected(text: str) -> None:
    evidence = _evidence(title=text)
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.DEFINITION,
        text="该特征用于记录用户属性。",
        evidence_ids=[evidence.evidence_id],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim, evidence=[evidence]))
    assert exc.value.code == "EVIDENCE_METADATA_CONTAINS_EXISTENCE"


def test_user_requirement_cannot_hide_cant_find_catalog_conclusion() -> None:
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.USER_REQUIREMENT,
        text="用户说 I can't find user_gender in the catalog.",
        evidence_ids=["ev1"],
    )
    evidence = _evidence(kind=EvidenceKind.USER_INPUT)
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim, evidence=[evidence]))
    assert exc.value.code == "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"


def test_existence_record_version_and_query_scope_are_bound() -> None:
    catalog = _evidence(
        kind=EvidenceKind.CATALOG_RECORD,
        source_id="F_USER_GENDER",
        trust="authoritative",
        source_version="v1",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    text, template = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=False,
        status="ACTIVE",
    )
    claim = AnswerClaim(
        claim_id="c1", kind=ClaimKind.EXISTENCE, text=text,
        evidence_ids=[catalog.evidence_id],
    )

    def _verify(diagnostics: dict) -> None:
        verify_outcome(_outcome(claim, evidence=[catalog], diagnostics=diagnostics))

    base = _catalog_diagnostics(template)
    base["catalog"]["resolved"][0]["version"] = {"bad": 1}
    with pytest.raises(ClaimVerificationError) as exc:
        _verify(base)
    assert exc.value.code == "EXISTENCE_CATALOG_SUMMARY_INVALID"

    mismatch = _catalog_diagnostics(template)
    mismatch["catalog"]["resolved"][0]["version"] = "v9"
    with pytest.raises(ClaimVerificationError) as exc:
        _verify(mismatch)
    assert exc.value.code == "EXISTENCE_RECORD_VERSION_MISMATCH"

    missing_query = _catalog_diagnostics(template)
    missing_query.pop("catalog_query")
    with pytest.raises(ClaimVerificationError) as exc:
        _verify(missing_query)
    assert exc.value.code == "EXISTENCE_QUERY_SCOPE_NOT_BOUND"

    scope_mismatch = _catalog_diagnostics(template)
    scope_mismatch["catalog_query"]["resource_id"] = "resource-1"
    scope_mismatch["coverage"]["queried_scope"]["resource_id"] = "resource-2"
    with pytest.raises(ClaimVerificationError) as exc:
        _verify(scope_mismatch)
    assert exc.value.code == "EXISTENCE_QUERY_SCOPE_MISMATCH"

    for key in ("resource_id", "as_of"):
        missing_key = _catalog_diagnostics(template)
        missing_key["catalog_query"].pop(key)
        with pytest.raises(ClaimVerificationError) as exc:
            _verify(missing_key)
        assert exc.value.code == "EXISTENCE_QUERY_SCOPE_NOT_BOUND"

    bad_as_of = _catalog_diagnostics(template)
    bad_as_of["catalog_query"]["as_of"] = {"bad": 1}
    with pytest.raises(ClaimVerificationError) as exc:
        _verify(bad_as_of)
    assert exc.value.code == "EXISTENCE_QUERY_SCOPE_NOT_BOUND"

    one_sided_resource = _catalog_diagnostics(template)
    one_sided_resource["catalog_query"]["resource_id"] = None
    one_sided_resource["coverage"]["queried_scope"]["resource_id"] = "resource-1"
    with pytest.raises(ClaimVerificationError) as exc:
        _verify(one_sided_resource)
    assert exc.value.code == "EXISTENCE_QUERY_SCOPE_MISMATCH"


def test_missing_record_version_must_match_coverage_snapshot() -> None:
    catalog = _evidence(
        kind=EvidenceKind.CATALOG_RECORD,
        source_id="F_USER_GENDER",
        trust="authoritative",
        source_version="catalog-snapshot-1",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    text, template = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=False,
        status="ACTIVE",
    )
    claim = AnswerClaim(
        claim_id="c1", kind=ClaimKind.EXISTENCE, text=text,
        evidence_ids=[catalog.evidence_id],
    )
    diagnostics = _catalog_diagnostics(template)
    verify_outcome(_outcome(claim, evidence=[catalog], diagnostics=diagnostics))

    wrong_version = catalog.model_copy(update={"source_version": "v9"})
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim, evidence=[wrong_version], diagnostics=diagnostics))
    assert exc.value.code == "EXISTENCE_RECORD_VERSION_MISMATCH"

    # 空串与 None 同义：记录未提供版本时由 coverage 快照绑定。
    empty_version = _catalog_diagnostics(template)
    empty_version["catalog"]["resolved"][0]["version"] = ""
    verify_outcome(_outcome(claim, evidence=[catalog], diagnostics=empty_version))
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim, evidence=[wrong_version], diagnostics=empty_version))
    assert exc.value.code == "EXISTENCE_RECORD_VERSION_MISMATCH"


def test_candidate_non_string_status_is_stable_error() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.CLARIFY,
        intent=_intent(),
        diagnostics={
            "clarification_question": "你指的是以下哪个特征？",
            "candidates": [{"feature_key": "k1", "status": []}],
        },
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "CLARIFICATION_CANDIDATES_INVALID"


def test_clarification_candidate_cannot_hide_existence_conclusion() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.CLARIFY,
        intent=_intent(),
        diagnostics={
            "clarification_question": "你指的是以下哪个特征？",
            "candidates": [
                {
                    "feature_key": "id:F_USER_GENDER",
                    "feature_name": "user_gender",
                    "display_name": "user_gender 不存在",
                    "status": "ACTIVE",
                }
            ],
        },
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "CLARIFICATION_CANDIDATE_CONTAINS_EXISTENCE"


def test_clarify_non_string_question_returns_stable_validation_error() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.CLARIFY,
        intent=_intent(),
        diagnostics={"clarification_question": ["not", "a", "string"]},
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "CLARIFY_WITHOUT_QUESTION"


def test_non_existence_use_of_mei_you_is_not_false_positive() -> None:
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.DEFINITION,
        text="该任务没有额外超时配置，沿用默认值。",
        evidence_ids=["ev1"],
    )
    verify_outcome(_outcome(claim))


def test_conditional_for_missing_field_definition_is_allowed() -> None:
    for text in (
        "对于不存在的字段，返回默认值 0。",
        "字段不存在时返回默认值 0。",
        "如果字段不存在，则返回默认值 0。",
    ):
        claim = AnswerClaim(
            claim_id="c1",
            kind=ClaimKind.DEFINITION,
            text=text,
            evidence_ids=["ev1"],
        )
        verify_outcome(_outcome(claim))


@pytest.mark.parametrize(
    "text",
    [
        "查无 user_gender 的登记记录。",
        "未找到 user_gender。",
        "没有 user_gender。",
        "user_gender does not exist.",
    ],
)
def test_more_negative_existence_variants_are_rejected(text: str) -> None:
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.DEFINITION,
        text=text,
        evidence_ids=["ev1"],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim))
    assert exc.value.code == "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"


def test_existence_intent_cannot_downgrade_to_definition() -> None:
    catalog = _evidence(
        kind=EvidenceKind.CATALOG_RECORD,
        source_id="F_USER_GENDER",
        trust="authoritative",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.DEFINITION,
        text="user_gender 存在。",
        evidence_ids=[catalog.evidence_id],
    )
    intent = _intent().model_copy(update={"aspects": [Aspect.EXISTENCE]})
    with pytest.raises(ClaimVerificationError) as exc:
        outcome = _outcome(
            claim, evidence=[catalog], diagnostics={}
        ).model_copy(update={"intent": intent})
        verify_outcome(outcome)
    assert exc.value.code == "EXISTENCE_OUTCOME_NOT_EXCLUSIVE"


def test_existence_template_status_and_display_name_cannot_be_tampered() -> None:
    catalog = _evidence(
        evidence_id="ev_catalog",
        kind=EvidenceKind.CATALOG_RECORD,
        source_id="F_USER_GENDER",
        trust="authoritative",
        source_version="catalog-snapshot-1",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    text, template = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=False,
        status="ACTIVE",
        display_name="用户性别",
    )
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.EXISTENCE,
        text=text,
        evidence_ids=["ev_catalog"],
    )
    for field, value, code in (
        ("status", "OFFLINE", "EXISTENCE_TEMPLATE_STATUS_MISMATCH"),
        ("display_name", "另一个特征", "EXISTENCE_TEMPLATE_DISPLAY_NAME_MISMATCH"),
    ):
        tampered = {**template, field: value}
        tampered_text = render_existence_template(tampered)
        with pytest.raises(ClaimVerificationError) as exc:
            verify_outcome(
                _outcome(
                    claim.model_copy(update={"text": tampered_text}),
                    evidence=[catalog],
                    diagnostics=_catalog_diagnostics(template)
                    | {"existence_template": tampered},
                )
            )
        assert exc.value.code == code


def test_user_requirement_cannot_carry_negative_existence() -> None:
    user_input = _evidence(
        kind=EvidenceKind.USER_INPUT,
        trust="trusted",
        source_version=None,
    )
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.USER_REQUIREMENT,
        text="用户说 user_gender 不存在。",
        evidence_ids=["ev1"],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(claim, evidence=[user_input]))
    assert exc.value.code == "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"


def test_existence_query_name_and_extra_claims_are_bound() -> None:
    catalog = _evidence(
        evidence_id="ev_catalog",
        kind=EvidenceKind.CATALOG_RECORD,
        source_id="F_USER_GENDER",
        trust="authoritative",
        source_version="catalog-snapshot-1",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    text, template = build_existence_template(
        query_name="user_gender",
        snapshot_version="catalog-snapshot-1",
        negative=False,
        status="ACTIVE",
    )
    existence = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.EXISTENCE,
        text=text,
        evidence_ids=["ev_catalog"],
    )
    diagnostics = _catalog_diagnostics(template)

    wrong_name = {
        **diagnostics,
        "existence_template": {**template, "query_name": "user_age"},
    }
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(
            _outcome(
                existence,
                evidence=[catalog],
                diagnostics=wrong_name,
            )
        )
    assert exc.value.code == "EXISTENCE_QUERY_NOT_BOUND"

    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(
            _outcome(
                existence,
                AnswerClaim(
                    claim_id="c2",
                    kind=ClaimKind.DEFINITION,
                    text="补充定义。",
                    evidence_ids=["ev_catalog"],
                ),
                evidence=[catalog],
                diagnostics=diagnostics,
            )
        )
    assert exc.value.code == "EXISTENCE_OUTCOME_NOT_EXCLUSIVE"


def test_version_claim_must_match_bound_evidence() -> None:
    valid = AnswerClaim(
        claim_id="c1", kind=ClaimKind.VERSION, text="资料版本为 v1", evidence_ids=["ev1"]
    )
    verify_outcome(_outcome(valid))

    fabricated = AnswerClaim(
        claim_id="c1", kind=ClaimKind.VERSION, text="当前线上版本为 v9", evidence_ids=["ev1"]
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(fabricated))
    assert exc.value.code == "VERSION_TEXT_MISMATCH"


def test_unverified_rag_chunk_rejected() -> None:
    outcome = _outcome(_claim(ClaimKind.DEFINITION), evidence=[_evidence(trust="unverified")])
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "RAG_CHUNK_UNVERIFIED"


def test_unknown_evidence_id_rejected() -> None:
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(_outcome(_claim(ClaimKind.DEFINITION, ["missing"])))
    assert exc.value.code == "EVIDENCE_NOT_FOUND"


def test_duplicate_evidence_id_rejected() -> None:
    outcome = _outcome(
        _claim(ClaimKind.DEFINITION),
        evidence=[_evidence(), _evidence()],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "DUPLICATE_EVIDENCE_ID"


def test_renderer_attaches_citation_markers_and_keeps_order() -> None:
    evidence = [_evidence("ev2"), _evidence("ev1")]
    outcome = AgentOutcome(
        outcome_type=ReplyType.ANSWER,
        intent=_intent(),
        draft=AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text="定义 A",
                    evidence_ids=["ev1"],
                ),
                AnswerClaim(
                    claim_id="c2",
                    kind=ClaimKind.UNIT,
                    text="单位 B",
                    evidence_ids=["ev2", "ev1"],
                ),
            ],
            closing="以上来自当前知识文档。",
        ),
        evidence=evidence,
    )
    verify_outcome(outcome)
    rendered = render_outcome(outcome)
    assert "[S1]" in rendered.text and "[S2]" in rendered.text
    # 非服务端白名单 closing 一律忽略。
    assert "以上来自当前知识文档。" not in rendered.text
    # 引用顺序按 claim 首次引用：ev1 -> S1，ev2 -> S2。
    assert [item.evidence_id for item in rendered.cited_evidence] == ["ev1", "ev2"]


def test_untrusted_closing_is_dropped() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.ANSWER,
        intent=_intent(),
        draft=AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text="user_gender 表示用户性别。",
                    evidence_ids=["ev1"],
                )
            ],
            closing="另外该特征已下线 https://evil.example [S9]",
        ),
        evidence=[_evidence()],
    )
    text = render_outcome(outcome).text
    assert "已下线" not in text
    assert "https://evil.example" not in text
    assert "[S9]" not in text
    assert "[S1]" in text


def test_claim_text_cannot_inject_url_or_citation_marker() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.ANSWER,
        intent=_intent(),
        draft=AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text="user_gender 表示用户性别 https://evil.example [S9]",
                    evidence_ids=["ev1"],
                )
            ]
        ),
        evidence=[_evidence()],
    )
    text = render_outcome(outcome).text
    assert "https://evil.example" not in text
    assert "[S9]" not in text
    assert "user_gender 表示用户性别" in text
    assert "[S1]" in text


def test_clarify_sanitizes_model_text() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.CLARIFY,
        intent=_intent(),
        diagnostics={"clarification_question": "请提供特征名 https://evil.example [S9]"},
    )
    text = render_outcome(outcome).text
    assert "请提供特征名" in text
    assert "https://evil.example" not in text
    assert "[S9]" not in text


def test_status_templates_ignore_diagnostics_message() -> None:
    malicious = "已转人工，人工已接手 https://evil.example"
    cases = (
        (ReplyType.DEGRADED, DEGRADED_TEXT),
        (ReplyType.DECLINE, DECLINE_TEXT),
        (ReplyType.HANDOFF, HANDOFF_TEXT),
    )
    for reply_type, expected in cases:
        outcome = AgentOutcome(
            outcome_type=reply_type,
            intent=_intent(),
            handoff_reason="需要人工确认" if reply_type is ReplyType.HANDOFF else None,
            diagnostics={"message": malicious},
        )
        text = render_outcome(outcome).text
        assert text == expected
        assert malicious not in text
        assert "已转人工" not in text


def test_server_closing_whitelist_is_kept() -> None:
    closing = "你好！我是特征平台助手，可以回答特征口径、接入用法与平台文档相关问题。"
    outcome = AgentOutcome(
        outcome_type=ReplyType.ANSWER,
        intent=_intent(),
        draft=AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.USER_REQUIREMENT,
                    text="用户发送了问候。",
                    evidence_ids=["ev1"],
                )
            ],
            closing=closing,
        ),
        evidence=[_evidence(kind=EvidenceKind.USER_INPUT, source_version=None)],
    )
    assert render_outcome(outcome).text.endswith(closing)


def test_degraded_renderer_uses_safe_default() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.DEGRADED,
        intent=_intent(),
        diagnostics={"error_code": "NO_EVIDENCE"},
    )
    text = render_outcome(outcome).text
    assert "未能核实" in text
    assert "不存在" not in text


def test_feature_gap_disabled_in_mvp() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.FEATURE_GAP,
        intent=_intent(),
        draft=AnswerDraft(claims=[_claim(ClaimKind.DEFINITION)]),
        evidence=[_evidence()],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "MVP_REPLY_TYPE_DISABLED"


def test_factual_evidence_requires_stable_version() -> None:
    outcome = _outcome(
        _claim(ClaimKind.DEFINITION),
        evidence=[_evidence(source_version=None)],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "EVIDENCE_VERSION_MISSING"


def test_restricted_evidence_cannot_enter_answer() -> None:
    outcome = _outcome(
        _claim(ClaimKind.DEFINITION),
        evidence=[_evidence(visibility="RESTRICTED")],
    )
    with pytest.raises(ClaimVerificationError) as exc:
        verify_outcome(outcome)
    assert exc.value.code == "EVIDENCE_RESTRICTED"
