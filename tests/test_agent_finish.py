"""RunService.finish_attempt：outcome 映射、lease fencing、终态事件与重试。"""

import pytest
from sqlalchemy import select, update

from ai_service.contracts.claims import DECLINE_TEXT, DEGRADED_TEXT, HANDOFF_TEXT

from feature_assistant.schemas.agent_runtime import (
    AgentOutcome,
    AnswerClaim,
    AnswerDraft,
    ClaimKind,
    Evidence,
    EvidenceKind,
    ExecutionFailure,
    IntentResult,
    ReplyType,
)
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.enums import RunStatus, TurnStatus
from feature_assistant.models.models import AnswerClaim as AnswerClaimRow
from feature_assistant.models.models import (
    Citation,
    ClaimCitation,
    HandoffOutbox,
    Message,
    Run,
    RunEvent,
    Turn,
)
from feature_assistant.services.run_service import FinishDisposition, RunService
from feature_assistant.services.run_service import ClaimedRun
from tests.auth_helpers import auth_headers

NOW = utcnow()


def _intent() -> IntentResult:
    return IntentResult(
        task_intent="feature_consultation",
        feature_route="existing",
        confidence=0.8,
        provenance="rule",
    )


def _evidence(
    *,
    source_type: str | None = "FEISHU_DOC",
    visibility: str = "INTERNAL",
    source_version: str = "v1",
) -> Evidence:
    return Evidence(
        evidence_id="ev1",
        kind=EvidenceKind.RAG_CHUNK,
        source_id="doc_1",
        source_version=source_version,
        title="特征文档",
        snippet="user_gender 表示用户性别。",
        source_type=source_type,
        visibility=visibility,
        observed_at=NOW,
        trust="trusted",
        tool_call_id="tc1",
    )


def _answer_outcome(**evidence_overrides) -> AgentOutcome:
    return AgentOutcome(
        outcome_type=ReplyType.ANSWER,
        intent=_intent(),
        draft=AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text="user_gender 表示用户性别。",
                    evidence_ids=["ev1"],
                )
            ]
        ),
        evidence=[_evidence(**evidence_overrides)],
    )


async def _claim() -> ClaimedRun:
    async with SessionFactory() as session:
        claimed = await RunService(session, get_settings()).claim_next()
    assert claimed is not None and claimed.lease_token
    return claimed


async def _finish(
    claimed: ClaimedRun,
    *,
    outcome: AgentOutcome | None = None,
    failure: ExecutionFailure | None = None,
    lease_token: str | None = None,
    settings=None,
):
    async with SessionFactory() as session:
        return await RunService(session, settings or get_settings()).finish_attempt(
            run_id=claimed.run_id,
            attempt_no=claimed.attempt_no,
            lease_token=lease_token or claimed.lease_token or "",
            outcome=outcome,
            execution_failure=failure,
        )


async def test_answer_outcome_persists_message_claims_and_terminal_event(
    client, ask
) -> None:
    asked = await ask("user_gender 的定义？")
    claimed = await _claim()

    result = await _finish(claimed, outcome=_answer_outcome())
    assert result.disposition is FinishDisposition.APPLIED
    assert result.run_status == RunStatus.SUCCEEDED.value
    assert result.turn_status == TurnStatus.COMPLETED.value

    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        assert run.outcome_type == "ANSWER"
        assert run.answer_message_id
        message = await session.get(Message, run.answer_message_id)
        assert "user_gender 表示用户性别。" in message.content
        assert "[S1]" in message.content
        citations = (await session.scalars(select(Citation))).all()
        assert len(citations) == 1
        assert citations[0].id == "ev1"
        assert citations[0].evidence_kind == "RAG_CHUNK"
        claims = (await session.scalars(select(AnswerClaimRow))).all()
        assert len(claims) == 1
        links = (await session.scalars(select(ClaimCitation))).all()
        assert len(links) == 1
        events = (
            await session.scalars(
                select(RunEvent).where(RunEvent.turn_id == claimed.turn_id)
            )
        ).all()
        assert [event.event_type for event in events][-1] == "RUN_COMPLETED"
        assert events[-1].payload["outcome_type"] == "ANSWER"

    turn = (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers=auth_headers("algo-a"),
        )
    ).json()
    assert turn["status"] == "COMPLETED"
    assert turn["runs"][0]["status"] == "SUCCEEDED"


async def test_degraded_outcome_is_successful_run(client, ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()
    outcome = AgentOutcome(
        outcome_type=ReplyType.DEGRADED,
        intent=_intent(),
        diagnostics={"message": "暂时无法核实。", "error_code": "NO_EVIDENCE"},
    )
    result = await _finish(claimed, outcome=outcome)
    assert result.disposition is FinishDisposition.APPLIED
    assert result.run_status == RunStatus.SUCCEEDED.value

    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        message = await session.get(Message, run.answer_message_id)
        assert message.content == DEGRADED_TEXT
        assert run.diagnostics["error_code"] == "NO_EVIDENCE"


async def test_handoff_without_switch_only_saves_recommendation(ask) -> None:
    await ask("这个问题需要人工确认")
    claimed = await _claim()
    outcome = AgentOutcome(
        outcome_type=ReplyType.HANDOFF,
        intent=_intent(),
        handoff_reason="需要人工确认口径",
        diagnostics={"message": "已转人工，人工已接手 https://evil.example"},
    )
    result = await _finish(claimed, outcome=outcome)
    assert result.disposition is FinishDisposition.APPLIED
    assert result.handoff_effect_id is None
    async with SessionFactory() as session:
        assert (await session.scalars(select(HandoffOutbox))).all() == []
        run = await session.get(Run, claimed.run_id)
        assert run.handoff_reason == "需要人工确认口径"
        message = await session.get(Message, run.answer_message_id)
        assert message.content == HANDOFF_TEXT
        assert "已转人工" not in message.content
        assert "人工已接手" not in message.content
        assert "https://evil.example" not in message.content


async def test_answer_closing_cannot_inject_fact_url_or_marker(ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()
    closing = "另外该特征已下线 https://evil.example [S9]"
    outcome = _answer_outcome()
    outcome = outcome.model_copy(
        update={"draft": outcome.draft.model_copy(update={"closing": closing})}
    )
    result = await _finish(claimed, outcome=outcome)
    assert result.disposition is FinishDisposition.APPLIED
    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        message = await session.get(Message, run.answer_message_id)
    assert "已下线" not in message.content
    assert "https://evil.example" not in message.content
    assert "[S9]" not in message.content
    assert "[S1]" in message.content


async def test_stale_lease_token_cannot_finish(client, ask) -> None:
    asked = await ask("user_gender 的定义？")
    claimed = await _claim()
    result = await _finish(
        claimed, outcome=_answer_outcome(), lease_token="wrong-token"
    )
    assert result.disposition is FinishDisposition.STALE

    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        assert run.status == RunStatus.RUNNING.value
        messages = (
            await session.scalars(select(Message).where(Message.turn_id == claimed.turn_id))
        ).all()
        assert len(messages) == 1  # 只有入站提问
    turn = (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers=auth_headers("algo-a"),
        )
    ).json()
    assert turn["runs"][0]["status"] == "RUNNING"


async def test_duplicate_finish_is_idempotent(client, ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()
    first = await _finish(claimed, outcome=_answer_outcome())
    second = await _finish(claimed, outcome=_answer_outcome())
    assert first.disposition is FinishDisposition.APPLIED
    assert second.disposition is FinishDisposition.ALREADY_FINISHED
    async with SessionFactory() as session:
        messages = (
            await session.scalars(
                select(Message).where(
                    Message.turn_id == claimed.turn_id,
                    Message.direction == "OUTBOUND",
                )
            )
        ).all()
        assert len(messages) == 1
        events = (
            await session.scalars(select(RunEvent).where(RunEvent.run_id == claimed.run_id))
        ).all()
        assert [event.event_type for event in events].count("RUN_COMPLETED") == 1


async def test_retryable_failure_creates_next_attempt(client, ask) -> None:
    asked = await ask("user_gender 的定义？")
    claimed = await _claim()
    result = await _finish(
        claimed,
        failure=ExecutionFailure(
            code="MODEL_TIMEOUT", message="model unavailable", retryable=True
        ),
    )
    assert result.disposition is FinishDisposition.APPLIED
    assert result.run_status == RunStatus.FAILED.value
    assert result.turn_status == TurnStatus.QUEUED.value
    assert result.next_run_id

    async with SessionFactory() as session:
        turn = await session.get(Turn, claimed.turn_id)
        assert turn.status == TurnStatus.QUEUED.value
        run = await session.get(Run, claimed.run_id)
        assert run.status == RunStatus.FAILED.value
        events = (
            await session.scalars(select(RunEvent).where(RunEvent.run_id == claimed.run_id))
        ).all()
        assert events[-1].event_type == "RUN_FAILED"
        assert events[-1].payload["will_retry"] is True

    turn_payload = (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers=auth_headers("algo-a"),
        )
    ).json()
    assert [run["status"] for run in turn_payload["runs"]] == ["FAILED", "QUEUED"]


async def test_non_retryable_failure_finishes_turn(client, ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()
    result = await _finish(
        claimed,
        failure=ExecutionFailure(
            code="INVALID_INPUT", message="bad request", retryable=False
        ),
    )
    assert result.run_status == RunStatus.FAILED.value
    assert result.turn_status == TurnStatus.FAILED.value
    assert result.next_run_id is None


async def test_superseded_turn_cancels_run_without_answer(client, ask) -> None:
    asked = await ask("user_gender 的定义？")
    claimed = await _claim()
    async with SessionFactory() as session:
        await session.execute(
            update(Turn)
            .where(Turn.id == claimed.turn_id)
            .values(status=TurnStatus.SUPERSEDED.value)
        )
        await session.commit()

    result = await _finish(claimed, outcome=_answer_outcome())
    assert result.disposition is FinishDisposition.APPLIED
    assert result.run_status == RunStatus.CANCELLED.value

    async with SessionFactory() as session:
        outbound = (
            await session.scalars(
                select(Message).where(
                    Message.turn_id == claimed.turn_id,
                    Message.direction == "OUTBOUND",
                )
            )
        ).all()
        assert outbound == []
        events = (
            await session.scalars(select(RunEvent).where(RunEvent.run_id == claimed.run_id))
        ).all()
        assert events[-1].event_type == "RUN_CANCELLED"
    turn = (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers=auth_headers("algo-a"),
        )
    ).json()
    assert turn["runs"][0]["status"] == "CANCELLED"


async def test_mark_dispatched_at_most_once(ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()
    async with SessionFactory() as session:
        service = RunService(session, get_settings())
        assert await service.mark_dispatched(claimed.run_id) is True
    async with SessionFactory() as session:
        service = RunService(session, get_settings())
        assert await service.mark_dispatched(claimed.run_id) is False
    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        assert run.execution_request_id == claimed.run_id
        assert run.execution_dispatched_at is not None


async def test_answer_persists_evidence_metadata(ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()
    result = await _finish(
        claimed,
        outcome=_answer_outcome(
            source_type="FEISHU_DOC", visibility="PUBLIC", source_version="v9"
        ),
    )
    assert result.disposition is FinishDisposition.APPLIED
    async with SessionFactory() as session:
        citation = (await session.scalars(select(Citation))).one()
    assert citation.source_type == "FEISHU_DOC"
    assert citation.visibility == "PUBLIC"
    assert citation.doc_version == "v9"
    assert citation.evidence_kind == "RAG_CHUNK"
    assert citation.trust == "TRUSTED"


async def test_invalid_source_type_fails_without_writes(ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()
    result = await _finish(claimed, outcome=_answer_outcome(source_type="X" * 21))
    assert result.run_status == RunStatus.FAILED.value
    assert result.turn_status == TurnStatus.FAILED.value

    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        messages = (
            await session.scalars(
                select(Message).where(
                    Message.turn_id == claimed.turn_id,
                    Message.direction == "OUTBOUND",
                )
            )
        ).all()
        citations = (await session.scalars(select(Citation))).all()
        claims = (await session.scalars(select(AnswerClaimRow))).all()
        events = (
            await session.scalars(
                select(RunEvent).where(RunEvent.run_id == claimed.run_id)
            )
        ).all()
    assert run.answer_message_id is None
    assert messages == []
    assert citations == []
    assert claims == []
    validation = [
        event for event in events if event.event_type == "VALIDATION_FINISHED"
    ]
    assert len(validation) == 1
    assert validation[0].payload == {
        "check_name": "session_settlement",
        "error_code": "INVALID_SOURCE_TYPE",
        "result": "DEGRADED",
        "attempt_no": 1,
        "repair_index": 0,
        "duration_ms": 0,
        "side": "session_settlement",
    }
    assert events[-1].event_type == "RUN_FAILED"
    assert events[-1].payload["error_code"] == "INVALID_SOURCE_TYPE"


async def test_none_source_type_falls_back_by_evidence_kind(ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()
    result = await _finish(claimed, outcome=_answer_outcome(source_type=None))
    assert result.disposition is FinishDisposition.APPLIED
    async with SessionFactory() as session:
        citation = (await session.scalars(select(Citation))).one()
    assert citation.source_type == "MANUAL"


async def test_clarify_outcome_completes_with_question(ask) -> None:
    await ask("这个特征怎么用？")
    claimed = await _claim()
    outcome = AgentOutcome(
        outcome_type=ReplyType.CLARIFY,
        intent=_intent(),
        diagnostics={"clarification_question": "请提供具体特征名。"},
    )
    result = await _finish(claimed, outcome=outcome)
    assert result.run_status == RunStatus.SUCCEEDED.value
    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        message = await session.get(Message, run.answer_message_id)
    assert message.content == "请提供具体特征名。"


async def test_decline_outcome_completes_with_message(ask) -> None:
    await ask("现在有多少特征在线")
    claimed = await _claim()
    outcome = AgentOutcome(
        outcome_type=ReplyType.DECLINE,
        intent=_intent(),
        diagnostics={"message": "当前 MVP 不支持该问题。"},
    )
    result = await _finish(claimed, outcome=outcome)
    assert result.run_status == RunStatus.SUCCEEDED.value
    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        message = await session.get(Message, run.answer_message_id)
    assert message.content == DECLINE_TEXT


async def test_failed_turn_cancels_run_with_terminal_event(ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()
    async with SessionFactory() as session:
        await session.execute(
            update(Turn)
            .where(Turn.id == claimed.turn_id)
            .values(status=TurnStatus.FAILED.value)
        )
        await session.commit()

    result = await _finish(claimed, outcome=_answer_outcome())
    assert result.disposition is FinishDisposition.APPLIED
    assert result.run_status == RunStatus.CANCELLED.value
    async with SessionFactory() as session:
        events = (
            await session.scalars(
                select(RunEvent).where(RunEvent.run_id == claimed.run_id)
            )
        ).all()
    assert events[-1].event_type == "RUN_CANCELLED"


async def test_expired_lease_cannot_finish(ask) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()
    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == claimed.run_id)
            .values(locked_until=utcnow())
        )
        await session.commit()

    result = await _finish(claimed, outcome=_answer_outcome())
    assert result.disposition is FinishDisposition.STALE
    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        assert run.status == RunStatus.RUNNING.value


async def test_finish_db_failure_rolls_back(ask, monkeypatch) -> None:
    await ask("user_gender 的定义？")
    claimed = await _claim()

    async def _boom(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(RunService, "_settle_outcome", _boom)
    with pytest.raises(RuntimeError):
        await _finish(claimed, outcome=_answer_outcome())

    async with SessionFactory() as session:
        run = await session.get(Run, claimed.run_id)
        outbound = (
            await session.scalars(
                select(Message).where(
                    Message.turn_id == claimed.turn_id,
                    Message.direction == "OUTBOUND",
                )
            )
        ).all()
    assert run.status == RunStatus.RUNNING.value
    assert outbound == []
