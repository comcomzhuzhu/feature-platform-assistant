"""AI-Service 遥测的轻量共享类型与 trace 上下文。

本模块不依赖 Session ORM、日志平台或第三方 SDK。trace 上下文使用
ContextVar，保证同一进程内并发 attempt 不会互相串用；模型调用元数据通过
可选返回值传递，避免在共享 Builder 实例上保存请求状态。
"""

from __future__ import annotations

import json
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any

from ai_service.contracts.agent import CONTRACT_VERSION

PROMPT_VERSION = "structured-claims-v1"


@dataclass(frozen=True)
class TraceContext:
    """一次 attempt 的日志与出站 HTTP trace 标识。"""

    trace_id: str
    run_id: str
    turn_id: str
    attempt_no: int

    def headers(self) -> dict[str, str]:
        """返回非敏感 trace header；不传播 principal 或权限信息。"""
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
    """读取当前上下文；直接调用 provider 且未设置时返回 None。"""
    return _CURRENT_TRACE.get()


@dataclass(frozen=True)
class ModelCallMetadata:
    """一次真实模型调用的非敏感元数据。"""

    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    prompt_version: str = PROMPT_VERSION
    contract_version: str = CONTRACT_VERSION

    def as_payload(self) -> dict[str, Any]:
        """转换为事件 payload；缺失 token 保持 None，不伪造为 0。"""
        return {
            "model": self.model[:128],
            "prompt_version": self.prompt_version,
            "contract_version": self.contract_version,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
        }


MAX_EVENT_PAYLOAD_BYTES = 32 * 1024


def bound_event_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """把遥测 payload 限制在事件行上限内，并保留必需诊断字段。

    先裁剪体积最大的可选明细；若仍超限，再对所有字符串做 UTF-8 字节截断。
    不删除 check_name/result/error_code/status/count 等必填标量。发生裁剪时
    设置 ``payload_truncated=true``，避免诊断端误以为候选列表完整。
    """
    bounded = dict(payload)
    truncated = False
    raw_evidence_ids = bounded.get("evidence_ids")
    if isinstance(raw_evidence_ids, list):
        normalized = [str(item)[:256] for item in raw_evidence_ids[:20]]
        if normalized != raw_evidence_ids:
            truncated = True
        bounded["evidence_ids"] = normalized

    for key in ("candidates", "coverage", "top_scores", "evidence_ids"):
        if _json_size(bounded) <= MAX_EVENT_PAYLOAD_BYTES:
            break
        if key not in bounded:
            continue
        if key == "candidates" and isinstance(bounded[key], list):
            bounded[key] = bounded[key][:3]
            truncated = True
        elif key == "evidence_ids" and isinstance(bounded[key], list):
            bounded[key] = [
                str(item)[:128] for item in bounded[key][:10]
            ]
            if _json_size(bounded) > MAX_EVENT_PAYLOAD_BYTES:
                bounded[key] = bounded[key][:3]
            truncated = True
        elif key == "top_scores" and isinstance(bounded[key], list):
            bounded[key] = bounded[key][:3]
            truncated = True
        elif key == "coverage":
            bounded[key] = {}
            truncated = True

    if _json_size(bounded) > MAX_EVENT_PAYLOAD_BYTES:
        try:
            bounded = _shrink_strings(bounded)
        except RecursionError:
            bounded = _emergency_payload(bounded)
        truncated = True
    if _json_size(bounded) > MAX_EVENT_PAYLOAD_BYTES:
        bounded = _emergency_payload(bounded)
        truncated = True
    if truncated:
        bounded["payload_truncated"] = True
    return bounded


def _json_size(payload: dict[str, Any]) -> int:
    try:
        encoded = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        # 超深/循环或不可序列化结构按超限处理，交给浅层兜底，不中断 Agent。
        return MAX_EVENT_PAYLOAD_BYTES + 1
    return len(encoded)


def _emergency_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """极端嵌套输入的最终兜底：只保留浅层稳定标量和必要列表。"""
    safe: dict[str, Any] = {}
    for key, value in list(payload.items())[:40]:
        if isinstance(value, (str, int, float, bool)) or value is None:
            safe[str(key)[:80]] = value if not isinstance(value, str) else value[:256]
        elif key == "evidence_ids" and isinstance(value, list):
            safe[key] = [str(item)[:256] for item in value[:3]]
        elif key == "candidates":
            safe[key] = []
        elif key == "coverage":
            safe[key] = {}
    safe["payload_truncated"] = True
    return safe


def _shrink_strings(value: Any, *, max_length: int = 256) -> Any:
    """递归截断长字符串和列表；仅用于异常大的可选诊断值。"""
    if isinstance(value, str):
        encoded = value.encode("utf-8")
        if len(encoded) <= max_length:
            return value
        return encoded[: max_length - 2].decode("utf-8", errors="ignore")
    if isinstance(value, list):
        return [_shrink_strings(item, max_length=max_length) for item in value[:10]]
    if isinstance(value, dict):
        return {
            str(key)[:80]: _shrink_strings(item, max_length=max_length)
            for key, item in list(value.items())[:40]
        }
    return value
