"""进程内轻量指标。

单实例、重启清零，只作为**导出源**，不作为查询源；生产由时序库承接长期指标。
维度必须有界：只接受 ``ALLOWED_LABELS`` 中的键，值归一到固定集合或截断长度；
禁止把 run/turn/trace 标识或用户标识放进维度。
"""

from collections import Counter
from dataclasses import dataclass

from ai_service.contracts.agent import ReplyType
from feature_assistant.models.enums import ChannelType

UNKNOWN = "unknown"

# 允许的维度键；新增维度必须同时更新 docs/DESIGN.md §13.3。
ALLOWED_LABELS = frozenset({"channel", "outcome_type", "model", "prompt_version"})

# 渠道维度归一：飞书群与飞书单聊合并为 feishu，避免维度基数膨胀。
# 调用方既可以传原始 ChannelType 值，也可以直接传归一后的维度值。
_CHANNEL_LABELS = {
    ChannelType.FEISHU_GROUP.value: "feishu",
    ChannelType.FEISHU_P2P.value: "feishu",
    ChannelType.WEB.value: "web",
}
_CHANNEL_LABEL_VALUES = frozenset(_CHANNEL_LABELS.values())
_OUTCOME_LABELS = frozenset(item.value for item in ReplyType)
_MAX_LABEL_VALUE_LENGTH = 64

_SeriesKey = tuple[str, tuple[tuple[str, str], ...]]

_counters: Counter[_SeriesKey] = Counter()


@dataclass
class _Timing:
    count: int = 0
    total: float = 0.0
    maximum: float = 0.0
    minimum: float = 0.0


_timings: dict[_SeriesKey, _Timing] = {}


def _normalize_value(key: str, value: object) -> str:
    """把维度值归一到有界集合；无法识别或缺失统一为 ``unknown``。"""
    text = UNKNOWN if value is None else str(value).strip()
    if key == "channel":
        if text in _CHANNEL_LABELS:
            return _CHANNEL_LABELS[text]
        return text if text in _CHANNEL_LABEL_VALUES else UNKNOWN
    if key == "outcome_type":
        return text if text in _OUTCOME_LABELS else UNKNOWN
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
    _counters[(name, _normalize_labels(labels))] += value


def observe(name: str, value: float, **labels: object) -> None:
    """记录一次耗时/数值样本（单位由调用方约定，耗时统一用秒）。"""
    key = (name, _normalize_labels(labels))
    timing = _timings.get(key)
    if timing is None:
        _timings[key] = _Timing(
            count=1, total=value, maximum=value, minimum=value
        )
        return
    timing.count += 1
    timing.total += value
    timing.maximum = max(timing.maximum, value)
    timing.minimum = min(timing.minimum, value)


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def snapshot() -> dict[str, object]:
    """返回带维度的计数、时延序列与跨维度聚合的派生比率。

    比率由原始计数器跨维度求和后计算，保证与时序库侧重算口径一致。
    """
    counters = [
        {"name": name, "labels": dict(label_items), "value": value}
        for (name, label_items), value in sorted(_counters.items())
    ]
    timings = [
        {
            "name": name,
            "labels": dict(label_items),
            "count": timing.count,
            "avg": round(timing.total / timing.count, 3) if timing.count else 0.0,
            "max": round(timing.maximum, 3),
            "min": round(timing.minimum, 3),
        }
        for (name, label_items), timing in sorted(_timings.items())
    ]
    totals: Counter[str] = Counter()
    for (name, _), value in _counters.items():
        totals[name] += value
    succeeded = totals["runs_succeeded"]
    failed = totals["runs_failed"]
    sent = totals["delivery_sent"]
    delivery_failed = totals["delivery_failed"]
    ratios = {
        "run_success_rate": _ratio(succeeded, succeeded + failed),
        "delivery_success_rate": _ratio(sent, sent + delivery_failed),
        "handoff_rate": _ratio(totals["handoffs_created"], totals["turns_created"]),
    }
    return {"counters": counters, "timings": timings, "ratios": ratios}


def reset() -> None:
    """清空计数器与时延样本（测试用）。"""
    _counters.clear()
    _timings.clear()
