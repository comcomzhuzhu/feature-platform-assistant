"""出站投递：成功置 SENT、失败重试与退避。"""

import json

from httpx import AsyncClient

from feature_assistant.channels.feishu.delivery import (
    DeliveryService,
    build_delivery_service,
)
from feature_assistant.common.settings import get_settings
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import Message
from feature_assistant.worker.run_worker import RunWorker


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
        f"/api/v1/chat/turns/{turn_id}", headers={"X-User-Id": "algo-a"}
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
    assert "【占位回答】" in json.dumps(card, ensure_ascii=False)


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
