"""S9 T1：跨服务协议——HttpEventSink、HttpLeaseChecker、SharedHttpClients。

全部用 ``httpx.MockTransport`` 覆盖状态码/超时/坏响应，不依赖真实环境。
被测对象只读；本文件不改生产代码。
"""

from __future__ import annotations

import json

import httpx
import pytest

from ai_service.cancellation import HttpLeaseChecker
from ai_service.contracts.event import Event, EventAck, EventType
from ai_service.contracts.evidence import SourceType
from ai_service.contracts.request import PrincipalContext, Request
from ai_service.http_clients import SharedHttpClients
from ai_service.observability import (
    EventEmitter,
    EventSinkFailure,
    HttpEventSink,
    InMemoryEventSink,
)
from ai_service.policy.scope import KnowledgeScope
from ai_service.settings import AIServiceSettings
from ai_service.tools import RagTool
from ai_service.utils import utcnow


def _settings(**overrides) -> AIServiceSettings:
    values = {
        "session_service_url": "http://session.invalid",
        "internal_service_token": "test-token",
        "session_event_timeout_seconds": 1.0,
        "session_lease_timeout_seconds": 1.0,
    }
    values.update(overrides)
    return AIServiceSettings(**values)


def _event(seq: int = 1) -> Event:
    return Event(
        event_id=f"evt_{seq}",
        request_id="req_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        client_seq=seq,
        event_type=EventType.PLAN_CREATED,
        occurred_at=utcnow(),
        payload={"seq": seq},
    )


def _ack(event: Event, *, accepted: bool = True, seq: int = 1) -> EventAck:
    return EventAck(
        event_id=event.event_id,
        accepted=accepted,
        duplicate=False,
        turn_id=event.turn_id,
        run_id=event.run_id,
        client_seq=event.client_seq,
        seq=seq,
        persisted_at=utcnow(),
    )


def _sink(handler, **kwargs) -> tuple[HttpEventSink, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    sink = HttpEventSink(
        _settings(),
        client=client,
        retry_delay_seconds=0,
        **kwargs,
    )
    return sink, client


# ---------------------------------------------------------------- HttpEventSink


async def test_event_sink_sends_ndjson_and_requires_durable_ack() -> None:
    captured: list[httpx.Request] = []
    events = [_event(1), _event(2)]

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        body = "\n".join(_ack(event, seq=index).model_dump_json()
                         for index, event in enumerate(events, start=1)) + "\n"
        return httpx.Response(200, text=body)

    sink, client = _sink(handler)
    try:
        acks = await sink.emit_many(events)
    finally:
        await client.aclose()

    assert [ack.event_id for ack in acks] == ["evt_1", "evt_2"]
    assert [ack.accepted for ack in acks] == [True, True]
    request = captured[0]
    assert request.url.path == "/internal/v1/agent/events"
    assert request.headers["content-type"] == "application/x-ndjson"
    assert request.headers["authorization"] == "Bearer test-token"
    lines = request.content.decode("utf-8").splitlines()
    assert len(lines) == 2
    assert [json.loads(line)["event_id"] for line in lines] == ["evt_1", "evt_2"]
    assert [json.loads(line)["client_seq"] for line in lines] == [1, 2]


async def test_event_sink_ack_count_mismatch_fails_without_retry() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, text=_ack(_event(1)).model_dump_json() + "\n")

    sink, client = _sink(handler)
    try:
        with pytest.raises(EventSinkFailure):
            await sink.emit_many([_event(1), _event(2)])
    finally:
        await client.aclose()

    assert calls == 1


async def test_event_sink_rejected_ack_fails() -> None:
    event = _event(1)

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text=_ack(event, accepted=False).model_dump_json() + "\n"
        )

    sink, client = _sink(handler)
    try:
        with pytest.raises(EventSinkFailure):
            await sink.emit(event)
    finally:
        await client.aclose()


async def test_event_sink_client_error_is_not_retried() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": "bad request"})

    sink, client = _sink(handler)
    try:
        with pytest.raises(EventSinkFailure):
            await sink.emit(_event(1))
    finally:
        await client.aclose()

    assert calls == 1


async def test_event_sink_server_error_retries_with_same_event_payload() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(503, json={"error": "busy"})

    sink, client = _sink(handler)
    try:
        with pytest.raises(EventSinkFailure):
            await sink.emit(_event(1))
    finally:
        await client.aclose()

    assert len(captured) == 3
    bodies = [item.content for item in captured]
    assert bodies[0] == bodies[1] == bodies[2]
    payload = json.loads(bodies[0].decode("utf-8").splitlines()[0])
    assert payload["event_id"] == "evt_1"
    assert payload["client_seq"] == 1


async def test_event_sink_partial_ack_retries_only_remaining_events() -> None:
    captured: list[httpx.Request] = []
    first, second = _event(1), _event(2)

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if len(captured) == 1:
            return httpx.Response(
                500, json={"acks": [json.loads(_ack(first).model_dump_json())]}
            )
        return httpx.Response(200, text=_ack(second, seq=2).model_dump_json() + "\n")

    sink, client = _sink(handler)
    try:
        acks = await sink.emit_many([first, second])
    finally:
        await client.aclose()

    assert [ack.event_id for ack in acks] == ["evt_1", "evt_2"]
    assert len(captured) == 2
    second_body = captured[1].content.decode("utf-8").splitlines()
    assert len(second_body) == 1
    assert json.loads(second_body[0])["event_id"] == "evt_2"


async def test_event_sink_partial_ack_covering_all_events_returns_without_retry() -> None:
    calls = 0
    events = [_event(1), _event(2)]

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            500,
            json={
                "acks": [
                    json.loads(_ack(event, seq=index).model_dump_json())
                    for index, event in enumerate(events, start=1)
                ]
            },
        )

    sink, client = _sink(handler)
    try:
        acks = await sink.emit_many(events)
    finally:
        await client.aclose()

    assert [ack.event_id for ack in acks] == ["evt_1", "evt_2"]
    assert calls == 1


async def test_event_sink_timeout_retries_then_fails() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.TimeoutException("timeout")

    sink, client = _sink(handler)
    try:
        with pytest.raises(EventSinkFailure):
            await sink.emit(_event(1))
    finally:
        await client.aclose()

    assert calls == 3


async def test_event_emitter_increments_sequence_and_event_ids_are_unique() -> None:
    sink = InMemoryEventSink()
    emitter = EventEmitter(sink, _request())

    first = await emitter.emit(EventType.PLAN_CREATED)
    second = await emitter.emit(EventType.RUN_SETTLED)

    assert [event.client_seq for event in sink.events] == [1, 2]
    assert len({event.event_id for event in sink.events}) == 2
    assert (first.seq, second.seq) == (1, 2)
    assert all(ack.accepted for ack in (first, second))


class _BrokenSink:
    async def emit(self, event: Event) -> EventAck:
        raise RuntimeError("sink down")


async def test_event_emitter_wraps_unexpected_sink_error() -> None:
    emitter = EventEmitter(_BrokenSink(), _request())

    with pytest.raises(EventSinkFailure):
        await emitter.emit(EventType.PLAN_CREATED)


def _request() -> Request:
    return Request(
        request_id="req_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        conversation_id="conv_1",
        question="user_gender 的定义是什么？",
        principal=PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        deadline_at=utcnow(),
        cancellation_ref="run:run_1",
    )


# ---------------------------------------------------------------- HttpLeaseChecker


def _checker(handler) -> tuple[HttpLeaseChecker, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return HttpLeaseChecker(_settings(), client=client), client


async def test_lease_checker_active_lease_returns_snapshot() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "active": True,
                "run_id": "run_9",
                "turn_id": "turn_9",
                "conversation_id": "conv_9",
                "attempt_no": 2,
            },
        )

    checker, client = _checker(handler)
    try:
        snapshot = await checker.get_lease("run_9")
    finally:
        await client.aclose()

    assert snapshot.available is True
    assert snapshot.active is True
    assert snapshot.run_id == "run_9"
    assert snapshot.turn_id == "turn_9"
    assert snapshot.conversation_id == "conv_9"
    assert snapshot.attempt_no == 2
    request = captured[0]
    assert request.url.path == "/internal/v1/agent/runs/run_9/lease"
    assert request.headers["authorization"] == "Bearer test-token"


async def test_lease_checker_404_is_invalid_but_available() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={})

    checker, client = _checker(handler)
    try:
        snapshot = await checker.get_lease("run_9")
    finally:
        await client.aclose()

    assert snapshot.available is True
    assert snapshot.active is False
    assert snapshot.reason == "LEASE_INVALID"
    assert snapshot.run_id == "run_9"


async def test_lease_checker_inactive_lease() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"active": False})

    checker, client = _checker(handler)
    try:
        snapshot = await checker.get_lease("run_9")
    finally:
        await client.aclose()

    assert snapshot.available is True
    assert snapshot.active is False


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={}),
    ],
)
async def test_lease_checker_unconfirmable_response_is_unavailable(
    response: httpx.Response,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return response

    checker, client = _checker(handler)
    try:
        snapshot = await checker.get_lease("run_9")
    finally:
        await client.aclose()

    assert snapshot.available is False
    assert snapshot.active is False
    assert snapshot.reason == "LEASE_CHECK_UNAVAILABLE"


async def test_lease_checker_timeout_is_unavailable() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timeout")

    checker, client = _checker(handler)
    try:
        snapshot = await checker.get_lease("run_9")
    finally:
        await client.aclose()

    assert snapshot.available is False
    assert snapshot.reason == "LEASE_CHECK_UNAVAILABLE"


async def test_lease_checker_does_not_close_injected_client() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"active": True})

    checker, client = _checker(handler)
    try:
        await checker.get_lease("run_9")
        assert client.is_closed is False
    finally:
        await client.aclose()


# ---------------------------------------------------------------- SharedHttpClients


async def test_shared_clients_keep_trust_env_boundaries() -> None:
    settings = _settings(
        ai_model_trust_env_proxy=True,
        rag_trust_env_proxy=False,
        catalog_trust_env_proxy=True,
    )
    shared = SharedHttpClients(settings)
    try:
        assert shared.model.trust_env is True
        assert shared.rag.trust_env is False
        assert shared.catalog.trust_env is True
        assert shared.internal.trust_env is True
    finally:
        await shared.close()


async def test_shared_clients_close_releases_all_and_is_idempotent() -> None:
    shared = SharedHttpClients(_settings())

    await shared.close()
    assert all(
        client.is_closed
        for client in (shared.model, shared.rag, shared.catalog, shared.internal)
    )
    await shared.close()


async def test_shared_clients_close_continues_after_single_error(monkeypatch) -> None:
    shared = SharedHttpClients(_settings())

    async def _boom() -> None:
        raise RuntimeError("model close failed")

    monkeypatch.setattr(shared.model, "aclose", _boom)
    with pytest.raises(RuntimeError):
        await shared.close()

    assert shared.rag.is_closed is True
    assert shared.catalog.is_closed is True
    assert shared.internal.is_closed is True


async def test_adapters_do_not_close_injected_clients() -> None:
    def event_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=_ack(_event(1)).model_dump_json() + "\n")

    event_client = httpx.AsyncClient(transport=httpx.MockTransport(event_handler))

    def rag_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"hits": [], "coverage": {"complete": True}}
        )

    rag_client = httpx.AsyncClient(transport=httpx.MockTransport(rag_handler))

    sink = HttpEventSink(_settings(), client=event_client, retry_delay_seconds=0)
    rag = RagTool(
        base_url="http://rag.invalid",
        timeout_seconds=1.0,
        connect_timeout_seconds=0.5,
        client=rag_client,
    )
    try:
        await sink.emit(_event(1))
        await rag.retrieve(
            "user_gender",
            [SourceType.FEISHU_DOC],
            KnowledgeScope(
                permission_codes=("knowledge:read",),
                source_types=(),
                resource_ids=(),
                feature_domains=(),
                as_of=None,
            ),
        )
        assert event_client.is_closed is False
        assert rag_client.is_closed is False
    finally:
        await event_client.aclose()
        await rag_client.aclose()
