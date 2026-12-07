"""执行 attempt：失败重试、重试退避、租约过期回收。"""

from datetime import timedelta

from httpx import AsyncClient
from sqlalchemy import select, update

from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.infrastructure.retrieval import PlaceholderRetrieval
from feature_assistant.models.models import Run, RunEvent, Turn
from feature_assistant.schemas.agent_runtime import ExecutionFailure
from feature_assistant.schemas import AssistantReply
from feature_assistant.services.answer_service import AnswerService
from feature_assistant.services.run_service import FinishDisposition, RunService
from feature_assistant.worker.run_worker import RunWorker
from tests.fake_agent_service import FakeAgentServiceClient


class _FailingChatModel:
    async def answer(self, *, question, history, citations, inputs=None) -> AssistantReply:
        raise RuntimeError("model unavailable")


def _failing_worker(**settings_overrides) -> RunWorker:
    settings = get_settings().model_copy(update=settings_overrides)
    service = AnswerService(PlaceholderRetrieval(), _FailingChatModel())
    return RunWorker(SessionFactory, settings, FakeAgentServiceClient(service))


async def _get_turn(client: AsyncClient, turn_id: str) -> dict:
    response = await client.get(
        f"/api/v1/chat/turns/{turn_id}", headers={"X-User-Id": "algo-a"}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_failure_retries_until_max_attempts(client: AsyncClient, ask) -> None:
    # conftest: MAX_ATTEMPTS=2、RETRY_DELAY_SECONDS=0
    asked = await ask("user_age 的单位？")
    worker = _failing_worker()

    assert await worker.run_once() is True
    turn = await _get_turn(client, asked["turn_id"])
    assert turn["status"] == "QUEUED"
    assert [run["status"] for run in turn["runs"]] == ["FAILED", "QUEUED"]
    assert turn["runs"][0]["attempt_no"] == 1
    assert "RuntimeError: model unavailable" in turn["runs"][0]["last_error"]

    assert await worker.run_once() is True
    turn = await _get_turn(client, asked["turn_id"])
    assert turn["status"] == "FAILED"
    assert [run["status"] for run in turn["runs"]] == ["FAILED", "FAILED"]
    assert turn["runs"][1]["attempt_no"] == 2
    assert turn["runs"][1]["answer_message_id"] is None

    assert await worker.run_once() is False


async def test_retry_delay_blocks_immediate_claim(
    client: AsyncClient,
    ask,
    claim,
) -> None:
    await ask("user_age 的单位？")
    worker = _failing_worker(retry_delay_seconds=60)

    assert await worker.run_once() is True
    # 下一次 attempt 已创建，但 available_at 在未来
    assert await claim() is None


async def test_lease_expiry_creates_new_attempt(
    client: AsyncClient,
    ask,
    claim,
    expire,
    finish,
) -> None:
    asked = await ask("user_age 的单位？")
    first_claim = await claim()
    assert first_claim is not None
    assert first_claim.attempt_no == 1

    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == first_claim.run_id)
            .values(locked_until=utcnow() - timedelta(seconds=1))
        )
        await session.commit()

    assert await expire() == 1
    turn = await _get_turn(client, asked["turn_id"])
    assert turn["status"] == "QUEUED"
    assert [run["status"] for run in turn["runs"]] == ["EXPIRED", "QUEUED"]
    assert turn["runs"][0]["last_error"] == "lease expired"

    async with SessionFactory() as session:
        events = (
            await session.scalars(
                select(RunEvent).where(RunEvent.run_id == first_claim.run_id)
            )
        ).all()
    assert events[-1].event_type == "RUN_FAILED"
    assert events[-1].payload["error_code"] == "LEASE_EXPIRED"
    assert events[-1].payload["will_retry"] is True

    second_claim = await claim()
    assert second_claim is not None
    assert second_claim.run_id != first_claim.run_id
    assert second_claim.attempt_no == 2

    await finish(
        second_claim.run_id,
        AssistantReply(answer="租约恢复后的回答", citations=[]),
    )
    turn = await _get_turn(client, asked["turn_id"])
    assert turn["status"] == "COMPLETED"
    assert [run["status"] for run in turn["runs"]] == ["EXPIRED", "SUCCEEDED"]
    assert turn["runs"][1]["answer_message_id"] is not None


async def test_finish_after_lease_expiry_is_stale(
    client: AsyncClient,
    ask,
    claim,
    expire,
) -> None:
    asked = await ask("user_age 的单位？")
    first_claim = await claim()
    assert first_claim is not None

    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == first_claim.run_id)
            .values(locked_until=utcnow() - timedelta(seconds=1))
        )
        await session.commit()

    assert await expire() == 1

    async with SessionFactory() as session:
        result = await RunService(session, get_settings()).finish_attempt(
            run_id=first_claim.run_id,
            attempt_no=first_claim.attempt_no,
            lease_token=first_claim.lease_token or "",
            execution_failure=ExecutionFailure(
                code="LATE_FINISH", message="late finish", retryable=False
            ),
        )
        run = await session.get(Run, first_claim.run_id)

    assert result.disposition is FinishDisposition.STALE
    assert run.status == "EXPIRED"

    turn = await _get_turn(client, asked["turn_id"])
    assert [item["status"] for item in turn["runs"]] == ["EXPIRED", "QUEUED"]


async def test_lease_expiry_on_terminal_turn_writes_cancelled_event(
    client: AsyncClient,
    ask,
    claim,
    expire,
) -> None:
    await ask("user_age 的单位？")
    claimed = await claim()
    assert claimed is not None

    async with SessionFactory() as session:
        await session.execute(
            update(Turn)
            .where(Turn.id == claimed.turn_id)
            .values(status="SUPERSEDED")
        )
        await session.execute(
            update(Run)
            .where(Run.id == claimed.run_id)
            .values(locked_until=utcnow() - timedelta(seconds=1))
        )
        await session.commit()

    assert await expire() == 1

    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        events = (
            await session.scalars(
                select(RunEvent).where(RunEvent.run_id == claimed.run_id)
            )
        ).all()
    assert run.status == "CANCELLED"
    assert events[-1].event_type == "RUN_CANCELLED"
    assert events[-1].payload["reason_code"] == "TURN_TERMINAL"
