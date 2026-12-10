"""目标态可观测指标（R6）：有界维度 + histogram bucket。

设计依据：``docs/agent-runtime-selection.md`` §10。

- 单实例、进程内、重启清零；长期指标由 ``/metrics`` 抓取后进时序库；
- 维度值只允许固定集合或截断长度，禁止 run/turn/trace、问题正文、用户标识；
- 桶上界 ≠ 精确 P95，取数必须写明 bucket 配置与进程内限制。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
UNKNOWN = "unknown"

_ALLOWED_LABELS = frozenset(
    {
        "stage",
        "result",
        "error_code",
        "template",
        "outcome_type",
        "tool",
        "status",
        "sop_found",
        "reason",
        "model",
        "prompt_version",
        "direction",
    }
)

_RESULT_VALUES = frozenset(
    {
        "ok",
        "error",
        "skipped",
        "degraded",
        "answered",
        "clarified",
        "declined",
        "handoff",
        "cancelled",
        "failed",
    }
)
_STAGE_VALUES = frozenset(
    {
        "understanding",
        "policy",
        "execution",
        "generation",
        "verification",
        "render",
        "settlement",
    }
)
_TEMPLATE_VALUES = frozenset(
    {
        "EXISTENCE",
        "CONSULTATION",
        "SOP",
        "CLARIFY",
        "DECLINE",
        "HANDOFF",
        "SMALLTALK",
        "RUNTIME",
    }
)
_OUTCOME_VALUES = frozenset(
    {"ANSWER", "CLARIFY", "DECLINE", "HANDOFF", "DEGRADED", "FAILED", "CANCELLED"}
)
_STATUS_VALUES = frozenset(
    {
        "OK",
        "EMPTY",
        "FAILED",
        "DENIED",
        "TIMEOUT",
        "INVALID_INPUT",
        "RESPONSE_TOO_LARGE",
        "NOT_CONFIGURED",
        "SKIPPED",
    }
)
_TOOL_VALUES = frozenset({"catalog", "rag"})
_SOP_VALUES = frozenset({"true", "false"})
_DIRECTION_VALUES = frozenset({"input", "output"})
_ERROR_CODE_PATTERN = re.compile(r"^[A-Z0-9_]{1,64}$")

HISTOGRAM_METRICS = frozenset(
    {
        "agent_stage_seconds",
        "agent_model_call_seconds",
        "agent_tool_seconds",
    }
)
HISTOGRAM_BUCKETS = (
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.0,
    3.0,
    5.0,
    8.0,
    12.0,
    20.0,
    30.0,
)

_METRIC_NAME_PATTERN = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_SeriesKey = tuple[str, tuple[tuple[str, str], ...]]

_counters: Counter[_SeriesKey] = Counter()


@dataclass
class _Timing:
    count: int = 0
    total: float = 0.0
    buckets: list[int] = field(default_factory=list)


_timings: dict[_SeriesKey, _Timing] = {}


def _normalize_value(key: str, value: object) -> str:
    text = UNKNOWN if value is None else str(value).strip()
    if key == "result":
        return text.lower() if text.lower() in _RESULT_VALUES else UNKNOWN
    if key == "stage":
        return text.lower() if text.lower() in _STAGE_VALUES else UNKNOWN
    if key == "template":
        return text if text in _TEMPLATE_VALUES else UNKNOWN
    if key == "outcome_type":
        return text if text in _OUTCOME_VALUES else UNKNOWN
    if key == "status":
        return text if text in _STATUS_VALUES else UNKNOWN
    if key == "tool":
        return text.lower() if text.lower() in _TOOL_VALUES else UNKNOWN
    if key == "sop_found":
        normalized = text.lower()
        return normalized if normalized in _SOP_VALUES else UNKNOWN
    if key == "direction":
        return text.lower() if text.lower() in _DIRECTION_VALUES else UNKNOWN
    if key == "error_code":
        return text if _ERROR_CODE_PATTERN.match(text) else UNKNOWN
    if not text:
        return UNKNOWN
    return text[:64]


def _normalize_labels(labels: dict[str, object]) -> tuple[tuple[str, str], ...]:
    unknown = set(labels) - _ALLOWED_LABELS
    if unknown:
        raise ValueError(f"指标维度不在允许集合内：{sorted(unknown)}")
    return tuple(
        sorted((key, _normalize_value(key, value)) for key, value in labels.items())
    )


def incr(name: str, value: int = 1, **labels: object) -> None:
    if not _METRIC_NAME_PATTERN.match(name):
        raise ValueError(f"指标名不符合 Prometheus 命名规则：{name!r}")
    _counters[(name, _normalize_labels(labels))] += value


def observe(name: str, value: float, **labels: object) -> None:
    if not _METRIC_NAME_PATTERN.match(name):
        raise ValueError(f"指标名不符合 Prometheus 命名规则：{name!r}")
    key = (name, _normalize_labels(labels))
    timing = _timings.get(key)
    if timing is None:
        timing = _Timing()
        if name in HISTOGRAM_METRICS:
            timing.buckets = [0] * len(HISTOGRAM_BUCKETS)
        _timings[key] = timing
    timing.count += 1
    timing.total += value
    if name in HISTOGRAM_METRICS:
        for index, bound in enumerate(HISTOGRAM_BUCKETS):
            if value <= bound:
                timing.buckets[index] += 1


def reset() -> None:
    _counters.clear()
    _timings.clear()


def _escape_label_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _render_labels(label_items: tuple[tuple[str, str], ...]) -> str:
    if not label_items:
        return ""
    inner = ",".join(
        f'{key}="{_escape_label_value(value)}"' for key, value in label_items
    )
    return "{" + inner + "}"


def render_prometheus() -> str:
    lines: list[str] = []
    for name in sorted({key[0] for key in _counters}):
        lines.append(f"# HELP {name}_total 进程内计数器 {name}")
        lines.append(f"# TYPE {name}_total counter")
        for (metric_name, label_items), value in sorted(_counters.items()):
            if metric_name == name:
                lines.append(f"{name}_total{_render_labels(label_items)} {value}")
    for name in sorted({key[0] for key in _timings}):
        is_histogram = name in HISTOGRAM_METRICS
        lines.append(f"# HELP {name} 进程内数值汇总 {name}")
        lines.append(f"# TYPE {name} {'histogram' if is_histogram else 'summary'}")
        for (metric_name, label_items), timing in sorted(_timings.items()):
            if metric_name != name:
                continue
            labels = _render_labels(label_items)
            if is_histogram:
                for bound, count in zip(HISTOGRAM_BUCKETS, timing.buckets):
                    bucket_labels = _render_labels(
                        tuple(sorted((*label_items, ("le", f"{bound:g}"))))
                    )
                    lines.append(f"{name}_bucket{bucket_labels} {count}")
                inf_labels = _render_labels(
                    tuple(sorted((*label_items, ("le", "+Inf"))))
                )
                lines.append(f"{name}_bucket{inf_labels} {timing.count}")
            lines.append(f"{name}_count{labels} {timing.count}")
            lines.append(f"{name}_sum{labels} {timing.total:.6f}")
    return "\n".join(lines) + "\n" if lines else ""
