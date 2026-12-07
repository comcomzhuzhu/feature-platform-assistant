"""工单群绑定：待绑定收敛、回调鉴权、群生命周期关单。"""

import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime

from httpx import AsyncClient
from sqlalchemy import func, select

from feature_assistant.common.settings import get_settings
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.enums import TicketBindSource
from feature_assistant.models.models import Conversation, Ticket, Turn
from feature_assistant.services.ticket_group_service import TicketGroupService

_BIND_URL = "/api/v1/internal/feishu/ticket-groups/bind"
_SECRET = "test-secret"


def _signed_headers(
    body: bytes,
    *,
    secret: str = _SECRET,
    timestamp: int | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    ts = str(int(time.time()) if timestamp is None else timestamp)
    nonce = nonce or uuid.uuid4().hex
    signature = hmac.new(
        secret.encode("utf-8"),
        ts.encode("utf-8") + b"\n" + nonce.encode("utf-8") + b"\n" + body,
        hashlib.sha256,
    ).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Service-Name": "feature-platform-bot",
        "X-Service-Timestamp": ts,
        "X-Service-Nonce": nonce,
        "X-Service-Signature": signature,
    }


async def _bind(client: AsyncClient, chat_id: str, owner: str, **extra) -> dict:
    body = json.dumps(
        {
            "chat_id": chat_id,
            "initiator_open_id": owner,
            "initiator_union_id": f"on_{owner}",
            "requester_name": "提问者",
            "oncall_union_ids": ["on_oncall"],
            "group_name": "工单-测试",
            "group_created_at": "2026-12-05T02:00:00+00:00",
            "create_uuid": "uuid-1",
            "event_id": "evt-1",
            **extra,
        }
    ).encode("utf-8")
    return await client.post(_BIND_URL, content=body, headers=_signed_headers(body))


def _group_event(event_type: str, chat_id: str, **event) -> dict:
    return {
        "header": {"event_type": event_type, "token": "test-token"},
        "event": {"chat_id": chat_id, **event},
    }


async def _count(model) -> int:
    async with SessionFactory() as session:
        return await session.scalar(select(func.count()).select_from(model))


async def test_three_signals_converge_to_one_ticket(
    client: AsyncClient, bind_group
) -> None:
    # 群事件先到
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_group_event(
            "im.chat.member.bot.added_v1", "chat_conv", name="工单-收敛"
        ),
    )
    # 首条消息后到
    await client.post(
        "/api/v1/channels/feishu/events",
        json={
            "header": {"event_type": "im.message.receive_v1"},
            "event": {
                "sender": {
                    "sender_type": "user",
                    "sender_id": {"open_id": "ou_a"},
                },
                "message": {
                    "message_id": "om_conv",
                    "chat_id": "chat_conv",
                    "chat_type": "group",
                    "message_type": "text",
                    "content": json.dumps({"text": "绑定前的消息"}),
                    "mentions": [],
                },
            },
        },
    )
    assert await _count(Ticket) == 1
    assert await _count(Conversation) == 0

    # 回调最后到，补 owner 并绑定
    response = await _bind(client, "chat_conv", "ou_a")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["bind_status"] == "BOUND"
    assert payload["owner_user_id"] == "ou_a"

    async with SessionFactory() as session:
        tickets = (await session.scalars(select(Ticket))).all()
    assert len(tickets) == 1
    ticket = tickets[0]
    assert ticket.chat_id == "chat_conv"
    assert ticket.bind_source == "CALLBACK"
    assert ticket.conversation_id == payload["conversation_id"]
    assert ticket.summary == "工单-测试"
    assert ticket.requester_union_id == "on_ou_a"
    assert ticket.requester_name == "提问者"
    assert ticket.oncall_union_ids == ["on_oncall"]
    assert ticket.group_created_at == datetime(2026, 12, 5, 2, 0)
    assert ticket.created_at is not None


async def test_callback_is_idempotent_and_keeps_original_owner(
    client: AsyncClient
) -> None:
    first = await _bind(client, "chat_idem", "ou_a")
    assert first.status_code == 200
    second = await _bind(client, "chat_idem", "ou_b")
    assert second.status_code == 200
    # owner 冲突保留原 owner，不覆盖。
    assert second.json()["owner_user_id"] == "ou_a"
    assert second.json()["ticket_id"] == first.json()["ticket_id"]
    assert await _count(Ticket) == 1
    assert await _count(Conversation) == 1


async def test_conflict_callback_keeps_requester_union_and_group_metadata(
    client: AsyncClient,
) -> None:
    first = await _bind(client, "chat_conflict", "ou_a")
    assert first.status_code == 200
    second = await _bind(
        client,
        "chat_conflict",
        "ou_b",
        requester_name="另一个人",
        group_name="工单-被改",
        oncall_union_ids=["on_other"],
    )
    assert second.status_code == 200
    assert second.json()["owner_user_id"] == "ou_a"

    async with SessionFactory() as session:
        ticket = await session.scalar(
            select(Ticket).where(Ticket.chat_id == "chat_conflict")
        )
        conversation = await session.scalar(
            select(Conversation).where(Conversation.external_ref == "chat_conflict")
        )
    assert ticket is not None
    # 冲突回调不能形成「身份是 A 的、群名和值班名单是 B 的」混合记录。
    assert ticket.requester_union_id == "on_ou_a"
    assert ticket.requester_name == "提问者"
    assert ticket.group_name == "工单-测试"
    assert ticket.summary == "工单-测试"
    assert ticket.oncall_union_ids == ["on_oncall"]
    assert conversation is not None
    assert conversation.owner_union_id == "on_ou_a"


async def test_bound_ticket_backfills_union_only_for_same_initiator() -> None:
    """历史 BOUND 工单缺 union 时，只有同一发起人的回调可以补全。"""
    async with SessionFactory() as session:
        await TicketGroupService(session, get_settings()).bind_ticket_group(
            "chat_legacy", "ou_a"
        )
        await session.commit()

    async with SessionFactory() as session:
        await TicketGroupService(session, get_settings()).bind_ticket_group(
            "chat_legacy", "ou_a", requester_union_id="on_a"
        )
        await session.commit()
    async with SessionFactory() as session:
        ticket = await session.scalar(
            select(Ticket).where(Ticket.chat_id == "chat_legacy")
        )
        conversation = await session.scalar(
            select(Conversation).where(Conversation.external_ref == "chat_legacy")
        )
    assert ticket is not None and ticket.requester_union_id == "on_a"
    assert conversation is not None and conversation.owner_union_id == "on_a"

    async with SessionFactory() as session:
        await TicketGroupService(session, get_settings()).bind_ticket_group(
            "chat_legacy", "ou_b", requester_union_id="on_b"
        )
        await session.commit()
    async with SessionFactory() as session:
        ticket = await session.scalar(
            select(Ticket).where(Ticket.chat_id == "chat_legacy")
        )
        conversation = await session.scalar(
            select(Conversation).where(Conversation.external_ref == "chat_legacy")
        )
    assert ticket is not None and ticket.requester_union_id == "on_a"
    assert conversation is not None and conversation.owner_union_id == "on_a"


async def test_callback_requires_valid_signature_and_fresh_nonce(
    client: AsyncClient,
) -> None:
    body = json.dumps(
        {
            "chat_id": "chat_auth",
            "initiator_open_id": "ou_a",
            "initiator_union_id": "on_a",
            "group_created_at": "2026-12-05T02:00:00Z",
        }
    ).encode("utf-8")

    missing = await client.post(
        _BIND_URL,
        content=body,
        headers={"Content-Type": "application/json"},
    )
    assert missing.status_code == 401

    bad_secret = await client.post(
        _BIND_URL, content=body, headers=_signed_headers(body, secret="wrong")
    )
    assert bad_secret.status_code == 401

    stale = await client.post(
        _BIND_URL,
        content=body,
        headers=_signed_headers(body, timestamp=int(time.time()) - 3600),
    )
    assert stale.status_code == 401

    nonce = uuid.uuid4().hex
    headers = _signed_headers(body, nonce=nonce)
    assert (await client.post(_BIND_URL, content=body, headers=headers)).status_code == 200
    replay = await client.post(_BIND_URL, content=body, headers=headers)
    assert replay.status_code == 401

    assert await _count(Ticket) == 1


async def test_pending_ticket_is_unique_per_chat_id() -> None:
    async with SessionFactory() as session:
        service = TicketGroupService(session, get_settings())
        first = await service.ensure_pending_ticket(
            "chat_unique", source=TicketBindSource.GROUP_EVENT
        )
        second = await service.ensure_pending_ticket(
            "chat_unique", source=TicketBindSource.FIRST_MESSAGE
        )
        await session.commit()
    assert first.id == second.id
    assert await _count(Ticket) == 1


async def test_group_disband_closes_ticket_and_cancels_turns(
    client: AsyncClient, bind_group
) -> None:
    await bind_group("chat_disband", "ou_a")
    await client.post(
        "/api/v1/channels/feishu/events",
        json={
            "header": {"event_type": "im.message.receive_v1"},
            "event": {
                "sender": {
                    "sender_type": "user",
                    "sender_id": {"open_id": "ou_a"},
                },
                "message": {
                    "message_id": "om_disband",
                    "chat_id": "chat_disband",
                    "chat_type": "group",
                    "message_type": "text",
                    "content": json.dumps({"text": "还没回答"}),
                    "mentions": [],
                },
            },
        },
    )

    response = await client.post(
        "/api/v1/channels/feishu/events",
        json=_group_event("im.chat.disbanded_v1", "chat_disband"),
    )
    assert response.status_code == 200

    async with SessionFactory() as session:
        ticket = await session.scalar(
            select(Ticket).where(Ticket.chat_id == "chat_disband")
        )
        conversation = await session.scalar(
            select(Conversation).where(Conversation.external_ref == "chat_disband")
        )
        turn = await session.scalar(select(Turn))
    assert ticket is not None and ticket.status == "RESOLVED"
    assert conversation is not None and conversation.status == "CLOSED"
    assert turn is not None and turn.status == "CANCELLED"


async def test_bot_removed_closes_ticket_group(
    client: AsyncClient, bind_group
) -> None:
    await bind_group("chat_removed", "ou_a")
    response = await client.post(
        "/api/v1/channels/feishu/events",
        json=_group_event("im.chat.member.bot.deleted_v1", "chat_removed"),
    )
    assert response.status_code == 200
    async with SessionFactory() as session:
        ticket = await session.scalar(
            select(Ticket).where(Ticket.chat_id == "chat_removed")
        )
        conversation = await session.scalar(
            select(Conversation).where(Conversation.external_ref == "chat_removed")
        )
    assert ticket is not None and ticket.status == "RESOLVED"
    assert conversation is not None and conversation.status == "CLOSED"
