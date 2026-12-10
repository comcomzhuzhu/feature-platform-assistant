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

__all__ = [
    "EventEmitter",
    "EventSink",
    "EventSinkFailure",
    "HttpEventSink",
    "InMemoryEventSink",
    "bound_payload",
    "metrics",
]
