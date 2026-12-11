"""确定性前置门控（S3）：渠道 / 人群 / 时段，不由模型决定。

设计依据：``docs/agent-runtime-selection.md`` §6。

- 规则表由调用方提供；默认空规则表示不拦截，保持旧请求行为；
- 门控只产出布尔值与枚举原因码，策略层仍只消费 ``PolicySignals.precondition_blocked``；
- 优先级：``precondition_blocked`` 先于域外（out_of_scope）与 SOP 手册返回。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from enum import StrEnum
from typing import Callable

from ai_service.contracts.request import ChannelType, Request
from ai_service.utils import utcnow


class PreconditionReason(StrEnum):
    """门控原因码；只用于诊断与测试，不进入用户文案。"""

    CHANNEL_NOT_ALLOWED = "CHANNEL_NOT_ALLOWED"
    AUDIENCE_BLOCKED = "AUDIENCE_BLOCKED"
    OUTSIDE_SERVICE_HOURS = "OUTSIDE_SERVICE_HOURS"


@dataclass(frozen=True)
class PreconditionRules:
    """可枚举的门控规则；空集合/None 表示不限制。"""

    allowed_channels: frozenset[ChannelType] = frozenset()
    blocked_audiences: frozenset[str] = frozenset()
    service_hours: tuple[time, time] | None = None
    # 本地时区偏移（分钟）；默认 Asia/Shanghai +08:00，避免依赖 tzdata。
    timezone_offset_minutes: int = 480

    def __post_init__(self) -> None:
        if not -720 <= self.timezone_offset_minutes <= 840:
            raise ValueError("timezone_offset_minutes 超出合法范围")
        if self.service_hours is not None:
            start, end = self.service_hours
            if not isinstance(start, time) or not isinstance(end, time):
                raise ValueError("service_hours 必须是 (time, time)")


@dataclass(frozen=True)
class PreconditionDecision:
    blocked: bool
    reason: PreconditionReason | None = None


_ALLOWED = PreconditionDecision(blocked=False)


def _local_time(now: datetime, offset_minutes: int) -> time:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(timezone(timedelta(minutes=offset_minutes)))
    return local.time()


def _within_hours(current: time, start: time, end: time) -> bool:
    if start == end:
        return True
    if start < end:
        return start <= current < end
    # 跨零点窗口，例如 22:00-06:00。
    return current >= start or current < end


def evaluate_precondition(
    request: Request,
    *,
    rules: PreconditionRules | None = None,
    now: datetime | None = None,
) -> PreconditionDecision:
    """按渠道 → 人群 → 时段顺序判定；首个命中即返回，保证确定性。"""

    active = rules or PreconditionRules()
    if active.allowed_channels and (
        request.channel is None or request.channel not in active.allowed_channels
    ):
        return PreconditionDecision(
            blocked=True, reason=PreconditionReason.CHANNEL_NOT_ALLOWED
        )
    if (
        request.audience
        and request.audience in active.blocked_audiences
    ):
        return PreconditionDecision(
            blocked=True, reason=PreconditionReason.AUDIENCE_BLOCKED
        )
    if active.service_hours is not None:
        current = _local_time(
            now or utcnow(), active.timezone_offset_minutes
        )
        start, end = active.service_hours
        if not _within_hours(current, start, end):
            return PreconditionDecision(
                blocked=True,
                reason=PreconditionReason.OUTSIDE_SERVICE_HOURS,
            )
    return _ALLOWED


def build_precondition_gate(
    rules: PreconditionRules,
    *,
    clock: Callable[[], datetime] = utcnow,
) -> Callable[[Request], bool]:
    """适配 ``StaticSignalProvider(precondition_gate=...)`` 的布尔门控。"""

    return lambda request: evaluate_precondition(
        request, rules=rules, now=clock()
    ).blocked
