"""内部 run 诊断 API：跨 attempt 时间线、claim-evidence 与鉴权。

使用独立内存 SQLite + create_all，规避当前沙箱 Alembic 文件库限制；
这不替代 PostgreSQL 或 Alembic 迁移一致性验证。
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory as DefaultSessionFactory
from feature_assistant.models.base import Base
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    RunStatus,
    TurnStatus,
)
from feature_assistant.models.models import (
    AnswerClaim,
    Citation,
    ClaimCitation,
    Conversation,
    Message,
    Run,
    RunEvent,
    Turn,
)
from feature_assistant.routers import internal_agent
from feature_assistant.routers.internal_agent import router
from feature_assistant.services.run_diagnostics import RunDiagnosticsService

AUTH = {"Authorization": "Bearer test-internal-token"}


@pytest.fixture
async def diagnostic_db():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = utcnow()
    async with factory() as session:
        conversation = Conversation(
            id="conv_diag",
            channel=ChannelType.WEB.value,
            owner_user_id="user_1",
            status=ConversationStatus.ACTIVE.value,
        )
        turn = Turn(
            id="turn_diag",
            conversation_id="conv_diag",
            status=TurnStatus.COMPLETED.value,
            merged_question="特征定义和单位？",
        )
        session.add_all([conversation, turn])
        await session.flush()
        first = Run(
            id="run_diag_1",
            turn_id=turn.id,
            attempt_no=1,
            status=RunStatus.FAILED.value,
            trace_id="trace_diag",
            available_at=now,
            started_at=now,
            finished_at=now,
            last_error="EVIDENCE_NOT_FOUND",
            diagnostics={"error_code": "EVIDENCE_NOT_FOUND"},
            created_at=now,
        )
        second = Run(
            id="run_diag_2",
            turn_id=turn.id,
            attempt_no=2,
            status=RunStatus.SUCCEEDED.value,
            trace_id="trace_diag",
            outcome_type="ANSWER",
            provider="openai_compatible",
            model="test-model",
            prompt_tokens=12,
            completion_tokens=5,
            available_at=now,
            started_at=now,
            finished_at=now,
            created_at=now + timedelta(seconds=1),
        )
        session.add_all([first, second])
        await session.flush()
        answer = Message(
            id="msg_answer",
            conversation_id=conversation.id,
            turn_id=turn.id,
            direction="OUTBOUND",
            sender_type="BOT",
            sender_ref="bot",
            sender_name="助手",
            content="该特征表示点击次数。[S1]\n单位为次。[S2]",
            status="SENT",
            created_at=now,
        )
        second.answer_message_id = answer.id
        session.add(answer)
        await session.flush()
        session.add_all(
            [
                RunEvent(
                    event_id="evt_1",
                    turn_id=turn.id,
                    run_id=first.id,
                    attempt_no=1,
                    client_seq=1,
                    seq=1,
                    event_type="VALIDATION_FINISHED",
                    payload={
                        "check_name": "claim_verifier",
                        "error_code": "EVIDENCE_NOT_FOUND",
                        "result": "DEGRADED",
                        "attempt_no": 1,
                        "repair_index": 0,
                        "duration_ms": 2,
                        "claim_id": "c1",
                        "evidence_ids": ["missing"],
                    },
                    created_at=now,
                ),
                RunEvent(
                    event_id="evt_2",
                    turn_id=turn.id,
                    run_id=second.id,
                    attempt_no=2,
                    client_seq=1,
                    seq=2,
                    event_type="VALIDATION_FINISHED",
                    payload={
                        "check_name": "claim_verifier",
                        "error_code": "NONE",
                        "result": "REPAIRED",
                        "attempt_no": 2,
                        "repair_index": 1,
                        "duration_ms": 3,
                    },
                    created_at=now,
                ),
                RunEvent(
                    event_id="evt_3",
                    turn_id=turn.id,
                    run_id=second.id,
                    attempt_no=2,
                    client_seq=2,
                    seq=3,
                    event_type="MODEL_CALL_FINISHED",
                    payload={
                        "status": "OK",
                        "duration_ms": 10,
                        "call_index": 2,
                        "repair_index": 1,
                        "attempt_no": 2,
                        "model": "test-model",
                        "prompt_version": "structured-claims-v1",
                        "contract_version": "test-contract",
                        "input_tokens": 12,
                        "output_tokens": 5,
                    },
                    created_at=now,
                ),
            ]
        )
        citations = [
            Citation(
                id="cite_1",
                run_id=second.id,
                source_type="MANUAL",
                source_id="TABLE:features:click",
                title="点击特征",
                doc_version="sha256-v1",
                snippet="点击次数，单位次。",
                rank=1,
                evidence_kind="RAG_CHUNK",
                visibility="INTERNAL",
                trust="TRUSTED",
                observed_at=now,
                created_at=now,
            ),
            Citation(
                id="cite_2",
                run_id=second.id,
                source_type="SQL",
                source_id="sql/click.sql",
                title="click.sql",
                doc_version="commit-2",
                rank=2,
                evidence_kind="RAG_CHUNK",
                visibility="RESTRICTED",
                trust="TRUSTED",
                observed_at=now,
                created_at=now,
            ),
        ]
        session.add_all(citations)
        await session.flush()
        claims = [
            AnswerClaim(
                id="claim_row_1",
                run_id=second.id,
                claim_id="c1",
                kind="definition",
                text="该特征表示点击次数。",
                position=1,
                created_at=now,
            ),
            AnswerClaim(
                id="claim_row_2",
                run_id=second.id,
                claim_id="c2",
                kind="unit",
                text="单位为次。",
                position=2,
                created_at=now,
            ),
        ]
        session.add_all(claims)
        await session.flush()
        session.add_all(
            [
                ClaimCitation(
                    id="cc_1",
                    answer_claim_id=claims[0].id,
                    citation_id=citations[0].id,
                    created_at=now,
                ),
                ClaimCitation(
                    id="cc_2",
                    answer_claim_id=claims[1].id,
                    citation_id=citations[1].id,
                    created_at=now,
                ),
            ]
        )
        await session.commit()

    yield factory
    await engine.dispose()


async def _client(factory) -> AsyncClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_settings] = lambda: Settings(
        internal_service_token="test-internal-token"
    )
    # 内部路由使用模块级 SessionFactory，而非 get_session 依赖。
    internal_agent.SessionFactory = factory
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test")


async def test_run_and_trace_diagnostics_assemble_evidence(diagnostic_db) -> None:
    async with diagnostic_db() as session:
        by_run = await RunDiagnosticsService(session).get_by_run("run_diag_1")
        by_trace = await RunDiagnosticsService(session).get_by_trace("trace_diag")

    assert [run.run_id for run in by_run.runs] == ["run_diag_1", "run_diag_2"]
    assert [run.attempt_no for run in by_trace.runs] == [1, 2]
    first, second = by_run.runs
    assert first.last_error == "EVIDENCE_NOT_FOUND"
    assert first.validations[0].claim_id == "c1"
    assert first.validations[0].evidence_ids == ["missing"]
    assert second.repair_count == 1
    assert second.validations[0].result == "REPAIRED"
    assert second.model == "test-model"
    assert second.prompt_tokens == 12
    assert second.answer is not None and "[S1]" in second.answer.text
    assert second.outcome_digest and len(second.outcome_digest) == 16
    assert [claim.claim_id for claim in second.claims] == ["c1", "c2"]
    assert second.claims[0].evidence[0].doc_version == "sha256-v1"
    assert second.claims[1].evidence[0].visibility == "RESTRICTED"
    assert second.claims[1].evidence[0].trust == "TRUSTED"
    assert [event.seq for event in second.events] == [2, 3]


async def test_failed_repair_still_counts_as_one_attempt(diagnostic_db) -> None:
    async with diagnostic_db() as session:
        event = RunEvent(
            event_id="evt_failed_repair",
            turn_id="turn_diag",
            run_id="run_diag_2",
            attempt_no=2,
            client_seq=99,
            seq=99,
            event_type="VALIDATION_FINISHED",
            payload={
                "check_name": "claim_verifier",
                "error_code": "EVIDENCE_NOT_FOUND",
                "result": "DEGRADED",
                "attempt_no": 2,
                "repair_index": 1,
                "duration_ms": 1,
            },
            created_at=utcnow(),
        )
        session.add(event)
        await session.commit()
        response = await RunDiagnosticsService(session).get_by_run("run_diag_2")
    second = next(run for run in response.runs if run.run_id == "run_diag_2")
    assert second.repair_count == 1


async def test_run_query_covers_same_trace_across_turns(diagnostic_db) -> None:
    now = utcnow()
    async with diagnostic_db() as session:
        other_turn = Turn(
            id="turn_diag_other",
            conversation_id="conv_diag",
            status=TurnStatus.RUNNING.value,
            merged_question="第二个 turn",
            created_at=now + timedelta(seconds=2),
        )
        other_run = Run(
            id="run_diag_other",
            turn_id=other_turn.id,
            attempt_no=1,
            status=RunStatus.RUNNING.value,
            trace_id="trace_diag",
            available_at=now,
            started_at=now,
            created_at=now + timedelta(seconds=2),
        )
        session.add_all([other_turn, other_run])
        await session.commit()
        response = await RunDiagnosticsService(session).get_by_run("run_diag_1")
    assert {run.run_id for run in response.runs} == {
        "run_diag_1",
        "run_diag_2",
        "run_diag_other",
    }
    assert {turn.turn_id for turn in response.turns} == {
        "turn_diag",
        "turn_diag_other",
    }


async def test_per_run_event_and_claim_limits_mark_truncated(diagnostic_db) -> None:
    now = utcnow()
    async with diagnostic_db() as session:
        await session.execute(
            RunEvent.__table__.delete().where(RunEvent.run_id == "run_diag_2")
        )
        await session.execute(
            AnswerClaim.__table__.delete().where(AnswerClaim.run_id == "run_diag_2")
        )
        session.add_all(
            [
                RunEvent(
                    event_id=f"evt_bulk_{index}",
                    turn_id="turn_diag",
                    run_id="run_diag_2",
                    attempt_no=2,
                    client_seq=index,
                    seq=1000 + index,
                    event_type="PHASE_CHANGED",
                    payload={"to_phase": "GATHER"},
                    created_at=now,
                )
                for index in range(1001)
            ]
        )
        session.add_all(
            [
                AnswerClaim(
                    id=f"claim_bulk_{index}",
                    run_id="run_diag_2",
                    claim_id=f"c{index}",
                    kind="definition",
                    text=f"claim {index}",
                    position=index,
                    created_at=now,
                )
                for index in range(101)
            ]
        )
        await session.commit()
        response = await RunDiagnosticsService(session).get_by_run("run_diag_2")

    second = next(run for run in response.runs if run.run_id == "run_diag_2")
    assert len(second.events) == 1000
    assert len(second.claims) == 100
    assert second.events_truncated is True
    assert second.claims_truncated is True
    assert response.truncated is True


async def test_diagnostics_do_not_load_unrelated_relationship_tables(diagnostic_db) -> None:
    statements: list[str] = []

    def capture(*args) -> None:
        statements.append(str(args[2]))

    sync_engine = diagnostic_db.kw["bind"].sync_engine
    event.listen(sync_engine, "before_cursor_execute", capture)
    try:
        async with diagnostic_db() as session:
            await RunDiagnosticsService(session).get_by_run("run_diag_1")
    finally:
        event.remove(sync_engine, "before_cursor_execute", capture)

    sql = "\n".join(statements).lower()
    assert "from messages" not in sql or "where messages.id in" in sql
    assert "from turn_messages" not in sql
    assert sql.count("from citations") == 1


async def test_legacy_trace_falls_back_to_turn_id(diagnostic_db) -> None:
    async with diagnostic_db() as session:
        run = await session.get(Run, "run_diag_1")
        run.trace_id = None
        await session.commit()
        response = await RunDiagnosticsService(session).get_by_trace("turn_diag")
    assert response.trace_id == "turn_diag"
    assert len(response.runs) == 2


async def test_selection_token_is_masked_in_diagnostics(diagnostic_db) -> None:
    async with diagnostic_db() as session:
        run = await session.get(Run, "run_diag_1")
        run.diagnostics = {
            "reason_code": "FEATURE_AMBIGUOUS",
            "candidates": [
                {
                    "candidate_id": "f1",
                    "feature_key": "derived:profile:user_gender",
                    "selection_token": "body.signature",
                }
            ],
        }
        await session.commit()
        response = await RunDiagnosticsService(session).get_by_run("run_diag_1")
    first = next(item for item in response.runs if item.run_id == "run_diag_1")
    candidate = first.diagnostics["candidates"][0]
    assert candidate["selection_token"] == "***"
    assert candidate["feature_key"] == "derived:profile:user_gender"


async def test_non_mapping_event_payload_is_safely_projected(diagnostic_db) -> None:
    for payload in (["bad"], "bad", 123):
        async with diagnostic_db() as session:
            event = await session.get(RunEvent, "evt_1")
            assert event is not None
            event.payload = payload
            await session.commit()
            response = await RunDiagnosticsService(session).get_by_run("run_diag_1")

        first = next(run for run in response.runs if run.run_id == "run_diag_1")
        projected = next(event for event in first.events if event.event_id == "evt_1")
        assert projected.payload == {}
        assert projected.event_type == "VALIDATION_FINISHED"
        assert projected.seq == 1


async def test_diagnostics_api_auth_params_404_and_read_only(diagnostic_db) -> None:
    client = await _client(diagnostic_db)
    before_runs = await _count(diagnostic_db, Run)
    before_events = await _count(diagnostic_db, RunEvent)
    before_messages = await _count(diagnostic_db, Message)

    unauthorized = await client.get("/internal/v1/agent/diagnostics?run_id=run_diag_1")
    assert unauthorized.status_code == 401
    missing = await client.get(
        "/internal/v1/agent/diagnostics", headers=AUTH
    )
    both = await client.get(
        "/internal/v1/agent/diagnostics?run_id=run_diag_1&trace_id=trace_diag",
        headers=AUTH,
    )
    assert missing.status_code == 400
    assert both.status_code == 400
    oversized_unauthorized = await client.get(
        "/internal/v1/agent/diagnostics?run_id=" + "x" * 100
    )
    assert oversized_unauthorized.status_code == 401
    oversized_authorized = await client.get(
        "/internal/v1/agent/diagnostics?run_id=" + "x" * 100, headers=AUTH
    )
    assert oversized_authorized.status_code == 422
    not_found = await client.get(
        "/internal/v1/agent/diagnostics?run_id=run_missing", headers=AUTH
    )
    assert not_found.status_code == 404
    assert not_found.json()["detail"]["error_code"] == "RUN_NOT_FOUND"

    response = await client.get(
        "/internal/v1/agent/diagnostics?trace_id=trace_diag", headers=AUTH
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["query"] == {"run_id": None, "trace_id": "trace_diag"}
    assert len(body["runs"]) == 2
    assert body["runs"][1]["claims"][0]["evidence"][0]["citation_id"] == "cite_1"

    assert await _count(diagnostic_db, Run) == before_runs
    assert await _count(diagnostic_db, RunEvent) == before_events
    assert await _count(diagnostic_db, Message) == before_messages
    await client.aclose()
    internal_agent.SessionFactory = DefaultSessionFactory


async def _count(factory, model) -> int:
    async with factory() as session:
        return int(await session.scalar(select(func.count()).select_from(model)) or 0)
