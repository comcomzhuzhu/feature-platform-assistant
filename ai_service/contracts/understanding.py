"""Understanding 契约：LLM 唯一产出的结构化理解结果。

设计依据：``docs/agent-runtime-selection.md`` §4.1 / §5。

硬约束：

- 字段全部是服务端枚举或有界自由文本，模型不产工具、URL、SQL、权限码、
  workflow 名，也不得输出任何「存在/不存在」结论；
- ``resolved_query`` 只用于检索，不覆盖原始 question 与输入快照；
- ``provenance`` 固定为 ``llm``，不存在规则来源。
"""

import re
from enum import StrEnum
from typing import Literal

from pydantic import Field, ValidationInfo, field_validator, model_validator

from ai_service.contracts.common import ContractModel


class TaskIntent(StrEnum):
    FEATURE_CONSULTATION = "feature_consultation"
    FEATURE_REQUIREMENT = "feature_requirement"
    KNOWLEDGE_QA = "knowledge_qa"
    BUSINESS_QUERY = "business_query"
    SMALLTALK = "smalltalk"
    CLARIFICATION = "clarification"
    UNSUPPORTED = "unsupported"


class Aspect(StrEnum):
    DEFINITION = "definition"
    UNIT = "unit"
    SOURCE = "source"
    VERSION = "version"
    LOOKUP = "lookup"
    USAGE = "usage"
    LINEAGE = "lineage"
    QUALITY = "quality"
    EXISTENCE = "existence"


class MentionSource(StrEnum):
    CURRENT = "current"
    HISTORY = "history"


class SopScenario(StrEnum):
    REGISTER_FEATURE = "register_feature"
    CHANGE_DEFINITION = "change_definition"
    REQUEST_PERMISSION = "request_permission"
    ONCALL = "oncall"
    OTHER = "other"


class ClarificationReason(StrEnum):
    MISSING_SUBJECT = "missing_subject"
    MULTIPLE_NAMES = "multiple_names"
    MIXED_ASPECTS = "mixed_aspects"
    AMBIGUOUS_REF = "ambiguous_ref"
    OTHER = "other"


# 自由文本禁止项：命中即视为非法理解结果，不重试、不进入策略层。
_FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("URL", re.compile(r"https?://|www\.", re.IGNORECASE)),
    (
        "SQL",
        re.compile(
            r"\b(?:select|insert|update|delete|drop|alter|truncate)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "TOOL",
        re.compile(
            r"\b(?:catalog|rag|sop|query_feature|search_knowledge)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "WORKFLOW",
        re.compile(
            r"\b(?:knowledge_answer|feature_answer|feature_consultation|"
            r"feature_requirement|definition_lookup)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "PERMISSION",
        re.compile(
            r"\b[a-z][a-z0-9_]*:[a-z][a-z0-9_:]*\b|permission|权限码",
            re.IGNORECASE,
        ),
    ),
    (
        "EXISTENCE",
        re.compile(
            r"不存在|未被收录|未被登记|未收录|未登记|查无|已存在|已收录|"
            r"已登记|存在于"
        ),
    ),
)


def _reject_forbidden_content(value: str | None, field_name: str) -> str | None:
    """自由文本字段不得夹带控制面或存在性结论。"""

    if value is None:
        return None
    for kind, pattern in _FORBIDDEN_PATTERNS:
        if pattern.search(value):
            raise ValueError(f"FORBIDDEN_CONTENT:{kind}:{field_name}")
    return value


class FeatureMention(ContractModel):
    """一次特征提及；模型可给候选名称，但不得给存在性结论。"""

    text: str = Field(min_length=1, max_length=256)
    resolved_name: str | None = Field(default=None, max_length=256)
    source: MentionSource = MentionSource.CURRENT

    @field_validator("text", "resolved_name")
    @classmethod
    def _check_free_text(cls, value: str | None, info: ValidationInfo) -> str | None:
        return _reject_forbidden_content(value, info.field_name)


class Understanding(ContractModel):
    """一次 LLM 结构化理解的完整输出；不做多轮、不做工具循环。"""

    task_intent: TaskIntent
    aspects: list[Aspect] = Field(default_factory=list, max_length=9)
    feature_mentions: list[FeatureMention] = Field(default_factory=list, max_length=10)
    resolved_query: str = Field(default="", max_length=2000)
    sop_scenario: SopScenario | None = None
    multi_intent: bool = False
    out_of_scope: bool = False
    needs_clarification: bool = False
    clarification_reason: ClarificationReason | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    provenance: Literal["llm"] = "llm"

    @field_validator("resolved_query")
    @classmethod
    def _check_resolved_query(cls, value: str) -> str:
        checked = _reject_forbidden_content(value, "resolved_query")
        return checked or ""

    @field_validator("aspects")
    @classmethod
    def _check_aspects_unique(cls, value: list[Aspect]) -> list[Aspect]:
        if len(set(value)) != len(value):
            raise ValueError("aspects 不得重复")
        return value

    @model_validator(mode="after")
    def _check_clarification_flag(self) -> "Understanding":
        if self.needs_clarification != (self.clarification_reason is not None):
            raise ValueError("needs_clarification 与 clarification_reason 必须同时出现")
        return self
