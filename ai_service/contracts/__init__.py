"""ai-service 契约（唯一真源）。

按 ``docs/agent-runtime-selection.md`` §4 冻结 Request / Understanding /
ExecutionPlan / Evidence / Claim / Outcome / Event / Response；Session 只重导出，
不得复制定义。
"""

from ai_service.contracts.claim import AnswerDraft, Claim, ClaimKind
from ai_service.contracts.common import CONTRACT_VERSION, ContractModel
from ai_service.contracts.event import Event, EventAck, EventType
from ai_service.contracts.evidence import (
    Evidence,
    EvidenceKind,
    SourceType,
    Trust,
    Visibility,
)
from ai_service.contracts.outcome import Outcome, OutcomeType
from ai_service.contracts.plan import (
    CatalogStep,
    CatalogStepInput,
    ClarificationQuestion,
    DenyReason,
    ExecutionPlan,
    FilteredAspect,
    FilterReason,
    HandoffReason,
    PlanStep,
    PlanTemplate,
    RagStep,
    RagStepInput,
    RiskTier,
)
from ai_service.contracts.request import (
    FeatureSelection,
    HistoryMessage,
    PrincipalContext,
    PrincipalScope,
    Request,
)
from ai_service.contracts.response import (
    AgentExecuteResponse,
    AgentFailure,
    Citation,
)
from ai_service.contracts.understanding import (
    Aspect,
    ClarificationReason,
    FeatureMention,
    MentionSource,
    SopScenario,
    TaskIntent,
    Understanding,
)

__all__ = [
    "CONTRACT_VERSION",
    "AgentExecuteResponse",
    "AgentFailure",
    "AnswerDraft",
    "Aspect",
    "CatalogStep",
    "CatalogStepInput",
    "Citation",
    "Claim",
    "ClaimKind",
    "ClarificationQuestion",
    "ClarificationReason",
    "ContractModel",
    "DenyReason",
    "Event",
    "EventAck",
    "EventType",
    "Evidence",
    "EvidenceKind",
    "ExecutionPlan",
    "FeatureMention",
    "FeatureSelection",
    "FilterReason",
    "FilteredAspect",
    "HandoffReason",
    "HistoryMessage",
    "MentionSource",
    "Outcome",
    "OutcomeType",
    "PlanStep",
    "PlanTemplate",
    "PrincipalContext",
    "PrincipalScope",
    "RagStep",
    "RagStepInput",
    "Request",
    "RiskTier",
    "SopScenario",
    "SourceType",
    "TaskIntent",
    "Trust",
    "Understanding",
    "Visibility",
]
