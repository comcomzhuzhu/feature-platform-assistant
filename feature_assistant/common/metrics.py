"""进程内轻量指标。

单实例、重启清零，仅用于小规模观测与排查；生产接入 Prometheus 时替换本模块。
"""

from collections import Counter
from dataclasses import dataclass

_counters: Counter[str] = Counter()


@dataclass
class _Timing:
    count: int = 0
    total: float = 0.0
    maximum: float = 0.0
    minimum: float = 0.0


_timings: dict[str, _Timing] = {}


def incr(name: str, value: int = 1) -> None:
    """累加一个计数器。"""
    _counters[name] += value


def observe(name: str, value: float) -> None:
    """记录一次耗时/数值样本（单位由调用方约定）。"""
    timing = _timings.get(name)
    if timing is None:
        _timings[name] = _Timing(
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
    """返回计数、时延与派生比率快照。"""
    counters = dict(sorted(_counters.items()))
    timings = {
        name: {
            "count": timing.count,
            "avg": round(timing.total / timing.count, 3) if timing.count else 0.0,
            "max": round(timing.maximum, 3),
            "min": round(timing.minimum, 3),
        }
        for name, timing in sorted(_timings.items())
    }
    succeeded = counters.get("runs_succeeded", 0)
    failed = counters.get("runs_failed", 0)
    sent = counters.get("delivery_sent", 0)
    delivery_failed = counters.get("delivery_failed", 0)
    ratios = {
        "run_success_rate": _ratio(succeeded, succeeded + failed),
        "delivery_success_rate": _ratio(sent, sent + delivery_failed),
        "handoff_rate": _ratio(
            counters.get("handoffs_created", 0), counters.get("turns_created", 0)
        ),
    }
    return {"counters": counters, "timings": timings, "ratios": ratios}


def reset() -> None:
    """清空计数器与时延样本（测试用）。"""
    _counters.clear()
    _timings.clear()
