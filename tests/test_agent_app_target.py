"""R6 app 装配：鉴权、attempt 防重、租约预检、身份与结构化响应。"""

from datetime import datetime

import pytest
from httpx import ASGITransport, AsyncClient

import ai_service.app as app_module
from ai_service.cancellation import LeaseSnapshot
from ai_service.contracts.outcome import Outcome, OutcomeType
from ai_service.contracts.request import PrincipalContext, Request as AgentRequest
from ai_service.observability import EventSinkFailure, InMemoryEventSink, metrics
from ai_service.render import AnswerRenderer
from ai_service.runtime.agent_runtime import RunState, RuntimeResult
from ai_service.settings import AIServiceSettings

_AUTH = {"Authorization": "Bearer test-internal-token"}


class _StubRuntime:
    def __init__(self, result: RuntimeResult | None = None) -> None:
        self.result = result or _degraded_result()
        self.calls = 0

    async def run(self, request, *, events, lease_checker):
        self.calls += 1
        return self.result


class _FailingRuntime:
    async def run(self, request, *, events, lease_checker):
        raise EventSinkFailure("sink down")


class _Lease:
    def __init__(
        self,
        *,
        available: bool = True,
        active: bool = True,
        turn_id: str = "turn_1",
    ) -> None:
        self._available = available
        self._active = active
        self._turn_id = turn_id
        self.calls = 0

    async def get_lease(self, run_id: str) -> LeaseSnapshot:
        self.calls += 1
        return LeaseSnapshot(
            available=self._available,
            active=self._active,
            reason="LEASE_INVALID",
            run_id=run_id,
            turn_id=self._turn_id,
            conversation_id="conv_1",
            attempt_no=1,
        )


def _degraded_result() -> RuntimeResult:
    renderer = AnswerRenderer()
    return RuntimeResult(
        state=RunState.SETTLED,
        outcome=Outcome(
            outcome_type=OutcomeType.DEGRADED,
            diagnostics={"error_code": "NO_EVIDENCE"},
        ),
        rendered=renderer.render_degraded("NO_EVIDENCE"),
        diagnostics={"error_code": "NO_EVIDENCE"},
    )


def _request(run_id: str = "run_1") -> AgentRequest:
    return AgentRequest(
        request_id=run_id,
        trace_id="trace_1",
        turn_id="turn_1",
        run_id=run_id,
        attempt_no=1,
        conversation_id="conv_1",
        question="user_gender 的定义是什么？",
        principal=PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        deadline_at=datetime(2099, 1, 1, 0, 0),
        cancellation_ref=f"run:{run_id}",
    )


@pytest.fixture(autouse=True)
def _overrides():
    settings = AIServiceSettings(internal_service_token="test-internal-token")
    runtime = _StubRuntime()
    lease = _Lease()
    sink = InMemoryEventSink()
    app_module.app.dependency_overrides[app_module.get_ai_settings] = lambda: settings
    app_module.app.dependency_overrides[app_module.build_runtime] = lambda: runtime
    app_module.app.dependency_overrides[app_module.build_lease_checker] = lambda: lease
    app_module.app.dependency_overrides[app_module.build_event_sink] = lambda: sink
    yield runtime, lease
    app_module.app.dependency_overrides.clear()


async def _client() -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app_module.app),
        base_url="http://ai.test",
    )


async def test_execute_requires_bearer_token() -> None:
    async with await _client() as client:
        response = await client.post(
            "/v1/agent/execute", json=_request().model_dump(mode="json")
        )
    assert response.status_code == 401


async def test_execute_returns_outcome_text_and_citations() -> None:
    async with await _client() as client:
        response = await client.post(
            "/v1/agent/execute",
            json=_request().model_dump(mode="json"),
            headers=_AUTH,
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["failure"] is None
    assert body["outcome"]["outcome_type"] == "DEGRADED"
    assert body["answer_text"]
    assert body["citations"] == []


async def test_attempt_conflict_returns_409() -> None:
    await app_module._attempts.acquire("run_1")
    try:
        async with await _client() as client:
            response = await client.post(
                "/v1/agent/execute",
                json=_request().model_dump(mode="json"),
                headers=_AUTH,
            )
        assert response.status_code == 409
    finally:
        await app_module._attempts.release("run_1")


async def test_identity_mismatch_returns_422(_overrides) -> None:
    runtime, _ = _overrides
    app_module.app.dependency_overrides[app_module.build_lease_checker] = (
        lambda: _Lease(turn_id="other_turn")
    )
    async with await _client() as client:
        response = await client.post(
            "/v1/agent/execute",
            json=_request().model_dump(mode="json"),
            headers=_AUTH,
        )
    assert response.status_code == 422
    assert runtime.calls == 0


async def test_lease_unavailable_returns_failure_without_runtime(_overrides) -> None:
    runtime, _ = _overrides
    app_module.app.dependency_overrides[app_module.build_lease_checker] = (
        lambda: _Lease(available=False, active=False)
    )
    async with await _client() as client:
        response = await client.post(
            "/v1/agent/execute",
            json=_request().model_dump(mode="json"),
            headers=_AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["outcome"] is None
    assert body["failure"]["code"] == "LEASE_CHECK_UNAVAILABLE"
    assert runtime.calls == 0


async def test_event_sink_failure_returns_structured_failure(_overrides) -> None:
    app_module.app.dependency_overrides[app_module.build_runtime] = (
        lambda: _FailingRuntime()
    )
    async with await _client() as client:
        response = await client.post(
            "/v1/agent/execute",
            json=_request().model_dump(mode="json"),
            headers=_AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["outcome"] is None
    assert body["failure"]["code"] == "EVENT_SINK_UNAVAILABLE"


async def test_metrics_endpoint_requires_token_and_exports() -> None:
    metrics.reset()
    metrics.incr("agent_verification", result="degraded", error_code="CLAIM_VERIFICATION_FAILED")
    async with await _client() as client:
        unauthorized = await client.get("/metrics")
        authorized = await client.get("/metrics", headers=_AUTH)
    assert unauthorized.status_code == 401
    assert authorized.status_code == 200
    assert "CLAIM_VERIFICATION_FAILED" in authorized.text


async def test_healthz_does_not_require_token() -> None:
    async with await _client() as client:
        response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
