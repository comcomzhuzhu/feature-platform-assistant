"""目标态事件通道（R6）：NDJSON 上报 + durable ack。

设计依据：``docs/agent-runtime-selection.md`` §9 / §10。

事件只用于轨迹与诊断，不是第二套状态机；每次 emit 必须拿到 Session 的
durable ack，失败即抛 ``EventSinkFailure``，由 runtime 终止执行。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Protocol

import httpx

from ai_service.contracts.event import Event, EventAck, EventType
from ai_service.contracts.request import Request
from ai_service.settings import AIServiceSettings
from ai_service.utils import new_id, utcnow

MAX_EVENT_PAYLOAD_BYTES = 8000


class EventSinkFailure(RuntimeError):
    """事件通道不可用或 ack 不可确认；调用方必须停止执行。"""


class EventSink(Protocol):
    async def emit(self, event: Event) -> EventAck: ...


class InMemoryEventSink:
    """测试/本地装配用的内存 sink；仍返回 durable ack 形状。"""

    def __init__(self) -> None:
        self.events: list[Event] = []

    async def emit(self, event: Event) -> EventAck:
        self.events.append(event)
        return EventAck(
            event_id=event.event_id,
            accepted=True,
            duplicate=False,
            turn_id=event.turn_id,
            run_id=event.run_id,
            client_seq=event.client_seq,
            seq=len(self.events),
            persisted_at=utcnow(),
        )


class HttpEventSink:
    """把事件按 NDJSON 发给 Session，只有收到 ack 才返回。"""

    def __init__(
        self,
        settings: AIServiceSettings,
        *,
        client: httpx.AsyncClient | None = None,
        max_attempts: int = 3,
        retry_delay_seconds: float = 0.2,
    ) -> None:
        self._settings = settings
        self._client = client
        self._max_attempts = max_attempts
        self._retry_delay_seconds = retry_delay_seconds

    async def emit(self, event: Event) -> EventAck:
        acks = await self.emit_many([event])
        return acks[0]

    async def emit_many(self, events: list[Event]) -> list[EventAck]:
        if not events:
            return []
        url = (
            f"{self._settings.session_service_url.rstrip('/')}"
            "/internal/v1/agent/events"
        )
        headers = {
            "Authorization": f"Bearer {self._settings.internal_service_token}",
            "Content-Type": "application/x-ndjson",
        }
        timeout = httpx.Timeout(
            self._settings.session_event_timeout_seconds,
            connect=min(2.0, self._settings.session_event_timeout_seconds),
        )
        pending = list(events)
        acknowledged: list[EventAck] = []
        last_error: Exception | None = None
        for attempt in range(self._max_attempts):
            body = "\n".join(event.model_dump_json() for event in pending) + "\n"
            try:
                client = self._client or httpx.AsyncClient()
                close_client = self._client is None
                try:
                    response = await client.post(
                        url,
                        content=body.encode("utf-8"),
                        headers=headers,
                        timeout=timeout,
                    )
                finally:
                    if close_client:
                        await client.aclose()
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                last_error = exc
                if attempt + 1 < self._max_attempts and self._retry_delay_seconds:
                    await asyncio.sleep(self._retry_delay_seconds)
                continue

            if response.status_code == 200:
                acks = self._parse_acks(response.text)
                if len(acks) != len(pending):
                    raise EventSinkFailure(
                        f"事件 ack 数量不匹配：events={len(pending)} acks={len(acks)}"
                    )
                acknowledged.extend(acks)
                if any(not ack.accepted for ack in acknowledged):
                    raise EventSinkFailure("事件被 Session 拒绝")
                return acknowledged

            detail = self._error_detail(response)
            last_error = EventSinkFailure(
                f"事件上报失败：status={response.status_code} {detail}"
            )
            if response.status_code < 500:
                raise last_error
            partial = self._partial_acks(response)
            if partial:
                acknowledged.extend(partial)
                pending = pending[len(partial):]
                if not pending:
                    if any(not ack.accepted for ack in acknowledged):
                        raise EventSinkFailure("事件被 Session 拒绝")
                    return acknowledged
            if attempt + 1 < self._max_attempts and self._retry_delay_seconds:
                await asyncio.sleep(self._retry_delay_seconds)

        raise EventSinkFailure(f"事件上报重试耗尽：{last_error}")

    @staticmethod
    def _partial_acks(response: httpx.Response) -> list[EventAck]:
        try:
            payload = response.json()
        except ValueError:
            return []
        raw_acks = payload.get("acks") if isinstance(payload, dict) else None
        if not isinstance(raw_acks, list):
            return []
        try:
            return [EventAck.model_validate(item) for item in raw_acks]
        except Exception:  # noqa: BLE001 - 非法 ack 按不可确认处理
            return []

    @staticmethod
    def _parse_acks(text: str) -> list[EventAck]:
        return [
            EventAck.model_validate_json(line)
            for line in text.splitlines()
            if line.strip()
        ]

    @staticmethod
    def _error_detail(response: httpx.Response) -> str:
        try:
            payload = response.json()
        except ValueError:
            return response.text[:300]
        return str(payload)[:300]


class EventEmitter:
    """为一次 request 递增 client_seq 并强制 durable ack。"""

    def __init__(self, sink: EventSink, request: Request) -> None:
        self._sink = sink
        self._request = request
        self._seq = 0

    async def emit(
        self,
        event_type: EventType,
        payload: dict[str, Any] | None = None,
    ) -> EventAck:
        self._seq += 1
        event = Event(
            event_id=new_id("evt"),
            request_id=self._request.request_id,
            trace_id=self._request.trace_id,
            turn_id=self._request.turn_id,
            run_id=self._request.run_id,
            attempt_no=self._request.attempt_no,
            client_seq=self._seq,
            event_type=event_type,
            occurred_at=utcnow(),
            payload=bound_payload(payload or {}),
        )
        try:
            ack = await self._sink.emit(event)
        except EventSinkFailure:
            raise
        except Exception as exc:  # noqa: BLE001 - 事件失败必须终止执行
            raise EventSinkFailure(f"事件上报失败：{type(exc).__name__}") from exc
        if not ack.accepted:
            raise EventSinkFailure("事件未被 Session 接受")
        return ack


def bound_payload(
    payload: dict[str, Any],
    *,
    max_bytes: int = MAX_EVENT_PAYLOAD_BYTES,
) -> dict[str, Any]:
    """把事件 payload 限制在事件行上限内；裁剪时标记 payload_truncated。"""

    try:
        encoded = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        return {"payload_truncated": True}
    if len(encoded) <= max_bytes:
        return payload

    bounded: dict[str, Any] = {}
    for key, value in list(payload.items())[:40]:
        if isinstance(value, str):
            bounded[str(key)[:80]] = value[:256]
        elif isinstance(value, bool | int | float) or value is None:
            bounded[str(key)[:80]] = value
        elif isinstance(value, list):
            bounded[str(key)[:80]] = [
                str(item)[:128] for item in value[:10]
            ]
        elif isinstance(value, dict):
            bounded[str(key)[:80]] = {
                str(item_key)[:40]: str(item_value)[:128]
                for item_key, item_value in list(value.items())[:10]
            }
    bounded["payload_truncated"] = True
    return bounded
