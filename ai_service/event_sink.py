"""AI-Service 的跨服务 EventSink：NDJSON 上报 + durable ack + 有界重试。"""

from __future__ import annotations

import asyncio

import httpx

from ai_service.contracts.agent import AgentEvent, EventAck
from ai_service.runtime.driver import EventSinkFailure
from ai_service.settings import AIServiceSettings


class HttpEventSink:
    """把事件按 NDJSON 批次发给 Session Service，只有收到 ack 才返回。"""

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

    async def emit(self, event: AgentEvent) -> EventAck:
        acks = await self.emit_many([event])
        return acks[0]

    async def emit_many(self, events: list[AgentEvent]) -> list[EventAck]:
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
                        url, content=body.encode("utf-8"), headers=headers, timeout=timeout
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
        return [EventAck.model_validate(item) for item in raw_acks]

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
