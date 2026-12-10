"""LLM 结构化理解层（R2）：prompt、schema 校验、禁止项、超时、重试与降级。

不得承担：选工具、产业务结论、写用户可见文案。
"""

from ai_service.understanding.prompt import (
    MAX_HISTORY_CHARS,
    MAX_HISTORY_MESSAGES,
    PROMPT_VERSION,
    build_messages,
)
from ai_service.understanding.service import (
    MAX_ATTEMPTS,
    UNDERSTANDING_UNAVAILABLE,
    UnderstandingFailure,
    UnderstandingResult,
    UnderstandingService,
)

__all__ = [
    "MAX_ATTEMPTS",
    "MAX_HISTORY_CHARS",
    "MAX_HISTORY_MESSAGES",
    "PROMPT_VERSION",
    "UNDERSTANDING_UNAVAILABLE",
    "UnderstandingFailure",
    "UnderstandingResult",
    "UnderstandingService",
    "build_messages",
]
