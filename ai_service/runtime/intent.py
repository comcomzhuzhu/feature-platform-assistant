"""分层意图分类与兼容矩阵。

MVP 使用规则分类（``provenance="rule"``），不依赖模型 function calling。
不在兼容矩阵内的组合视为结构化输出无效：调用方最多修复一次，仍失败则 DEGRADED。
"""

from __future__ import annotations

import re

from ai_service.contracts.agent import (
    Aspect,
    FeatureRoute,
    IntentResult,
    TaskIntent,
)
from ai_service.feature_identity import normalize_feature_ref
from ai_service.settings import get_ai_settings

# 兼容矩阵：TaskIntent -> 允许的 FeatureRoute 集合（None 表示必须为空）。
_ALLOWED_ROUTES: dict[TaskIntent, frozenset[FeatureRoute | None]] = {
    TaskIntent.FEATURE_CONSULTATION: frozenset(
        {FeatureRoute.EXISTING, FeatureRoute.UNSURE, FeatureRoute.POTENTIAL_GAP}
    ),
    TaskIntent.FEATURE_REQUIREMENT: frozenset(
        {FeatureRoute.POTENTIAL_GAP, FeatureRoute.EXISTING, FeatureRoute.UNSURE}
    ),
    TaskIntent.KNOWLEDGE_QA: frozenset({None}),
    TaskIntent.SMALLTALK: frozenset({None}),
    TaskIntent.UNSUPPORTED: frozenset({None}),
    TaskIntent.CLARIFICATION: frozenset({None}),
    # business_query 在 MVP 不启用；Router 必须把它映射为 unsupported。
    TaskIntent.BUSINESS_QUERY: frozenset({None}),
}

_GREETING = re.compile(r"^(你好|您好|hi|hello|在吗|早上好|下午好|晚上好)[!！。,.，\s]*$", re.I)
_REQUIREMENT_WORDS = ("新增", "加一个", "需要开发", "希望支持", "变更", "扩展", "能不能加", "补充")
_FEATURE_WORDS = ("特征", "字段", "口径", "单位", "血缘", "来源", "版本", "feature", "user_")
_KNOWLEDGE_WORDS = ("流程", "规则", "怎么接入", "文档", "平台", "规范", "说明")
_BUSINESS_WORDS = ("现在有多少", "线上有多少", "大盘", "报表", "统计", "实时状态", "查一下线上")
_ASPECT_WORDS: tuple[tuple[Aspect, tuple[str, ...]], ...] = (
    (Aspect.DEFINITION, ("定义", "含义", "口径", "是什么")),
    (Aspect.UNIT, ("单位", "量纲", "取值范围")),
    (Aspect.SOURCE, ("来源", "上游", "哪张表")),
    (Aspect.VERSION, ("版本", "生效", "历史版本")),
    (Aspect.USAGE, ("怎么用", "用法", "接入")),
    (Aspect.LINEAGE, ("血缘", "依赖")),
    (Aspect.QUALITY, ("质量", "延迟", "完整性")),
    (Aspect.LOOKUP, ("怎么查", "查询", "在哪")),
)

# 仅接受字段样式（如 user_click_cnt_1d、feat.click_1d），避免把 feature、
# Hello、SQL 等普通英文词当成确定特征名。中文特征名由 query 向量/关键词召回。
_FEATURE_REF = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9]*"
    r"(?:[_.][A-Za-z0-9]+)+(?![A-Za-z0-9_])"
)
_FEATURE_REF_STOPWORDS = {
    "feature_name", "feature_names", "feature_ref", "feature_domain", "feature_domains",
    "source_type", "source_types", "source_id", "source_version", "doc_version",
    "resource_id", "resource_ids", "knowledge_base", "user_input", "user_id", "item_id",
}


def validate_compatibility(intent: IntentResult) -> str | None:
    """返回 None 表示合法，否则返回稳定错误码。"""
    allowed = _ALLOWED_ROUTES.get(intent.task_intent)
    if allowed is None:
        return "INTENT_UNKNOWN"
    if intent.feature_route not in allowed:
        return "INTENT_ROUTE_INCOMPATIBLE"
    if intent.task_intent == TaskIntent.BUSINESS_QUERY:
        return "BUSINESS_QUERY_DISABLED"
    return None


class RuleBasedIntentClassifier:
    """确定性规则分类器；只用于 MVP 路由参考，不作为业务事实。"""

    def classify(self, question: str) -> IntentResult:
        text = question.strip()
        if _GREETING.match(text):
            return self._result(TaskIntent.SMALLTALK, confidence=0.9, signals=["greeting"])

        if any(word in text for word in _BUSINESS_WORDS):
            return self._result(
                TaskIntent.UNSUPPORTED, confidence=0.8, signals=["business_query_disabled"]
            )

        if any(word in text for word in _REQUIREMENT_WORDS):
            return self._result(
                TaskIntent.FEATURE_REQUIREMENT,
                FeatureRoute.POTENTIAL_GAP,
                aspects=self._aspects(text),
                feature_ref=self._feature_ref(text),
                confidence=0.7,
                signals=["requirement"],
            )

        if any(word in text for word in _FEATURE_WORDS):
            return self._result(
                TaskIntent.FEATURE_CONSULTATION,
                FeatureRoute.EXISTING,
                aspects=self._aspects(text),
                feature_ref=self._feature_ref(text),
                confidence=0.75,
                signals=["feature_keyword"],
            )

        if any(word in text for word in _KNOWLEDGE_WORDS):
            return self._result(
                TaskIntent.KNOWLEDGE_QA, confidence=0.65, signals=["knowledge_keyword"]
            )

        return self._result(TaskIntent.KNOWLEDGE_QA, confidence=0.4, signals=["fallback"])

    @staticmethod
    def _result(
        task_intent: TaskIntent,
        feature_route: FeatureRoute | None = None,
        *,
        aspects: list[Aspect] | None = None,
        feature_ref: str | None = None,
        confidence: float,
        signals: list[str],
    ) -> IntentResult:
        normalized = (
            normalize_feature_ref(
                feature_ref,
                qualifier_prefixes=get_ai_settings().feature_qualifier_prefix_set,
            )
            if feature_ref
            else None
        )
        return IntentResult(
            task_intent=task_intent,
            feature_route=feature_route,
            aspects=aspects or [],
            feature_ref=feature_ref,
            normalized_feature_ref=normalized or None,
            confidence=confidence,
            provenance="rule",
            signals=signals,
        )

    @staticmethod
    def _aspects(text: str) -> list[Aspect]:
        found: list[Aspect] = []
        for aspect, words in _ASPECT_WORDS:
            if any(word in text for word in words):
                found.append(aspect)
        return found

    @staticmethod
    def _feature_ref(text: str) -> str | None:
        for match in _FEATURE_REF.finditer(text):
            candidate = match.group(0).strip(".")
            if candidate.lower() not in _FEATURE_REF_STOPWORDS:
                return candidate
        return None
