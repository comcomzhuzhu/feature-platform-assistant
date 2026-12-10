"""执行层：按计划调用只读工具、聚合证据并生成结构化 claims。

不得承担：自行改变计划、写业务副作用。
"""

from ai_service.execution.engine import ExecutionEngine, ExecutionResult
from ai_service.execution.generation import (
    GENERATION_PROMPT_VERSION,
    ClaimGenerator,
    GenerationFailure,
    GenerationResult,
    SkipReason,
)

__all__ = [
    "GENERATION_PROMPT_VERSION",
    "ClaimGenerator",
    "ExecutionEngine",
    "ExecutionResult",
    "GenerationFailure",
    "GenerationResult",
    "SkipReason",
]
