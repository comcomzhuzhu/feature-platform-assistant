"""独立 AI-Service execute 入口：鉴权、契约响应与单 attempt 注册表。"""

import asyncio
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient

from tests.support.legacy_app import app as ai_app
from tests.support.legacy_app import build_driver, build_event_sink, build_lease_checker
from ai_service.cancellation import LeaseSnapshot
from ai_service.runtime.driver import AgentCancelledError
from ai_service.settings import AIServiceSettings, get_ai_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas.agent_runtime import (
    AgentEvent,
    AgentEventType,
    AgentOutcome,
    AgentRequest,
    IntentResult,
    PrincipalContext,
    ReplyType,
)

_AUTH = {"Authorization": "Bearer test-internal-token"}


class _RecordingSink:
    def __init__(self) -> None:
        self.events: list[AgentEvent] = []

    async def emit(self, event: AgentEvent):
        from feature_assistant.schemas.agent_runtime import EventAck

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


class _NeverCancelled:
    reason = "LEASE_INVALID"

    async def get_lease(self, run_id: str) -> LeaseSnapshot:
        return LeaseSnapshot(
            available=True,
            active=True,
            reason="LEASE_INVALID",
            run_id=run_id,
            turn_id="turn-1",
            conversation_id="conv-1",
            attempt_no=1,
        )

    async def is_cancelled(self, cancellation_ref: str) -> bool:
        return False


class _FakeDriver:
    def __init__(self, sink: _RecordingSink, *, wait: asyncio.Event | None = None) -> None:
        self._sink = sink
        self._wait = wait

    async def run(self, request, sink, *, cancellation=None):
        if self._wait is not None:
            await self._wait.wait()
        await sink.emit(
            AgentEvent(
                event_id=f"evt-{request.run_id}",
                request_id=request.request_id,
                trace_id=request.trace_id,
                turn_id=request.turn_id,
                run_id=request.run_id,
                attempt_no=request.attempt_no,
                client_seq=1,
                event_type=AgentEventType.PHASE_CHANGED,
                occurred_at=utcnow(),
                payload={"to_phase": "UNDERSTAND"},
            )
        )
        return AgentOutcome(
            outcome_type=ReplyType.DEGRADED,
            intent=IntentResult(
                task_intent="knowledge_qa", confidence=0.0, provenance="rule"
            ),
            diagnostics={"message": "暂时无法核实。"},
        )


def _request(run_id: str = "run-1") -> AgentRequest:
    return AgentRequest(
        request_id=run_id,
        trace_id="turn-1",
        turn_id="turn-1",
        run_id=run_id,
        attempt_no=1,
        conversation_id="conv-1",
        question="user_gender 的定义？",
        principal=PrincipalContext(principal_id="algo-a", principal_type="user"),
        deadline_at=utcnow() + timedelta(seconds=20),
        cancellation_ref=f"run:{run_id}",
    )


@pytest.fixture(autouse=True)
def _overrides():
    settings = AIServiceSettings(internal_service_token="test-internal-token")
    sink = _RecordingSink()
    checker = _NeverCancelled()
    driver = _FakeDriver(sink)
    ai_app.dependency_overrides[get_ai_settings] = lambda: settings
    ai_app.dependency_overrides[build_event_sink] = lambda: sink
    ai_app.dependency_overrides[build_lease_checker] = lambda: checker
    ai_app.dependency_overrides[build_driver] = lambda: driver
    yield sink
    ai_app.dependency_overrides.clear()


async def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=ai_app), base_url="http://ai.test")


async def test_execute_returns_outcome_and_emits_events() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=ai_app), base_url="http://ai.test"
    ) as client:
        response = await client.post(
            "/v1/agent/execute", json=_request().model_dump(mode="json"), headers=_AUTH
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"]["outcome_type"] == "DEGRADED"
    assert body["failure"] is None


async def test_execute_requires_internal_token() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=ai_app), base_url="http://ai.test"
    ) as client:
        response = await client.post(
            "/v1/agent/execute", json=_request().model_dump(mode="json")
        )
    assert response.status_code == 401


async def test_execute_rejects_invalid_request() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=ai_app), base_url="http://ai.test"
    ) as client:
        response = await client.post("/v1/agent/execute", json={"run_id": "x"}, headers=_AUTH)
    assert response.status_code == 422


async def test_duplicate_concurrent_run_id_returns_409() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    sink = _RecordingSink()

    class _BlockingDriver(_FakeDriver):
        async def run(self, request, sink, *, cancellation=None):
            started.set()
            await release.wait()
            return await super().run(request, sink, cancellation=cancellation)

    ai_app.dependency_overrides[build_driver] = lambda: _BlockingDriver(sink, wait=None)
    async with AsyncClient(
        transport=ASGITransport(app=ai_app), base_url="http://ai.test"
    ) as client:
        first = asyncio.create_task(
            client.post(
                "/v1/agent/execute",
                json=_request("run-dup").model_dump(mode="json"),
                headers=_AUTH,
            )
        )
        await started.wait()
        second = await client.post(
            "/v1/agent/execute",
            json=_request("run-dup").model_dump(mode="json"),
            headers=_AUTH,
        )
        release.set()
        first_response = await first
    assert second.status_code == 409
    assert second.json()["detail"]["error_code"] == "ATTEMPT_ALREADY_EXECUTING"
    assert first_response.status_code == 200


class _CancelledDriver:
    async def run(self, request, sink, *, cancellation=None):
        raise AgentCancelledError("attempt 已取消")


async def test_cancelled_execution_returns_lease_invalid_failure() -> None:
    ai_app.dependency_overrides[build_driver] = lambda: _CancelledDriver()
    async with AsyncClient(
        transport=ASGITransport(app=ai_app), base_url="http://ai.test"
    ) as client:
        response = await client.post(
            "/v1/agent/execute", json=_request("run-cancel").model_dump(mode="json"), headers=_AUTH
        )
    assert response.status_code == 200
    failure = response.json()["failure"]
    assert failure["code"] == "LEASE_INVALID"
    assert failure["retryable"] is True
    assert response.json()["outcome"] is None


async def test_unavailable_lease_check_reports_diagnostic_code() -> None:
    class _Unavailable:
        reason = "LEASE_CHECK_UNAVAILABLE"

        async def get_lease(self, run_id: str) -> LeaseSnapshot:
            return LeaseSnapshot(False, False, "LEASE_CHECK_UNAVAILABLE")

        async def is_cancelled(self, cancellation_ref: str) -> bool:
            return True

    ai_app.dependency_overrides[build_lease_checker] = lambda: _Unavailable()
    async with AsyncClient(
        transport=ASGITransport(app=ai_app), base_url="http://ai.test"
    ) as client:
        response = await client.post(
            "/v1/agent/execute",
            json=_request("run-cancel-2").model_dump(mode="json"),
            headers=_AUTH,
        )
    assert response.status_code == 200
    assert response.json()["failure"]["code"] == "LEASE_CHECK_UNAVAILABLE"


class _TrackingDriver(_FakeDriver):
    def __init__(self) -> None:
        super().__init__(_RecordingSink())
        self.called = False

    async def run(self, request, sink, *, cancellation=None):
        self.called = True
        return await super().run(request, sink, cancellation=cancellation)


async def test_inactive_lease_stops_before_driver() -> None:
    class _Inactive:
        reason = "LEASE_INVALID"

        async def get_lease(self, run_id: str) -> LeaseSnapshot:
            return LeaseSnapshot(
                available=True,
                active=False,
                reason="LEASE_INVALID",
                run_id=run_id,
                turn_id="turn-1",
                conversation_id="conv-1",
                attempt_no=1,
            )

        async def is_cancelled(self, cancellation_ref: str) -> bool:
            return True

    driver = _TrackingDriver()
    ai_app.dependency_overrides[build_driver] = lambda: driver
    ai_app.dependency_overrides[build_lease_checker] = lambda: _Inactive()
    async with AsyncClient(
        transport=ASGITransport(app=ai_app), base_url="http://ai.test"
    ) as client:
        response = await client.post(
            "/v1/agent/execute",
            json=_request("run-inactive").model_dump(mode="json"),
            headers=_AUTH,
        )
    assert response.status_code == 200
    assert response.json()["failure"]["code"] == "LEASE_INVALID"
    assert driver.called is False


async def test_identity_mismatch_returns_422_before_driver() -> None:
    class _Mismatched:
        reason = "LEASE_INVALID"

        async def get_lease(self, run_id: str) -> LeaseSnapshot:
            return LeaseSnapshot(
                available=True,
                active=True,
                reason="LEASE_INVALID",
                run_id=run_id,
                turn_id="turn-other",
                conversation_id="conv-1",
                attempt_no=1,
            )

        async def is_cancelled(self, cancellation_ref: str) -> bool:
            return False

    driver = _TrackingDriver()
    ai_app.dependency_overrides[build_driver] = lambda: driver
    ai_app.dependency_overrides[build_lease_checker] = lambda: _Mismatched()
    async with AsyncClient(
        transport=ASGITransport(app=ai_app), base_url="http://ai.test"
    ) as client:
        response = await client.post(
            "/v1/agent/execute",
            json=_request("run-mismatch").model_dump(mode="json"),
            headers=_AUTH,
        )
    assert response.status_code == 422
    assert response.json()["detail"]["error_code"] == "REQUEST_IDENTITY_MISMATCH"
    assert driver.called is False


async def test_inactive_lease_emits_diagnostic_event() -> None:
    class _Inactive:
        reason = "LEASE_INVALID"

        async def get_lease(self, run_id: str) -> LeaseSnapshot:
            return LeaseSnapshot(True, False, "LEASE_INVALID")

        async def is_cancelled(self, cancellation_ref: str) -> bool:
            return True

    sink = _RecordingSink()
    ai_app.dependency_overrides[build_event_sink] = lambda: sink
    ai_app.dependency_overrides[build_lease_checker] = lambda: _Inactive()
    async with AsyncClient(
        transport=ASGITransport(app=ai_app), base_url="http://ai.test"
    ) as client:
        response = await client.post(
            "/v1/agent/execute",
            json=_request("run-inactive-event").model_dump(mode="json"),
            headers=_AUTH,
        )
    assert response.status_code == 200
    assert [event.event_type.value for event in sink.events] == ["EXECUTION_FAILED"]
    assert sink.events[0].payload["error_code"] == "LEASE_INVALID"
    assert "RUN_CANCELLED" not in [event.event_type.value for event in sink.events]


async def test_production_lifespan_requires_internal_token(monkeypatch) -> None:
    import ai_service.app as app_module

    settings = AIServiceSettings(
        app_env="production",
        internal_service_token="",
        model_api_key="test-model-key",
    )
    monkeypatch.setattr(app_module, "get_ai_settings", lambda: settings)
    with pytest.raises(RuntimeError):
        async with app_module.lifespan(ai_app):
            pass
