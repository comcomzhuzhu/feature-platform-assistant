"""并发加固：幂等冲突、转人工告知、CLOSED 提示、投递抢占、事件时间与非文本消息。"""

import asyncio
import json

from httpx import AsyncClient
from sqlalchemy import select, update

from feature_assistant.channels.feishu.delivery import DeliveryService
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.infrastructure.retrieval import PlaceholderRetrieval
from feature_assistant.models.models import Conversation, Message, Run, Turn
from feature_assistant.schemas import AssistantReply
from feature_assistant.services.answer_service import AnswerService
from feature_assistant.worker.run_worker import RunWorker
from tests.fake_agent_service import FakeAgentServiceClient


class _FailingChatModel:
    async def answer(self, *, question, history, citations, inputs=None) -> AssistantReply:
        raise RuntimeError("model unavailable")


class _CountingSender:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls = 0
        self._fail = fail

    async def reply_text(self, *, message_id: str, text: str) -> None:
        self.calls += 1
        if self._fail:
            raise RuntimeError("feishu unavailable")

    async def reply_card(self, *, message_id: str, card: dict) -> str:
        self.calls += 1
        if self._fail:
            raise RuntimeError("feishu unavailable")
        return "om_card"


def _failing_worker() -> RunWorker:
    settings = get_settings().model_copy(update={"agent_handoff_enabled": True})
    service = AnswerService(PlaceholderRetrieval(), _FailingChatModel())
    return RunWorker(SessionFactory, settings, FakeAgentServiceClient(service))


def _group_event(
    message_id: str,
    text: str,
    *,
    chat_id: str = "chat_1",
    root_id: str = "root_1",
    create_time: int | None = None,
    sender_ref: str = "ou_a",
) -> dict:
    message = {
        "message_id": message_id,
        "chat_id": chat_id,
        "chat_type": "group",
        "message_type": "text",
        "content": json.dumps({"text": text}, ensure_ascii=False),
        "mentions": [{"key": "@_user_1", "id": {"open_id": "ou_bot"}}],
        "root_id": root_id,
    }
    if create_time is not None:
        message["create_time"] = str(create_time)
    return {
        "header": {"event_type": "im.message.receive_v1", "token": "test-token"},
        "event": {
            "sender": {"sender_type": "user", "sender_id": {"open_id": sender_ref}},
            "message": message,
        },
    }


def _p2p_event(message_id: str, *, message_type: str, content: dict) -> dict:
    return {
        "header": {"event_type": "im.message.receive_v1", "token": "test-token"},
        "event": {
            "sender": {"sender_type": "user", "sender_id": {"open_id": "ou_p2p"}},
            "message": {
                "message_id": message_id,
                "chat_id": "chat_p2p",
                "chat_type": "p2p",
                "message_type": message_type,
                "content": json.dumps(content, ensure_ascii=False),
                "mentions": [],
            },
        },
    }


async def _get_turn(client: AsyncClient, turn_id: str) -> dict:
    response = await client.get(
        f"/api/v1/chat/turns/{turn_id}", headers={"X-User-Id": "algo-a"}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _post(client: AsyncClient, payload: dict):
    return await client.post("/api/v1/channels/feishu/events", json=payload)


# ------------------------------------------------------------------ 并发重复投递


async def test_concurrent_duplicate_event_is_idempotent(
    client: AsyncClient, bind_group
) -> None:
    await bind_group("chat_1", "ou_a")
    payload = _group_event("om_dup_1", "@_user_1 请问 user_age", create_time=1_700_000_000_000)
    first, second = await asyncio.gather(_post(client, payload), _post(client, payload))
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text

    async with SessionFactory() as session:
        count = len(
            (
                await session.scalars(
                    select(Message).where(Message.external_message_id == "om_dup_1")
                )
            ).all()
        )
    assert count == 1


async def test_concurrent_web_asks_keep_latest(
    client: AsyncClient,
) -> None:
    headers = {"X-User-Id": "algo-a"}

    async def _ask(question: str) -> dict:
        return (
            await client.post(
                "/api/v1/chat/messages",
                json={"question": question},
                headers=headers,
            )
        ).json()

    first, second = await asyncio.gather(_ask("第一问"), _ask("第二问"))
    conversation_id = first["conversation_id"]
    detail = (
        await client.get(
            f"/api/v1/chat/conversations/{conversation_id}", headers=headers
        )
    ).json()
    statuses = sorted(turn["status"] for turn in detail["turns"] if turn["status"] != "CANCELLED")
    assert statuses == ["QUEUED", "SUPERSEDED"]


# ------------------------------------------------------------------ 转人工告知


async def test_auto_handoff_notifies_cancelled_queue(
    client: AsyncClient, ingest, close_due
) -> None:
    first = await ingest(
        "第一问", external_ref="chat_1:root_notice", external_message_id="om_notice_1"
    )
    assert await close_due() == 1
    second = await ingest(
        "第二问", external_ref="chat_1:root_notice", external_message_id="om_notice_2"
    )

    worker = _failing_worker()
    assert await worker.run_once() is True
    assert await worker.run_once() is True
    assert await worker.run_once() is True

    cancelled = await _get_turn(client, second["turn_id"])
    assert cancelled["status"] == "CANCELLED"
    # 告知消息不再绑定已取消 turn（否则会被投递层作废），按会话维度查询。
    async with SessionFactory() as session:
        notice = await session.scalar(
            select(Message).where(
                Message.conversation_id == first["conversation_id"],
                Message.direction == "OUTBOUND",
                Message.content.contains("已转人工"),
            )
        )
    assert notice is not None
    assert notice.turn_id is None
    assert notice.status == "PENDING"

    delivery = DeliveryService(SessionFactory, _CountingSender(), get_settings())
    assert await delivery.deliver_pending() >= 1
    async with SessionFactory() as session:
        refreshed = await session.get(Message, notice.id)
    assert refreshed is not None and refreshed.status == "SENT"

    failed = await _get_turn(client, first["turn_id"])
    assert failed["status"] == "FAILED"


# ------------------------------------------------------------------ 桥接与 CLOSED


async def test_relay_after_resolved_still_writes_back(
    client: AsyncClient, ask
) -> None:
    asked = await ask("user_gender 的来源？")
    conversation_id = asked["conversation_id"]
    await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/handoff",
        json={},
        headers={"X-User-Id": "algo-a"},
    )
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, conversation_id)
        assert conversation is not None
        conversation.handoff_ref = "chat_order:om_root"
        await session.commit()

    resolved = await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/resolve",
        json={},
        headers={"X-User-Id": "algo-a"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "RESOLVED"

    response = await _post(
        client,
        {
            "header": {"event_type": "im.message.receive_v1", "token": "test-token"},
            "event": {
                "sender": {"sender_type": "user", "sender_id": {"open_id": "ou_oncall"}},
                "message": {
                    "message_id": "om_relay_resolved",
                    "chat_id": "chat_order",
                    "chat_type": "group",
                    "message_type": "text",
                    "content": json.dumps({"text": "人工补充"}, ensure_ascii=False),
                    "mentions": [],
                    "root_id": "om_root",
                },
            },
        },
    )
    assert response.status_code == 200, response.text

    async with SessionFactory() as session:
        relayed = await session.scalar(
            select(Message).where(Message.external_message_id == "om_relay_resolved")
        )
    assert relayed is not None
    assert relayed.direction == "OUTBOUND"
    assert relayed.sender_type == "HUMAN"


async def test_closed_conversation_gets_traceable_notice(
    client: AsyncClient, ingest
) -> None:
    asked = await ingest(
        "第一问", external_ref="chat_1:root_closed", external_message_id="om_closed_1"
    )
    closed = await client.patch(
        f"/api/v1/chat/conversations/{asked['conversation_id']}/status",
        json={"status": "CLOSED"},
        headers={"X-User-Id": "algo-a"},
    )
    assert closed.status_code == 200

    response = await _post(
        client,
        _group_event(
            "om_closed_2",
            "@_user_1 再问一句",
            root_id="root_closed",
        ),
    )
    assert response.status_code == 200, response.text

    async with SessionFactory() as session:
        inbound = await session.scalar(
            select(Message).where(Message.external_message_id == "om_closed_2")
        )
        notice = await session.scalar(
            select(Message).where(
                Message.direction == "OUTBOUND",
                Message.reply_external_message_id == "om_closed_2",
            )
        )
    assert inbound is not None and inbound.turn_id is None
    assert notice is not None
    assert notice.status == "PENDING"
    assert "会话已关闭" in notice.content


# ------------------------------------------------------------------ 投递抢占


async def test_delivery_does_not_repeat_after_sent(
    client: AsyncClient, ingest, close_due, worker: RunWorker
) -> None:
    await ingest("请问 user_age", external_message_id="om_send_once")
    assert await close_due() == 1
    assert await worker.run_once() is True

    sender = _CountingSender()
    delivery = DeliveryService(SessionFactory, sender, get_settings())
    assert await delivery.deliver_pending() == 1
    assert sender.calls == 1

    # 已 SENT：不再进入候选，也不会重复发送。
    assert await delivery.deliver_pending() == 0
    assert sender.calls == 1


async def test_delivery_failure_backoff_blocks_immediate_retry(
    client: AsyncClient, ingest, close_due, worker: RunWorker
) -> None:
    await ingest("请问 user_age", external_message_id="om_send_backoff")
    assert await close_due() == 1
    assert await worker.run_once() is True

    sender = _CountingSender(fail=True)
    delivery = DeliveryService(SessionFactory, sender, get_settings())
    assert await delivery.deliver_pending() == 1
    assert sender.calls == 1

    assert await delivery.deliver_pending() == 0
    assert sender.calls == 1

    async with SessionFactory() as session:
        message = await session.scalar(
            select(Message).where(
                Message.direction == "OUTBOUND",
                Message.status == "FAILED",
            )
        )
    assert message is not None
    assert message.delivery_attempts == 1


# ------------------------------------------------------------------ 事件时间与非文本


async def test_merge_orders_by_event_time(
    client: AsyncClient, bind_group, close_due
) -> None:
    await bind_group("chat_1", "ou_a")
    late = _group_event(
        "om_time_late", "@_user_1 第二句", root_id="root_time", create_time=2_000
    )
    early = _group_event(
        "om_time_early", "@_user_1 第一句", root_id="root_time", create_time=1_000
    )
    assert (await _post(client, late)).status_code == 200
    assert (await _post(client, early)).status_code == 200

    assert await close_due() == 1
    async with SessionFactory() as session:
        turn = await session.scalar(select(Turn).where(Turn.merged_question.is_not(None)))
    assert turn is not None
    assert turn.merged_question == "第一句\n第二句"


async def test_non_text_message_gets_unsupported_reply(client: AsyncClient) -> None:
    response = await _post(
        client, _p2p_event("om_image_1", message_type="image", content={"image_key": "k1"})
    )
    assert response.status_code == 200, response.text

    async with SessionFactory() as session:
        inbound = await session.scalar(
            select(Message).where(Message.external_message_id == "om_image_1")
        )
        notice = await session.scalar(
            select(Message).where(
                Message.direction == "OUTBOUND",
                Message.reply_external_message_id == "om_image_1",
            )
        )
        turns = (await session.scalars(select(Turn))).all()
    assert inbound is not None
    assert "暂不支持" in inbound.content
    assert notice is not None and "只支持文本" in notice.content
    assert turns == []


# ------------------------------------------------------------------ 租约回收幂等


async def test_expire_is_idempotent(client: AsyncClient, ask, claim, expire) -> None:
    await ask("user_age 的单位？")
    claimed = await claim()
    assert claimed is not None

    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == claimed.run_id)
            .values(locked_until=utcnow().replace(year=2020))
        )
        await session.commit()

    assert await expire() == 1
    assert await expire() == 0
