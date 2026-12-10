"""确定性策略层：风险分层、aspects 过滤、澄清与 handoff 规则。"""

import pytest

from ai_service.contracts.agent import (
    Aspect,
    FeatureRoute,
    IntentResult,
    TaskIntent,
)
from ai_service.runtime.policy import (
    CLARIFY_MISSING_SUBJECT,
    CLARIFY_MIXED_ASPECTS,
    CLARIFY_MULTIPLE_NAMES,
    HANDOFF_CLARIFY_FAILED,
    HANDOFF_EXPLICIT,
    HANDOFF_UNAVAILABLE,
    DenyReason,
    FilterReason,
    PolicyEngine,
    RiskTier,
)
from ai_service.runtime.understanding import (
    ClarificationReason,
    ConversationUnderstanding,
    FeatureMention,
    SopScenario,
)


def _understanding(
    *,
    task: TaskIntent = TaskIntent.FEATURE_CONSULTATION,
    aspects: list[Aspect] | None = None,
    question: str = "",
    mentions: list[FeatureMention] | None = None,
    out_of_scope: bool = False,
    needs_clarification: bool = False,
    reason: ClarificationReason | None = None,
    scenario: SopScenario | None = None,
) -> ConversationUnderstanding:
    return ConversationUnderstanding(
        task_intent=task,
        aspects=aspects or [],
        feature_mentions=mentions or [],
        out_of_scope=out_of_scope,
        needs_clarification=needs_clarification,
        clarification_reason=reason,
        sop_scenario=scenario,
        confidence=0.9,
    )


def _intent(**overrides) -> IntentResult:
    payload = {
        "task_intent": TaskIntent.FEATURE_CONSULTATION,
        "feature_route": FeatureRoute.EXISTING,
        "confidence": 0.9,
        "provenance": "rule",
    }
    payload.update(overrides)
    return IntentResult(**payload)


def test_usage_overlabel_is_filtered_with_explainable_reason() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(aspects=[Aspect.DEFINITION, Aspect.USAGE]),
        question="user_content_click_list 的序列长度是什么？",
    )
    assert decision.workflow_id is not None
    assert decision.aspects == [Aspect.DEFINITION]
    assert decision.risk_tier is RiskTier.MEDIUM
    assert decision.filtered_aspects[0].aspect is Aspect.USAGE
    assert (
        decision.filtered_aspects[0].reason
        is FilterReason.USAGE_WITHOUT_INTEGRATION_CONTEXT
    )


def test_usage_is_kept_with_integration_context() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(aspects=[Aspect.DEFINITION, Aspect.USAGE]),
        question="user_gender 怎么接入？",
    )
    assert decision.aspects == [Aspect.DEFINITION, Aspect.USAGE]
    assert decision.filtered_aspects == []


def test_existence_is_high_risk_and_denied_nothing() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(aspects=[Aspect.EXISTENCE]),
        question="user_gender 是否存在？",
    )
    assert decision.workflow_id is not None
    assert decision.aspects == [Aspect.EXISTENCE]
    assert decision.risk_tier is RiskTier.HIGH
    assert decision.deny_reason is None
    assert not decision.handoff


def test_out_of_scope_is_denied_not_downgraded() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(
            task=TaskIntent.KNOWLEDGE_QA,
            aspects=[Aspect.DEFINITION],
            out_of_scope=True,
        )
    )
    assert decision.deny_reason is DenyReason.OUT_OF_SCOPE
    assert decision.workflow_id is None
    assert decision.aspects == []
    assert len(decision.filtered_aspects) == 1


def test_business_query_is_denied() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(task=TaskIntent.BUSINESS_QUERY)
    )
    assert decision.deny_reason is DenyReason.BUSINESS_QUERY_DISABLED
    assert decision.workflow_id is None


def test_incompatible_intent_route_is_denied() -> None:
    decision = PolicyEngine().decide(
        intent=_intent(
            task_intent=TaskIntent.KNOWLEDGE_QA,
            feature_route=FeatureRoute.EXISTING,
        )
    )
    assert decision.deny_reason is DenyReason.INTENT_ROUTE_INCOMPATIBLE
    assert decision.workflow_id is None


def test_multiple_names_use_server_fixed_question() -> None:
    decision = PolicyEngine().decide(
        intent=_intent(
            aspects=[Aspect.EXISTENCE],
            needs_clarification=True,
            clarification_question="模型自由文本不应被采用",
            signals=["existence_question", "multiple_names"],
        )
    )
    assert decision.needs_clarification
    assert decision.clarification_question == CLARIFY_MULTIPLE_NAMES


def test_mixed_existence_uses_server_fixed_question() -> None:
    decision = PolicyEngine().decide(
        intent=_intent(aspects=[Aspect.EXISTENCE, Aspect.DEFINITION])
    )
    assert decision.needs_clarification
    assert decision.clarification_question == CLARIFY_MIXED_ASPECTS


def test_missing_subject_uses_server_fixed_question() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(
            aspects=[Aspect.DEFINITION],
            needs_clarification=True,
            reason=ClarificationReason.MISSING_SUBJECT,
        )
    )
    assert decision.needs_clarification
    assert decision.clarification_question == CLARIFY_MISSING_SUBJECT


def test_explicit_handoff_is_first_class_command() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(task=TaskIntent.KNOWLEDGE_QA),
        question="请帮我转人工",
    )
    assert decision.handoff
    assert decision.handoff_reason == HANDOFF_EXPLICIT
    assert decision.deny_reason is None
    assert not decision.needs_clarification


def test_existence_without_catalog_does_not_handoff() -> None:
    """存在性问法不再因目录不可用直接转人工，由执行层给出固定提示/发现候选。"""
    decision = PolicyEngine().decide(
        understanding=_understanding(aspects=[Aspect.EXISTENCE]),
        catalog_available=False,
        retrieval_available=True,
    )
    assert not decision.handoff
    assert decision.workflow_id is not None


def test_high_risk_permission_without_catalog_still_handoffs() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(
            aspects=[Aspect.DEFINITION], scenario=SopScenario.REQUEST_PERMISSION
        ),
        catalog_available=False,
    )
    assert decision.handoff
    assert decision.handoff_reason == HANDOFF_UNAVAILABLE


def test_high_risk_with_catalog_available_does_not_handoff_when_retrieval_missing() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(aspects=[Aspect.EXISTENCE]),
        catalog_available=True,
        retrieval_available=False,
    )
    assert not decision.handoff


def test_repeated_clarification_failure_triggers_handoff() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(aspects=[Aspect.DEFINITION]),
        clarification_failures=2,
    )
    assert decision.handoff
    assert decision.handoff_reason == HANDOFF_CLARIFY_FAILED


def test_permission_scenario_is_high_risk() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(
            aspects=[Aspect.DEFINITION],
            scenario=SopScenario.REQUEST_PERMISSION,
        )
    )
    assert decision.risk_tier is RiskTier.HIGH


def test_smalltalk_is_low_risk_and_filters_all_aspects() -> None:
    decision = PolicyEngine().decide(
        understanding=_understanding(
            task=TaskIntent.SMALLTALK,
            aspects=[Aspect.USAGE],
        )
    )
    assert decision.risk_tier is RiskTier.LOW
    assert decision.aspects == []
    assert decision.filtered_aspects[0].reason is (
        FilterReason.ASPECT_NOT_ALLOWED_FOR_WORKFLOW
    )


def test_requires_exactly_one_input() -> None:
    engine = PolicyEngine()
    with pytest.raises(ValueError, match="必须且只能提供"):
        engine.decide()
    with pytest.raises(ValueError, match="必须且只能提供"):
        engine.decide(
            understanding=_understanding(),
            intent=_intent(),
        )
