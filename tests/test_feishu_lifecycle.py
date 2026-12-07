"""飞书生命周期：撤回、转人工暂停、图片桥接、领取顺序、失败提示、反馈与指标。"""

import asyncio
import json

import httpx
from httpx import AsyncClient
from sqlalchemy import func, select

from feature_assistant.channels.feishu.cards import card_action_response
from feature_assistant.channels.feishu.client import FeishuClient
from feature_assistant.channels.feishu.events import (
    _schedule_receipt,
    parse_message_event,
    process_feishu_event,
)
from feature_assistant.channels.feishu.delivery import DeliveryService
from feature_assistant.common import metrics
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.infrastructure.retrieval import PlaceholderRetrieval
from feature_assistant.models.models import Conversation, Message, Ticket, Turn
from feature_assistant.schemas import AssistantReply
from feature_assistant.services.answer_service import AnswerService
from feature_assistant.services.run_service import RunService
from feature_assistant.worker.run_worker import RunWorker
from tests.fake_agent_service import FakeAgentServiceClient


class _FailingChatModel:
    async def answer(self, *, question, history, citations, inputs=None) -> AssistantReply:
        raise RuntimeError("model unavailable")


class _CardSender:
    def __init__(self) -> None:
        self.cards: list[tuple[str, dict]] = []

    async def reply_text(self, *, message_id: str, text: str) -> None:
        return None

    async def reply_card(self, *, message_id: str, card: dict) -> str:
        self.cards.append((message_id, card))
        return "om_card"


def _failing_worker() -> RunWorker:
    settings = get_settings()
    service = AnswerService(PlaceholderRetrieval(), _FailingChatModel())
    return RunWorker(SessionFactory, settings, FakeAgentServiceClient(service))


def _event(
    message_id: str,
    text: str,
    *,
    chat_id: str = "chat_1",
    root_id: str = "root_1",
    create_time: int | None = None,
    message_type: str = "text",
    content: dict | None = None,
    sender_ref: str = "ou_a",
    mentioned: bool = True,
) -> dict:
    mentions = (
        [{"key": "@_user_1", "id": {"open_id": "ou_bot"}}] if mentioned else []
    )
    message = {
        "message_id": message_id,
        "chat_id": chat_id,
        "chat_type": "group",
        "message_type": message_type,
        "content": json.dumps(content if content is not None else {"text": text}),
        "mentions": mentions,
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


def _recall_event(message_id: str) -> dict:
    return {
        "header": {"event_type": "im.message.recalled_v1", "token": "test-token"},
        "event": {"message_id": message_id, "chat_id": "chat_1"},
    }


def _card_event(
    action: str,
    conversation_id: str,
    *,
    message_id: str | None = None,
    operator: str = "algo-a",
    operator_union_id: str | None = None,
    **extra,
) -> dict:
    value = {
        "action": action,
        "conversation_id": conversation_id,
        "message_id": message_id,
    }
    value.update(extra)
    return {
        "header": {"event_type": "card.action.trigger", "token": "test-token"},
        "event": {
            "operator": {
                "open_id": operator,
                **(
                    {"union_id": operator_union_id}
                    if operator_union_id is not None
                    else {}
                ),
            },
            "action": {"value": value},
        },
    }


async def _post(client: AsyncClient, payload: dict):
    return await client.post("/api/v1/channels/feishu/events", json=payload)


async def test_receipt_uses_typing_reaction(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    class _ReceiptClient:
        async def add_reaction(self, *, message_id: str, emoji_type: str) -> None:
            calls.append((message_id, emoji_type))

    settings = get_settings()
    monkeypatch.setattr(settings, "feishu_receipt_reaction_enabled", True)
    monkeypatch.setattr(
        "feature_assistant.channels.feishu.events.build_feishu_client",
        lambda _settings: _ReceiptClient(),
    )

    _schedule_receipt(settings, "om_typing_receipt")
    await asyncio.sleep(0)

    assert calls == [("om_typing_receipt", "Typing")]


async def test_add_reaction_sends_typing_emoji_type(monkeypatch) -> None:
    requests: list[tuple[str, dict]] = []

    class _HttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:
            return None

        async def post(self, url: str, **kwargs):
            requests.append((url, kwargs))
            return httpx.Response(200, json={"code": 0})

    sender = FeishuClient(
        app_id="app_id",
        app_secret="app_secret",
        base_url="https://example.test",
    )

    async def _tenant_token() -> str:
        return "tenant_token"

    monkeypatch.setattr(sender, "_tenant_token", _tenant_token)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kwargs: _HttpClient())

    await sender.add_reaction(message_id="om_typing_payload")

    assert requests == [
        (
            "https://example.test/im/v1/messages/om_typing_payload/reactions",
            {
                "headers": {"Authorization": "Bearer tenant_token"},
                "json": {"reaction_type": {"emoji_type": "Typing"}},
            },
        )
    ]


async def _get_turn(client: AsyncClient, turn_id: str) -> dict:
    response = await client.get(
        f"/api/v1/chat/turns/{turn_id}", headers={"X-User-Id": "algo-a"}
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_mention_without_bot_open_id_is_not_triggered() -> None:
    payload = _event("om_mention", "@_user_1 hi", mentioned=True)
    event = parse_message_event(payload, bot_open_id=None)
    assert event is not None and event.mentioned_bot is False

    matched = parse_message_event(payload, bot_open_id="ou_bot")
    assert matched is not None and matched.mentioned_bot is True


async def test_recalled_message_excluded_from_merge(
    client: AsyncClient, ingest, close_due
) -> None:
    asked = await ingest("第一条", external_message_id="om_recall_1")
    await ingest("第二条", external_message_id="om_recall_2")

    assert (await _post(client, _recall_event("om_recall_1"))).status_code == 200
    assert await close_due() == 1

    turn = await _get_turn(client, asked["turn_id"])
    assert turn["merged_question"] == "第二条"
    assert [item["excerpt"] for item in turn["input_messages"]] == ["第二条"]


async def test_all_recalled_turn_is_cancelled(
    client: AsyncClient, ingest, close_due
) -> None:
    asked = await ingest("会被撤回", external_message_id="om_recall_all")
    assert (await _post(client, _recall_event("om_recall_all"))).status_code == 200
    assert await close_due() == 1

    turn = await _get_turn(client, asked["turn_id"])
    assert turn["status"] == "CANCELLED"
    assert turn["input_messages"] == []


async def test_image_relays_to_handoff_thread(client: AsyncClient, ask) -> None:
    asked = await ask("user_gender 的来源？")
    await client.post(
        f"/api/v1/chat/conversations/{asked['conversation_id']}/handoff",
        json={},
        headers={"X-User-Id": "algo-a"},
    )
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, asked["conversation_id"])
        assert conversation is not None
        conversation.handoff_ref = "chat_order:om_root"
        await session.commit()

    response = await _post(
        client,
        _event(
            "om_image_relay",
            "",
            chat_id="chat_order",
            root_id="om_root",
            message_type="image",
            content={"image_key": "img_1"},
            sender_ref="ou_oncall",
        ),
    )
    assert response.status_code == 200, response.text

    async with SessionFactory() as session:
        relayed = await session.scalar(
            select(Message).where(Message.external_message_id == "om_image_relay")
        )
        unsupported = await session.scalar(
            select(Message).where(
                Message.conversation_id == asked["conversation_id"],
                Message.content.contains("只支持文本"),
            )
        )
    assert relayed is not None
    assert relayed.content == "[图片]"
    assert relayed.sender_type == "HUMAN"
    assert unsupported is None


async def test_group_ai_paused_after_handoff(
    client: AsyncClient, ingest, close_due
) -> None:
    asked = await ingest(
        "第一问",
        external_ref="chat_1:root_pause",
        external_message_id="om_pause_1",
        sender_ref="ou_a",
    )
    assert await close_due() == 1
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, asked["conversation_id"])
        assert conversation is not None
        conversation.handoff_at = utcnow()
        await session.commit()

    blocked = await _post(
        client,
        _event("om_pause_2", "@_user_1 再问", root_id="root_pause"),
    )
    assert blocked.status_code == 200, blocked.text

    async with SessionFactory() as session:
        notice = await session.scalar(
            select(Message).where(
                Message.reply_external_message_id == "om_pause_2",
                Message.direction == "OUTBOUND",
            )
        )
        turn_count = len((await session.scalars(select(Turn))).all())
    assert notice is not None and "已转人工" in notice.content
    assert turn_count == 1

    assert (
        await _post(client, _event("om_pause_3", "/收集", root_id="root_pause"))
    ).status_code == 200
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, asked["conversation_id"])
    assert conversation is not None and conversation.handoff_at is None

    reopened = await _post(
        client, _event("om_pause_4", "@_user_1 重开", root_id="root_pause")
    )
    assert reopened.status_code == 200
    async with SessionFactory() as session:
        turns = (await session.scalars(select(Turn))).all()
    assert len(turns) == 2


async def test_ticket_group_card_resolve_uses_union_identity(
    client: AsyncClient, bind_group
) -> None:
    await bind_group("chat_card_union", "ou_bot1_owner", union_id="on_owner")
    async with SessionFactory() as session:
        conversation = await session.scalar(
            select(Conversation).where(Conversation.external_ref == "chat_card_union")
        )
        assert conversation is not None
        conversation_id = conversation.id

    denied = await _post(
        client,
        _card_event(
            "resolve_confirm",
            conversation_id,
            operator="ou_bot2_owner",
            operator_union_id="on_other",
        ),
    )
    assert denied.status_code == 200
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, conversation_id)
        assert conversation is not None and conversation.status == "ACTIVE"

    allowed = await _post(
        client,
        _card_event(
            "resolve_confirm",
            conversation_id,
            operator="ou_bot2_owner",
            operator_union_id="on_owner",
        ),
    )
    assert allowed.status_code == 200
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, conversation_id)
        ticket = await session.scalar(
            select(Ticket).where(Ticket.conversation_id == conversation_id)
        )
    assert conversation is not None and conversation.status == "CLOSED"
    assert ticket is not None and ticket.status == "RESOLVED"


async def test_claim_orders_by_first_message_time(
    client: AsyncClient, bind_group, close_due, claim
) -> None:
    await bind_group("chat_late", "ou_a")
    await bind_group("chat_early", "ou_a")
    late = _event(
        "om_order_late",
        "@_user_1 晚",
        chat_id="chat_late",
        root_id="root_late",
        create_time=2_000,
    )
    early = _event(
        "om_order_early",
        "@_user_1 早",
        chat_id="chat_early",
        root_id="root_early",
        create_time=1_000,
    )
    assert (await _post(client, late)).status_code == 200
    assert (await _post(client, early)).status_code == 200
    assert await close_due() == 2

    first = await claim()
    second = await claim()
    assert first is not None and first.question == "早"
    assert second is not None and second.question == "晚"


async def test_retry_notice_created(client: AsyncClient, ask) -> None:
    asked = await ask("user_age 的单位？")
    worker = _failing_worker()
    assert await worker.run_once() is True

    turn = await _get_turn(client, asked["turn_id"])
    notices = [m for m in turn["messages"] if "正在重试" in m["content"]]
    assert len(notices) == 1
    assert notices[0]["status"] == "SENT"


async def test_feedback_card_and_callback(
    client: AsyncClient, ingest, close_due, worker: RunWorker
) -> None:
    asked = await ingest("请问 user_age", external_message_id="om_feedback")
    assert await close_due() == 1
    assert await worker.run_once() is True

    sender = _CardSender()
    delivery = DeliveryService(SessionFactory, sender, get_settings())
    assert await delivery.deliver_pending() == 1
    _, card = sender.cards[0]
    assert "feedback_up" in json.dumps(card, ensure_ascii=False)

    turn = await _get_turn(client, asked["turn_id"])
    answer_id = turn["messages"][-1]["id"]

    other = await _post(
        client,
        _card_event(
            "feedback_down",
            asked["conversation_id"],
            message_id=answer_id,
            operator="ou_other",
        ),
    )
    assert other.status_code == 200

    mine = await _post(
        client,
        _card_event("feedback_up", asked["conversation_id"], message_id=answer_id),
    )
    assert mine.status_code == 200
    async with SessionFactory() as session:
        answer = await session.get(Message, answer_id)
    assert answer is not None and answer.feedback == "UP"


async def test_csat_submit_updates_card_in_place(
    client: AsyncClient, ingest
) -> None:
    asked = await ingest("请问 user_age", external_message_id="om_csat_in_place")
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, asked["conversation_id"])
        assert conversation is not None
        conversation.csat_requested_at = utcnow()
        await session.commit()

    card = await process_feishu_event(
        _card_event(
            "csat_submit",
            asked["conversation_id"],
            message_id="om_card",
            score=5,
        ),
        get_settings(),
    )
    assert card is not None
    rendered = json.dumps(card, ensure_ascii=False)
    assert "5 分" in rendered
    assert "button" not in rendered
    response = card_action_response(card)
    assert response["card"]["type"] == "raw"
    assert response["toast"]["type"] == "success"

    # 重复点击仍返回静态卡片，不新增任何消息。
    repeat = await process_feishu_event(
        _card_event(
            "csat_submit",
            asked["conversation_id"],
            message_id="om_card",
            score=5,
        ),
        get_settings(),
    )
    assert repeat is not None
    async with SessionFactory() as session:
        message_count = await session.scalar(select(func.count(Message.id)))
    assert message_count == 1


async def test_metrics_endpoint(client: AsyncClient) -> None:
    metrics.reset()
    assert (await client.get("/api/v1/metrics")).status_code == 401

    headers = {"Authorization": "Bearer test-internal-token"}
    response = await client.get("/api/v1/metrics", headers=headers)
    assert response.status_code == 200
    payload = response.json()
    assert {"counters", "timings", "ratios"} <= set(payload)

    assert (
        await _post(client, _event("om_metric_1", "@_user_1 hi", root_id="root_metric"))
    ).status_code == 200
    counters = (await client.get("/api/v1/metrics", headers=headers)).json()["counters"]
    received = [
        item["value"]
        for item in counters
        if item["name"] == "events_received"
        and item["labels"] == {"channel": "feishu"}
    ]
    assert received and received[0] >= 1


async def test_multi_sender_reply_prefers_owner_last(
    client: AsyncClient, ingest, close_due, worker: RunWorker
) -> None:
    await ingest(
        "发起人第一条",
        external_ref="chat_1:root_owner",
        external_message_id="om_owner_a1",
        sender_ref="ou_a",
    )
    await ingest(
        "发起人第二条",
        external_ref="chat_1:root_owner",
        external_message_id="om_owner_a2",
        sender_ref="ou_a",
    )
    await ingest(
        "其他人的消息",
        external_ref="chat_1:root_owner",
        external_message_id="om_owner_b1",
        sender_ref="ou_b",
    )
    assert await close_due() == 1
    assert await worker.run_once() is True

    sender = _CardSender()
    delivery = DeliveryService(SessionFactory, sender, get_settings())
    assert await delivery.deliver_pending() == 1

    target, card = sender.cards[0]
    # 全局最后一条是 ou_b，但应优先 reply 发起人 ou_a 的最后一条。
    assert target == "om_owner_a2"
    assert "collapsible_panel" in json.dumps(card, ensure_ascii=False)


async def test_single_message_card_has_no_summary_panel(
    client: AsyncClient, ingest, close_due, worker: RunWorker
) -> None:
    await ingest("只有一条", external_message_id="om_single_card")
    assert await close_due() == 1
    assert await worker.run_once() is True

    sender = _CardSender()
    delivery = DeliveryService(SessionFactory, sender, get_settings())
    assert await delivery.deliver_pending() == 1
    _, card = sender.cards[0]
    assert "collapsible_panel" not in json.dumps(card, ensure_ascii=False)


async def test_load_inputs_are_numbered(client: AsyncClient, ingest, close_due) -> None:
    asked = await ingest(
        "第一条", external_message_id="om_numbered_1", sender_ref="ou_a"
    )
    await ingest(
        "第二条", external_message_id="om_numbered_2", sender_ref="ou_a"
    )
    assert await close_due() == 1

    async with SessionFactory() as session:
        inputs = await RunService(session, get_settings()).load_inputs(
            asked["turn_id"]
        )
    assert inputs == ["[M1] ou_a：第一条", "[M2] ou_a：第二条"]


async def test_trace_endpoint(client: AsyncClient, ingest, close_due) -> None:
    asked = await ingest("trace 测试", external_message_id="om_trace_1")
    assert await close_due() == 1

    response = await client.get(
        "/api/v1/chat/traces/om_trace_1", headers={"X-User-Id": "algo-a"}
    )
    assert response.status_code == 200, response.text
    trace = response.json()
    assert trace["turn_id"] == asked["turn_id"]
    assert trace["turn_status"] == "QUEUED"
    assert len(trace["run_ids"]) == 1
    assert len(trace["input_message_ids"]) == 1
