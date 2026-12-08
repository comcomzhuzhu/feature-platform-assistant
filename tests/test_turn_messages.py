"""Turn 输入消息快照：封口记录、API 暴露与飞书回复摘要。"""

import json

from httpx import AsyncClient
from sqlalchemy import select

from feature_assistant.channels.feishu.delivery import DeliveryService
from feature_assistant.common.settings import get_settings
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import Turn, TurnMessage
from feature_assistant.worker.run_worker import RunWorker
from tests.auth_helpers import auth_headers


class _FakeSender:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.cards: list[tuple[str, dict]] = []

    async def reply_text(self, *, message_id: str, text: str) -> None:
        self.calls.append((message_id, text))

    async def reply_card(self, *, message_id: str, card: dict) -> str:
        self.cards.append((message_id, card))
        return "om_card"


async def _get_turn(client: AsyncClient, turn_id: str) -> dict:
    response = await client.get(
        f"/api/v1/chat/turns/{turn_id}", headers=auth_headers("algo-a")
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_close_records_input_messages(
    client: AsyncClient, ingest, close_due
) -> None:
    asked = await ingest("请问 user_gender", external_message_id="om_input_1")
    await ingest("它的单位是什么", external_message_id="om_input_2")
    assert await close_due() == 1

    async with SessionFactory() as session:
        rows = (
            await session.scalars(
                select(TurnMessage)
                .where(TurnMessage.turn_id == asked["turn_id"])
                .order_by(TurnMessage.position)
            )
        ).all()
    assert [(row.position, row.excerpt) for row in rows] == [
        (1, "请问 user_gender"),
        (2, "它的单位是什么"),
    ]

    turn = await _get_turn(client, asked["turn_id"])
    assert [item["position"] for item in turn["input_messages"]] == [1, 2]
    assert turn["input_messages"][0]["excerpt"] == "请问 user_gender"


async def test_multi_sender_is_recorded_and_labelled(
    client: AsyncClient, ingest, close_due
) -> None:
    await ingest("口径是什么", external_message_id="om_multi_1", sender_ref="ou_a")
    await ingest("单位是什么", external_message_id="om_multi_2", sender_ref="ou_b")
    assert await close_due() == 1

    async with SessionFactory() as session:
        rows = (
            await session.scalars(
                select(TurnMessage).order_by(TurnMessage.position)
            )
        ).all()
        turn = await session.scalar(select(Turn))
    assert [row.sender_ref for row in rows] == ["ou_a", "ou_b"]
    assert turn is not None
    assert turn.merged_question == "[ou_a] 口径是什么\n[ou_b] 单位是什么"


async def test_excerpt_is_truncated(client: AsyncClient, ingest, close_due) -> None:
    await ingest("长" * 100, external_message_id="om_long_1")
    assert await close_due() == 1

    async with SessionFactory() as session:
        row = await session.scalar(select(TurnMessage))
    assert row is not None
    assert row.excerpt is not None
    assert row.excerpt.endswith("…")
    assert len(row.excerpt) == 81


async def test_delivery_renders_input_summary_and_replies_last(
    client: AsyncClient, ingest, close_due, worker: RunWorker
) -> None:
    asked = await ingest("请问 user_gender", external_message_id="om_reply_1")
    await ingest("它的单位是什么", external_message_id="om_reply_2")
    assert await close_due() == 1
    assert await worker.run_once() is True

    sender = _FakeSender()
    delivery = DeliveryService(SessionFactory, sender, get_settings())
    assert await delivery.deliver_pending() == 1

    target, card = sender.cards[0]
    rendered = json.dumps(card, ensure_ascii=False)
    # reply 到最后一条入站消息，线程根不变。
    assert target == "om_reply_2"
    assert "已综合你的 2 条消息" in rendered
    assert "请问 user_gender" in rendered
    assert "它的单位是什么" in rendered
    assert "当前资料未能核实这个问题" in rendered
    assert "【占位回答】" not in rendered
    assert "feedback_up" in rendered

    turn = await _get_turn(client, asked["turn_id"])
    assert len(turn["input_messages"]) == 2
