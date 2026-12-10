"""trace 上下文：同一进程内并发 attempt 的日志与出站 HTTP 标识。

设计依据：``docs/agent-runtime-selection.md`` §10。

使用 ``ContextVar`` 隔离并发 attempt；header 不传播 principal 或权限信息。
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass


@dataclass(frozen=True)
class TraceContext:
    """一次 attempt 的日志与出站 HTTP trace 标识。"""

    trace_id: str
    run_id: str
    turn_id: str
    attempt_no: int

    def headers(self) -> dict[str, str]:
        """返回非敏感 trace header。"""
        return {
            "X-Trace-ID": self.trace_id,
            "X-Run-ID": self.run_id,
            "X-Turn-ID": self.turn_id,
            "X-Attempt-No": str(self.attempt_no),
        }

    def log_fields(self) -> str:
        """生成统一 key=value 日志前缀，不包含问题或证据正文。"""
        return (
            f"trace_id={self.trace_id} run_id={self.run_id} "
            f"turn_id={self.turn_id} attempt_no={self.attempt_no}"
        )


_CURRENT_TRACE: ContextVar[TraceContext | None] = ContextVar(
    "ai_service_trace_context", default=None
)


def set_trace_context(context: TraceContext) -> Token[TraceContext | None]:
    """设置当前异步任务的 trace 上下文，调用方必须 reset。"""
    return _CURRENT_TRACE.set(context)


def reset_trace_context(token: Token[TraceContext | None]) -> None:
    """恢复进入工具调用前的上下文。"""
    _CURRENT_TRACE.reset(token)


def current_trace_context() -> TraceContext | None:
    """读取当前上下文；未设置时返回 None。"""
    return _CURRENT_TRACE.get()
