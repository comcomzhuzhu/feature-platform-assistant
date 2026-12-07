"""独立内存 SQLite 结算测试：不依赖临时文件与 Alembic 沙箱限制。

只验证 AgentOutcome → answer/citation/claim_citation 的事务落库；
完整 Alembic 迁移一致性仍由既有测试在正常环境执行。
"""

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from ai_service.contracts.agent import (
    AgentOutcome,
    AnswerClaim,
    AnswerDraft,
    ClaimKind,
    Evidence,
    EvidenceKind,
    IntentResult,
    ReplyType,
)
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.models.base import Base
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    RunStatus,
    TurnStatus,
)
from feature_assistant.models.models import (
    AnswerClaim as AnswerClaimRow,
    Citation,
    ClaimCitation,
    Conversation,
    Message,
    Run,
    RunEvent,
    Turn,
)
from feature_assistant.services.run_service import FinishDisposition, RunService


@pytest.mark.asyncio
async def test_rag_answer_persists_citation_and_claim_links() -> None:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    now = utcnow()
    async with session_factory() as session:
        session.add(
            Conversation(
                id="conv_rag",
                channel=ChannelType.WEB.value,
                owner_user_id="user_1",
                status=ConversationStatus.ACTIVE.value,
            )
        )
        session.add(
            Turn(
                id="turn_rag",
                conversation_id="conv_rag",
                status=TurnStatus.RUNNING.value,
                merged_question="user_click_cnt_1d 的定义？",
            )
        )
        run = Run(
            id="run_rag",
            turn_id="turn_rag",
            attempt_no=1,
            status=RunStatus.RUNNING.value,
            available_at=now,
            started_at=now,
            locked_until=now + timedelta(minutes=5),
            lease_token="lease_rag",
        )
        session.add(run)
        await session.commit()

        evidence = Evidence(
            evidence_id="ev_rag_1",
            kind=EvidenceKind.RAG_CHUNK,
            source_id="TABLE:features:user_click_cnt_1d",
            source_version="sha256-version",
            title="user_click_cnt_1d",
            snippet="近一天点击次数，单位次。",
            url=None,
            source_type="MANUAL",
            visibility="INTERNAL",
            trust="trusted",
            observed_at=now,
            tool_call_id="tc_rag",
        )
        outcome = AgentOutcome(
            outcome_type=ReplyType.ANSWER,
            intent=IntentResult(
                task_intent="feature_consultation",
                feature_route="existing",
                confidence=0.9,
                provenance="rule",
            ),
            draft=AnswerDraft(
                claims=[
                    AnswerClaim(
                        claim_id="c1",
                        kind=ClaimKind.DEFINITION,
                        text="user_click_cnt_1d 表示近一天点击次数，单位次。",
                        evidence_ids=[evidence.evidence_id],
                    )
                ]
            ),
            evidence=[evidence],
        )
        result = await RunService(session, get_settings()).finish_attempt(
            run_id=run.id,
            attempt_no=1,
            lease_token="lease_rag",
            outcome=outcome,
        )
        assert result.disposition is FinishDisposition.APPLIED
        assert result.run_status == RunStatus.SUCCEEDED.value

        message = await session.get(Message, run.answer_message_id)
        assert message is not None
        assert "[S1]" in message.content
        citation = await session.scalar(select(Citation).where(Citation.run_id == run.id))
        assert citation is not None
        assert citation.source_type == "MANUAL"
        assert citation.doc_version == "sha256-version"
        assert citation.evidence_kind == "RAG_CHUNK"
        claim = await session.scalar(select(AnswerClaimRow))
        assert claim is not None
        link = await session.scalar(select(ClaimCitation))
        assert link is not None
        assert link.answer_claim_id == claim.id
        assert link.citation_id == citation.id

    await engine.dispose()


@pytest.mark.asyncio
async def test_session_settlement_bounds_long_evidence_id() -> None:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    now = utcnow()
    async with session_factory() as session:
        session.add(
            Conversation(
                id="conv_long_id",
                channel=ChannelType.WEB.value,
                owner_user_id="user_1",
                status=ConversationStatus.ACTIVE.value,
            )
        )
        session.add(
            Turn(
                id="turn_long_id",
                conversation_id="conv_long_id",
                status=TurnStatus.RUNNING.value,
                merged_question="特征口径？",
            )
        )
        run = Run(
            id="run_long_id",
            turn_id="turn_long_id",
            attempt_no=1,
            status=RunStatus.RUNNING.value,
            available_at=now,
            started_at=now,
            locked_until=now + timedelta(minutes=5),
            lease_token="lease_long_id",
        )
        session.add(run)
        await session.commit()

        evidence = Evidence(
            evidence_id="ev_other",
            kind=EvidenceKind.RAG_CHUNK,
            source_id="doc_long",
            source_version="v1",
            title="非法引用",
            snippet="内容",
            source_type="MANUAL",
            visibility="INTERNAL",
            trust="trusted",
            observed_at=now,
        )
        outcome = AgentOutcome(
            outcome_type=ReplyType.ANSWER,
            intent=IntentResult(
                task_intent="feature_consultation",
                feature_route="existing",
                confidence=0.9,
                provenance="rule",
            ),
            draft=AnswerDraft(
                claims=[
                    AnswerClaim(
                        claim_id="c1",
                        kind=ClaimKind.DEFINITION,
                        text="特征定义",
                        evidence_ids=["x" * 70_000],
                    )
                ]
            ),
            evidence=[evidence],
        )
        result = await RunService(session, get_settings()).finish_attempt(
            run_id=run.id,
            attempt_no=1,
            lease_token="lease_long_id",
            outcome=outcome,
        )
        assert result.run_status == RunStatus.FAILED.value
        validation = await session.scalar(
            select(RunEvent).where(RunEvent.event_type == "VALIDATION_FINISHED")
        )
        assert validation is not None
        assert len(validation.payload["evidence_ids"][0]) == 256
        assert validation.payload["payload_truncated"] is True

    await engine.dispose()


@pytest.mark.asyncio
async def test_session_settlement_validation_failure_is_recorded() -> None:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    now = utcnow()
    async with session_factory() as session:
        session.add(
            Conversation(
                id="conv_invalid",
                channel=ChannelType.WEB.value,
                owner_user_id="user_1",
                status=ConversationStatus.ACTIVE.value,
            )
        )
        session.add(
            Turn(
                id="turn_invalid",
                conversation_id="conv_invalid",
                status=TurnStatus.RUNNING.value,
                merged_question="特征口径？",
            )
        )
        run = Run(
            id="run_invalid",
            turn_id="turn_invalid",
            attempt_no=1,
            status=RunStatus.RUNNING.value,
            available_at=now,
            started_at=now,
            locked_until=now + timedelta(minutes=5),
            lease_token="lease_invalid",
        )
        session.add(run)
        await session.commit()

        evidence = Evidence(
            evidence_id="ev_invalid",
            kind=EvidenceKind.RAG_CHUNK,
            source_id="doc_invalid",
            source_version="v1",
            title="非法来源",
            snippet="内容",
            source_type="X" * 21,
            visibility="INTERNAL",
            trust="trusted",
            observed_at=now,
        )
        outcome = AgentOutcome(
            outcome_type=ReplyType.ANSWER,
            intent=IntentResult(
                task_intent="feature_consultation",
                feature_route="existing",
                confidence=0.9,
                provenance="rule",
            ),
            draft=AnswerDraft(
                claims=[
                    AnswerClaim(
                        claim_id="c1",
                        kind=ClaimKind.DEFINITION,
                        text="特征定义",
                        evidence_ids=[evidence.evidence_id],
                    )
                ]
            ),
            evidence=[evidence],
        )
        result = await RunService(session, get_settings()).finish_attempt(
            run_id=run.id,
            attempt_no=1,
            lease_token="lease_invalid",
            outcome=outcome,
        )
        assert result.run_status == RunStatus.FAILED.value
        validation = await session.scalar(
            select(RunEvent).where(RunEvent.event_type == "VALIDATION_FINISHED")
        )
        assert validation is not None
        assert validation.payload["side"] == "session_settlement"
        assert validation.payload["result"] == "DEGRADED"
        assert validation.payload["error_code"] == "INVALID_SOURCE_TYPE"
        assert await session.scalar(select(Citation)) is None
        assert await session.scalar(select(AnswerClaimRow)) is None

    await engine.dispose()
