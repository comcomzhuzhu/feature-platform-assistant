"""ExecutionPlan 契约：确定性策略层的唯一产物。

设计依据：``docs/agent-runtime-selection.md`` §4.2 / §6 / §7。

- 模板由策略层选择，模型不产出步骤、顺序或工具；
- 步骤最多 2 步，工具封闭为 ``catalog`` / ``rag``；
- SOP 不是独立检索系统：用 ``rag`` 步骤并限定 ``source_types=[SOP]`` 表达；
- ``filtered_aspects`` / ``deny_reason`` / ``handoff_reason`` 必须可追溯；
- 澄清问题只能取服务端固定集合。
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, model_validator

from ai_service.contracts.common import ContractModel
from ai_service.contracts.evidence import SourceType
from ai_service.contracts.understanding import Aspect


class PlanTemplate(StrEnum):
    EXISTENCE = "EXISTENCE"
    CONSULTATION = "CONSULTATION"
    SOP = "SOP"
    CLARIFY = "CLARIFY"
    DECLINE = "DECLINE"
    HANDOFF = "HANDOFF"
    SMALLTALK = "SMALLTALK"


class RiskTier(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class DenyReason(StrEnum):
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    UNSUPPORTED = "UNSUPPORTED"
    BUSINESS_QUERY_DISABLED = "BUSINESS_QUERY_DISABLED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    SCOPE_EMPTY = "SCOPE_EMPTY"


class FilterReason(StrEnum):
    NOT_ALLOWED_FOR_TEMPLATE = "not_allowed_for_template"
    SCOPE_RESTRICTED = "scope_restricted"
    LOW_CONFIDENCE = "low_confidence"


class HandoffReason(StrEnum):
    EXPLICIT_REQUEST = "EXPLICIT_REQUEST"
    HIGH_RISK_UNAVAILABLE = "HIGH_RISK_UNAVAILABLE"
    CLARIFICATION_FAILED = "CLARIFICATION_FAILED"
    PRECONDITION_BLOCKED = "PRECONDITION_BLOCKED"


class ClarificationQuestion(StrEnum):
    """服务端固定澄清问题；策略层不得使用模型自由文本。"""

    MISSING_SUBJECT = "请提供要查询的特征名或字段名，例如 user_gender。"
    MULTIPLE_NAMES = (
        "一次请只查询一个特征；请提供单个完整字段名，例如 user_gender。"
    )
    MIXED_ASPECTS = (
        "一次请只查询一个特征或一个方面；"
        "请拆分存在性与口径、来源等问题后分别提问。"
    )
    AMBIGUOUS_REFERENCE = "无法确定你指的是哪个特征；请提供完整字段名，例如 user_gender。"


class FilteredAspect(ContractModel):
    aspect: Aspect
    reason: FilterReason


class CatalogStepInput(ContractModel):
    feature_ref: str = Field(min_length=1, max_length=256)


class RagStepInput(ContractModel):
    query: str = Field(min_length=1, max_length=2000)
    source_types: list[SourceType] = Field(min_length=1, max_length=5)
    top_k: int = Field(default=5, ge=1, le=20)


class CatalogStep(ContractModel):
    tool: Literal["catalog"] = "catalog"
    inputs: CatalogStepInput


class RagStep(ContractModel):
    tool: Literal["rag"] = "rag"
    inputs: RagStepInput


# 工具白名单由判别式封闭：任何 ``sop`` / ``query_feature`` / ``search_knowledge``
# 都会在反序列化阶段失败，模型无法决定工具。
PlanStep = Annotated[CatalogStep | RagStep, Field(discriminator="tool")]


class ExecutionPlan(ContractModel):
    """一次执行的确定性计划；模板与步骤的合法组合在契约层封闭。"""

    template: PlanTemplate
    steps: list[PlanStep] = Field(default_factory=list, max_length=2)
    risk_tier: RiskTier
    aspects: list[Aspect] = Field(default_factory=list, max_length=9)
    filtered_aspects: list[FilteredAspect] = Field(default_factory=list, max_length=9)
    clarification_question: ClarificationQuestion | None = None
    deny_reason: DenyReason | None = None
    handoff: bool = False
    handoff_reason: HandoffReason | None = None

    @model_validator(mode="after")
    def _check_template_steps(self) -> "ExecutionPlan":
        tools = [step.tool for step in self.steps]
        if self.template is PlanTemplate.EXISTENCE:
            if tools != ["catalog"]:
                raise ValueError("EXISTENCE 模板必须且只能包含一个 catalog 步骤")
            if self.risk_tier is not RiskTier.HIGH:
                raise ValueError("EXISTENCE 模板的 risk_tier 必须是 high")
        elif self.template is PlanTemplate.CONSULTATION:
            if tools not in (["rag"], ["catalog", "rag"]):
                raise ValueError("CONSULTATION 模板只允许 [rag] 或 [catalog, rag]")
        elif self.template is PlanTemplate.SOP:
            if tools != ["rag"]:
                raise ValueError("SOP 模板必须且只能包含一个 rag 步骤")
            step = self.steps[0]
            if not isinstance(step, RagStep):
                raise ValueError("SOP 模板必须使用 rag 步骤")
            if step.inputs.source_types != [SourceType.SOP]:
                raise ValueError("SOP 模板的 rag 步骤只能检索 SOP 来源")
        elif self.steps:
            raise ValueError(f"{self.template.value} 模板不得包含工具步骤")
        return self

    @model_validator(mode="after")
    def _check_traceability(self) -> "ExecutionPlan":
        if len(set(self.aspects)) != len(self.aspects):
            raise ValueError("aspects 不得重复")
        filtered = [item.aspect for item in self.filtered_aspects]
        if len(set(filtered)) != len(filtered):
            raise ValueError("filtered_aspects 不得重复")
        if set(filtered) & set(self.aspects):
            raise ValueError("filtered_aspects 不得与 aspects 重叠")
        return self

    @model_validator(mode="after")
    def _check_decision_channels(self) -> "ExecutionPlan":
        is_clarify = self.template is PlanTemplate.CLARIFY
        if is_clarify != (self.clarification_question is not None):
            raise ValueError("澄清问题只允许且必须出现在 CLARIFY 模板")
        is_decline = self.template is PlanTemplate.DECLINE
        if is_decline != (self.deny_reason is not None):
            raise ValueError("deny_reason 只允许且必须出现在 DECLINE 模板")
        is_handoff = self.template is PlanTemplate.HANDOFF
        if self.handoff is not is_handoff:
            raise ValueError("handoff 标记必须与 HANDOFF 模板一致")
        if is_handoff != (self.handoff_reason is not None):
            raise ValueError("handoff_reason 只允许且必须出现在 HANDOFF 模板")
        return self
