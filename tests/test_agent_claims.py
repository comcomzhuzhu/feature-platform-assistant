"""Claim × Evidence 兼容矩阵与确定性渲染。"""

from datetime import datetime

import pytest

from ai_service.contracts.claims import (
    DECLINE_TEXT,
    DEGRADED_TEXT,
    HANDOFF_TEXT,
    ClaimVerificationError,
    render_outcome,
    verify_outcome,
)
from feature_assistant.schemas.agent_runtime import (
    AgentOutcome,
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
        confidence=0.8,
        provenance="rule",
    )


def _evidence(
    evidence_id: str = "ev1",
    kind: EvidenceKind = EvidenceKind.RAG_CHUNK,
    trust: str = "trusted",
    source_version: str | None = "v1",
    visibility: str = "INTERNAL",
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=kind,
        source_id="doc_1",
        source_version=source_version,
        title="特征文档",
        snippet="user_gender 表示用户性别。",
        source_type="FEISHU_DOC",
        visibility=visibility,
        observed_at=NOW,
        trust=trust,
    )


def _outcome(*claims: AnswerClaim, evidence: list[Evidence] | None = None) -> AgentOutcome:
    return AgentOutcome(
        outcome_type=ReplyType.ANSWER,
        intent=_intent(),
        draft=AnswerDraft(claims=list(claims)),
        evidence=evidence or [_evidence()],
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
        trust="authoritative",
        source_version="catalog-snapshot-1",
    ).model_copy(update={"source_type": "PLATFORM_API"})
    claim = AnswerClaim(
        claim_id="c1",
        kind=ClaimKind.EXISTENCE,
        text="user_gender 已在特征平台注册，状态 ACTIVE。",
        evidence_ids=["ev_catalog"],
    )
    verify_outcome(_outcome(claim, evidence=[catalog]))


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
