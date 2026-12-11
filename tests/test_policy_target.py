"""R3 策略层：模板/步骤白名单、风险分层、过滤与 handoff 可追溯。"""

from datetime import datetime

from ai_service.contracts.evidence import SourceType
from ai_service.contracts.plan import (
    ClarificationQuestion,
    DenyReason,
    FilterReason,
    HandoffReason,
    PlanTemplate,
    RiskTier,
)
from ai_service.contracts.request import (
    FeatureSelection,
    PrincipalContext,
    PrincipalScope,
    Request,
)
from ai_service.contracts.understanding import (
    Aspect,
    ClarificationReason,
    SopScenario,
    TaskIntent,
    Understanding,
)
from ai_service.policy import (
    PolicyEngine,
    PolicySignals,
    resolve_knowledge_scope,
)


def _principal(**overrides) -> PrincipalContext:
    payload = {
        "principal_id": "u1",
        "principal_type": "user",
        "permission_codes": ["knowledge:read"],
    }
    payload.update(overrides)
    return PrincipalContext(**payload)


def _request(
    question: str = "user_gender 的定义是什么？",
    *,
    principal: PrincipalContext | None = None,
    feature_selection: FeatureSelection | None = None,
) -> Request:
    return Request(
        request_id="req_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        conversation_id="conv_1",
        question=question,
        principal=principal or _principal(),
        feature_selection=feature_selection,
        deadline_at=datetime(2026, 12, 10, 10, 0),
        cancellation_ref="run:run_1",
    )


def _understanding(**overrides) -> Understanding:
    payload = {
        "task_intent": TaskIntent.FEATURE_CONSULTATION,
        "aspects": [Aspect.DEFINITION],
        "feature_mentions": [
            {"text": "user_gender", "resolved_name": "user_gender", "source": "current"}
        ],
        "resolved_query": "user_gender 的定义",
        "confidence": 0.9,
    }
    payload.update(overrides)
    return Understanding(**payload)


def _signals(**overrides) -> PolicySignals:
    payload = {
        "catalog_available": True,
        "retrieval_available": True,
        "clarification_failures": 0,
        "precondition_blocked": False,
    }
    payload.update(overrides)
    return PolicySignals(**payload)


def test_existence_plan_is_catalog_only_and_high_risk() -> None:
    plan = PolicyEngine().decide(
        _understanding(
            aspects=[Aspect.EXISTENCE],
            resolved_query="user_gender 是否存在",
        ),
        _request("user_gender 存在吗？"),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.EXISTENCE
    assert plan.risk_tier is RiskTier.HIGH
    assert [step.tool for step in plan.steps] == ["catalog"]
    assert plan.steps[0].inputs.feature_ref == "user_gender"
    assert plan.aspects == [Aspect.EXISTENCE]
    assert plan.filtered_aspects == []


def test_existence_with_attribute_mixed_clarifies() -> None:
    plan = PolicyEngine().decide(
        _understanding(aspects=[Aspect.EXISTENCE, Aspect.DEFINITION]),
        _request("user_gender 存在吗？它的定义是什么？"),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.CLARIFY
    assert plan.clarification_question is ClarificationQuestion.MIXED_ASPECTS
    assert plan.risk_tier is RiskTier.HIGH
    assert plan.steps == []
    assert {item.aspect for item in plan.filtered_aspects} == {
        Aspect.EXISTENCE,
        Aspect.DEFINITION,
    }


def test_consultation_plan_probes_catalog_and_uses_rag() -> None:
    engine = PolicyEngine()
    understanding = _understanding(resolved_query="定义是什么")
    request = _request()

    # 目录未配置也保留探测步骤：执行层记 NOT_CONFIGURED，renderer 输出「无法核验」。
    rag_only = engine.decide(
        understanding,
        request,
        signals=_signals(catalog_available=False),
    )
    assert rag_only.template is PlanTemplate.CONSULTATION
    assert [step.tool for step in rag_only.steps] == ["catalog", "rag"]
    rag_input = rag_only.steps[1].inputs
    assert rag_input.query == "user_gender 定义是什么"
    assert rag_input.source_types == [
        SourceType.FEISHU_DOC,
        SourceType.TICKET,
        SourceType.CODE,
        SourceType.SQL,
        SourceType.MANUAL,
    ]
    assert rag_input.top_k == 5

    with_catalog = engine.decide(understanding, request, signals=_signals())
    assert [step.tool for step in with_catalog.steps] == ["catalog", "rag"]
    assert with_catalog.steps[0].inputs.feature_ref == "user_gender"


def test_sop_plan_uses_sop_source_and_scenario_query() -> None:
    plan = PolicyEngine().decide(
        _understanding(
            task_intent=TaskIntent.KNOWLEDGE_QA,
            aspects=[],
            feature_mentions=[],
            sop_scenario=SopScenario.REGISTER_FEATURE,
            resolved_query="",
        ),
        _request("怎么注册特征？"),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.SOP
    assert plan.risk_tier is RiskTier.MEDIUM
    assert [step.tool for step in plan.steps] == ["rag"]
    sop_input = plan.steps[0].inputs
    assert sop_input.query == "注册特征SOP"
    assert sop_input.source_types == [SourceType.SOP]


def test_sop_scenario_does_not_require_feature_subject() -> None:
    plan = PolicyEngine().decide(
        _understanding(
            task_intent=TaskIntent.FEATURE_REQUIREMENT,
            aspects=[Aspect.USAGE],
            feature_mentions=[],
            sop_scenario=SopScenario.REGISTER_FEATURE,
            resolved_query="",
        ),
        _request("新特征怎么注册？"),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.SOP
    assert plan.clarification_question is None
    assert plan.steps[0].inputs.query == "注册特征SOP"


def test_permission_sop_is_high_risk() -> None:
    plan = PolicyEngine().decide(
        _understanding(
            task_intent=TaskIntent.KNOWLEDGE_QA,
            aspects=[],
            feature_mentions=[],
            sop_scenario=SopScenario.REQUEST_PERMISSION,
            resolved_query="",
        ),
        _request("怎么申请特征权限？"),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.SOP
    assert plan.risk_tier is RiskTier.HIGH


def test_empty_scope_fails_closed_for_knowledge_tasks() -> None:
    empty_principal = PrincipalContext(principal_id="u1", principal_type="user")
    plan = PolicyEngine().decide(
        _understanding(),
        _request(principal=empty_principal),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.DECLINE
    assert plan.deny_reason is DenyReason.SCOPE_EMPTY
    assert plan.steps == []
    assert plan.filtered_aspects[0].reason is FilterReason.SCOPE_RESTRICTED


def test_smalltalk_does_not_require_knowledge_scope() -> None:
    empty_principal = PrincipalContext(principal_id="u1", principal_type="user")
    plan = PolicyEngine().decide(
        _understanding(
            task_intent=TaskIntent.SMALLTALK,
            aspects=[],
            feature_mentions=[],
            resolved_query="",
            confidence=0.99,
        ),
        _request("你好", principal=empty_principal),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.SMALLTALK
    assert plan.risk_tier is RiskTier.LOW


def test_unsupported_and_out_of_scope_use_dedicated_decline_channel() -> None:
    engine = PolicyEngine()
    unsupported = engine.decide(
        _understanding(
            task_intent=TaskIntent.UNSUPPORTED,
            aspects=[],
            feature_mentions=[],
            resolved_query="",
        ),
        _request("今天天气怎么样"),
        signals=_signals(),
    )
    assert unsupported.template is PlanTemplate.DECLINE
    assert unsupported.deny_reason is DenyReason.UNSUPPORTED
    assert unsupported.steps == []

    out_of_scope = engine.decide(
        _understanding(out_of_scope=True),
        _request(),
        signals=_signals(),
    )
    assert out_of_scope.template is PlanTemplate.DECLINE
    assert out_of_scope.deny_reason is DenyReason.OUT_OF_SCOPE

    business = engine.decide(
        _understanding(task_intent=TaskIntent.BUSINESS_QUERY),
        _request("查一下 user_gender 的统计结果"),
        signals=_signals(),
    )
    assert business.template is PlanTemplate.DECLINE
    assert business.deny_reason is DenyReason.BUSINESS_QUERY_DISABLED


def test_explicit_handoff_has_priority() -> None:
    plan = PolicyEngine().decide(
        _understanding(out_of_scope=True),
        _request("这个我搞不定，请转人工"),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.HANDOFF
    assert plan.handoff is True
    assert plan.handoff_reason is HandoffReason.EXPLICIT_REQUEST
    assert plan.steps == []


def test_precondition_gate_handoffs() -> None:
    plan = PolicyEngine().decide(
        _understanding(),
        _request(),
        signals=_signals(precondition_blocked=True),
    )

    assert plan.template is PlanTemplate.HANDOFF
    assert plan.handoff_reason is HandoffReason.PRECONDITION_BLOCKED


def test_clarification_failures_at_two_handoff() -> None:
    engine = PolicyEngine()
    handoff = engine.decide(
        _understanding(),
        _request(),
        signals=_signals(clarification_failures=2),
    )
    assert handoff.template is PlanTemplate.HANDOFF
    assert handoff.handoff_reason is HandoffReason.CLARIFICATION_FAILED

    normal = engine.decide(
        _understanding(),
        _request(),
        signals=_signals(clarification_failures=1),
    )
    assert normal.template is PlanTemplate.CONSULTATION


def test_high_risk_handoffs_only_when_catalog_and_rag_both_unavailable() -> None:
    engine = PolicyEngine()
    understanding = _understanding(aspects=[Aspect.EXISTENCE])
    request = _request("user_gender 存在吗？")

    unavailable = engine.decide(
        understanding,
        request,
        signals=_signals(catalog_available=False, retrieval_available=False),
    )
    assert unavailable.template is PlanTemplate.HANDOFF
    assert unavailable.handoff_reason is HandoffReason.HIGH_RISK_UNAVAILABLE

    catalog_only = engine.decide(
        understanding,
        request,
        signals=_signals(catalog_available=True, retrieval_available=False),
    )
    assert catalog_only.template is PlanTemplate.EXISTENCE

    medium = engine.decide(
        _understanding(),
        _request(),
        signals=_signals(catalog_available=False, retrieval_available=False),
    )
    assert medium.template is PlanTemplate.CONSULTATION


def test_filter_reasons_are_traceable() -> None:
    engine = PolicyEngine()

    sop = engine.decide(
        _understanding(
            task_intent=TaskIntent.KNOWLEDGE_QA,
            aspects=[Aspect.DEFINITION],
            sop_scenario=SopScenario.REGISTER_FEATURE,
            resolved_query="",
        ),
        _request("怎么注册特征？"),
        signals=_signals(),
    )
    assert sop.template is PlanTemplate.SOP
    assert sop.aspects == []
    assert sop.filtered_aspects[0].reason is FilterReason.NOT_ALLOWED_FOR_TEMPLATE

    restricted = engine.decide(
        _understanding(),
        _request(
            principal=_principal(allowed_source_types=[SourceType.PLATFORM_API])
        ),
        signals=_signals(),
    )
    assert restricted.template is PlanTemplate.DECLINE
    assert restricted.deny_reason is DenyReason.PERMISSION_DENIED
    assert restricted.filtered_aspects[0].reason is FilterReason.SCOPE_RESTRICTED

    low_confidence = engine.decide(
        _understanding(confidence=0.2),
        _request(),
        signals=_signals(),
    )
    assert low_confidence.template is PlanTemplate.CONSULTATION
    assert low_confidence.aspects == []
    assert low_confidence.filtered_aspects[0].reason is FilterReason.LOW_CONFIDENCE

    existence = engine.decide(
        _understanding(aspects=[Aspect.EXISTENCE], confidence=0.2),
        _request("user_gender 存在吗？"),
        signals=_signals(),
    )
    assert existence.aspects == [Aspect.EXISTENCE]


def test_clarification_questions_are_fixed_server_values() -> None:
    engine = PolicyEngine()

    multiple = engine.decide(
        _understanding(
            needs_clarification=True,
            clarification_reason=ClarificationReason.MULTIPLE_NAMES,
        ),
        _request(),
        signals=_signals(),
    )
    assert multiple.template is PlanTemplate.CLARIFY
    assert multiple.clarification_question is ClarificationQuestion.MULTIPLE_NAMES

    ambiguous = engine.decide(
        _understanding(
            needs_clarification=True,
            clarification_reason=ClarificationReason.AMBIGUOUS_REF,
        ),
        _request(),
        signals=_signals(),
    )
    assert ambiguous.clarification_question is ClarificationQuestion.AMBIGUOUS_REFERENCE

    missing = engine.decide(
        _understanding(feature_mentions=[]),
        _request("这个的定义是什么？"),
        signals=_signals(),
    )
    assert missing.template is PlanTemplate.CLARIFY
    assert missing.clarification_question is ClarificationQuestion.MISSING_SUBJECT


def test_multiple_feature_mentions_clarify_without_model_text() -> None:
    plan = PolicyEngine().decide(
        _understanding(
            feature_mentions=[
                {"text": "user_gender", "resolved_name": "user_gender"},
                {"text": "user_age", "resolved_name": "user_age"},
            ]
        ),
        _request("user_gender 和 user_age 的定义"),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.CLARIFY
    assert plan.clarification_question is ClarificationQuestion.MULTIPLE_NAMES


def test_feature_selection_drives_catalog_and_query() -> None:
    selection = FeatureSelection(
        feature_key="selected_feature",
        status="ACTIVE",
        source_turn_id="turn_0",
        selection_ref="sel_1",
    )
    plan = PolicyEngine().decide(
        _understanding(resolved_query="它的定义是什么"),
        _request("它的定义是什么？", feature_selection=selection),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.CONSULTATION
    assert plan.steps[0].tool == "catalog"
    assert plan.steps[0].inputs.feature_ref == "selected_feature"
    assert "selected_feature" in plan.steps[1].inputs.query


def test_sop_source_must_be_allowed_by_principal() -> None:
    plan = PolicyEngine().decide(
        _understanding(
            task_intent=TaskIntent.KNOWLEDGE_QA,
            aspects=[],
            feature_mentions=[],
            sop_scenario=SopScenario.REGISTER_FEATURE,
            resolved_query="",
        ),
        _request(
            "怎么注册特征？",
            principal=_principal(allowed_source_types=[SourceType.FEISHU_DOC]),
        ),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.DECLINE
    assert plan.deny_reason is DenyReason.PERMISSION_DENIED


def test_consultation_requires_document_source_when_only_sop_allowed() -> None:
    plan = PolicyEngine().decide(
        _understanding(),
        _request(
            principal=_principal(allowed_source_types=[SourceType.SOP]),
        ),
        signals=_signals(),
    )

    assert plan.template is PlanTemplate.DECLINE
    assert plan.deny_reason is DenyReason.PERMISSION_DENIED


def test_resolve_knowledge_scope_dedupes_and_keeps_as_of() -> None:
    as_of = datetime(2026, 12, 1, 8, 0)
    principal = _principal(
        allowed_source_types=[
            SourceType.SOP,
            SourceType.FEISHU_DOC,
            SourceType.SOP,
        ],
        scope=PrincipalScope(
            feature_domains=["user"],
            resource_ids=["res_1"],
            as_of=as_of,
        ),
    )
    scope = resolve_knowledge_scope(principal)

    assert scope.source_types == (SourceType.SOP, SourceType.FEISHU_DOC)
    assert scope.resource_ids == ("res_1",)
    assert scope.feature_domains == ("user",)
    assert scope.as_of == as_of
    assert scope.is_empty is False

    empty = resolve_knowledge_scope(
        PrincipalContext(principal_id="u1", principal_type="user")
    )
    assert empty.is_empty is True


def test_plans_roundtrip_through_contract_validation() -> None:
    engine = PolicyEngine()
    cases = [
        (_understanding(), _signals()),
        (
            _understanding(aspects=[Aspect.EXISTENCE]),
            _signals(),
        ),
        (
            _understanding(
                task_intent=TaskIntent.KNOWLEDGE_QA,
                aspects=[],
                sop_scenario=SopScenario.REGISTER_FEATURE,
                resolved_query="",
            ),
            _signals(),
        ),
        (_understanding(task_intent=TaskIntent.SMALLTALK, aspects=[]), _signals()),
        (_understanding(out_of_scope=True), _signals()),
        (
            _understanding(),
            _signals(precondition_blocked=True),
        ),
    ]
    for understanding, signals in cases:
        plan = engine.decide(understanding, _request(), signals=signals)
        assert (
            execute_plan_type(plan.model_dump(mode="json")) is not None
        )


def execute_plan_type(payload: dict) -> str:
    """用契约重新校验一次，确认策略层没有绕过 model_validator。"""

    from ai_service.contracts.plan import ExecutionPlan

    return ExecutionPlan.model_validate(payload).template.value
