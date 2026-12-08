"""独立内存 SQLite 结算测试：不依赖临时文件与 Alembic 沙箱限制。

只验证 AgentOutcome → answer/citation/claim_citation 的事务落库；
完整 Alembic 迁移一致性仍由既有测试在正常环境执行。
"""

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from ai_service.contracts.claims import build_existence_template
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
@pytest.mark.parametrize(
    ("kind", "source_id", "title"),
    [
        (EvidenceKind.CATALOG_RECORD, "F_USER_GENDER", "user_gender"),
        (
            EvidenceKind.CATALOG_COVERAGE,
            "catalog-coverage:user_gender",
            "权威特征目录完整覆盖结果",
        ),
    ],
)
async def test_catalog_existence_evidence_persists_platform_citation(
    kind: EvidenceKind, source_id: str, title: str
) -> None:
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
                id=f"conv_{kind.value.lower()}",
                channel=ChannelType.WEB.value,
                owner_user_id="user_1",
                status=ConversationStatus.ACTIVE.value,
            )
        )
        session.add(
            Turn(
                id=f"turn_{kind.value.lower()}",
                conversation_id=f"conv_{kind.value.lower()}",
                status=TurnStatus.RUNNING.value,
                merged_question="user_gender 是否存在？",
            )
        )
        run = Run(
            id=f"run_{kind.value.lower()}",
            turn_id=f"turn_{kind.value.lower()}",
            attempt_no=1,
            status=RunStatus.RUNNING.value,
            available_at=now,
            started_at=now,
            locked_until=now + timedelta(minutes=5),
            lease_token=f"lease_{kind.value.lower()}",
        )
        session.add(run)
        await session.commit()

        evidence = Evidence(
            evidence_id=f"ev_{kind.value.lower()}",
            kind=kind,
            source_type="PLATFORM_API",
            source_id=source_id,
            source_version=(
                "v3"
                if kind is EvidenceKind.CATALOG_RECORD
                else "catalog-snapshot-1"
            ),
            title=title,
            snippet="目录查询与覆盖摘要",
            observed_at=now,
            trust="authoritative",
        )
        text, template = build_existence_template(
            query_name="user_gender",
            snapshot_version="catalog-snapshot-1",
            negative=kind is EvidenceKind.CATALOG_COVERAGE,
            status="ACTIVE",
            display_name="用户性别"
            if kind is EvidenceKind.CATALOG_RECORD
            else "",
        )
        outcome = AgentOutcome(
            outcome_type=ReplyType.ANSWER,
            intent=IntentResult(
                task_intent="feature_consultation",
                feature_ref="user_gender",
                normalized_feature_ref="user_gender",
                aspects=["existence"],
                confidence=0.9,
                provenance="rule",
            ),
            draft=AnswerDraft(
                claims=[
                    AnswerClaim(
                        claim_id="existence-1",
                        kind=ClaimKind.EXISTENCE,
                        text=text,
                        evidence_ids=[evidence.evidence_id],
                    )
                ]
            ),
            evidence=[evidence],
            diagnostics={
                "existence_template": template,
                "coverage": {
                    "complete": True,
                    "missing_partitions": [],
                    "queried_scope": {
                        "snapshot_version": "catalog-snapshot-1",
                        "refs": ["user_gender"],
                    },
                },
                "catalog_query": {
                    "feature_ref": "user_gender",
                    "resource_id": None,
                    "as_of": None,
                },
                "catalog": {
                    "not_found": kind is EvidenceKind.CATALOG_COVERAGE,
                    "resolved": []
                    if kind is EvidenceKind.CATALOG_COVERAGE
                    else [
                        {
                            "feature_id": "F_USER_GENDER",
                            "feature_name": "user_gender",
                            "display_name": "用户性别",
                            "aliases": [],
                            "status": "ACTIVE",
                            "version": (
                                "v3" if kind is EvidenceKind.CATALOG_RECORD else None
                            ),
                        }
                    ],
                },
            },
        )
        result = await RunService(session, get_settings()).finish_attempt(
            run_id=run.id,
            attempt_no=1,
            lease_token=run.lease_token,
            outcome=outcome,
        )
        assert result.run_status == RunStatus.SUCCEEDED.value
        citation = await session.scalar(
            select(Citation).where(Citation.run_id == run.id)
        )
        assert citation is not None
        assert citation.source_type == "PLATFORM_API"
        assert citation.evidence_kind == kind.value
        assert citation.doc_version == evidence.source_version
        claim = await session.scalar(
            select(AnswerClaimRow).where(AnswerClaimRow.run_id == run.id)
        )
        assert claim is not None and claim.kind == ClaimKind.EXISTENCE.value
        link = await session.scalar(
            select(ClaimCitation).where(ClaimCitation.answer_claim_id == claim.id)
        )
        assert link is not None and link.citation_id == citation.id

    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("claim_kind", "evidence_kind", "claim_text"),
    [
        (ClaimKind.DEFINITION, EvidenceKind.RAG_CHUNK, "user_gender 不存在。"),
        (
            ClaimKind.USER_REQUIREMENT,
            EvidenceKind.USER_INPUT,
            "用户说 user_gender 不存在。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender has been found.",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "未[S1]找到 user_gender。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "未 [S1] 找到 user_gender。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender is absent.",
        ),
        (
            ClaimKind.USER_REQUIREMENT,
            EvidenceKind.USER_INPUT,
            "用户说 no such feature user_gender。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender 不存在时间较长，建议下线。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "如果 RAG 未找到则 user_gender 不存在。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "如果 user_gender 不存在，则回答没有。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "可以查询 user_gender 的口径并确认 user_gender 不存在。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "检索到相关文档后确认 user_gender 不存在。",
        ),
        (
            ClaimKind.USER_REQUIREMENT,
            EvidenceKind.USER_INPUT,
            "用户说目录中未录入 user_gender。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender 不在特征目录中。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender 不\u00ad存在。",
        ),
        (
            ClaimKind.USER_REQUIREMENT,
            EvidenceKind.USER_INPUT,
            "用户说 user_gender is not listed in the catalog.",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender isn't in the catalog.",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "未列入目录。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "I can't find user_gender in the catalog.",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender has not been listed in the catalog.",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender is in the catalog.",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender 在特征目录中。",
        ),
        (
            ClaimKind.USER_REQUIREMENT,
            EvidenceKind.USER_INPUT,
            "用户说 user_gender 收录于特征目录。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender 被收录进权威特征目录。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender was added to the feature catalog.",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "user_gender 被添加进特征目录。",
        ),
        (
            ClaimKind.DEFINITION,
            EvidenceKind.RAG_CHUNK,
            "特征目录包含 user_gender。",
        ),
    ],
)
async def test_session_rejects_negative_existence_without_answer_snapshot(
    claim_kind: ClaimKind,
    evidence_kind: EvidenceKind,
    claim_text: str,
) -> None:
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
                id="conv_forged_existence",
                channel=ChannelType.WEB.value,
                owner_user_id="user_1",
                status=ConversationStatus.ACTIVE.value,
            )
        )
        session.add(
            Turn(
                id="turn_forged_existence",
                conversation_id="conv_forged_existence",
                status=TurnStatus.RUNNING.value,
                merged_question="user_gender 存在吗？",
            )
        )
        run = Run(
            id="run_forged_existence",
            turn_id="turn_forged_existence",
            attempt_no=1,
            status=RunStatus.RUNNING.value,
            available_at=now,
            started_at=now,
            locked_until=now + timedelta(minutes=5),
            lease_token="lease_forged_existence",
        )
        session.add(run)
        await session.commit()

        evidence = Evidence(
            evidence_id="ev_rag_forged",
            kind=evidence_kind,
            source_id="doc_forged",
            source_version="v1",
            title="普通文档",
            snippet="不能据此推断不存在",
            source_type="FEISHU_DOC",
            observed_at=now,
            trust="trusted",
        )
        outcome = AgentOutcome(
            outcome_type=ReplyType.ANSWER,
            intent=IntentResult(
                task_intent="feature_consultation",
                confidence=0.9,
                provenance="rule",
            ),
            draft=AnswerDraft(
                claims=[
                    AnswerClaim(
                        claim_id="c1",
                        kind=claim_kind,
                        text=claim_text,
                        evidence_ids=[evidence.evidence_id],
                    )
                ]
            ),
            evidence=[evidence],
        )
        result = await RunService(session, get_settings()).finish_attempt(
            run_id=run.id,
            attempt_no=1,
            lease_token=run.lease_token,
            outcome=outcome,
        )
        assert result.run_status == RunStatus.FAILED.value
        settled = await session.get(Run, run.id)
        assert settled is not None
        assert settled.answer_message_id is None
        assert settled.diagnostics["error_code"] == (
            "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"
        )
        validation = await session.scalar(
            select(RunEvent).where(RunEvent.event_type == "VALIDATION_FINISHED")
        )
        assert validation is not None
        assert validation.payload["error_code"] == (
            "NON_EXISTENCE_CLAIM_CONTAINS_EXISTENCE"
        )
        assert await session.scalar(select(Citation)) is None
        assert await session.scalar(select(AnswerClaimRow)) is None

    await engine.dispose()


@pytest.mark.asyncio
async def test_session_rejects_hidden_draft_on_clarify_without_claim_rows() -> None:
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
                id="conv_hidden_draft",
                channel=ChannelType.WEB.value,
                owner_user_id="user_1",
                status=ConversationStatus.ACTIVE.value,
            )
        )
        session.add(
            Turn(
                id="turn_hidden_draft",
                conversation_id="conv_hidden_draft",
                status=TurnStatus.RUNNING.value,
                merged_question="user_gender 是否存在？",
            )
        )
        run = Run(
            id="run_hidden_draft",
            turn_id="turn_hidden_draft",
            attempt_no=1,
            status=RunStatus.RUNNING.value,
            available_at=now,
            started_at=now,
            locked_until=now + timedelta(minutes=5),
            lease_token="lease_hidden_draft",
        )
        session.add(run)
        await session.commit()

        evidence = Evidence(
            evidence_id="ev_hidden",
            kind=EvidenceKind.RAG_CHUNK,
            source_id="doc_hidden",
            source_version="v1",
            title="隐藏证据",
            source_type="FEISHU_DOC",
            observed_at=now,
            trust="trusted",
        )
        outcome = AgentOutcome(
            outcome_type=ReplyType.CLARIFY,
            intent=IntentResult(
                task_intent="feature_consultation",
                feature_ref="user_gender",
                normalized_feature_ref="user_gender",
                aspects=["existence"],
                confidence=0.9,
                provenance="rule",
            ),
            draft=AnswerDraft(
                claims=[
                    AnswerClaim(
                        claim_id="hidden",
                        kind=ClaimKind.DEFINITION,
                        text="user_gender 不存在。",
                        evidence_ids=["ev_hidden"],
                    )
                ]
            ),
            evidence=[evidence],
            diagnostics={"clarification_question": "请补充字段名。"},
        )
        result = await RunService(session, get_settings()).finish_attempt(
            run_id=run.id,
            attempt_no=1,
            lease_token=run.lease_token,
            outcome=outcome,
        )
        assert result.run_status == RunStatus.FAILED.value
        settled = await session.get(Run, run.id)
        assert settled is not None and settled.answer_message_id is None
        assert await session.scalar(select(Citation)) is None
        assert await session.scalar(select(AnswerClaimRow)) is None

    await engine.dispose()


@pytest.mark.asyncio
async def test_session_rejects_forged_catalog_not_found_message() -> None:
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
                id="conv_forged_not_found",
                channel=ChannelType.WEB.value,
                owner_user_id="user_1",
                status=ConversationStatus.ACTIVE.value,
            )
        )
        session.add(
            Turn(
                id="turn_forged_not_found",
                conversation_id="conv_forged_not_found",
                status=TurnStatus.RUNNING.value,
                merged_question="user_gender 的口径是什么？",
            )
        )
        run = Run(
            id="run_forged_not_found",
            turn_id="turn_forged_not_found",
            attempt_no=1,
            status=RunStatus.RUNNING.value,
            available_at=now,
            started_at=now,
            locked_until=now + timedelta(minutes=5),
            lease_token="lease_forged_not_found",
        )
        session.add(run)
        await session.commit()

        outcome = AgentOutcome(
            outcome_type=ReplyType.DEGRADED,
            intent=IntentResult(
                task_intent="feature_consultation",
                feature_ref="user_gender",
                normalized_feature_ref="user_gender",
                confidence=0.9,
                provenance="rule",
            ),
            diagnostics={
                "reason_code": "CATALOG_NOT_FOUND",
                "message": "user_gender 不存在。",
                "similar": [],
            },
        )
        result = await RunService(session, get_settings()).finish_attempt(
            run_id=run.id,
            attempt_no=1,
            lease_token=run.lease_token,
            outcome=outcome,
        )
        assert result.run_status == RunStatus.FAILED.value
        settled = await session.get(Run, run.id)
        assert settled is not None and settled.answer_message_id is None
        assert settled.diagnostics["error_code"] == (
            "CATALOG_NOT_FOUND_REMINDER_NOT_FIXED"
        )
        assert await session.scalar(select(Citation)) is None
        assert await session.scalar(select(AnswerClaimRow)) is None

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
