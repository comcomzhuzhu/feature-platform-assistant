"""执行层（R4）：按 ExecutionPlan 调用只读工具、聚合证据。

不得承担：自行改变计划、写业务副作用。
"""

from ai_service.execution.engine import ExecutionEngine, ExecutionResult

__all__ = ["ExecutionEngine", "ExecutionResult"]
