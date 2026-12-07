"""Session Worker → AI-Service HTTP 客户端错误映射。"""

import logging
from datetime import timedelta

import httpx
import pytest

from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas.agent_runtime import (
    AgentExecutionResult,
    AgentOutcome,
    AgentRequest,
    IntentResult,
    PrincipalContext,
    ReplyType,
)
from feature_assistant.services.agent_client import (
    AgentAttemptAlreadyExecuting,
    AgentServiceProtocolError,
    AgentServiceRejected,
    AgentServiceUnavailable,
    HttpAgentServiceClient,
)


def _request() -> AgentRequest:
    return AgentRequest(
        request_id="run-1",
        trace_id="turn-1",
        turn_id="turn-1",
        run_id="run-1",
        attempt_no=1,
        conversation_id="conv-1",
        question="user_gender 的定义？",
        principal=PrincipalContext(principal_id="algo-a", principal_type="user"),
        deadline_at=utcnow() + timedelta(seconds=20),
        cancellation_ref="run:run-1",
    )


def _client(handler) -> HttpAgentServiceClient:
    return HttpAgentServiceClient(
        get_settings(), client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )


async def test_client_logs_run_ids_without_internal_token(caplog) -> None:
    caplog.set_level(logging.INFO, logger="feature_assistant.services.agent_client")

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text='{"outcome":null,"failure":null}')

    with pytest.raises(AgentServiceProtocolError):
        await _client(handler).execute(_request())

    assert "ai_service_request_start run=run-1" in caplog.text
    assert "ai_service_http_response run=run-1" in caplog.text
    assert "http_status=200" in caplog.text
    assert "test-internal-token" not in caplog.text


async def test_client_parses_outcome() -> None:
    outcome = AgentOutcome(
        outcome_type=ReplyType.DEGRADED,
        intent=IntentResult(
            task_intent="knowledge_qa", confidence=0.0, provenance="rule"
        ),
        diagnostics={"message": "暂时无法核实。"},
    )
    payload = AgentExecutionResult(outcome=outcome).model_dump_json()

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=payload)

    result = await _client(handler).execute(_request())
    assert result.outcome is not None
    assert result.outcome.outcome_type is ReplyType.DEGRADED


async def test_client_maps_409_and_4xx() -> None:
    async def conflict(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"error_code": "ATTEMPT_ALREADY_EXECUTING"})

    with pytest.raises(AgentAttemptAlreadyExecuting):
        await _client(conflict).execute(_request())

    async def rejected(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "invalid"})

    with pytest.raises(AgentServiceRejected):
        await _client(rejected).execute(_request())


async def test_client_parses_422_error_code() -> None:
    async def rejected(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422, json={"detail": {"error_code": "REQUEST_IDENTITY_MISMATCH"}}
        )

    with pytest.raises(AgentServiceRejected) as exc:
        await _client(rejected).execute(_request())
    assert exc.value.status_code == 422
    assert exc.value.error_code == "REQUEST_IDENTITY_MISMATCH"


async def test_client_reads_top_level_error_code() -> None:
    async def rejected(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error_code": "UNAUTHORIZED"})

    with pytest.raises(AgentServiceRejected) as exc:
        await _client(rejected).execute(_request())
    assert exc.value.error_code == "UNAUTHORIZED"


async def test_client_maps_5xx_to_unavailable() -> None:
    async def unavailable(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error_code": "UNAVAILABLE"})

    with pytest.raises(AgentServiceUnavailable):
        await _client(unavailable).execute(_request())


async def test_client_maps_timeout_to_unavailable() -> None:
    async def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    with pytest.raises(AgentServiceUnavailable):
        await _client(timeout).execute(_request())


async def test_client_maps_invalid_200_body_to_protocol_error() -> None:
    async def invalid(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text='{"outcome":null,"failure":null}')

    with pytest.raises(AgentServiceProtocolError):
        await _client(invalid).execute(_request())


async def test_client_sends_internal_token() -> None:
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["authorization"])
        return httpx.Response(200, text='{"outcome":null,"failure":null}')

    with pytest.raises(AgentServiceProtocolError):
        await _client(handler).execute(_request())
    assert seen == ["Bearer test-internal-token"]
