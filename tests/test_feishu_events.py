"""飞书工单群事件入口：绑定闸门、owner 免 @、其他人 @、幂等。"""

import json

from httpx import AsyncClient
from sqlalchemy import func, select

from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import Conversation, Message, Ticket, Turn
from feature_assistant.worker.run_worker import RunWorker


def _event(
    message_id: str,
    text: str,
    *,
    mentioned: bool = True,
    chat_id: str = "chat_1",
    root_id: str | None = None,
    sender_ref: str = "ou_a",
    sender_union_id: str | None = None,
) -> dict:
    mentions = (
        [{"key": "@_user_1", "id": {"open_id": "ou_bot"}, "name": "小助手"}]
        if mentioned
        else []
    )
    return {
        "header": {"event_type": "im.message.receive_v1", "token": "test-token"},
        "event": {
            "sender": {
                "sender_type": "user",
                "sender_id": {
                    "open_id": sender_ref,
                    **({"union_id": sender_union_id} if sender_union_id else {}),
                },
            },
            "message": {
                "message_id": message_id,
                "chat_id": chat_id,
                "chat_type": "group",
                "message_type": "text",
                "content": json.dumps({"text": text}, ensure_ascii=False),
                "mentions": mentions,
                "root_id": root_id,
            },
        },
    }


async def _count(model) -> int:
    async with SessionFactory() as session:
        return await session.scalar(select(func.count()).select_from(model))


async def test_url_verification(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/channels/feishu/events",
        json={"challenge": "abc123", "type": "url_verification"},
    )
    assert response.status_code == 200
    assert response.json() == {"challenge": "abc123"}


async def test_unbound_group_only_creates_pending_ticket(
    client: AsyncClient,
) -> None:
    """没有工单的群：首条消息只登记 PENDING 工单，不建会话、不落消息。"""
    response = await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_pending_1", "任意群首条", mentioned=False, chat_id="chat_pending"),
    )
    assert response.status_code == 200
    assert await _count(Conversation) == 0
    assert await _count(Turn) == 0
    assert await _count(Message) == 0

    async with SessionFactory() as session:
        ticket = await session.scalar(select(Ticket))
    assert ticket is not None
    assert ticket.chat_id == "chat_pending"
    assert ticket.bind_status == "PENDING"
    assert ticket.bind_source == "FIRST_MESSAGE"
    assert ticket.owner_user_id is None
    assert ticket.summary == "待绑定工单"


async def test_bound_group_owner_message_starts_collecting(
    client: AsyncClient, bind_group
) -> None:
    await bind_group("chat_1", "ou_a")
    response = await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_1", "@_user_1 请问 user_gender 的单位"),
    )
    assert response.status_code == 200
    assert response.json() == {"code": 0}

    async with SessionFactory() as session:
        turn = await session.scalar(select(Turn))
        message = await session.scalar(select(Message))
    assert turn is not None
    assert turn.status == "COLLECTING"
    assert message.external_message_id == "om_1"
    assert message.content == "请问 user_gender 的单位"


async def test_unmentioned_non_owner_message_ignored(
    client: AsyncClient, bind_group
) -> None:
    await bind_group("chat_1", "ou_a")
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_2", "随便聊聊", mentioned=False, sender_ref="ou_b"),
    )
    assert await _count(Conversation) == 1
    assert await _count(Turn) == 0
    assert await _count(Message) == 0


async def test_unmentioned_owner_matches_union_across_apps(
    client: AsyncClient, bind_group
) -> None:
    """bot1 回调 open_id 与 bot2 事件 open_id 不同，union_id 相同仍免 @。"""
    await bind_group("chat_union", "ou_bot1_owner", union_id="on_owner")
    response = await client.post(
        "/api/v1/channels/feishu/events",
        json=_event(
            "om_union_owner",
            "跨应用发起人的追问",
            mentioned=False,
            chat_id="chat_union",
            sender_ref="ou_bot2_owner",
            sender_union_id="on_owner",
        ),
    )
    assert response.status_code == 200

    async with SessionFactory() as session:
        turn = await session.scalar(select(Turn))
        message = await session.scalar(select(Message))
    assert turn is not None and turn.status == "COLLECTING"
    assert message is not None
    assert message.sender_ref == "ou_bot2_owner"
    assert message.sender_union_id == "on_owner"


async def test_unmentioned_other_union_is_ignored_even_if_open_id_matches(
    client: AsyncClient, bind_group
) -> None:
    await bind_group("chat_union_diff", "ou_a", union_id="on_owner")
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event(
            "om_union_other",
            "不是发起人",
            mentioned=False,
            chat_id="chat_union_diff",
            # 即使 open_id 偶然相同，只要两侧 union 均存在，就以 union 为准。
            sender_ref="ou_a",
            sender_union_id="on_other",
        ),
    )
    assert await _count(Turn) == 0
    assert await _count(Message) == 0


async def test_oncall_union_is_recorded_but_does_not_get_free_pass(
    client: AsyncClient, bind_group
) -> None:
    await bind_group(
        "chat_oncall",
        "ou_owner",
        union_id="on_owner",
        oncall_union_ids=["on_oncall"],
    )
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event(
            "om_oncall_plain",
            "值班同学普通讨论",
            mentioned=False,
            chat_id="chat_oncall",
            sender_ref="ou_oncall",
            sender_union_id="on_oncall",
        ),
    )
    assert await _count(Turn) == 0

    response = await client.post(
        "/api/v1/channels/feishu/events",
        json=_event(
            "om_oncall_mention",
            "@_user_1 值班同学提问",
            mentioned=True,
            chat_id="chat_oncall",
            sender_ref="ou_oncall",
            sender_union_id="on_oncall",
        ),
    )
    assert response.status_code == 200
    assert await _count(Turn) == 1


async def test_pending_group_message_ignored_until_bound(
    client: AsyncClient, bind_group
) -> None:
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_pending_2", "绑定前的消息", mentioned=False, chat_id="chat_late"),
    )
    assert await _count(Conversation) == 0

    await bind_group("chat_late", "ou_a")
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_pending_3", "绑定后的消息", mentioned=False, chat_id="chat_late"),
    )
    async with SessionFactory() as session:
        turn = await session.scalar(select(Turn))
    assert turn is not None and turn.status == "COLLECTING"


async def test_duplicate_event_is_idempotent(client: AsyncClient, bind_group) -> None:
    await bind_group("chat_1", "ou_a")
    payload = _event("om_3", "@_user_1 重复投递")
    await client.post("/api/v1/channels/feishu/events", json=payload)
    await client.post("/api/v1/channels/feishu/events", json=payload)
    assert await _count(Message) == 1
    assert await _count(Turn) == 1


async def test_followup_without_mention_after_bot_reply(
    client: AsyncClient,
    bind_group,
    close_due,
    worker: RunWorker,
) -> None:
    await bind_group("chat_1", "ou_a")
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_4", "@_user_1 第一问"),
    )
    assert await close_due() == 1
    assert await worker.run_once() is True

    # 绑定 owner 的非 @ 消息继续收集。
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_5", "那单位呢", mentioned=False, root_id="om_4"),
    )
    async with SessionFactory() as session:
        statuses = (await session.scalars(select(Turn.status).order_by(Turn.created_at))).all()
    assert statuses == ["COMPLETED", "COLLECTING"]


async def test_consecutive_followups_not_dropped(
    client: AsyncClient,
    bind_group,
    close_due,
    worker: RunWorker,
) -> None:
    await bind_group("chat_1", "ou_a")
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_10", "@_user_1 第一问"),
    )
    assert await close_due() == 1
    assert await worker.run_once() is True

    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_11", "那单位呢", mentioned=False, root_id="om_10"),
    )
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_12", "还有来源", mentioned=False, root_id="om_10"),
    )

    async with SessionFactory() as session:
        turns = (
            await session.scalars(select(Turn).order_by(Turn.created_at))
        ).all()
        messages = (
            await session.scalars(select(Message).order_by(Message.created_at))
        ).all()
    assert [turn.status for turn in turns] == ["COMPLETED", "COLLECTING"]
    assert turns[1].message_count == 2
    assert [message.content for message in messages[-2:]] == ["那单位呢", "还有来源"]


async def test_other_user_without_mention_is_ignored(
    client: AsyncClient,
    bind_group,
    close_due,
    worker: RunWorker,
) -> None:
    await bind_group("chat_1", "ou_a")
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_20", "@_user_1 第一问"),
    )
    assert await close_due() == 1
    assert await worker.run_once() is True

    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event(
            "om_21", "我也想问", mentioned=False, root_id="om_20", sender_ref="ou_b"
        ),
    )
    assert await _count(Turn) == 1


async def test_initiator_first_message_without_mention(
    client: AsyncClient,
    bind_group,
    close_due,
    worker: RunWorker,
) -> None:
    await bind_group("chat_order", "ou_a")
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_40", "请问 user_gender 的单位", mentioned=False, chat_id="chat_order"),
    )
    async with SessionFactory() as session:
        turn = await session.scalar(select(Turn))
    assert turn is not None and turn.status == "COLLECTING"

    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_41", "还有来源", mentioned=False, chat_id="chat_order", root_id="om_40"),
    )
    assert await close_due() == 1
    await worker.run_once()
    async with SessionFactory() as session:
        turn = await session.scalar(select(Turn))
    assert turn.merged_question == "请问 user_gender 的单位\n还有来源"


async def test_multi_sender_window_has_speaker_labels(
    client: AsyncClient,
    bind_group,
    close_due,
) -> None:
    await bind_group("chat_order", "ou_a")
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event("om_60", "发起人的问题", mentioned=False, chat_id="chat_order"),
    )
    await client.post(
        "/api/v1/channels/feishu/events",
        json=_event(
            "om_61",
            "@_user_1 同事补充",
            chat_id="chat_order",
            root_id="om_60",
            sender_ref="ou_b",
        ),
    )
    assert await close_due() == 1
    async with SessionFactory() as session:
        turn = await session.scalar(select(Turn))
    assert turn.merged_question == "[ou_a] 发起人的问题\n[ou_b] 同事补充"


async def test_bot_sender_message_is_ignored(client: AsyncClient, bind_group) -> None:
    await bind_group("chat_1", "ou_a")
    payload = _event("om_bot", "机器人消息")
    payload["event"]["sender"]["sender_type"] = "app"
    await client.post("/api/v1/channels/feishu/events", json=payload)
    assert await _count(Message) == 0
    assert await _count(Turn) == 0
