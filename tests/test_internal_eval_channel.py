"""内部评测通道：鉴权、幂等、免工单绑定、粘性合并与快照。"""

from datetime import timedelta

from httpx import AsyncClient
from sqlalchemy import select

from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import Ticket

INTERNAL_HEADERS = {"Authorization": "Bearer test-internal-token"}


async def test_eval_endpoints_require_internal_token(client: AsyncClient) -> None:
    missing = await client.post(
        "/internal/v1/eval/sessions", json={"eval_session_id": "eval_auth"}
    )
    assert missing.status_code == 401

    wrong = await client.post(
        "/internal/v1/eval/sessions",
        json={"eval_session_id": "eval_auth"},
        headers={"Authorization": "Bearer wrong"},
    )
    assert wrong.status_code == 401

    ok = await client.post(
        "/internal/v1/eval/sessions",
        json={"eval_session_id": "eval_auth"},
        headers=INTERNAL_HEADERS,
    )
    assert ok.status_code == 201


async def test_eval_session_is_idempotent_and_creates_no_ticket(
    client: AsyncClient,
) -> None:
    first = await client.post(
        "/internal/v1/eval/sessions",
        json={"eval_session_id": "eval_idem"},
        headers=INTERNAL_HEADERS,
    )
    second = await client.post(
        "/internal/v1/eval/sessions",
        json={"eval_session_id": "eval_idem"},
        headers=INTERNAL_HEADERS,
    )
    assert first.status_code == 201
    assert first.json()["conversation_id"] == second.json()["conversation_id"]
    assert first.json()["external_ref"] == "eval:eval_idem"

    async with SessionFactory() as session:
        ticket = await session.scalar(
            select(Ticket).where(Ticket.chat_id == "eval:eval_idem")
        )
    assert ticket is None, "评测会话不应创建工单"


async def test_sticky_messages_merge_into_single_turn(
    client: AsyncClient, close_due
) -> None:
    created = await client.post(
        "/internal/v1/eval/sessions",
        json={"eval_session_id": "eval_sticky"},
        headers=INTERNAL_HEADERS,
    )
    assert created.status_code == 201

    now = utcnow()
    first = await client.post(
        "/internal/v1/eval/messages",
        json={
            "eval_session_id": "eval_sticky",
            "question": "点击内容特征有吗？",
            "client_message_id": "m1",
            "event_time": now.isoformat(),
        },
        headers=INTERNAL_HEADERS,
    )
    assert first.status_code == 202, first.text
    assert first.json()["turn_status"] == "COLLECTING"
    assert first.json()["run_id"] is None

    second = await client.post(
        "/internal/v1/eval/messages",
        json={
            "eval_session_id": "eval_sticky",
            "question": "叫什么？",
            "client_message_id": "m2",
            "event_time": (now + timedelta(seconds=2)).isoformat(),
        },
        headers=INTERNAL_HEADERS,
    )
    assert second.status_code == 202, second.text
    assert second.json()["turn_id"] == first.json()["turn_id"]

    # COLLECTING 期间 merged_question 为空，封口后才生成合并问题。
    assert await close_due() == 1

    snapshot = await client.get(
        "/internal/v1/eval/sessions/eval_sticky", headers=INTERNAL_HEADERS
    )
    assert snapshot.status_code == 200
    turns = snapshot.json()["turns"]
    assert len(turns) == 1
    assert turns[0]["message_count"] == 2
    assert "点击内容特征有吗" in turns[0]["merged_question"]
    assert "叫什么" in turns[0]["merged_question"]
    assert turns[0]["runs"][0]["status"] == "QUEUED"


async def test_eval_message_is_idempotent(client: AsyncClient) -> None:
    await client.post(
        "/internal/v1/eval/sessions",
        json={"eval_session_id": "eval_dup"},
        headers=INTERNAL_HEADERS,
    )
    payload = {
        "eval_session_id": "eval_dup",
        "question": "user_gender 是什么？",
        "client_message_id": "same",
    }
    first = await client.post(
        "/internal/v1/eval/messages", json=payload, headers=INTERNAL_HEADERS
    )
    second = await client.post(
        "/internal/v1/eval/messages", json=payload, headers=INTERNAL_HEADERS
    )
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["turn_id"] == second.json()["turn_id"]
    assert first.json()["message_id"] == second.json()["message_id"]


async def test_snapshot_unknown_session_returns_404(client: AsyncClient) -> None:
    response = await client.get(
        "/internal/v1/eval/sessions/not_exists", headers=INTERNAL_HEADERS
    )
    assert response.status_code == 404
    assert response.json()["detail"]["error_code"] == "EVAL_SESSION_NOT_FOUND"


async def test_eval_session_id_rejects_unsafe_characters(client: AsyncClient) -> None:
    response = await client.post(
        "/internal/v1/eval/sessions",
        json={"eval_session_id": "eval/../etc"},
        headers=INTERNAL_HEADERS,
    )
    assert response.status_code == 422
