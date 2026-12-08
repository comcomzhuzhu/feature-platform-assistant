"""Web 选择闭环：候选 token 下发、原问题恢复、幂等与 Worker 透传。

本文件使用独立内存 SQLite + create_all，并以 ``--noconftest`` 运行；这是为了
绕开本机已知的 SQLite 文件 Alembic DDL 沙箱限制，不替代 PostgreSQL/迁移回归。
"""

import os

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["INTERNAL_SERVICE_TOKEN"] = "test-internal-token"
os.environ["JWT_SECRET"] = "test-jwt-secret-with-at-least-32-characters"

from collections.abc import AsyncIterator

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from feature_assistant.app import app
from feature_assistant.common.settings import get_settings
from feature_assistant.dependencies import get_session
from feature_assistant.models import Base
from feature_assistant.models.models import Message, Turn
from feature_assistant.schemas.agent_runtime import (
    AgentExecutionResult,
    AgentOutcome,
    IntentResult,
    ReplyType,
)
from feature_assistant.services.feature_selection import issue_selection_token
from feature_assistant.services.run_service import RunService
from feature_assistant.worker.run_worker import RunWorker
from tests.auth_helpers import auth_headers


@pytest_asyncio.fixture
async def session_factory() -> AsyncIterator:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest_asyncio.fixture
async def client(session_factory) -> AsyncIterator[AsyncClient]:
    async def _session():
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_session] = _session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def ask(client: AsyncClient):
    async def _ask(question: str, user_id: str = "algo-a", **extra) -> dict:
        response = await client.post(
            "/api/v1/chat/messages",
            json={"question": question, **extra},
            headers=auth_headers(user_id),
        )
        assert response.status_code == 202, response.text
        return response.json()

    return _ask


def _clarify_outcome() -> AgentOutcome:
    return AgentOutcome(
        outcome_type=ReplyType.CLARIFY,
        intent=IntentResult(
            task_intent="feature_consultation",
            confidence=0.8,
            provenance="rule",
        ),
        diagnostics={
            "clarification_question": "你指的是以下哪个特征？",
            "reason_code": "FEATURE_AMBIGUOUS",
            "feature_ref": "user_gender",
            "selection_required": True,
            "candidates": [
                {
                    "candidate_id": "f1",
                    "feature_key": "derived:profile:user_gender",
                    "resource_id": "table_a",
                    "feature_id": "",
                    "display_name": "用户性别",
                    "feature_name": "user_gender",
                    "domain": "profile",
                    "owner": "owner_a",
                    "status": "ACTIVE",
                }
            ],
        },
    )


async def _finish_clarify(ask, session_factory) -> dict:
    asked = await ask("user_gender 的定义？")
    async with session_factory() as session:
        service = RunService(session)
        claimed = await service.claim_next()
        assert claimed is not None
        result = await service.finish_attempt(
            run_id=claimed.run_id,
            attempt_no=claimed.attempt_no,
            lease_token=claimed.lease_token or "",
            outcome=_clarify_outcome(),
        )
        assert result.run_status == "SUCCEEDED"
    return asked


async def test_web_candidate_token_and_selection_reaches_agent(
    client, ask, session_factory
) -> None:
    asked = await _finish_clarify(ask, session_factory)
    response = await client.get(
        f"/api/v1/chat/turns/{asked['turn_id']}",
        headers=auth_headers("algo-a"),
    )
    assert response.status_code == 200
    run = response.json()["runs"][0]
    candidate = run["diagnostics"]["candidates"][0]
    assert candidate["feature_key"] == "derived:profile:user_gender"
    assert candidate["selection_token"]
    assert "snippet" not in candidate
    assert "raw_payload" not in run["diagnostics"]

    captured = []

    class _Client:
        async def execute(self, request):
            captured.append(request)
            return AgentExecutionResult(
                outcome=AgentOutcome(
                    outcome_type=ReplyType.DEGRADED,
                    intent=IntentResult(
                        task_intent="knowledge_qa",
                        confidence=0.0,
                        provenance="rule",
                    ),
                )
            )

    worker = RunWorker(session_factory, get_settings(), _Client())

    selection_payload = {
        "question": "ignored",
        "conversation_id": asked["conversation_id"],
        "feature_selection": {
            "feature_key": candidate["feature_key"],
            "resource_id": candidate["resource_id"],
            "selection_token": candidate["selection_token"],
        },
    }
    selected = await client.post(
        "/api/v1/chat/messages",
        json=selection_payload,
        headers=auth_headers("algo-a"),
    )
    assert selected.status_code == 202, selected.text
    body = selected.json()
    assert body["turn_id"] != asked["turn_id"]

    duplicate = await client.post(
        "/api/v1/chat/messages",
        json=selection_payload,
        headers=auth_headers("algo-a"),
    )
    assert duplicate.status_code == 202
    assert duplicate.json()["turn_id"] == body["turn_id"]

    assert await worker.run_once() is True
    assert len(captured) == 1
    request = captured[0]
    assert request.question == "user_gender 的定义？"
    assert request.feature_selection.feature_key == candidate["feature_key"]
    assert request.feature_selection.resource_id == "table_a"
    assert request.feature_selection.source_turn_id == asked["turn_id"]
    assert candidate["selection_token"] not in str(request.model_dump())

    async with session_factory() as session:
        turn = await session.get(Turn, body["turn_id"])
        inbound = await session.scalar(
            select(Message).where(
                Message.turn_id == turn.id,
                Message.direction == "INBOUND",
            )
        )
        assert turn.merged_question == "user_gender 的定义？"
        assert inbound.content == "我选择了上述特征，请继续回答原问题"
        assert "selection_token" not in (inbound.raw_payload or {})
        assert "selection_token" not in (
            (inbound.raw_payload or {}).get("feature_selection") or {}
        )


async def test_deprecated_choice_matches_status_specific_candidate(
    client, ask, session_factory
) -> None:
    outcome = _clarify_outcome()
    outcome.diagnostics["candidates"].append(
        {
            **outcome.diagnostics["candidates"][0],
            "candidate_id": "f2",
            "status": "DEPRECATED",
        }
    )
    asked = await ask("user_gender 的定义？")
    async with session_factory() as session:
        service = RunService(session)
        claimed = await service.claim_next()
        assert claimed is not None
        await service.finish_attempt(
            run_id=claimed.run_id,
            attempt_no=claimed.attempt_no,
            lease_token=claimed.lease_token or "",
            outcome=outcome,
        )

    detail = await client.get(
        f"/api/v1/chat/turns/{asked['turn_id']}",
        headers=auth_headers("algo-a"),
    )
    candidates = detail.json()["runs"][0]["diagnostics"]["candidates"]
    deprecated = next(item for item in candidates if item["status"] == "DEPRECATED")
    response = await client.post(
        "/api/v1/chat/messages",
        json={
            "conversation_id": asked["conversation_id"],
            "question": "继续",
            "feature_selection": {
                "feature_key": deprecated["feature_key"],
                "resource_id": deprecated["resource_id"],
                "status": "DEPRECATED",
                "selection_token": deprecated["selection_token"],
            },
        },
        headers=auth_headers("algo-a"),
    )
    assert response.status_code == 202, response.text

    duplicate = await client.post(
        "/api/v1/chat/messages",
        json={
            "conversation_id": asked["conversation_id"],
            "question": "继续",
            "feature_selection": {
                "feature_key": deprecated["feature_key"],
                "resource_id": deprecated["resource_id"],
                # 旧客户端省略 status 也应采用 token 中已验签的状态。
                "selection_token": deprecated["selection_token"],
            },
        },
        headers=auth_headers("algo-a"),
    )
    assert duplicate.status_code == 202
    assert duplicate.json()["turn_id"] == response.json()["turn_id"]


async def test_malformed_candidates_do_not_crash_selection(
    client, ask, session_factory
) -> None:
    asked = await _finish_clarify(ask, session_factory)
    detail = await client.get(
        f"/api/v1/chat/turns/{asked['turn_id']}",
        headers=auth_headers("algo-a"),
    )
    candidate = detail.json()["runs"][0]["diagnostics"]["candidates"][0]
    payload = {
        "conversation_id": asked["conversation_id"],
        "question": "继续",
        "feature_selection": {
            "feature_key": candidate["feature_key"],
            "resource_id": candidate["resource_id"],
            "selection_token": candidate["selection_token"],
        },
    }

    from feature_assistant.models.models import Run

    for diagnostics in (
        {"candidates": ["bad", 123, None]},
        {"candidates": "bad"},
        ["bad"],
    ):
        async with session_factory() as session:
            from sqlalchemy import select

            run = await session.scalar(
                select(Run).where(Run.turn_id == asked["turn_id"])
            )
            assert run is not None
            run.diagnostics = diagnostics
            await session.commit()

        response = await client.post(
            "/api/v1/chat/messages",
            json=payload,
            headers=auth_headers("algo-a"),
        )
        assert response.status_code == 400, response.text
        assert "候选已变化" in response.json()["detail"]


async def test_forged_or_cross_conversation_selection_creates_no_turn(
    client, ask, session_factory
) -> None:
    asked = await _finish_clarify(ask, session_factory)
    forged = await client.post(
        "/api/v1/chat/messages",
        json={
            "question": "继续",
            "conversation_id": asked["conversation_id"],
            "feature_selection": {
                "feature_key": "derived:profile:user_gender",
                "resource_id": "table_a",
                "selection_token": "forged.token",
            },
        },
        headers=auth_headers("algo-a"),
    )
    assert forged.status_code == 400
    assert "失效" in forged.json()["detail"]

    other = await ask("另一个问题", user_id="algo-b")
    token = issue_selection_token(
        {
            "feature_key": "derived:profile:user_gender",
            "resource_id": "table_a",
            "feature_id": "",
            "display_name": "用户性别",
            "feature_name": "user_gender",
            "domain": "profile",
            "owner": "owner_a",
            "status": "ACTIVE",
        },
        conversation_id=asked["conversation_id"],
        source_turn_id=asked["turn_id"],
        user_id="algo-a",
        secret="test-internal-token",
    )
    cross = await client.post(
        "/api/v1/chat/messages",
        json={
            "question": "继续",
            "conversation_id": other["conversation_id"],
            # Web 请求体里的 sender_ref 不得覆盖已认证的 algo-a。
            "sender_ref": "algo-b",
            "sender_union_id": "forged-union",
            "feature_selection": {
                "feature_key": "derived:profile:user_gender",
                "resource_id": "table_a",
                "selection_token": token,
            },
        },
        headers=auth_headers("algo-a"),
    )
    assert cross.status_code in (403, 404)

    async with session_factory() as session:
        turns = (await session.scalars(select(Turn))).all()
    assert len(turns) == 2
