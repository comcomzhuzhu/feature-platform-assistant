"""一致性保障：失败自动转人工、收集窗口原子封口、事件同步落库、作废回答不投递。"""

import json

from httpx import AsyncClient
from sqlalchemy import select

from feature_assistant.channels.feishu.delivery import DeliveryService
from feature_assistant.common.settings import get_settings
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.infrastructure.retrieval import PlaceholderRetrieval
from feature_assistant.models.models import Conversation, Message, Ticket
from feature_assistant.schemas import AssistantReply
from feature_assistant.services.answer_service import AnswerService
from feature_assistant.services.run_service import RunService
from feature_assistant.worker.run_worker import RunWorker
from tests.fake_agent_service import FakeAgentServiceClient


class _FailingChatModel:
    async def answer(self, *, question, history, citations, inputs=None) -> AssistantReply:
        raise RuntimeError("model unavailable")


class _FakeSender:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def reply_text(self, *, message_id: str, text: str) -> None:
        self.calls.append((message_id, text))


def _failing_worker() -> RunWorker:
    settings = get_settings().model_copy(update={"agent_handoff_enabled": True})
    service = AnswerService(PlaceholderRetrieval(), _FailingChatModel())
    return RunWorker(SessionFactory, settings, FakeAgentServiceClient(service))


async def _get_turn(client: AsyncClient, turn_id: str) -> dict:
    response = await client.get(
        f"/api/v1/chat/turns/{turn_id}", headers={"X-User-Id": "algo-a"}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _p2p_event(message_id: str, text: str) -> dict:
    return {
        "header": {"event_type": "im.message.receive_v1"},
        "event": {
            "sender": {"sender_type": "user", "sender_id": {"open_id": "ou_ack"}},
            "message": {
                "message_id": message_id,
                "chat_id": "chat_p2p_ack",
                "chat_type": "p2p",
                "message_type": "text",
                "content": json.dumps({"text": text}, ensure_ascii=False),
                "mentions": [],
            },
        },
    }


# ----------------------------------------------------------------- 失败自动转人工


async def test_model_failure_escalates_web_conversation(client: AsyncClient, ask) -> None:
    asked = await ask("user_age 的单位？")
    worker = _failing_worker()

    # conftest: MAX_ATTEMPTS=2；第一次失败重试，第二次耗尽写 outbox，第三次执行副作用。
    assert await worker.run_once() is True
    assert await worker.run_once() is True
    assert await worker.run_once() is True

    turn = await _get_turn(client, asked["turn_id"])
    assert turn["status"] == "FAILED"
    notice = turn["messages"][-1]
    assert "已转人工" in notice["content"]
    assert notice["status"] == "SENT"

    async with SessionFactory() as session:
        conversation = await session.get(Conversation, asked["conversation_id"])
        ticket = await session.scalar(
            select(Ticket).where(Ticket.conversation_id == asked["conversation_id"])
        )
    assert conversation is not None and conversation.handoff_at is not None
    assert ticket is not None
    assert ticket.status == "OPEN"
    assert "AI 生成失败" in ticket.summary


async def test_model_failure_notifies_group_without_duplicate_card(
    client: AsyncClient, ingest, close_due
) -> None:
    asked = await ingest(
        "请问 user_age",
        external_ref="chat_order:root_fail",
        external_message_id="om_group_fail",
    )
    assert await close_due() == 1

    worker = _failing_worker()
    assert await worker.run_once() is True
    assert await worker.run_once() is True
    assert await worker.run_once() is True

    turn = await _get_turn(client, asked["turn_id"])
    assert turn["status"] == "FAILED"

    async with SessionFactory() as session:
        notice = await session.scalar(
            select(Message).where(
                Message.turn_id == asked["turn_id"],
                Message.direction == "OUTBOUND",
                Message.content.contains("已转人工"),
            )
        )
        card = await session.scalar(
            select(Message).where(
                Message.conversation_id == asked["conversation_id"],
                Message.content_type == "CARD",
            )
        )
    assert notice is not None
    assert notice.status == "PENDING"
    assert notice.reply_external_message_id == "om_group_fail"
    assert "工单" in notice.content
    # 群聊本身就在工单群，不再重复发通知卡片。
    assert card is None


# ----------------------------------------------------------------- 收集窗口封口


async def test_message_after_close_starts_new_collecting_turn(
    client: AsyncClient, ingest, close_due
) -> None:
    first = await ingest("第一句", external_message_id="om_gap_1")
    assert await close_due() == 1

    second = await ingest("封口后的追问", external_message_id="om_gap_2")
    assert second["turn_id"] != first["turn_id"]
    assert second["turn_status"] == "COLLECTING"

    first_turn = await _get_turn(client, first["turn_id"])
    assert first_turn["merged_question"] == "第一句"
    assert len(first_turn["messages"]) == 1


# ----------------------------------------------------------------- 事件同步落库


async def test_feishu_event_persists_before_ack(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/channels/feishu/events", json=_p2p_event("om_ack_1", "你好")
    )
    assert response.status_code == 200, response.text

    async with SessionFactory() as session:
        stored = await session.scalar(
            select(Message).where(Message.external_message_id == "om_ack_1")
        )
    assert stored is not None

    duplicated = await client.post(
        "/api/v1/channels/feishu/events", json=_p2p_event("om_ack_1", "你好")
    )
    assert duplicated.status_code == 200
    async with SessionFactory() as session:
        count = len(
            (
                await session.scalars(
                    select(Message).where(Message.external_message_id == "om_ack_1")
                )
            ).all()
        )
    assert count == 1


async def test_feishu_event_failure_returns_500(client: AsyncClient, monkeypatch) -> None:
    async def _boom(payload: dict, settings=None) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr("feature_assistant.routers.channels.process_feishu_event", _boom)
    response = await client.post(
        "/api/v1/channels/feishu/events", json=_p2p_event("om_ack_fail", "你好")
    )
    assert response.status_code == 500


# ----------------------------------------------------------------- 作废回答不投递


async def test_delivery_skips_superseded_turn(client: AsyncClient, ask) -> None:
    first = await ask("第一问")
    await ask("第二问")

    async with SessionFactory() as session:
        session.add(
            Message(
                id="msg_stale",
                conversation_id=first["conversation_id"],
                turn_id=first["turn_id"],
                direction="OUTBOUND",
                sender_type="BOT",
                sender_ref="bot",
                sender_name="特征平台助手",
                content_type="TEXT",
                content="这条回答不应发出",
                status="PENDING",
            )
        )
        await session.commit()

    sender = _FakeSender()
    delivery = DeliveryService(SessionFactory, sender, get_settings())
    assert await delivery.deliver_pending() == 1
    assert sender.calls == []

    async with SessionFactory() as session:
        stored = await session.get(Message, "msg_stale")
    assert stored is not None and stored.status == "CANCELLED"


async def test_history_keeps_superseded_question(client: AsyncClient, ask, claim) -> None:
    await ask("实时表在哪个库？")
    second = await ask("那它的字段呢？")

    claimed = await claim()
    assert claimed is not None
    assert claimed.turn_id == second["turn_id"]

    async with SessionFactory() as session:
        history = await RunService(session, get_settings()).load_history(claimed)
    assert "Q: 实时表在哪个库？" in history
    assert all("A: " not in item for item in history if "实时表" in item)
