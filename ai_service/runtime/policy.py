"""确定性策略层：理解结果 → workflow / aspects / 澄清 / 风险 / handoff。

纯函数式，不发起网络或数据库调用。输入支持 ``ConversationUnderstanding``
（卡 E 接线用）与既有 ``IntentResult``（当前规则输出，便于离线验证）。
本卡不改变路由：``driver`` 仍用规则分类器选择 workflow，只把 ``handoff``
作为一等命令接入。

规则全部写死：

- 枚举与兼容矩阵非法 → ``deny_reason``，不静默 fallback；
- aspects 按 workflow 白名单过滤，``usage`` 仅在问题含接入语义时保留；
- 缺主体 / 多名称 / 存在性+属性混合 → 固定澄清问题；
- 存在性只保留方面标记，策略层不产出任何存在性事实；
- 域外必须 deny，不得降级为 knowledge_qa。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from ai_service.contracts.agent import (
    Aspect,
    FeatureRoute,
    IntentResult,
    TaskIntent,
)
from ai_service.runtime.intent import validate_compatibility
from ai_service.runtime.understanding import (
    ClarificationReason,
    ConversationUnderstanding,
    SopScenario,
)
from ai_service.runtime.workflows import WorkflowId

# 服务端固定澄清问题；不接受模型自由文本。
CLARIFY_MISSING_SUBJECT = "请提供要查询的特征名或字段名，例如 user_gender。"
CLARIFY_MULTIPLE_NAMES = (
    "一次请只查询一个特征；请提供单个完整字段名，例如 user_gender。"
)
CLARIFY_MIXED_ASPECTS = (
    "一次请只查询一个特征或一个方面；"
    "请拆分存在性与口径、来源等问题后分别提问。"
)

# 服务端固定 handoff 原因；只由确定性规则触发。
HANDOFF_EXPLICIT = "用户显式请求人工介入。"
HANDOFF_UNAVAILABLE = "高风险问题在目录与知识库均不可用时转人工。"
HANDOFF_CLARIFY_FAILED = "连续澄清失败后转人工。"


class RiskTier(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class DenyReason(StrEnum):
    INTENT_UNKNOWN = "INTENT_UNKNOWN"
    INTENT_ROUTE_INCOMPATIBLE = "INTENT_ROUTE_INCOMPATIBLE"
    BUSINESS_QUERY_DISABLED = "BUSINESS_QUERY_DISABLED"
    WORKFLOW_DISABLED = "WORKFLOW_DISABLED"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"


class FilterReason(StrEnum):
    ASPECT_NOT_ALLOWED_FOR_WORKFLOW = "aspect_not_allowed_for_workflow"
    USAGE_WITHOUT_INTEGRATION_CONTEXT = "usage_without_integration_context"
    WORKFLOW_DENIED = "workflow_denied"


@dataclass(frozen=True)
class FilteredAspect:
    aspect: Aspect
    reason: FilterReason


@dataclass(frozen=True)
class PolicyDecision:
    workflow_id: WorkflowId | None
    aspects: list[Aspect]
    needs_clarification: bool
    clarification_question: str | None
    risk_tier: RiskTier
    handoff: bool
    handoff_reason: str | None
    deny_reason: DenyReason | None
    filtered_aspects: list[FilteredAspect]


# 与 workflows._INTENT_TO_WORKFLOW 保持一致；这里复制静态映射，
# 避免策略层依赖运行时 registry 的开关状态。
_TASK_TO_WORKFLOW = {
    TaskIntent.KNOWLEDGE_QA: WorkflowId.KNOWLEDGE_QA,
    TaskIntent.FEATURE_CONSULTATION: WorkflowId.FEATURE_CONSULTATION,
    TaskIntent.FEATURE_REQUIREMENT: WorkflowId.FEATURE_REQUIREMENT,
    TaskIntent.SMALLTALK: WorkflowId.SMALLTALK,
    TaskIntent.UNSUPPORTED: WorkflowId.UNSUPPORTED,
    TaskIntent.CLARIFICATION: WorkflowId.UNSUPPORTED,
    TaskIntent.BUSINESS_QUERY: WorkflowId.BUSINESS_QUERY,
}

_WORKFLOW_ASPECTS: dict[WorkflowId, frozenset[Aspect]] = {
    WorkflowId.FEATURE_CONSULTATION: frozenset(
        {
            Aspect.DEFINITION,
            Aspect.UNIT,
            Aspect.SOURCE,
            Aspect.VERSION,
            Aspect.LOOKUP,
            Aspect.USAGE,
            Aspect.LINEAGE,
            Aspect.QUALITY,
            Aspect.EXISTENCE,
        }
    ),
    WorkflowId.FEATURE_REQUIREMENT: frozenset(
        {Aspect.DEFINITION, Aspect.USAGE, Aspect.SOURCE}
    ),
    WorkflowId.KNOWLEDGE_QA: frozenset({Aspect.DEFINITION, Aspect.USAGE}),
    WorkflowId.SMALLTALK: frozenset(),
}

_MEDIUM_RISK_ASPECTS = frozenset(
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
)

# 「接入语义」必须是显式措辞；单独的「使用」会把定义类问题误判为 usage。
_ZH_INTEGRATION_HINTS = (
    "接入",
    "怎么用",
    "怎么使用",
    "用法",
    "调用",
    "使用方式",
    "使用文档",
    "开发文档",
    "接入文档",
    "接口",
    "示例",
    "样例",
)
_EN_INTEGRATION = re.compile(r"\b(?:api|sdk)\b", re.IGNORECASE)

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
    "handoff",
)


class PolicyEngine:
    """确定性策略层；同一输入永远得到同一输出。"""

    def decide(
        self,
        *,
        understanding: ConversationUnderstanding | None = None,
        intent: IntentResult | None = None,
        question: str = "",
        catalog_available: bool = True,
        retrieval_available: bool = True,
        clarification_failures: int = 0,
    ) -> PolicyDecision:
        """返回策略决定。

        ``understanding`` 与 ``intent`` 必须且只能提供一个；同时提供或都不提供
        属于调用方错误，抛 ``ValueError``。``question`` 用于 usage 接入语义与
        显式转人工判定；不参与 workflow 选择。``catalog_available`` /
        ``retrieval_available`` / ``clarification_failures`` 供卡 E 在失败点
        传入运行时信号；当前 driver 只使用显式转人工规则。
        """
        if (understanding is None) == (intent is None):
            raise ValueError("必须且只能提供 understanding 或 intent 之一")
        if intent is not None:
            return self._decide_intent(
                intent,
                question,
                catalog_available=catalog_available,
                retrieval_available=retrieval_available,
                clarification_failures=clarification_failures,
            )
        assert understanding is not None
        return self._decide_understanding(
            understanding,
            question,
            catalog_available=catalog_available,
            retrieval_available=retrieval_available,
            clarification_failures=clarification_failures,
        )

    # ------------------------------------------------------------------ 输入分支

    def _decide_intent(
        self,
        intent: IntentResult,
        question: str,
        *,
        catalog_available: bool,
        retrieval_available: bool,
        clarification_failures: int,
    ) -> PolicyDecision:
        aspects = _unique(intent.aspects)
        risk = _risk_tier(intent.task_intent, aspects, None, intent.feature_route)
        if intent.feature_route is FeatureRoute.OUT_OF_SCOPE:
            return _deny(DenyReason.OUT_OF_SCOPE, aspects, risk)
        error = validate_compatibility(intent)
        if error:
            return _deny(DenyReason(error), aspects, risk)
        workflow = _TASK_TO_WORKFLOW.get(intent.task_intent)
        if workflow is None or workflow in (
            WorkflowId.UNSUPPORTED,
            WorkflowId.BUSINESS_QUERY,
        ):
            reason = (
                DenyReason.BUSINESS_QUERY_DISABLED
                if workflow is WorkflowId.BUSINESS_QUERY
                else DenyReason.WORKFLOW_DISABLED
            )
            return _deny(reason, aspects, risk)

        kept, filtered = _filter_aspects(aspects, workflow, question)
        clarification = _intent_clarification(intent, aspects)
        if clarification is None and _mixed_existence(aspects):
            clarification = CLARIFY_MIXED_ASPECTS
        handoff_reason = _handoff_reason(
            question,
            risk,
            catalog_available=catalog_available,
            retrieval_available=retrieval_available,
            clarification_failures=clarification_failures,
        )
        return PolicyDecision(
            workflow_id=workflow,
            aspects=kept,
            needs_clarification=clarification is not None and handoff_reason is None,
            clarification_question=clarification if handoff_reason is None else None,
            risk_tier=risk,
            handoff=handoff_reason is not None,
            handoff_reason=handoff_reason,
            deny_reason=None,
            filtered_aspects=filtered,
        )

    def _decide_understanding(
        self,
        understanding: ConversationUnderstanding,
        question: str,
        *,
        catalog_available: bool,
        retrieval_available: bool,
        clarification_failures: int,
    ) -> PolicyDecision:
        aspects = _unique(understanding.aspects)
        risk = _risk_tier(
            understanding.task_intent,
            aspects,
            understanding.sop_scenario,
            None,
        )
        if understanding.out_of_scope:
            return _deny(DenyReason.OUT_OF_SCOPE, aspects, risk)
        if understanding.task_intent is TaskIntent.BUSINESS_QUERY:
            return _deny(DenyReason.BUSINESS_QUERY_DISABLED, aspects, risk)
        workflow = _TASK_TO_WORKFLOW.get(understanding.task_intent)
        if workflow is None or workflow in (
            WorkflowId.UNSUPPORTED,
            WorkflowId.BUSINESS_QUERY,
        ):
            return _deny(DenyReason.WORKFLOW_DISABLED, aspects, risk)

        kept, filtered = _filter_aspects(aspects, workflow, question)
        clarification = _understanding_clarification(understanding, aspects)
        handoff_reason = _handoff_reason(
            question,
            risk,
            catalog_available=catalog_available,
            retrieval_available=retrieval_available,
            clarification_failures=clarification_failures,
        )
        return PolicyDecision(
            workflow_id=workflow,
            aspects=kept,
            needs_clarification=clarification is not None and handoff_reason is None,
            clarification_question=clarification if handoff_reason is None else None,
            risk_tier=risk,
            handoff=handoff_reason is not None,
            handoff_reason=handoff_reason,
            deny_reason=None,
            filtered_aspects=filtered,
        )


# ---------------------------------------------------------------------- 规则


def _unique(aspects: list[Aspect]) -> list[Aspect]:
    seen: set[Aspect] = set()
    ordered: list[Aspect] = []
    for aspect in aspects:
        if aspect not in seen:
            seen.add(aspect)
            ordered.append(aspect)
    return ordered


def _risk_tier(
    task: TaskIntent,
    aspects: list[Aspect],
    scenario: SopScenario | None,
    route: FeatureRoute | None,
) -> RiskTier:
    if task in (
        TaskIntent.SMALLTALK,
        TaskIntent.UNSUPPORTED,
        TaskIntent.BUSINESS_QUERY,
    ):
        return RiskTier.LOW
    if (
        Aspect.EXISTENCE in aspects
        or scenario is SopScenario.REQUEST_PERMISSION
        or route is FeatureRoute.UNSURE
    ):
        return RiskTier.HIGH
    if any(aspect in _MEDIUM_RISK_ASPECTS for aspect in aspects):
        return RiskTier.MEDIUM
    return RiskTier.LOW


def _filter_aspects(
    aspects: list[Aspect],
    workflow: WorkflowId,
    question: str,
) -> tuple[list[Aspect], list[FilteredAspect]]:
    allowed = _WORKFLOW_ASPECTS.get(workflow, frozenset())
    kept: list[Aspect] = []
    filtered: list[FilteredAspect] = []
    for aspect in aspects:
        if aspect not in allowed:
            filtered.append(
                FilteredAspect(aspect, FilterReason.ASPECT_NOT_ALLOWED_FOR_WORKFLOW)
            )
            continue
        if aspect is Aspect.USAGE and not _has_integration_context(question):
            filtered.append(
                FilteredAspect(
                    aspect, FilterReason.USAGE_WITHOUT_INTEGRATION_CONTEXT
                )
            )
            continue
        kept.append(aspect)
    return kept, filtered


def _has_integration_context(question: str) -> bool:
    if any(hint in question for hint in _ZH_INTEGRATION_HINTS):
        return True
    return bool(_EN_INTEGRATION.search(question))


def _mixed_existence(aspects: list[Aspect]) -> bool:
    return Aspect.EXISTENCE in aspects and len(aspects) > 1


def _intent_clarification(
    intent: IntentResult,
    aspects: list[Aspect],
) -> str | None:
    if intent.needs_clarification:
        signals = set(intent.signals)
        if "multiple_names" in signals:
            return CLARIFY_MULTIPLE_NAMES
        if "existence_with_other_aspects" in signals:
            return CLARIFY_MIXED_ASPECTS
        return CLARIFY_MISSING_SUBJECT
    if _mixed_existence(aspects):
        return CLARIFY_MIXED_ASPECTS
    return None


def _understanding_clarification(
    understanding: ConversationUnderstanding,
    aspects: list[Aspect],
) -> str | None:
    reason = understanding.clarification_reason
    if reason is ClarificationReason.MULTIPLE_NAMES:
        return CLARIFY_MULTIPLE_NAMES
    if reason is ClarificationReason.MIXED_ASPECTS:
        return CLARIFY_MIXED_ASPECTS
    if reason is not None:
        return CLARIFY_MISSING_SUBJECT
    if len(understanding.feature_mentions) > 1:
        return CLARIFY_MULTIPLE_NAMES
    if _mixed_existence(aspects):
        return CLARIFY_MIXED_ASPECTS
    if understanding.needs_clarification:
        return CLARIFY_MISSING_SUBJECT
    if (
        understanding.task_intent
        in (TaskIntent.FEATURE_CONSULTATION, TaskIntent.FEATURE_REQUIREMENT)
        and aspects
        and not understanding.feature_mentions
    ):
        return CLARIFY_MISSING_SUBJECT
    return None


def _handoff_reason(
    question: str,
    risk: RiskTier,
    *,
    catalog_available: bool,
    retrieval_available: bool,
    clarification_failures: int,
) -> str | None:
    lowered = question.lower()
    if any(hint in lowered for hint in _EXPLICIT_HANDOFF_HINTS):
        return HANDOFF_EXPLICIT
    if risk is RiskTier.HIGH and not catalog_available and not retrieval_available:
        return HANDOFF_UNAVAILABLE
    if clarification_failures >= 2:
        return HANDOFF_CLARIFY_FAILED
    return None


def _deny(
    reason: DenyReason,
    aspects: list[Aspect],
    risk: RiskTier,
) -> PolicyDecision:
    return PolicyDecision(
        workflow_id=None,
        aspects=[],
        needs_clarification=False,
        clarification_question=None,
        risk_tier=risk,
        handoff=False,
        handoff_reason=None,
        deny_reason=reason,
        filtered_aspects=[
            FilteredAspect(aspect, FilterReason.WORKFLOW_DENIED) for aspect in aspects
        ],
    )
