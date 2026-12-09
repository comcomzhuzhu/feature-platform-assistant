"""租约过期与取消路径必须写稳定的 diagnostics.error_code（任务卡 F T2）。"""

from datetime import timedelta

from sqlalchemy import select, update

from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.enums import RunStatus, TurnStatus
from feature_assistant.models.models import Run, Turn
from feature_assistant.schemas.agent_runtime import ExecutionFailure
from feature_assistant.services.conversation_service import ConversationService
from feature_assistant.services.run_service import ClaimedRun, RunService


async def _claim() -> ClaimedRun:
    async with SessionFactory() as session:
        claimed = await RunService(session, get_settings()).claim_next()
    assert claimed is not None and claimed.lease_token
    return claimed


async def test_expired_run_writes_lease_expired_and_keeps_diagnostics(ask) -> None:
    await ask("user_gender 是否存在？")
    claimed = await _claim()

    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == claimed.run_id)
            .values(
                locked_until=utcnow() - timedelta(seconds=5),
                diagnostics={"existing": "keep"},
            )
        )
        await session.commit()

    # max_attempts=1 让本次过期进入终态失败（重试中的 attempt 保持既有公开行为）。
    settings = get_settings().model_copy(update={"max_attempts": 1})
    async with SessionFactory() as session:
        expired = await RunService(session, settings).expire_stale_runs()
    assert expired >= 1

    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        assert run.status == RunStatus.EXPIRED.value
        assert run.diagnostics["error_code"] == "LEASE_EXPIRED"
        assert run.diagnostics["existing"] == "keep"


async def test_retrying_expiry_writes_lease_expired_retrying(ask) -> None:
    await ask("user_gender 是否存在？")
    claimed = await _claim()

    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == claimed.run_id)
            .values(
                locked_until=utcnow() - timedelta(seconds=5),
                diagnostics={"existing": "keep"},
            )
        )
        await session.commit()

    # max_attempts=2 让本次过期进入重试分支。
    settings = get_settings().model_copy(update={"max_attempts": 2})
    async with SessionFactory() as session:
        expired = await RunService(session, settings).expire_stale_runs()
    assert expired >= 1

    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        assert run.status == RunStatus.EXPIRED.value
        assert run.diagnostics["error_code"] == "LEASE_EXPIRED_RETRYING"
        assert run.diagnostics["cancel_reason"] == "RETRY_SCHEDULED"
        assert run.diagnostics["existing"] == "keep"

        next_run = (
            await session.scalars(
                select(Run).where(
                    Run.turn_id == claimed.turn_id,
                    Run.attempt_no == claimed.attempt_no + 1,
                )
            )
        ).one()
        assert next_run.status == RunStatus.QUEUED.value


async def test_batch_cancel_writes_run_cancelled_and_reason(ask) -> None:
    asked = await ask("user_gender 的定义？")

    async with SessionFactory() as session:
        turn = await session.get(Turn, asked["turn_id"])
        assert turn is not None
        closed = await ConversationService(
            session, get_settings()
        ).cancel_open_turns(turn.conversation_id)
        closed_ids = [item.id for item in closed]
        await session.commit()

    assert asked["turn_id"] in closed_ids

    async with SessionFactory() as session:
        run = (
            await session.scalars(
                select(Run).where(Run.turn_id == asked["turn_id"])
            )
        ).one()
        assert run.status == RunStatus.CANCELLED.value
        assert run.diagnostics["error_code"] == "RUN_CANCELLED"
        assert run.diagnostics["cancel_reason"] == "TURN_CANCELLED"


async def test_cancelled_run_writes_run_cancelled_and_reason(ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()

    async with SessionFactory() as session:
        await session.execute(
            update(Turn)
            .where(Turn.id == claimed.turn_id)
            .values(status=TurnStatus.CANCELLED.value)
        )
        await session.commit()

    async with SessionFactory() as session:
        result = await RunService(session, get_settings()).finish_attempt(
            run_id=claimed.run_id,
            attempt_no=claimed.attempt_no,
            lease_token=claimed.lease_token or "",
            execution_failure=ExecutionFailure(
                code="TEST_FAILURE", message="turn cancelled", retryable=False
            ),
        )
    assert result.run_status == RunStatus.CANCELLED.value

    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        assert run.diagnostics["error_code"] == "RUN_CANCELLED"
        assert run.diagnostics["cancel_reason"] == "TURN_TERMINAL"
