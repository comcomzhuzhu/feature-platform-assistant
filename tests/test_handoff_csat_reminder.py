"""转人工、双向桥接、满意度与两段式超时。"""

import json
from datetime import timedelta

from httpx import AsyncClient
from sqlalchemy import select

from feature_assistant.channels.feishu.delivery import DeliveryService
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import Conversation, Message, Ticket
from feature_assistant.services.reminder_service import ReminderService
from feature_assistant.worker.run_worker import RunWorker
from tests.auth_helpers import auth_headers


async def _conversation(conversation_id: str) -> Conversation:
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, conversation_id)
        assert conversation is not None
        return conversation


async def _set_handoff_ref(conversation_id: str, handoff_ref: str) -> None:
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, conversation_id)
        assert conversation is not None
        conversation.handoff_ref = handoff_ref
        await session.commit()


async def _card_event(
    action: str,
    conversation_id: str,
    *,
    operator: str = "algo-a",
    score: int | None = None,
) -> dict:
    value = {"action": action, "conversation_id": conversation_id}
    if score is not None:
        value["score"] = score
    return {
        "header": {"event_type": "card.action.trigger", "token": "test-token"},
        "event": {
            "operator": {"open_id": operator},
            "action": {"value": value},
            "context": {"open_message_id": "om_card", "open_chat_id": "chat_order"},
        },
    }


async def _post_card(client: AsyncClient, payload: dict) -> dict:
    response = await client.post("/api/v1/channels/feishu/events", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


class _CardSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []

    async def reply_text(self, *, message_id: str, text: str) -> None:
        return None

    async def reply_card(self, *, message_id: str, card: dict) -> str:
        return "om_reply"

    async def send_card(self, *, chat_id: str, card: dict) -> str:
        self.sent.append((chat_id, card))
        return "om_root"


def test_reminder_delay_defaults_to_three_hours_with_two_hour_floor() -> None:
    assert Settings(_env_file=None).effective_conversation_reminder_minutes == 180
    assert (
        Settings(
            _env_file=None,
            conversation_reminder_minutes=30,
        ).effective_conversation_reminder_minutes
        == 120
    )


# --------------------------------------------------------------------- 转人工


async def test_web_handoff_creates_ticket_and_pauses_ai(client: AsyncClient, ask) -> None:
    asked = await ask("user_city 的口径？")
    conversation_id = asked["conversation_id"]

    response = await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/handoff",
        json={"reason": "口径需要人工确认", "category": "FEATURE_DEFINITION"},
        headers=auth_headers("algo-a"),
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["status"] == "WAITING_AGENT"
    assert payload["ticket_id"]

    conversation = await _conversation(conversation_id)
    assert conversation.handoff_at is not None

    async with SessionFactory() as session:
        ticket = await session.get(Ticket, payload["ticket_id"])
        notice = await session.scalar(
            select(Message).where(
                Message.conversation_id == conversation_id,
                Message.content_type == "CARD",
            )
        )
    assert ticket is not None and ticket.status == "OPEN"
    assert notice is not None and notice.delivery_chat_id == "chat_order"

    # 转人工后 AI 不再回答
    blocked = await client.post(
        "/api/v1/chat/messages",
        json={"question": "再问一句", "conversation_id": conversation_id},
        headers=auth_headers("algo-a"),
    )
    assert blocked.status_code == 409


async def test_web_handoff_twice_returns_same_ticket(client: AsyncClient, ask) -> None:
    asked = await ask("user_age 的单位？")
    conversation_id = asked["conversation_id"]
    first = await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/handoff",
        json={},
        headers=auth_headers("algo-a"),
    )
    second = await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/handoff",
        json={},
        headers=auth_headers("algo-a"),
    )
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["ticket_id"] == second.json()["ticket_id"]


async def test_bridge_web_message_to_feishu_thread(client: AsyncClient, ask) -> None:
    asked = await ask("user_gender 的来源？")
    conversation_id = asked["conversation_id"]
    await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/handoff",
        json={},
        headers=auth_headers("algo-a"),
    )
    await _set_handoff_ref(conversation_id, "chat_order:om_root")

    response = await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/messages",
        json={"content": "补充：我查的是离线表"},
        headers=auth_headers("algo-a"),
    )
    assert response.status_code == 201, response.text
    message = response.json()
    assert message["direction"] == "OUTBOUND"
    assert message["sender_type"] == "USER"
    assert message["status"] == "PENDING"
    assert message["content"].startswith("[网页]")

    async with SessionFactory() as session:
        stored = await session.get(Message, message["id"])
    assert stored is not None
    assert stored.reply_external_message_id == "om_root"


async def test_bridge_group_reply_to_web(client: AsyncClient, ask) -> None:
    asked = await ask("user_gender 的来源？")
    conversation_id = asked["conversation_id"]
    await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/handoff",
        json={},
        headers=auth_headers("algo-a"),
    )
    await _set_handoff_ref(conversation_id, "chat_order:om_root")

    human_event = {
        "header": {"event_type": "im.message.receive_v1", "token": "test-token"},
        "event": {
            "sender": {"sender_type": "user", "sender_id": {"open_id": "ou_oncall"}},
            "message": {
                "message_id": "om_human_1",
                "chat_id": "chat_order",
                "chat_type": "group",
                "message_type": "text",
                "content": json.dumps({"text": "来自 dwd_user 表"}, ensure_ascii=False),
                "mentions": [],
                "root_id": "om_root",
            },
        },
    }
    await client.post("/api/v1/channels/feishu/events", json=human_event)

    async with SessionFactory() as session:
        reply = await session.scalar(
            select(Message).where(Message.external_message_id == "om_human_1")
        )
        turns = await session.scalar(
            select(Message).where(Message.conversation_id == conversation_id)
        )
    assert reply is not None
    assert reply.direction == "OUTBOUND"
    assert reply.sender_type == "HUMAN"
    assert reply.status == "SENT"
    assert reply.content == "来自 dwd_user 表"
    # 桥接不触发 AI：会话仍只有 handoff 通知与这条人工回复
    assert turns is not None


async def test_handoff_notice_delivery_binds_thread_root(
    client: AsyncClient, ask
) -> None:
    asked = await ask("user_age 的枚举值？")
    conversation_id = asked["conversation_id"]
    await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/handoff",
        json={},
        headers=auth_headers("algo-a"),
    )

    sender = _CardSender()
    delivery = DeliveryService(SessionFactory, sender, get_settings())
    assert await delivery.deliver_pending() == 1
    assert sender.sent and sender.sent[0][0] == "chat_order"

    conversation = await _conversation(conversation_id)
    assert conversation.handoff_ref == "chat_order:om_root"


# --------------------------------------------------------------------- 满意度


async def test_resolve_with_score_stores_csat(client: AsyncClient, ask) -> None:
    asked = await ask("user_age 的单位？")
    conversation_id = asked["conversation_id"]

    response = await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/resolve",
        json={"csat_score": 5, "csat_comment": "回答很清楚"},
        headers=auth_headers("algo-a"),
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "RESOLVED"
    assert payload["resolution"] == "USER_CONFIRMED"
    assert payload["resolved_at"] is not None
    assert payload["csat_score"] == 5
    assert payload["csat_comment"] == "回答很清楚"
    assert payload["csat_submitted_at"] is not None


async def test_csat_submit_once_then_reopen_allows_again(
    client: AsyncClient, ask
) -> None:
    asked = await ask("user_age 的单位？")
    conversation_id = asked["conversation_id"]
    await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/resolve",
        json={},
        headers=auth_headers("algo-a"),
    )

    submitted = await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/csat",
        json={"score": 4},
        headers=auth_headers("algo-a"),
    )
    assert submitted.status_code == 200
    assert submitted.json()["csat_score"] == 4

    duplicated = await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/csat",
        json={"score": 5},
        headers=auth_headers("algo-a"),
    )
    assert duplicated.status_code == 409

    reopened = await client.patch(
        f"/api/v1/chat/conversations/{conversation_id}/status",
        json={"status": "ACTIVE"},
        headers=auth_headers("algo-a"),
    )
    assert reopened.status_code == 200
    assert reopened.json()["csat_score"] is None
    assert reopened.json()["csat_requested_at"] is None

    # 重开后再次解决并评价
    await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/resolve",
        json={},
        headers=auth_headers("algo-a"),
    )
    again = await client.post(
        f"/api/v1/chat/conversations/{conversation_id}/csat",
        json={"score": 3},
        headers=auth_headers("algo-a"),
    )
    assert again.status_code == 200
    assert again.json()["csat_score"] == 3


async def test_ticket_group_idle_card_closes_ticket_and_conversation(
    client: AsyncClient,
    ingest,
    close_due,
    worker: RunWorker,
) -> None:
    asked = await ingest(
        "user_age 的单位？",
        external_message_id="om_idle_close",
    )
    assert await close_due() == 1
    assert await worker.run_once() is True

    conversation = await _conversation(asked["conversation_id"])
    due = (conversation.next_reminder_at or utcnow()) + timedelta(seconds=1)
    async with SessionFactory() as session:
        assert await ReminderService(session, get_settings()).run_once(now=due) == 1

    async with SessionFactory() as session:
        conversation = await session.get(Conversation, asked["conversation_id"])
        ticket = await session.scalar(
            select(Ticket).where(Ticket.conversation_id == asked["conversation_id"])
        )
    assert conversation is not None
    assert conversation.reminder_count == 1
    assert conversation.next_reminder_at is None
    assert ticket is not None and ticket.status == "OPEN"

    body = await _post_card(
        client,
        await _card_event("resolve_confirm", asked["conversation_id"]),
    )
    assert body["card"]["data"]["header"]["title"]["content"] == "已标记解决"

    async with SessionFactory() as session:
        conversation = await session.get(Conversation, asked["conversation_id"])
        ticket = await session.scalar(
            select(Ticket).where(Ticket.conversation_id == asked["conversation_id"])
        )
        cards = (
            await session.scalars(
                select(Message).where(
                    Message.conversation_id == asked["conversation_id"],
                    Message.content_type == "CARD",
                )
            )
        ).all()
    assert conversation is not None
    assert conversation.status == "CLOSED"
    assert ticket is not None
    assert ticket.status == "RESOLVED"
    assert ticket.resolved_at is not None
    # 工单群 CSAT 本阶段关闭：关单不发起评分卡。
    assert conversation.csat_requested_at is None
    assert all("请评价这次服务" not in item.content for item in cards)


# --------------------------------------------------------------------- 超时提醒


async def test_idle_card_sent_once_and_never_auto_closes(
    client: AsyncClient,
    ingest,
    close_due,
    worker: RunWorker,
) -> None:
    asked = await ingest(
        "请问 user_gender 的单位",
        external_message_id="om_timeout_1",
    )
    assert await close_due() == 1
    assert await worker.run_once() is True

    conversation = await _conversation(asked["conversation_id"])
    assert conversation.next_reminder_at is not None
    first_due = conversation.next_reminder_at + timedelta(seconds=1)

    settings = get_settings()
    async with SessionFactory() as session:
        assert await ReminderService(session, settings).run_once(now=first_due) == 1
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, asked["conversation_id"])
        card = await session.scalar(
            select(Message)
            .where(
                Message.conversation_id == conversation.id,
                Message.content_type == "CARD",
            )
            .order_by(Message.created_at.desc())
        )
    assert conversation is not None
    assert conversation.reminder_count == 1
    assert conversation.next_reminder_at is None
    assert card is not None
    assert card.raw_payload["kind"] == "ticket_group_idle_card"

    # 无点击不自动关单，也不会重复发卡。
    async with SessionFactory() as session:
        assert (
            await ReminderService(session, settings).run_once(
                now=first_due + timedelta(days=3)
            )
            == 0
        )
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, asked["conversation_id"])
        ticket = await session.scalar(
            select(Ticket).where(Ticket.conversation_id == asked["conversation_id"])
        )
    assert conversation is not None and conversation.status == "ACTIVE"
    assert ticket is not None and ticket.status == "OPEN"


async def test_reminder_reply_target_prefers_initiator() -> None:
    """提醒卡回复发起人最后一条；owner_union_id 为 NULL 时不能全量命中。"""
    now = utcnow()
    async with SessionFactory() as session:
        conversation = Conversation(
            id="conv_reminder_owner",
            channel="feishu_group",
            external_ref="chat_reminder_owner",
            owner_user_id="ou_owner",
            owner_union_id=None,
            status="ACTIVE",
            created_at=now,
            last_active_at=now,
        )
        session.add(conversation)
        await session.flush()
        session.add_all(
            [
                Message(
                    id="msg_reminder_owner",
                    conversation_id=conversation.id,
                    direction="INBOUND",
                    sender_type="USER",
                    sender_ref="ou_owner",
                    external_message_id="om_reminder_owner",
                    content_type="TEXT",
                    content="发起人消息",
                    status="RECEIVED",
                    created_at=now,
                ),
                Message(
                    id="msg_reminder_other",
                    conversation_id=conversation.id,
                    direction="INBOUND",
                    sender_type="USER",
                    sender_ref="ou_other",
                    external_message_id="om_reminder_other",
                    content_type="TEXT",
                    content="其他成员消息",
                    status="RECEIVED",
                    created_at=now + timedelta(seconds=5),
                ),
            ]
        )
        await session.commit()

    async with SessionFactory() as session:
        conversation = await session.get(Conversation, "conv_reminder_owner")
        assert conversation is not None
        target = await ReminderService(session, get_settings())._reply_target(
            conversation
        )
    assert target == "om_reminder_owner"


async def test_reminder_switch_off_sends_no_card(
    client: AsyncClient,
    ingest,
    close_due,
    worker: RunWorker,
    monkeypatch,
) -> None:
    asked = await ingest(
        "请问 user_age 的单位",
        external_message_id="om_switch_off",
    )
    assert await close_due() == 1
    assert await worker.run_once() is True

    settings = get_settings()
    monkeypatch.setattr(settings, "ticket_group_reminder_enabled", False)
    conversation = await _conversation(asked["conversation_id"])
    due = (conversation.next_reminder_at or utcnow()) + timedelta(seconds=1)
    async with SessionFactory() as session:
        assert await ReminderService(session, settings).run_once(now=due) == 0
    conversation = await _conversation(asked["conversation_id"])
    assert conversation.reminder_count == 0


# --------------------------------------------------------------------- 卡片回调


async def test_only_initiator_can_submit_csat(
    client: AsyncClient,
    ask,
) -> None:
    asked = await ask("请问 user_gender 的单位")
    resolved = await client.post(
        f"/api/v1/chat/conversations/{asked['conversation_id']}/resolve",
        json={},
        headers=auth_headers("algo-a"),
    )
    assert resolved.status_code == 200
    assert resolved.json()["csat_requested_at"] is not None

    await _post_card(
        client,
        await _card_event("csat_submit", asked["conversation_id"], operator="ou_other", score=5),
    )
    conversation = await _conversation(asked["conversation_id"])
    assert conversation.csat_score is None

    await _post_card(
        client,
        await _card_event("csat_submit", asked["conversation_id"], score=4),
    )
    conversation = await _conversation(asked["conversation_id"])
    assert conversation.csat_score == 4


async def test_initiator_card_resolve_morphs_to_csat_survey(
    client: AsyncClient,
    ask,
) -> None:
    asked = await ask("请问 user_gender 的单位")

    body = await _post_card(
        client,
        await _card_event("resolve_confirm", asked["conversation_id"]),
    )
    conversation = await _conversation(asked["conversation_id"])
    assert conversation.status == "RESOLVED"
    assert conversation.resolution == "USER_CONFIRMED"
    assert conversation.csat_requested_at is not None

    # 原卡片原地变成评分卡，不再新建满意度卡片消息。
    assert body["card"]["type"] == "raw"
    assert (
        body["card"]["data"]["header"]["title"]["content"] == "请评价这次服务"
    )
    async with SessionFactory() as session:
        cards = (
            await session.execute(
                select(Message).where(
                    Message.conversation_id == conversation.id,
                    Message.content_type == "CARD",
                )
            )
        ).scalars().all()
    assert all("请评价这次服务" not in item.content for item in cards)
