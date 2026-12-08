"""出站投递：成功置 SENT、失败重试与退避。"""

import json
from datetime import timedelta

from httpx import AsyncClient

from feature_assistant.channels.feishu.delivery import (
    DeliveryService,
    build_delivery_service,
)
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import Conversation, Message, Turn
from feature_assistant.worker.run_worker import RunWorker
from tests.auth_helpers import auth_headers


class _FakeSender:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[tuple[str, str]] = []
        self.cards: list[tuple[str, dict]] = []
        self._fail = fail

    async def reply_text(self, *, message_id: str, text: str) -> None:
        if self._fail:
            raise RuntimeError("feishu unavailable")
        self.calls.append((message_id, text))

    async def reply_card(self, *, message_id: str, card: dict) -> str:
        if self._fail:
            raise RuntimeError("feishu unavailable")
        self.cards.append((message_id, card))
        return "om_card"


async def _get_turn(client: AsyncClient, turn_id: str) -> dict:
    response = await client.get(
        f"/api/v1/chat/turns/{turn_id}", headers=auth_headers("algo-a")
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_delivery_marks_message_sent(
    client: AsyncClient,
    ingest,
    close_due,
    worker: RunWorker,
) -> None:
    asked = await ingest("请问 user_age", external_message_id="om_deliver_1")
    assert await close_due() == 1
    assert await worker.run_once() is True

    sender = _FakeSender()
    delivery = DeliveryService(SessionFactory, sender, get_settings())
    assert await delivery.deliver_pending() == 1

    turn = await _get_turn(client, asked["turn_id"])
    answer = turn["messages"][-1]
    assert answer["status"] == "SENT"
    assert answer["sent_at"] is not None
    assert sender.cards
    message_id, card = sender.cards[0]
    assert message_id == "om_deliver_1"
    assert "当前资料未能核实这个问题" in json.dumps(card, ensure_ascii=False)
    assert "【占位回答】" not in json.dumps(card, ensure_ascii=False)


async def test_delivery_failure_schedules_retry(
    client: AsyncClient,
    ingest,
    close_due,
    worker: RunWorker,
) -> None:
    asked = await ingest("请问 user_age", external_message_id="om_deliver_2")
    assert await close_due() == 1
    assert await worker.run_once() is True

    delivery = DeliveryService(SessionFactory, _FakeSender(fail=True), get_settings())
    assert await delivery.deliver_pending() == 1

    turn = await _get_turn(client, asked["turn_id"])
    answer = turn["messages"][-1]
    assert answer["status"] == "FAILED"

    async with SessionFactory() as session:
        message = await session.get(Message, answer["id"])
    assert message is not None
    assert message.delivery_attempts == 1
    assert message.next_delivery_at is not None
    assert "feishu unavailable" in (message.error or "")


def test_build_delivery_service_requires_feishu_credentials() -> None:
    assert build_delivery_service(get_settings()) is None


async def test_reply_target_prefers_initiator_when_owner_union_is_null() -> None:
    """历史会话 owner_union_id 为 NULL 时不能把所有消息都当成发起人。"""
    now = utcnow()
    async with SessionFactory() as session:
        conversation = Conversation(
            id="conv_null_union",
            channel="feishu_group",
            external_ref="chat_null_union",
            owner_user_id="ou_owner",
            owner_union_id=None,
            status="ACTIVE",
            created_at=now,
            last_active_at=now,
        )
        turn = Turn(
            id="turn_null_union",
            conversation_id=conversation.id,
            status="COMPLETED",
            merged_question="问题",
            created_at=now,
        )
        session.add_all([conversation, turn])
        await session.flush()
        session.add_all(
            [
                Message(
                    id="msg_owner_in",
                    conversation_id=conversation.id,
                    turn_id=turn.id,
                    direction="INBOUND",
                    sender_type="USER",
                    sender_ref="ou_owner",
                    sender_union_id=None,
                    external_message_id="om_owner",
                    content_type="TEXT",
                    content="发起人消息",
                    status="RECEIVED",
                    created_at=now,
                ),
                Message(
                    id="msg_other_in",
                    conversation_id=conversation.id,
                    turn_id=turn.id,
                    direction="INBOUND",
                    sender_type="USER",
                    sender_ref="ou_other",
                    sender_union_id=None,
                    external_message_id="om_other",
                    content_type="TEXT",
                    content="其他成员消息",
                    status="RECEIVED",
                    created_at=now + timedelta(seconds=5),
                ),
                Message(
                    id="msg_out",
                    conversation_id=conversation.id,
                    turn_id=turn.id,
                    direction="OUTBOUND",
                    sender_type="BOT",
                    sender_ref="bot",
                    content_type="CARD",
                    content=json.dumps({"card": True}),
                    status="PENDING",
                    created_at=now + timedelta(seconds=10),
                ),
            ]
        )
        await session.commit()

    sender = _FakeSender()
    delivery = DeliveryService(SessionFactory, sender, get_settings())
    assert await delivery.deliver_pending() == 1
    # 发起人消息更早，但必须优先于更晚的其他成员消息。
    assert sender.cards[0][0] == "om_owner"
