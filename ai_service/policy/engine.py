"""确定性策略层：Understanding → ExecutionPlan。

设计依据：``docs/agent-runtime-selection.md`` §6。

- 纯确定性，不调模型、不做检索；
- principal → 知识范围；范围为空 fail-closed（``SCOPE_EMPTY``）；
- 风险分层、aspects 白名单过滤、固定澄清问题、域外专用通道、前置门控与 handoff；
- 计划模板与步骤由代码生成，模型不能决定步骤、顺序或工具。
"""

from dataclasses import dataclass

from ai_service.contracts.evidence import SourceType
from ai_service.contracts.plan import (
    CatalogStep,
    CatalogStepInput,
    ClarificationQuestion,
    DenyReason,
    ExecutionPlan,
    FilteredAspect,
    FilterReason,
    HandoffReason,
    PlanTemplate,
    RagStep,
    RagStepInput,
    RiskTier,
)
from ai_service.contracts.request import Request
from ai_service.contracts.understanding import (
    Aspect,
    ClarificationReason,
    SopScenario,
    TaskIntent,
    Understanding,
)
from ai_service.policy.scope import (
    KnowledgeScope,
    resolve_knowledge_scope,
)
from ai_service.policy.sop import SOP_QUERY_BY_SCENARIO

MIN_CONFIDENCE = 0.35
DEFAULT_TOP_K = 5
MAX_FEATURE_REF_LENGTH = 256
MAX_QUERY_LENGTH = 2000

_CONSULTATION_SOURCE_TYPES: tuple[SourceType, ...] = (
    SourceType.FEISHU_DOC,
    SourceType.TICKET,
    SourceType.CODE,
    SourceType.SQL,
    SourceType.MANUAL,
)

_SOP_SOURCE_TYPES: tuple[SourceType, ...] = (SourceType.SOP,)

_KNOWLEDGE_TASKS = frozenset(
    {
        TaskIntent.FEATURE_CONSULTATION,
        TaskIntent.FEATURE_REQUIREMENT,
        TaskIntent.KNOWLEDGE_QA,
    }
)

_ALLOWED_ASPECTS: dict[PlanTemplate, frozenset[Aspect]] = {
    PlanTemplate.EXISTENCE: frozenset({Aspect.EXISTENCE}),
    PlanTemplate.CONSULTATION: frozenset(
        {
            Aspect.DEFINITION,
            Aspect.UNIT,
            Aspect.SOURCE,
            Aspect.VERSION,
            Aspect.LOOKUP,
            Aspect.USAGE,
            Aspect.LINEAGE,
            Aspect.QUALITY,
        }
    ),
    PlanTemplate.SOP: frozenset(),
    PlanTemplate.CLARIFY: frozenset(),
    PlanTemplate.DECLINE: frozenset(),
    PlanTemplate.HANDOFF: frozenset(),
    PlanTemplate.SMALLTALK: frozenset(),
}

_CLARIFICATION_BY_REASON: dict[ClarificationReason, ClarificationQuestion] = {
    ClarificationReason.MISSING_SUBJECT: ClarificationQuestion.MISSING_SUBJECT,
    ClarificationReason.MULTIPLE_NAMES: ClarificationQuestion.MULTIPLE_NAMES,
    ClarificationReason.MIXED_ASPECTS: ClarificationQuestion.MIXED_ASPECTS,
    ClarificationReason.AMBIGUOUS_REF: ClarificationQuestion.AMBIGUOUS_REFERENCE,
    ClarificationReason.OTHER: ClarificationQuestion.MISSING_SUBJECT,
}

_EXPLICIT_HANDOFF_HINTS = (
    "转人工",
    "转接人工",
    "人工客服",
    "真人客服",
    "找人工",
    "要人工",
    "叫人工",
    "人工介入",
    "human agent",
    "human handoff",
)


@dataclass(frozen=True)
class PolicySignals:
    """策略层的确定性上下文信号；由调用方按配置/会话状态传入。"""

    catalog_available: bool = False
    retrieval_available: bool = False
    clarification_failures: int = 0
    precondition_blocked: bool = False


class PolicyEngine:
    """同一 Understanding + Request + Signals 永远得到同一 ExecutionPlan。"""

    def decide(
        self,
        understanding: Understanding,
        request: Request,
        *,
        signals: PolicySignals | None = None,
    ) -> ExecutionPlan:
        """把成功理解结果转换为可执行计划；不处理理解层降级。"""

        signals = signals or PolicySignals()
        scope = resolve_knowledge_scope(request.principal)
        aspects = understanding.aspects
        risk = _risk_tier(understanding)

        if _explicit_handoff(request.question):
            return _handoff(HandoffReason.EXPLICIT_REQUEST, risk, aspects)
        # 门控优先于 out_of_scope / 澄清 / SOP：命中即 HANDOFF，不返回手册。
        if signals.precondition_blocked:
            return _handoff(HandoffReason.PRECONDITION_BLOCKED, risk, aspects)

        if understanding.out_of_scope:
            return _decline(DenyReason.OUT_OF_SCOPE, risk, aspects)
        if understanding.task_intent is TaskIntent.UNSUPPORTED:
            return _decline(DenyReason.UNSUPPORTED, risk, aspects)
        if understanding.task_intent is TaskIntent.BUSINESS_QUERY:
            return _decline(DenyReason.BUSINESS_QUERY_DISABLED, risk, aspects)
        if understanding.task_intent is TaskIntent.SMALLTALK:
            return _smalltalk(risk, aspects)

        if signals.clarification_failures >= 2:
            return _handoff(HandoffReason.CLARIFICATION_FAILED, risk, aspects)
        if understanding.task_intent in _KNOWLEDGE_TASKS and scope.is_empty:
            return _decline(
                DenyReason.SCOPE_EMPTY,
                risk,
                aspects,
                filter_reason=FilterReason.SCOPE_RESTRICTED,
            )

        feature_ref = _feature_ref(understanding, request)
        clarification = _clarification_question(understanding, feature_ref)
        if clarification is not None:
            return _clarify(clarification, risk, aspects)

        template = _template(understanding)
        if template is PlanTemplate.SOP:
            # SOP 不使用 aspects；不按目录来源做权限过滤，避免误判为目录权限不足。
            kept, filtered = [], _filtered_all(aspects)
        else:
            kept, filtered = _filter_aspects(
                aspects,
                template,
                confidence=understanding.confidence,
                scope=scope,
            )
        if aspects and not kept and all(
            item.reason is FilterReason.SCOPE_RESTRICTED for item in filtered
        ):
            return _decline(
                DenyReason.PERMISSION_DENIED,
                risk,
                aspects,
                filtered=filtered,
            )

        rag_sources: tuple[SourceType, ...] = ()
        if template is PlanTemplate.EXISTENCE and not _catalog_allowed(scope):
            return _decline(
                DenyReason.PERMISSION_DENIED,
                risk,
                aspects,
                filtered=filtered,
            )
        if template is PlanTemplate.SOP:
            rag_sources = _sop_source_types(scope)
            if not rag_sources:
                return _decline(
                    DenyReason.PERMISSION_DENIED,
                    risk,
                    aspects,
                    filtered=filtered,
                )
        if template is PlanTemplate.CONSULTATION:
            rag_sources = _consultation_source_types(scope)
            if not rag_sources:
                return _decline(
                    DenyReason.PERMISSION_DENIED,
                    risk,
                    aspects,
                    filtered=filtered,
                )

        if (
            template is not PlanTemplate.SOP
            and risk is RiskTier.HIGH
            and not signals.catalog_available
            and not signals.retrieval_available
        ):
            # SOP 是本地受控手册，不依赖目录/RAG 可用性，不因高风险转人工。
            return _handoff(HandoffReason.HIGH_RISK_UNAVAILABLE, risk, aspects)

        if template is PlanTemplate.EXISTENCE:
            if feature_ref is None:
                return _clarify(
                    ClarificationQuestion.MISSING_SUBJECT, risk, aspects
                )
            return ExecutionPlan(
                template=PlanTemplate.EXISTENCE,
                steps=[
                    CatalogStep(inputs=CatalogStepInput(feature_ref=feature_ref))
                ],
                risk_tier=RiskTier.HIGH,
                aspects=kept,
                filtered_aspects=filtered,
            )

        if template is PlanTemplate.SOP:
            scenario = understanding.sop_scenario or SopScenario.OTHER
            return ExecutionPlan(
                template=PlanTemplate.SOP,
                steps=[
                    RagStep(
                        inputs=RagStepInput(
                            query=SOP_QUERY_BY_SCENARIO[scenario],
                            source_types=[SourceType.SOP],
                            top_k=DEFAULT_TOP_K,
                        )
                    )
                ],
                risk_tier=risk,
                aspects=kept,
                filtered_aspects=filtered,
            )

        return _consultation(
            understanding,
            request,
            feature_ref=feature_ref,
            risk=risk,
            aspects=kept,
            filtered=filtered,
            scope=scope,
            rag_sources=rag_sources,
            catalog_available=signals.catalog_available,
        )


def _risk_tier(understanding: Understanding) -> RiskTier:
    if understanding.task_intent in (
        TaskIntent.SMALLTALK,
        TaskIntent.UNSUPPORTED,
        TaskIntent.BUSINESS_QUERY,
    ):
        return RiskTier.LOW
    if (
        Aspect.EXISTENCE in understanding.aspects
        or understanding.sop_scenario is SopScenario.REQUEST_PERMISSION
    ):
        return RiskTier.HIGH
    if (
        understanding.task_intent
        in (
            TaskIntent.FEATURE_CONSULTATION,
            TaskIntent.FEATURE_REQUIREMENT,
            TaskIntent.KNOWLEDGE_QA,
        )
        or understanding.sop_scenario is not None
        or understanding.aspects
    ):
        return RiskTier.MEDIUM
    return RiskTier.LOW


def _template(understanding: Understanding) -> PlanTemplate:
    # 注册/新增特征等流程咨询优先返回手册，不先查目录。
    if understanding.sop_scenario is not None:
        return PlanTemplate.SOP
    if Aspect.EXISTENCE in understanding.aspects:
        return PlanTemplate.EXISTENCE
    return PlanTemplate.CONSULTATION


def _feature_ref(understanding: Understanding, request: Request) -> str | None:
    if request.feature_selection is not None:
        value = request.feature_selection.feature_key.strip()
        if value and len(value) <= MAX_FEATURE_REF_LENGTH:
            return value
    for mention in understanding.feature_mentions:
        value = (mention.resolved_name or mention.text).strip()
        if value and len(value) <= MAX_FEATURE_REF_LENGTH:
            return value
    return None


def _clarification_question(
    understanding: Understanding,
    feature_ref: str | None,
) -> ClarificationQuestion | None:
    # 流程咨询直接返回手册，不因特征名/多意图先澄清。
    if understanding.sop_scenario is not None:
        return None
    reason = understanding.clarification_reason
    if reason is not None:
        return _CLARIFICATION_BY_REASON[reason]
    if len(understanding.feature_mentions) > 1:
        return ClarificationQuestion.MULTIPLE_NAMES
    if Aspect.EXISTENCE in understanding.aspects and len(understanding.aspects) > 1:
        return ClarificationQuestion.MIXED_ASPECTS
    if (
        understanding.sop_scenario is None
        and understanding.task_intent
        in (TaskIntent.FEATURE_CONSULTATION, TaskIntent.FEATURE_REQUIREMENT)
        and understanding.aspects
        and feature_ref is None
    ):
        return ClarificationQuestion.MISSING_SUBJECT
    if Aspect.EXISTENCE in understanding.aspects and feature_ref is None:
        return ClarificationQuestion.MISSING_SUBJECT
    if understanding.task_intent is TaskIntent.CLARIFICATION:
        return ClarificationQuestion.MISSING_SUBJECT
    return None


def _source_allowed(aspect: Aspect, scope: KnowledgeScope) -> bool:
    if not scope.source_types:
        return True
    if aspect is Aspect.EXISTENCE:
        return SourceType.PLATFORM_API in scope.source_types
    return any(item is not SourceType.PLATFORM_API for item in scope.source_types)


def _filter_aspects(
    aspects: list[Aspect],
    template: PlanTemplate,
    *,
    confidence: float,
    scope: KnowledgeScope,
) -> tuple[list[Aspect], list[FilteredAspect]]:
    allowed = _ALLOWED_ASPECTS[template]
    kept: list[Aspect] = []
    filtered: list[FilteredAspect] = []
    for aspect in aspects:
        if not _source_allowed(aspect, scope):
            filtered.append(
                FilteredAspect(aspect=aspect, reason=FilterReason.SCOPE_RESTRICTED)
            )
        elif aspect not in allowed:
            filtered.append(
                FilteredAspect(
                    aspect=aspect,
                    reason=FilterReason.NOT_ALLOWED_FOR_TEMPLATE,
                )
            )
        elif confidence < MIN_CONFIDENCE and aspect is not Aspect.EXISTENCE:
            filtered.append(
                FilteredAspect(aspect=aspect, reason=FilterReason.LOW_CONFIDENCE)
            )
        else:
            kept.append(aspect)
    return kept, filtered


def _catalog_allowed(scope: KnowledgeScope) -> bool:
    return not scope.source_types or SourceType.PLATFORM_API in scope.source_types


def _consultation_source_types(scope: KnowledgeScope) -> tuple[SourceType, ...]:
    """咨询只检索文档类来源；SOP 文档只经由 SOP 模板召回。"""

    if not scope.source_types:
        return _CONSULTATION_SOURCE_TYPES
    return tuple(
        item for item in scope.source_types if item in _CONSULTATION_SOURCE_TYPES
    )


def _sop_source_types(scope: KnowledgeScope) -> tuple[SourceType, ...]:
    """SOP 仍受 principal 来源范围约束；Session 默认来源已包含 SOP。"""

    if not scope.source_types:
        return _SOP_SOURCE_TYPES
    return tuple(item for item in scope.source_types if item is SourceType.SOP)


def _retrieval_query(
    understanding: Understanding,
    request: Request,
    feature_ref: str | None,
) -> str:
    query = (understanding.resolved_query or request.question).strip()
    if feature_ref and feature_ref not in query:
        query = f"{feature_ref} {query}".strip()
    return query[:MAX_QUERY_LENGTH]


def _consultation(
    understanding: Understanding,
    request: Request,
    *,
    feature_ref: str | None,
    risk: RiskTier,
    aspects: list[Aspect],
    filtered: list[FilteredAspect],
    scope: KnowledgeScope,
    rag_sources: tuple[SourceType, ...],
    catalog_available: bool,
) -> ExecutionPlan:
    steps: list[CatalogStep | RagStep] = []
    if catalog_available and feature_ref is not None and _catalog_allowed(scope):
        steps.append(CatalogStep(inputs=CatalogStepInput(feature_ref=feature_ref)))
    steps.append(
        RagStep(
            inputs=RagStepInput(
                query=_retrieval_query(understanding, request, feature_ref),
                source_types=list(rag_sources),
                top_k=DEFAULT_TOP_K,
            )
        )
    )
    return ExecutionPlan(
        template=PlanTemplate.CONSULTATION,
        steps=steps,
        risk_tier=risk,
        aspects=aspects,
        filtered_aspects=filtered,
    )


def _filtered_all(
    aspects: list[Aspect],
    reason: FilterReason = FilterReason.NOT_ALLOWED_FOR_TEMPLATE,
) -> list[FilteredAspect]:
    return [
        FilteredAspect(aspect=aspect, reason=reason) for aspect in aspects
    ]


def _decline(
    reason: DenyReason,
    risk: RiskTier,
    aspects: list[Aspect],
    *,
    filter_reason: FilterReason = FilterReason.NOT_ALLOWED_FOR_TEMPLATE,
    filtered: list[FilteredAspect] | None = None,
) -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.DECLINE,
        risk_tier=risk,
        aspects=[],
        filtered_aspects=(
            filtered if filtered is not None else _filtered_all(aspects, filter_reason)
        ),
        deny_reason=reason,
    )


def _handoff(
    reason: HandoffReason,
    risk: RiskTier,
    aspects: list[Aspect],
) -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.HANDOFF,
        risk_tier=risk,
        aspects=[],
        filtered_aspects=_filtered_all(aspects),
        handoff=True,
        handoff_reason=reason,
    )


def _clarify(
    question: ClarificationQuestion,
    risk: RiskTier,
    aspects: list[Aspect],
) -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.CLARIFY,
        risk_tier=risk,
        aspects=[],
        filtered_aspects=_filtered_all(aspects),
        clarification_question=question,
    )


def _smalltalk(risk: RiskTier, aspects: list[Aspect]) -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.SMALLTALK,
        risk_tier=risk,
        aspects=[],
        filtered_aspects=_filtered_all(aspects),
    )


def _explicit_handoff(question: str) -> bool:
    lowered = question.lower()
    return any(hint in lowered for hint in _EXPLICIT_HANDOFF_HINTS)
