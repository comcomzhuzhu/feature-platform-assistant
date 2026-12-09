"""AI-Service 进程内指标（只作导出源）。

单实例、重启清零；生产由时序库通过 ``GET /metrics`` 抓取承接长期指标。
本模块不依赖 Session 侧任何模块，保持 AI-Service 的导入边界。
维度必须有界：只接受 ``ALLOWED_LABELS`` 中的键，值归一到固定集合或截断长度；
禁止把 run/turn/trace 标识、问题正文或用户标识放进维度。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

UNKNOWN = "unknown"

# Prometheus text exposition 的响应类型；抓取端按此解析。
PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

_METRIC_NAME_PATTERN = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")

# 允许的维度键；新增维度必须同时更新 docs/DESIGN.md §13.3。
ALLOWED_LABELS = frozenset({"model", "prompt_version", "result", "direction"})

_RESULT_VALUES = frozenset({"ok", "error"})
_DIRECTION_VALUES = frozenset({"input", "output"})
_MAX_LABEL_VALUE_LENGTH = 64

# 只给需要分位数的耗时指标加 bucket，避免无谓放大导出体积。
# 路由指标按 provenance 动态命名（understanding_routing_<provenance>_seconds）。
HISTOGRAM_METRICS = frozenset({"model_call_seconds", "understanding_shadow_seconds"})
HISTOGRAM_ROUTING_PREFIX = "understanding_routing_"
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

def _is_histogram_metric(name: str) -> bool:
    """模型/理解层耗时（含按 provenance 命名的路由耗时）需要 bucket。"""
    return name in HISTOGRAM_METRICS or (
        name.startswith(HISTOGRAM_ROUTING_PREFIX) and name.endswith("_seconds")
    )


_SeriesKey = tuple[str, tuple[tuple[str, str], ...]]

_counters: Counter[_SeriesKey] = Counter()


@dataclass
class _Timing:
    count: int = 0
    total: float = 0.0
    # 累计计数：buckets[i] 表示 <= HISTOGRAM_BUCKETS[i] 的样本数。
    buckets: list[int] = field(default_factory=list)


_timings: dict[_SeriesKey, _Timing] = {}


def _normalize_name(name: str) -> str:
    """校验指标名符合 Prometheus 命名规则；非法名字会让整次抓取被时序库拒绝。"""
    if not _METRIC_NAME_PATTERN.match(name):
        raise ValueError(f"指标名不符合 Prometheus 命名规则：{name!r}")
    return name


def _normalize_value(key: str, value: object) -> str:
    """把维度值归一到有界集合；无法识别或缺失统一为 ``unknown``。"""
    text = UNKNOWN if value is None else str(value).strip()
    if key == "result":
        return text if text in _RESULT_VALUES else UNKNOWN
    if key == "direction":
        return text if text in _DIRECTION_VALUES else UNKNOWN
    if not text:
        return UNKNOWN
    return text[:_MAX_LABEL_VALUE_LENGTH]


def _normalize_labels(labels: dict[str, object]) -> tuple[tuple[str, str], ...]:
    """校验维度键并归一维度值；出现未登记的维度键直接报错，避免维度发散。"""
    unknown_keys = set(labels) - ALLOWED_LABELS
    if unknown_keys:
        raise ValueError(f"指标维度不在允许集合内：{sorted(unknown_keys)}")
    return tuple(
        sorted((key, _normalize_value(key, value)) for key, value in labels.items())
    )


def incr(name: str, value: int = 1, **labels: object) -> None:
    """累加一个计数器；``labels`` 只能使用 ``ALLOWED_LABELS`` 中的键。"""
    _counters[(_normalize_name(name), _normalize_labels(labels))] += value


def observe(name: str, value: float, **labels: object) -> None:
    """记录一次耗时/数值样本（耗时统一用秒）。

    ``HISTOGRAM_METRICS`` 中的指标同时累加累计 bucket；其余指标保持
    count/sum 的 summary 语义。
    """
    normalized = _normalize_name(name)
    key = (normalized, _normalize_labels(labels))
    timing = _timings.get(key)
    if timing is None:
        timing = _Timing()
        if _is_histogram_metric(normalized):
            timing.buckets = [0] * len(HISTOGRAM_BUCKETS)
        _timings[key] = timing
    timing.count += 1
    timing.total += value
    if _is_histogram_metric(normalized):
        if not timing.buckets:
            timing.buckets = [0] * len(HISTOGRAM_BUCKETS)
        for index, bound in enumerate(HISTOGRAM_BUCKETS):
            if value <= bound:
                timing.buckets[index] += 1


def reset() -> None:
    """清空计数器与数值样本（测试用）。"""
    _counters.clear()
    _timings.clear()


def _escape_label_value(value: str) -> str:
    """按 exposition 规范转义标签值中的反斜杠、换行与双引号。"""
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _render_labels(label_items: tuple[tuple[str, str], ...]) -> str:
    """渲染标签集合；无维度时返回空串，不输出空花括号。"""
    if not label_items:
        return ""
    inner = ",".join(
        f'{key}="{_escape_label_value(value)}"' for key, value in label_items
    )
    return "{" + inner + "}"


def render_prometheus() -> str:
    """把进程内计数与数值样本渲染为 Prometheus text exposition format。

    计数导出为 ``<name>_total``（counter）；数值样本导出为 ``<name>_count`` 与
    ``<name>_sum``。``HISTOGRAM_METRICS`` 中的指标额外导出 ``<name>_bucket``
    （含 ``le="+Inf"``），``# TYPE`` 为 histogram；其余仍是 summary。
    无样本时返回空串。
    """
    lines: list[str] = []
    for name in sorted({key[0] for key in _counters}):
        lines.append(f"# HELP {name}_total 进程内计数器 {name}")
        lines.append(f"# TYPE {name}_total counter")
        for (metric_name, label_items), value in sorted(_counters.items()):
            if metric_name == name:
                lines.append(f"{name}_total{_render_labels(label_items)} {value}")
    for name in sorted({key[0] for key in _timings}):
        is_histogram = _is_histogram_metric(name)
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


def histogram_p95(name: str, **labels: object) -> float | None:
    """按累计 bucket 估算 P95 上界。

    返回第一个累计样本数达到 ``0.95 * count`` 的 bucket 上界；没有样本、
    非 histogram 指标或 P95 超过最大有限 bucket 时返回 ``None``。
    该值是桶上界，不是插值精确分位数；精确 P95 仍以时序库
    ``histogram_quantile`` 为准。
    """
    key = (_normalize_name(name), _normalize_labels(labels))
    timing = _timings.get(key)
    if timing is None or not timing.buckets or timing.count == 0:
        return None
    target = 0.95 * timing.count
    for bound, count in zip(HISTOGRAM_BUCKETS, timing.buckets):
        if count >= target:
            return bound
    return None
