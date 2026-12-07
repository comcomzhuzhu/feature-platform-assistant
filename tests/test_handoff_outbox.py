"""handoff_outbox：finish 事务外执行、幂等与 SUCCEEDED 跳过。"""

from datetime import timedelta

from sqlalchemy import select, update

from feature_assistant.schemas.agent_runtime import AgentOutcome, IntentResult, ReplyType
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import Conversation, HandoffOutbox, Ticket
from feature_assistant.services.handoff_outbox_service import HandoffOutboxService
from feature_assistant.services.run_service import RunService


def _intent() -> IntentResult:
    return IntentResult(
        task_intent="feature_consultation",
        feature_route="existing",
        confidence=0.8,
        provenance="rule",
    )


async def _pending_handoff(ask, *, settings):
    await ask("user_gender 的口径需要人工确认")
    async with SessionFactory() as session:
        claimed = await RunService(session, settings).claim_next()
    assert claimed is not None
    async with SessionFactory() as session:
        await RunService(session, settings).finish_attempt(
            run_id=claimed.run_id,
            attempt_no=claimed.attempt_no,
            lease_token=claimed.lease_token or "",
            outcome=AgentOutcome(
                outcome_type=ReplyType.HANDOFF,
                intent=_intent(),
                handoff_reason="需要人工确认口径",
                diagnostics={"message": "建议转人工跟进。"},
            ),
        )
    return claimed


async def test_expired_processing_lease_is_reclaimed(client, ask) -> None:
    settings = get_settings().model_copy(
        update={"agent_handoff_enabled": True, "handoff_outbox_max_attempts": 3}
    )
    claimed = await _pending_handoff(ask, settings=settings)
    now = utcnow()

    async with SessionFactory() as session:
        await session.execute(
            update(HandoffOutbox)
            .where(HandoffOutbox.run_id == claimed.run_id)
            .values(
                status="PROCESSING",
                locked_until=now - timedelta(seconds=1),
                attempts=1,
            )
        )
        await session.commit()

    async with SessionFactory() as session:
        assert await HandoffOutboxService(session, settings).run_once(now=now) == 1

    async with SessionFactory() as session:
        outbox = await session.scalar(
            select(HandoffOutbox).where(HandoffOutbox.run_id == claimed.run_id)
        )
        assert outbox is not None and outbox.status == "SUCCEEDED"
        assert outbox.attempts == 2
        assert outbox.ticket_id
        conversation = await session.get(Conversation, claimed.conversation_id)
        assert conversation is not None and conversation.handoff_at is not None


async def test_expired_processing_lease_exhausted_marks_failed(client, ask) -> None:
    settings = get_settings().model_copy(
        update={"agent_handoff_enabled": True, "handoff_outbox_max_attempts": 2}
    )
    claimed = await _pending_handoff(ask, settings=settings)
    now = utcnow()

    async with SessionFactory() as session:
        await session.execute(
            update(HandoffOutbox)
            .where(HandoffOutbox.run_id == claimed.run_id)
            .values(
                status="PROCESSING",
                locked_until=now - timedelta(seconds=1),
                attempts=2,
            )
        )
        await session.commit()

    async with SessionFactory() as session:
        assert await HandoffOutboxService(session, settings).run_once(now=now) == 0

    async with SessionFactory() as session:
        outbox = await session.scalar(
            select(HandoffOutbox).where(HandoffOutbox.run_id == claimed.run_id)
        )
        assert outbox is not None and outbox.status == "FAILED"
        assert "lease expired" in (outbox.last_error or "")
        assert (await session.scalars(select(Ticket))).all() == []


async def test_handoff_outbox_creates_ticket_once(client, ask) -> None:
    settings = get_settings().model_copy(update={"agent_handoff_enabled": True})
    await ask("user_gender 的口径需要人工确认")
    async with SessionFactory() as session:
        claimed = await RunService(session, settings).claim_next()
    assert claimed is not None

    async with SessionFactory() as session:
        result = await RunService(session, settings).finish_attempt(
            run_id=claimed.run_id,
            attempt_no=claimed.attempt_no,
            lease_token=claimed.lease_token or "",
            outcome=AgentOutcome(
                outcome_type=ReplyType.HANDOFF,
                intent=_intent(),
                handoff_reason="需要人工确认口径",
                diagnostics={"message": "建议转人工跟进。"},
            ),
        )
    assert result.handoff_effect_id

    async with SessionFactory() as session:
        outbox = (
            await session.scalars(
                select(HandoffOutbox).where(HandoffOutbox.run_id == claimed.run_id)
            )
        ).one()
        assert outbox.status == "PENDING"
        assert outbox.idempotency_key == f"handoff:{claimed.run_id}"

    async with SessionFactory() as session:
        processed = await HandoffOutboxService(session, settings).run_once(
            now=utcnow() + timedelta(seconds=1)
        )
    assert processed == 1

    async with SessionFactory() as session:
        outbox = await session.get(HandoffOutbox, outbox.id)
        assert outbox.status == "SUCCEEDED"
        assert outbox.ticket_id
        ticket = await session.get(Ticket, outbox.ticket_id)
        assert ticket is not None and ticket.status == "OPEN"
        conversation = await session.get(Conversation, claimed.conversation_id)
        assert conversation.handoff_at is not None
        tickets = (await session.scalars(select(Ticket))).all()
        assert len(tickets) == 1

    async with SessionFactory() as session:
        assert (
            await HandoffOutboxService(session, settings).run_once(
                now=utcnow() + timedelta(seconds=2)
            )
            == 0
        )


async def _expire_lease(run_id: str, now) -> None:
    async with SessionFactory() as session:
        await session.execute(
            update(HandoffOutbox)
            .where(HandoffOutbox.run_id == run_id)
            .values(locked_until=now - timedelta(seconds=1))
        )
        await session.commit()


async def test_stale_worker_cannot_mark_succeeded_outbox_failed(client, ask) -> None:
    settings = get_settings().model_copy(
        update={"agent_handoff_enabled": True, "handoff_outbox_max_attempts": 3}
    )
    claimed = await _pending_handoff(ask, settings=settings)
    now = utcnow()

    async with SessionFactory() as session_a:
        service_a = HandoffOutboxService(session_a, settings)
        outbox_a = await service_a._claim(now)
        assert outbox_a is not None and outbox_a.attempts == 1

        await _expire_lease(claimed.run_id, now)
        async with SessionFactory() as session_b:
            outbox_b = await HandoffOutboxService(session_b, settings)._claim(now)
            assert outbox_b is not None and outbox_b.attempts == 2
            assert await HandoffOutboxService(session_b, settings)._apply(
                outbox_b, now=now
            )

        await service_a._mark_failed(
            outbox_a.id,
            "stale worker failure",
            claimed_attempts=outbox_a.attempts,
            now=now,
        )

    async with SessionFactory() as session:
        outbox = await session.scalar(
            select(HandoffOutbox).where(HandoffOutbox.run_id == claimed.run_id)
        )
        assert outbox is not None
        assert outbox.status == "SUCCEEDED"
        assert outbox.attempts == 2
        assert len((await session.scalars(select(Ticket))).all()) == 1


async def test_stale_worker_cannot_apply_after_reclaim(client, ask) -> None:
    settings = get_settings().model_copy(
        update={"agent_handoff_enabled": True, "handoff_outbox_max_attempts": 3}
    )
    claimed = await _pending_handoff(ask, settings=settings)
    now = utcnow()

    async with SessionFactory() as session_a:
        service_a = HandoffOutboxService(session_a, settings)
        outbox_a = await service_a._claim(now)
        assert outbox_a is not None and outbox_a.attempts == 1

        await _expire_lease(claimed.run_id, now)
        async with SessionFactory() as session_b:
            service_b = HandoffOutboxService(session_b, settings)
            outbox_b = await service_b._claim(now)
            assert outbox_b is not None and outbox_b.attempts == 2

            assert await service_a._apply(outbox_a, now=now) is False
            async with SessionFactory() as session_check:
                assert (await session_check.scalars(select(Ticket))).all() == []
                current = await session_check.scalar(
                    select(HandoffOutbox).where(
                        HandoffOutbox.run_id == claimed.run_id
                    )
                )
                assert current is not None
                assert current.status == "PROCESSING"
                assert current.attempts == 2

            assert await service_b._apply(outbox_b, now=now) is True

    async with SessionFactory() as session:
        outbox = await session.scalar(
            select(HandoffOutbox).where(HandoffOutbox.run_id == claimed.run_id)
        )
        assert outbox is not None and outbox.status == "SUCCEEDED"
        assert len((await session.scalars(select(Ticket))).all()) == 1
