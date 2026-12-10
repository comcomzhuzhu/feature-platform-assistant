"""Event / EventAck 契约：执行轨迹与 durable ack。

设计依据：``docs/agent-runtime-selection.md`` §9 / §10。

事件只用于轨迹与诊断，不是第二套状态机；事件上报必须先拿到 Session 的
durable ack，失败即终止执行。
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator

from ai_service.contracts.common import ContractModel, normalize_naive_utc


class EventType(StrEnum):
    UNDERSTANDING_FINISHED = "UNDERSTANDING_FINISHED"
    PLAN_CREATED = "PLAN_CREATED"
    TOOL_STARTED = "TOOL_STARTED"
    TOOL_FINISHED = "TOOL_FINISHED"
    RETRIEVAL_FINISHED = "RETRIEVAL_FINISHED"
    MODEL_CALL_FINISHED = "MODEL_CALL_FINISHED"
    VERIFICATION_FINISHED = "VERIFICATION_FINISHED"
    RENDER_FINISHED = "RENDER_FINISHED"
    RUN_SETTLED = "RUN_SETTLED"


class Event(ContractModel):
    event_id: str = Field(min_length=1, max_length=64)
    request_id: str = Field(min_length=1, max_length=64)
    trace_id: str = Field(min_length=1, max_length=64)
    turn_id: str = Field(min_length=1, max_length=64)
    run_id: str = Field(min_length=1, max_length=64)
    attempt_no: int = Field(ge=1)
    client_seq: int = Field(ge=1)
    event_type: EventType
    occurred_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("occurred_at", mode="after")
    @classmethod
    def _normalize_occurred_at(cls, value: datetime) -> datetime:
        return normalize_naive_utc(value)


class EventAck(ContractModel):
    """Session 的 durable ack；``accepted=False`` 时执行方必须停止。"""

    event_id: str = Field(min_length=1, max_length=64)
    accepted: bool
    duplicate: bool = False
    turn_id: str = Field(min_length=1, max_length=64)
    run_id: str = Field(min_length=1, max_length=64)
    client_seq: int = Field(ge=1)
    seq: int = Field(ge=1)
    persisted_at: datetime

    @field_validator("persisted_at", mode="after")
    @classmethod
    def _normalize_persisted_at(cls, value: datetime) -> datetime:
        return normalize_naive_utc(value)
