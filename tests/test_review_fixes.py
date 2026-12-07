"""2026-11-28 缺陷审查回归：租约、投递恢复、结算竞态、姓名超时、引用筛选、加密事件。"""

import asyncio
import base64
import hashlib
import json
import time
from datetime import timedelta

import pytest
from Crypto.Cipher import AES
from httpx import AsyncClient
from sqlalchemy import select, text, update

from feature_assistant.channels.feishu.delivery import DeliveryService
from feature_assistant.channels.feishu.events import _NAME_CLIENTS, _resolve_sender_name
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.infrastructure.db import SessionFactory, init_db
from feature_assistant.infrastructure.model_client import OpenAICompatibleChatModel
from feature_assistant.models.enums import (
    KnowledgeSourceType,
    MessageDirection,
    MessageStatus,
    SenderType,
)
from feature_assistant.models.models import (
    Conversation,
    HandoffOutbox,
    Message,
    Run,
    Ticket,
    Turn,
)
from feature_assistant.schemas import AssistantReply, Citation
from feature_assistant.services.handoff_outbox_service import HandoffOutboxService
from feature_assistant.services.run_service import RunService


class _Sender:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def reply_text(self, *, message_id: str, text: str) -> None:
        self.calls.append(message_id)

    async def reply_card(self, *, message_id: str, card: dict) -> str:
        self.calls.append(message_id)
        return "om_card"


async def _service_call(turn_id: str) -> tuple[Run | None, Turn | None]:
    async with SessionFactory() as session:
        run = await session.scalar(
            select(Run).where(Run.turn_id == turn_id).order_by(Run.created_at.desc())
        )
        turn = await session.get(Turn, turn_id)
        return run, turn


def test_effective_lease_covers_model_timeout() -> None:
    settings = get_settings()
    assert settings.effective_run_lease_seconds >= int(settings.model_timeout_seconds) + 30


async def test_lease_exhausted_escalates_to_handoff(
    client: AsyncClient, ask, claim
) -> None:
    settings = get_settings().model_copy(update={"agent_handoff_enabled": True})
    asked = await ask("租约耗尽是否转人工？")
    claimed = await claim()
    assert claimed is not None

    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == claimed.run_id)
            .values(
                attempt_no=settings.max_attempts,
                locked_until=utcnow() - timedelta(seconds=1),
            )
        )
        await session.commit()

    async with SessionFactory() as session:
        assert await RunService(session, settings).expire_stale_runs() == 1

    async with SessionFactory() as session:
        outbox = await session.scalar(
            select(HandoffOutbox).where(HandoffOutbox.run_id == claimed.run_id)
        )
        assert outbox is not None and outbox.status == "PENDING"
        assert outbox.payload["summary"].startswith("AI 执行超时")

    async with SessionFactory() as session:
        assert await HandoffOutboxService(session, settings).run_once() == 1

    async with SessionFactory() as session:
        conversation = await session.get(Conversation, asked["conversation_id"])
        ticket = await session.scalar(
            select(Ticket).where(Ticket.conversation_id == asked["conversation_id"])
        )
        turn = await session.get(Turn, asked["turn_id"])
    assert conversation is not None and conversation.handoff_at is not None
    assert ticket is not None and ticket.status == "OPEN"
    assert turn is not None and turn.status == "FAILED"


async def test_lease_exhausted_without_handoff_switch_only_fails(
    client: AsyncClient, ask, claim
) -> None:
    settings = get_settings()
    asked = await ask("租约耗尽但开关关闭")
    claimed = await claim()
    assert claimed is not None

    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == claimed.run_id)
            .values(
                attempt_no=settings.max_attempts,
                locked_until=utcnow() - timedelta(seconds=1),
            )
        )
        await session.commit()

    async with SessionFactory() as session:
        assert await RunService(session, settings).expire_stale_runs() == 1

    async with SessionFactory() as session:
        assert (await session.scalars(select(HandoffOutbox))).all() == []
        assert (await session.scalars(select(Ticket))).all() == []
        conversation = await session.get(Conversation, asked["conversation_id"])
        turn = await session.get(Turn, asked["turn_id"])
    assert conversation is not None and conversation.handoff_at is None
    assert turn is not None and turn.status == "FAILED"


async def test_finish_does_not_overwrite_superseded_turn(
    client: AsyncClient, ask, claim, finish
) -> None:
    asked = await ask("竞态：答案不应覆盖已作废轮次")
    claimed = await claim()
    assert claimed is not None

    async with SessionFactory() as session:
        await session.execute(
            update(Turn)
            .where(Turn.id == claimed.turn_id)
            .values(status="SUPERSEDED")
        )
        await session.commit()

    await finish(
        claimed.run_id,
        AssistantReply(answer="这条回答不应落库", citations=[]),
    )

    run, turn = await _service_call(asked["turn_id"])
    assert run is not None and run.status == "CANCELLED"
    assert turn is not None and turn.status == "SUPERSEDED"
    async with SessionFactory() as session:
        answers = await session.scalar(
            select(Message.id).where(
                Message.turn_id == asked["turn_id"],
                Message.direction == MessageDirection.OUTBOUND.value,
            )
        )
    assert answers is None


async def test_settlement_claim_is_conditional(client: AsyncClient, ask, claim) -> None:
    asked = await ask("结算只能成功一次")
    claimed = await claim()
    assert claimed is not None

    async with SessionFactory() as session:
        service = RunService(session, get_settings())
        assert await service._claim_turn_for_settlement(
            asked["turn_id"], "COMPLETED", now=utcnow()
        )
        await session.commit()

    async with SessionFactory() as session:
        service = RunService(session, get_settings())
        assert not await service._claim_turn_for_settlement(
            asked["turn_id"], "COMPLETED", now=utcnow()
        )


async def test_exhausted_sending_message_is_recovered(
    client: AsyncClient, ask
) -> None:
    asked = await ask("发送中崩溃的回收")
    async with SessionFactory() as session:
        session.add(
            Message(
                id=new_id("msg"),
                conversation_id=asked["conversation_id"],
                direction=MessageDirection.OUTBOUND.value,
                sender_type=SenderType.BOT.value,
                sender_ref="bot",
                content_type="TEXT",
                content="never delivered",
                status=MessageStatus.SENDING.value,
                delivery_attempts=get_settings().max_delivery_attempts,
                next_delivery_at=utcnow() - timedelta(minutes=5),
                created_at=utcnow(),
            )
        )
        await session.commit()
        message_id = (
            await session.scalar(
                select(Message.id).where(Message.content == "never delivered")
            )
        )

    delivery = DeliveryService(SessionFactory, _Sender(), get_settings())
    assert await delivery.deliver_pending() == 0

    async with SessionFactory() as session:
        stored = await session.get(Message, message_id)
    assert stored is not None
    assert stored.status == "FAILED"
    assert stored.next_delivery_at is None


async def test_sender_name_lookup_times_out(client: AsyncClient) -> None:
    settings = get_settings()
    key = f"{settings.feishu_app_id}:{settings.feishu_app_secret}"

    class _SlowClient:
        async def get_user_name(self, *, open_id: str) -> str | None:
            await asyncio.sleep(5)
            return "慢调用"

    previous = _NAME_CLIENTS.get(key)
    _NAME_CLIENTS[key] = _SlowClient()
    started = time.perf_counter()
    try:
        assert await _resolve_sender_name(settings, "ou_slow") is None
    finally:
        if previous is None:
            _NAME_CLIENTS.pop(key, None)
        else:
            _NAME_CLIENTS[key] = previous
    assert time.perf_counter() - started < 2.5


def test_citations_keep_only_referenced_sources() -> None:
    first = Citation(
        source_type=KnowledgeSourceType.FEISHU_DOC,
        source_id="doc_1",
        title="口径 A",
        doc_version="v1",
    )
    second = Citation(
        source_type=KnowledgeSourceType.FEISHU_DOC,
        source_id="doc_2",
        title="口径 B",
        doc_version="v2",
    )
    assert OpenAICompatibleChatModel._select_cited(
        "结论一 [S2]，结论二 [s1]，无效 [S9]", [first, second]
    ) == [first, second]
    assert OpenAICompatibleChatModel._select_cited(
        "没有任何来源标注", [first, second]
    ) == []


def _encrypt(encrypt_key: str, payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    pad = 16 - len(raw) % 16
    iv = b"0123456789abcdef"
    key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
    ciphertext = AES.new(key, AES.MODE_CBC, iv).encrypt(raw + bytes([pad]) * pad)
    return base64.b64encode(iv + ciphertext).decode("ascii")


async def test_encrypted_event_is_decrypted_and_processed(
    client: AsyncClient, monkeypatch, bind_group
) -> None:
    encrypt_key = "test-encrypt-key"
    await bind_group("chat_crypt", "ou_crypt")
    settings = get_settings()
    monkeypatch.setattr(settings, "feishu_encrypt_key", encrypt_key)

    event = {
        "schema": "2.0",
        "header": {
            "event_id": "ev_crypt",
            "event_type": "im.message.receive_v1",
            "token": "test-token",
        },
        "event": {
            "sender": {
                "sender_type": "user",
                "sender_id": {"open_id": "ou_crypt"},
            },
            "message": {
                "message_id": "om_crypt",
                "chat_id": "chat_crypt",
                "chat_type": "group",
                "message_type": "text",
                "content": json.dumps({"text": "@_user_1 加密事件"}),
                "mentions": [
                    {"key": "@_user_1", "id": {"open_id": "ou_bot"}, "name": "AI"}
                ],
            },
        },
    }
    encrypted = _encrypt(encrypt_key, event)
    body = json.dumps({"encrypt": encrypted})
    timestamp, nonce = "1700000000", "nonce"
    signature = hashlib.sha256(
        (timestamp + nonce + encrypt_key).encode("utf-8") + body.encode("utf-8")
    ).hexdigest()

    response = await client.post(
        "/api/v1/channels/feishu/events",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Lark-Request-Timestamp": timestamp,
            "X-Lark-Request-Nonce": nonce,
            "X-Lark-Signature": signature,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"code": 0}

    async with SessionFactory() as session:
        message = await session.scalar(
            select(Message).where(Message.external_message_id == "om_crypt")
        )
        turn = await session.get(Turn, message.turn_id) if message is not None else None
    assert message is not None
    assert message.content == "加密事件"
    assert turn is not None and turn.status == "COLLECTING"


async def test_init_db_rejects_stale_revision() -> None:
    async with SessionFactory() as session:
        original = await session.scalar(text("SELECT version_num FROM alembic_version"))
    assert original is not None

    async with SessionFactory() as session:
        await session.execute(
            text("UPDATE alembic_version SET version_num = 'stale_revision'")
        )
        await session.commit()

    try:
        with pytest.raises(RuntimeError, match="迁移版本不一致"):
            await init_db()
    finally:
        async with SessionFactory() as session:
            await session.execute(
                text("UPDATE alembic_version SET version_num = :value"),
                {"value": original},
            )
            await session.commit()

    await init_db()
