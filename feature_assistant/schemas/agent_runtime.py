"""Session Service 的 AI-Service 契约导入点。

唯一真源：``ai_service.contracts``。本模块只重导出，不复制定义。
"""

from ai_service.contracts.event import Event as AgentEvent
from ai_service.contracts.event import EventAck, EventType
from ai_service.contracts.evidence import EvidenceKind
from ai_service.contracts.outcome import Outcome as AgentOutcome
from ai_service.contracts.outcome import OutcomeType
from ai_service.contracts.request import (
    FeatureSelection,
    HistoryMessage,
    PrincipalContext,
    PrincipalScope,
    Request as AgentRequest,
)
from ai_service.contracts.response import (
    AgentExecuteResponse as AgentExecutionResult,
    AgentFailure as ExecutionFailure,
)

__all__ = [
    "AgentEvent",
    "AgentExecutionResult",
    "AgentOutcome",
    "AgentRequest",
    "EventAck",
    "EventType",
    "EvidenceKind",
    "ExecutionFailure",
    "FeatureSelection",
    "HistoryMessage",
    "OutcomeType",
    "PrincipalContext",
    "PrincipalScope",
]
