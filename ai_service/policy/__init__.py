"""确定性策略层（R3）：Understanding → ExecutionPlan。

不得承担：调用模型、执行检索、写用户可见文案。
"""

from ai_service.policy.engine import (
    DEFAULT_TOP_K,
    MAX_FEATURE_REF_LENGTH,
    MAX_QUERY_LENGTH,
    MIN_CONFIDENCE,
    PolicyEngine,
    PolicySignals,
)
from ai_service.policy.precondition import (
    PreconditionDecision,
    PreconditionReason,
    PreconditionRules,
    build_precondition_gate,
    evaluate_precondition,
)
from ai_service.policy.scope import KnowledgeScope, resolve_knowledge_scope
from ai_service.policy.sop import (
    SOP_HANDBOOK_SCENARIO_BY_SOP,
    SOP_QUERY_BY_SCENARIO,
    SOP_SCENARIO_BY_QUERY,
)

__all__ = [
    "DEFAULT_TOP_K",
    "PreconditionDecision",
    "PreconditionReason",
    "PreconditionRules",
    "build_precondition_gate",
    "evaluate_precondition",
    "MAX_FEATURE_REF_LENGTH",
    "MAX_QUERY_LENGTH",
    "MIN_CONFIDENCE",
    "SOP_HANDBOOK_SCENARIO_BY_SOP",
    "SOP_QUERY_BY_SCENARIO",
    "SOP_SCENARIO_BY_QUERY",
    "KnowledgeScope",
    "PolicyEngine",
    "PolicySignals",
    "resolve_knowledge_scope",
]
