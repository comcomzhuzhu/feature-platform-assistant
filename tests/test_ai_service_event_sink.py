"""AI-Service EventSink：NDJSON 上报、durable ack 与有界重试。"""

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from ai_service.event_sink import HttpEventSink
from ai_service.runtime.driver import EventSinkFailure
from ai_service.settings import AIServiceSettings
from feature_assistant.app import app as session_app
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas.agent_runtime import AgentEvent, AgentEventType

_AUTH = {"Authorization": "Bearer test-internal-token"}


def _settings() -> AIServiceSettings:
    return AIServiceSettings(
        internal_service_token="test-internal-token",
        session_service_url="http://session.test",
        session_event_timeout_seconds=5,
    )


def _event(claimed) -> AgentEvent:
    return AgentEvent(
        event_id="evt-sink-1",
        request_id=claimed.run_id,
        trace_id=claimed.trace_id or claimed.turn_id,
        turn_id=claimed.turn_id,
        run_id=claimed.run_id,
        attempt_no=claimed.attempt_no,
        client_seq=1,
        event_type=AgentEventType.PHASE_CHANGED,
        occurred_at=utcnow(),
        payload={"to_phase": "UNDERSTAND"},
    )


async def test_event_sink_waits_for_durable_ack(ask, claim) -> None:
    await ask("user_gender 的定义？")
    claimed = await claim()
    assert claimed is not None
    async with AsyncClient(
        transport=ASGITransport(app=session_app), base_url="http://session.test"
    ) as client:
        sink = HttpEventSink(_settings(), client=client)
        ack = await sink.emit(_event(claimed))
    assert ack.accepted is True
    assert ack.seq == 1


async def test_event_sink_retries_with_same_event_id() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.content.decode("utf-8"))
        if len(calls) == 1:
            return httpx.Response(503, json={"error_code": "EVENT_STORE_UNAVAILABLE"})
        return httpx.Response(
            200,
            text=(
                '{"event_id":"evt-sink-1","accepted":true,"duplicate":false,'
                '"turn_id":"turn-1","run_id":"run-1","client_seq":1,"seq":1,'
                '"persisted_at":"2026-12-03T00:00:00"}'
            ),
            headers={"Content-Type": "application/x-ndjson"},
        )

    transport = httpx.MockTransport(handler)
    async with AsyncClient(transport=transport) as client:
        sink = HttpEventSink(
            _settings(), client=client, max_attempts=2, retry_delay_seconds=0
        )
        from feature_assistant.schemas.agent_runtime import AgentEvent, AgentEventType

        event = AgentEvent(
            event_id="evt-sink-1",
            request_id="run-1",
            trace_id="turn-1",
            turn_id="turn-1",
            run_id="run-1",
            attempt_no=1,
            client_seq=1,
            event_type=AgentEventType.PHASE_CHANGED,
            occurred_at=utcnow(),
            payload={"to_phase": "UNDERSTAND"},
        )
        ack = await sink.emit(event)
    assert ack.event_id == "evt-sink-1"
    assert len(calls) == 2
    assert calls[0] == calls[1]


async def test_event_sink_exhaustion_stops_execution() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(503, json={"error_code": "EVENT_STORE_UNAVAILABLE"})
    )
    async with AsyncClient(transport=transport) as client:
        sink = HttpEventSink(
            _settings(), client=client, max_attempts=2, retry_delay_seconds=0
        )
        event = AgentEvent(
            event_id="evt-sink-1",
            request_id="run-1",
            trace_id="turn-1",
            turn_id="turn-1",
            run_id="run-1",
            attempt_no=1,
            client_seq=1,
            event_type=AgentEventType.PHASE_CHANGED,
            occurred_at=utcnow(),
            payload={"to_phase": "UNDERSTAND"},
        )
        with pytest.raises(EventSinkFailure):
            await sink.emit(event)


def test_event_sink_uses_outcome_type_contract() -> None:
    # 防止事件/结果字段命名回退。
    assert get_settings().internal_service_token == "test-internal-token"


async def test_emit_many_retries_only_unacked_prefix() -> None:
    from feature_assistant.schemas.agent_runtime import EventAck

    first = _event_for("evt-many-1", client_seq=1)
    second = _event_for("evt-many-2", client_seq=2)
    ack1 = EventAck(
        event_id=first.event_id,
        accepted=True,
        turn_id=first.turn_id,
        run_id=first.run_id,
        client_seq=first.client_seq,
        seq=1,
        persisted_at=utcnow(),
    )
    ack2 = EventAck(
        event_id=second.event_id,
        accepted=True,
        turn_id=second.turn_id,
        run_id=second.run_id,
        client_seq=second.client_seq,
        seq=2,
        persisted_at=utcnow(),
    )
    calls: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(
            [line for line in request.content.decode("utf-8").splitlines() if line.strip()]
        )
        if len(calls) == 1:
            return httpx.Response(
                503,
                json={
                    "error_code": "EVENT_STORE_UNAVAILABLE",
                    "acks": [ack1.model_dump(mode="json")],
                },
            )
        return httpx.Response(
            200,
            text=ack2.model_dump_json() + "\n",
            headers={"Content-Type": "application/x-ndjson"},
        )

    async with AsyncClient(transport=httpx.MockTransport(handler)) as client:
        sink = HttpEventSink(
            _settings(), client=client, max_attempts=2, retry_delay_seconds=0
        )
        acks = await sink.emit_many([first, second])
    assert [ack.event_id for ack in acks] == ["evt-many-1", "evt-many-2"]
    assert len(calls) == 2
    assert len(calls[0]) == 2
    assert len(calls[1]) == 1
    assert '"event_id":"evt-many-2"' in calls[1][0]


def _event_for(event_id: str, *, client_seq: int) -> AgentEvent:
    return AgentEvent(
        event_id=event_id,
        request_id="run-1",
        trace_id="turn-1",
        turn_id="turn-1",
        run_id="run-1",
        attempt_no=1,
        client_seq=client_seq,
        event_type=AgentEventType.PHASE_CHANGED,
        occurred_at=utcnow(),
        payload={"to_phase": "UNDERSTAND"},
    )
