"""可观测层（R6）：事件、有界指标、trace。

不得承担：把问题正文或用户标识放进指标维度。
"""

from ai_service.observability import metrics
from ai_service.observability.events import (
    EventEmitter,
    EventSink,
    EventSinkFailure,
    HttpEventSink,
    InMemoryEventSink,
    bound_payload,
)
from ai_service.observability.trace import (
    TraceContext,
    current_trace_context,
    reset_trace_context,
    set_trace_context,
)

__all__ = [
    "EventEmitter",
    "EventSink",
    "EventSinkFailure",
    "HttpEventSink",
    "InMemoryEventSink",
    "TraceContext",
    "bound_payload",
    "current_trace_context",
    "metrics",
    "reset_trace_context",
    "set_trace_context",
]
