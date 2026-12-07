"""RunEvent：event_id 幂等、client_seq 冲突、turn seq 分配与 after_seq。"""

import pytest
from sqlalchemy import update

from feature_assistant.schemas.agent_runtime import AgentEvent, AgentEventType
from feature_assistant.schemas.agent_runtime import EventAck
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import Run
from feature_assistant.models.models import RunEvent as RunEventRow
from feature_assistant.services.run_event_service import (
    RunEventConflictError,
    RunEventService,
)
from feature_assistant.services.run_service import ClaimedRun, RunService


async def _claim(ask) -> ClaimedRun:
    await ask("user_gender 的定义？")
    async with SessionFactory() as session:
        claimed = await RunService(session, get_settings()).claim_next()
    assert claimed is not None
    return claimed


def _event(claimed: ClaimedRun, *, event_id: str, client_seq: int, text: str = "a") -> AgentEvent:
    return AgentEvent(
        event_id=event_id,
        request_id=claimed.run_id,
        trace_id=claimed.trace_id or claimed.turn_id,
        turn_id=claimed.turn_id,
        run_id=claimed.run_id,
        attempt_no=claimed.attempt_no,
        client_seq=client_seq,
        event_type=AgentEventType.PHASE_CHANGED,
        occurred_at=utcnow(),
        payload={"from_phase": "RECEIVED", "to_phase": "UNDERSTAND", "note": text},
    )


async def _append(event: AgentEvent) -> EventAck:
    async with SessionFactory() as session:
        ack = await RunEventService(session).append(event)
        await session.commit()
        return ack


async def test_seq_is_monotonic_per_turn(ask) -> None:
    claimed = await _claim(ask)
    first = await _append(_event(claimed, event_id="e1", client_seq=1))
    second = await _append(_event(claimed, event_id="e2", client_seq=2))
    assert first.seq == 1
    assert second.seq == 2
    assert first.duplicate is False


async def test_duplicate_event_id_returns_original_ack(ask) -> None:
    claimed = await _claim(ask)
    event = _event(claimed, event_id="e1", client_seq=1)
    first = await _append(event)
    duplicate = await _append(event)
    assert duplicate.duplicate is True
    assert duplicate.seq == first.seq


async def test_same_event_id_different_payload_conflicts(ask) -> None:
    claimed = await _claim(ask)
    await _append(_event(claimed, event_id="e1", client_seq=1, text="a"))
    with pytest.raises(RunEventConflictError):
        await _append(_event(claimed, event_id="e1", client_seq=2, text="b"))


async def test_same_client_seq_different_event_conflicts(ask) -> None:
    claimed = await _claim(ask)
    await _append(_event(claimed, event_id="e1", client_seq=1))
    with pytest.raises(RunEventConflictError):
        await _append(_event(claimed, event_id="e2", client_seq=1))


async def test_turn_seq_conflict_retries_once_with_new_seq(ask, monkeypatch) -> None:
    claimed = await _claim(ask)
    calls = {"n": 0}

    async with SessionFactory() as session:
        service = RunEventService(session)
        original_flush = session.flush

        async def flush_with_competing_writer(*args, **kwargs):
            if calls["n"] == 0:
                calls["n"] += 1
                async with SessionFactory() as other:
                    other.add(
                        RunEventRow(
                            event_id="competing",
                            turn_id=claimed.turn_id,
                            run_id=claimed.run_id,
                            attempt_no=claimed.attempt_no,
                            client_seq=99,
                            seq=1,
                            event_type="PHASE_CHANGED",
                            payload={},
                            created_at=utcnow(),
                        )
                    )
                    await other.commit()
            return await original_flush(*args, **kwargs)

        monkeypatch.setattr(session, "flush", flush_with_competing_writer)
        ack = await service.append(_event(claimed, event_id="e1", client_seq=1))
        await session.commit()

    assert ack.seq == 2
    assert ack.duplicate is False


async def test_after_seq_replay(ask) -> None:
    claimed = await _claim(ask)
    for index in range(1, 4):
        await _append(_event(claimed, event_id=f"e{index}", client_seq=index))
    async with SessionFactory() as session:
        events = await RunEventService(session).list_events(claimed.turn_id, after_seq=1)
    assert [event.seq for event in events] == [2, 3]
    assert [event.client_seq for event in events] == [2, 3]


async def test_late_event_after_terminal_run_is_rejected(ask) -> None:
    claimed = await _claim(ask)
    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == claimed.run_id)
            .values(status="SUCCEEDED", lease_token=None, locked_until=None)
        )
        await session.commit()

    with pytest.raises(RunEventConflictError):
        await _append(_event(claimed, event_id="late", client_seq=1))

    async with SessionFactory() as session:
        assert await RunEventService(session).list_events(claimed.turn_id) == []


async def test_session_terminal_event_allowed_after_run_finished(ask) -> None:
    claimed = await _claim(ask)
    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == claimed.run_id)
            .values(status="SUCCEEDED", lease_token=None, locked_until=None)
        )
        await session.commit()

    async with SessionFactory() as session:
        ack = await RunEventService(session).append_session_event(
            turn_id=claimed.turn_id,
            run_id=claimed.run_id,
            attempt_no=claimed.attempt_no,
            event_type="RUN_COMPLETED",
            payload={"outcome_type": "ANSWER"},
        )
        await session.commit()
    assert ack.seq == 1
