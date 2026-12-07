"""Worker Agent 路径：marker → 跨服务客户端 → finish_attempt。"""

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from ai_service.app import app as ai_app
from ai_service.app import build_driver, build_event_sink, build_lease_checker
from ai_service.cancellation import LeaseSnapshot
from ai_service.settings import AIServiceSettings, get_ai_settings
from feature_assistant.common.settings import get_settings
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import Message, Run, RunEvent, Turn
from feature_assistant.schemas.agent_runtime import (
    AgentExecutionResult,
    AgentOutcome,
    IntentResult,
    ReplyType,
)
from feature_assistant.services.agent_client import (
    AgentServiceProtocolError,
    AgentServiceRejected,
    AgentServiceUnavailable,
    HttpAgentServiceClient,
)
from feature_assistant.services.answer_service import build_answer_service
from feature_assistant.services.run_service import RunService
from feature_assistant.worker.run_worker import RunWorker
from tests.fake_agent_service import FakeAgentServiceClient


async def test_worker_agent_path_settles_through_client(client, ask) -> None:
    settings = get_settings()
    worker = RunWorker(
        SessionFactory,
        settings,
        FakeAgentServiceClient(build_answer_service(settings)),
    )

    asked = await ask("user_gender 这个特征的定义是什么？")
    assert await worker.run_once() is True

    async with SessionFactory() as session:
        turn = await session.get(Turn, asked["turn_id"])
        assert turn.status == "COMPLETED"
        run = (
            await session.scalars(select(Run).where(Run.turn_id == asked["turn_id"]))
        ).one()
        assert run.status == "SUCCEEDED"
        assert run.outcome_type == "DEGRADED"
        assert run.execution_request_id == run.id
        assert run.execution_dispatched_at is not None
        answer = (
            await session.scalars(
                select(Message).where(
                    Message.turn_id == asked["turn_id"],
                    Message.direction == "OUTBOUND",
                )
            )
        ).one()
        assert answer.content


class _CapturingClient:
    def __init__(self, inner) -> None:
        self._inner = inner
        self.requests = []

    async def execute(self, request):
        self.requests.append(request)
        return await self._inner.execute(request)


class _CountingClient:
    def __init__(self, result: AgentExecutionResult) -> None:
        self._result = result
        self.calls = []

    async def execute(self, request):
        self.calls.append(request)
        return self._result


class _ProtocolErrorClient:
    async def execute(self, request):
        raise AgentServiceProtocolError("响应不符合契约", status_code=502)


class _RejectedClient:
    async def execute(self, request):
        raise AgentServiceRejected(
            "执行归属不一致",
            status_code=422,
            error_code="REQUEST_IDENTITY_MISMATCH",
        )


class _UnavailableClient:
    def __init__(self) -> None:
        self.calls = 0

    async def execute(self, request):
        self.calls += 1
        raise AgentServiceUnavailable("connect timeout")


def _degraded_result() -> AgentExecutionResult:
    return AgentExecutionResult(
        outcome=AgentOutcome(
            outcome_type=ReplyType.DEGRADED,
            intent=IntentResult(
                task_intent="knowledge_qa", confidence=0.0, provenance="rule"
            ),
            diagnostics={"message": "暂时无法核实。"},
        )
    )


async def test_worker_settles_protocol_error_as_non_retryable(client, ask) -> None:
    worker = RunWorker(SessionFactory, get_settings(), _ProtocolErrorClient())
    asked = await ask("user_gender 的定义？")
    assert await worker.run_once() is True

    async with SessionFactory() as session:
        run = (
            await session.scalars(select(Run).where(Run.turn_id == asked["turn_id"]))
        ).one()
        turn = await session.get(Turn, asked["turn_id"])
    assert run.status == "FAILED"
    assert turn.status == "FAILED"


async def test_worker_settles_identity_mismatch_as_non_retryable(client, ask) -> None:
    worker = RunWorker(SessionFactory, get_settings(), _RejectedClient())
    asked = await ask("user_gender 的定义？")
    assert await worker.run_once() is True

    async with SessionFactory() as session:
        run = (
            await session.scalars(select(Run).where(Run.turn_id == asked["turn_id"]))
        ).one()
        turn = await session.get(Turn, asked["turn_id"])
        events = (
            await session.scalars(select(RunEvent).where(RunEvent.run_id == run.id))
        ).all()
    assert run.status == "FAILED"
    assert turn.status == "FAILED"
    assert events[-1].event_type == "RUN_FAILED"
    assert events[-1].payload["error_code"] == "REQUEST_IDENTITY_MISMATCH"


async def test_worker_keeps_run_running_when_service_unavailable(client, ask) -> None:
    client_stub = _UnavailableClient()
    worker = RunWorker(SessionFactory, get_settings(), client_stub)
    asked = await ask("user_gender 的定义？")
    assert await worker.run_once() is True

    async with SessionFactory() as session:
        run = (
            await session.scalars(select(Run).where(Run.turn_id == asked["turn_id"]))
        ).one()
    assert run.status == "RUNNING"
    assert run.execution_dispatched_at is not None
    assert run.execution_request_id == run.id

    # 模拟 Worker 重启：RUNNING 且 marker 已写，不会再次领取/发送同一 attempt。
    assert await worker.run_once() is False
    assert client_stub.calls == 1


async def test_worker_passes_permissions_scope_and_history(client, ask) -> None:
    settings = get_settings()
    capturing = _CapturingClient(
        FakeAgentServiceClient(build_answer_service(settings))
    )
    worker = RunWorker(SessionFactory, settings, capturing)

    await ask("user_gender 的定义？")
    assert await worker.run_once() is True
    await ask("那它的单位呢？")
    assert await worker.run_once() is True

    request = capturing.requests[-1]
    assert request.principal.permission_codes == settings.agent_default_permission_codes
    assert request.scope.allowed_source_types == settings.agent_allowed_source_types
    assert [message.role for message in request.history] == ["user", "assistant"]
    assert request.history[0].content == "user_gender 的定义？"


async def test_worker_injects_configured_domain_and_resource_scope(client, ask) -> None:
    base = get_settings()
    settings = base.model_copy(
        update={
            "agent_feature_domains": ["user_profile"],
            "agent_resource_ids": ["doc_1"],
        }
    )
    capturing = _CapturingClient(
        FakeAgentServiceClient(build_answer_service(settings))
    )
    worker = RunWorker(SessionFactory, settings, capturing)

    await ask("user_gender 的定义？")
    assert await worker.run_once() is True

    request = capturing.requests[-1]
    assert request.scope.feature_domains == ["user_profile"]
    assert request.scope.resource_ids == ["doc_1"]


async def test_worker_loads_turn_input_snapshot_for_group_turn(
    client, ingest, close_due
) -> None:
    settings = get_settings()
    capturing = _CapturingClient(
        FakeAgentServiceClient(build_answer_service(settings))
    )
    worker = RunWorker(SessionFactory, settings, capturing)

    await ingest("user_gender 的定义？")
    assert await close_due() == 1
    assert await worker.run_once() is True

    request = capturing.requests[-1]
    assert request.inputs
    assert request.inputs[0].startswith("[M1]")


async def test_dispatch_marker_prevents_duplicate_request(client, ask) -> None:
    counting = _CountingClient(_degraded_result())
    worker = RunWorker(SessionFactory, get_settings(), counting)

    await ask("user_gender 的定义？")
    async with SessionFactory() as session:
        claimed = await RunService(session, get_settings()).claim_next()
    assert claimed is not None

    await worker._execute_agent(claimed, [], [])
    await worker._execute_agent(claimed, [], [])
    assert len(counting.calls) == 1


class _NoopSink:
    async def emit(self, event):
        raise AssertionError("本用例不应上报事件")


class _NeverCancelled:
    reason = "LEASE_INVALID"

    async def get_lease(self, run_id: str) -> LeaseSnapshot:
        async with SessionFactory() as session:
            run = await session.get(Run, run_id)
            turn = await session.get(Turn, run.turn_id) if run is not None else None
        assert run is not None and turn is not None
        return LeaseSnapshot(
            available=True,
            active=True,
            reason="LEASE_INVALID",
            run_id=run.id,
            turn_id=run.turn_id,
            conversation_id=turn.conversation_id,
            attempt_no=run.attempt_no,
        )

    async def is_cancelled(self, cancellation_ref: str) -> bool:
        return False


class _DegradedDriver:
    async def run(self, request, sink, *, cancellation=None):
        return AgentOutcome(
            outcome_type=ReplyType.DEGRADED,
            intent=IntentResult(
                task_intent="knowledge_qa", confidence=0.0, provenance="rule"
            ),
            diagnostics={"message": "跨服务 HTTP 降级。"},
        )


async def test_worker_calls_ai_service_over_http(client, ask) -> None:
    ai_app.dependency_overrides[get_ai_settings] = lambda: AIServiceSettings(
        internal_service_token="test-internal-token"
    )
    ai_app.dependency_overrides[build_driver] = lambda: _DegradedDriver()
    ai_app.dependency_overrides[build_lease_checker] = lambda: _NeverCancelled()
    ai_app.dependency_overrides[build_event_sink] = lambda: _NoopSink()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=ai_app), base_url="http://ai.test"
        ) as http_client:
            worker = RunWorker(
                SessionFactory,
                get_settings(),
                HttpAgentServiceClient(get_settings(), client=http_client),
            )
            asked = await ask("user_gender 的定义？")
            assert await worker.run_once() is True
    finally:
        ai_app.dependency_overrides.clear()

    async with SessionFactory() as session:
        run = (
            await session.scalars(select(Run).where(Run.turn_id == asked["turn_id"]))
        ).one()
        message = await session.get(Message, run.answer_message_id)
    assert run.status == "SUCCEEDED"
    assert "当前资料未能核实这个问题" in message.content
    assert "跨服务 HTTP 降级。" not in message.content
