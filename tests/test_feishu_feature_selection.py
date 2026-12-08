"""飞书候选卡与选择回调：真实候选、原发起人、幂等和过期拒绝。

独立内存 SQLite；运行方式：``pytest --noconftest``。
"""

import os

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["INTERNAL_SERVICE_TOKEN"] = "test-internal-token"
os.environ["JWT_SECRET"] = "test-jwt-secret-with-at-least-32-characters"

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from feature_assistant.channels.feishu.cards import feature_clarification_card
from feature_assistant.channels.feishu.events import _process_card_action
from feature_assistant.common.settings import get_settings
from feature_assistant.models import Base
from feature_assistant.models.enums import ConversationStatus
from feature_assistant.models.models import Conversation, Message, Run, Turn
from feature_assistant.common.utils import utcnow
from feature_assistant.services.feature_selection import issue_selection_token

CANDIDATE = {
    "candidate_id": "f1",
    "feature_key": "derived:profile:user_gender",
    "resource_id": "table_a",
    "feature_id": "",
    "display_name": "用户性别",
    "feature_name": "user_gender",
    "domain": "profile",
    "owner": "owner_a",
    "status": "ACTIVE",
}


@pytest_asyncio.fixture
async def session_factory(monkeypatch) -> AsyncIterator:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(
        "feature_assistant.channels.feishu.events.SessionFactory", factory
    )
    yield factory
    await engine.dispose()


async def _conversation(session_factory) -> tuple[str, str]:
    async with session_factory() as session:
        conversation = Conversation(
            id="conv_feishu_1",
            channel="feishu_group",
            external_ref="chat_test",
            owner_user_id="ou_owner",
            status=ConversationStatus.ACTIVE.value,
            title="user_gender 的定义？",
        )
        turn = Turn(
            id="turn_clarify",
            conversation_id=conversation.id,
            status="COMPLETED",
            merged_question="user_gender 的定义？",
            message_count=1,
        )
        run = Run(
            id="run_clarify",
            turn_id=turn.id,
            attempt_no=1,
            status="SUCCEEDED",
            outcome_type="CLARIFY",
            diagnostics={"candidates": [CANDIDATE]},
        )
        session.add_all([conversation, turn, run])
        await session.commit()
    token = issue_selection_token(
        CANDIDATE,
        conversation_id=conversation.id,
        source_turn_id=turn.id,
        user_id="ou_owner",
        secret="test-internal-token",
    )
    return conversation.id, token


def _card_event(conversation_id: str, token: str, **overrides) -> dict:
    value = {
        "action": "select_feature",
        "conversation_id": conversation_id,
        "source_turn_id": "turn_clarify",
        "feature_key": CANDIDATE["feature_key"],
        "resource_id": CANDIDATE["resource_id"],
        "selection_token": token,
    }
    value.update(overrides)
    return {
        "header": {"event_type": "card.action.trigger"},
        "event": {"operator": {"open_id": "ou_owner"}, "action": {"value": value}},
    }


def _button_values(card: dict) -> list[dict]:
    actions = next(
        element["actions"]
        for element in card["elements"]
        if element.get("tag") == "action"
    )
    return [button["value"] for button in actions]


def test_card_has_at_most_five_real_candidates_without_snippet() -> None:
    candidates = []
    for index in range(7):
        item = {
            **CANDIDATE,
            "feature_key": f"derived:profile:user_gender_{index}",
            "selection_token": f"token_{index}",
            "snippet": "must-not-leak",
        }
        candidates.append(item)
    card = feature_clarification_card(
        conversation_id="conv_1",
        source_turn_id="turn_1",
        candidates=candidates,
    )
    values = _button_values(card)
    assert len(values) == 5
    assert values[0]["action"] == "select_feature"
    assert values[0]["source_turn_id"] == "turn_1"
    assert values[0]["feature_key"].startswith("derived:")
    assert values[0]["selection_token"] == "token_0"
    assert all("snippet" not in value for value in values)
    assert "must-not-leak" not in str(card)


async def test_valid_click_creates_one_selection_turn_and_duplicate_is_idempotent(
    session_factory,
) -> None:
    conversation_id, token = await _conversation(session_factory)
    settings = get_settings()
    event = _card_event(conversation_id, token)

    card = await _process_card_action(event, settings)
    assert card is not None
    assert "已提交选择" in str(card)
    card_again = await _process_card_action(event, settings)
    assert card_again is not None

    async with session_factory() as session:
        turns = (await session.scalars(select(Turn))).all()
        selection_turns = [turn for turn in turns if turn.id != "turn_clarify"]
        assert len(selection_turns) == 1
        assert selection_turns[0].merged_question == "user_gender 的定义？"
        inbound = await session.scalar(
            select(Message).where(
                Message.turn_id == selection_turns[0].id,
                Message.direction == "INBOUND",
            )
        )
        assert inbound is not None
        assert inbound.content == "我选择了上述特征，请继续回答原问题"
        assert inbound.raw_payload["feature_selection"]["feature_key"] == (
            CANDIDATE["feature_key"]
        )


@pytest.mark.parametrize(
    ("raw_candidates", "expected_text"),
    [
        (["bad", 123, None], "普通回答"),
        (
            [
                {**CANDIDATE, "selection_token": "signed-token"},
                "bad",
                123,
                {"feature_key": "derived:profile:must_not_render"},
            ],
            "请选择一个特征",
        ),
    ],
)
async def test_delivery_ignores_malformed_candidates_without_attribute_error(
    session_factory, raw_candidates, expected_text
) -> None:
    from feature_assistant.channels.feishu.delivery import DeliveryService
    from feature_assistant.models.models import Message

    class _Sender:
        def __init__(self) -> None:
            self.cards: list[dict] = []

        async def reply_card(self, *, message_id: str, card: dict) -> str:
            self.cards.append(card)
            return "om_reply"

    now = utcnow()
    async with session_factory() as session:
        conversation = Conversation(
            id="conv_delivery_bad_candidates",
            channel="feishu_group",
            owner_user_id="ou_owner",
            status=ConversationStatus.ACTIVE.value,
        )
        turn = Turn(
            id="turn_delivery_bad_candidates",
            conversation_id=conversation.id,
            status="COMPLETED",
            merged_question="user_gender 的定义？",
        )
        message = Message(
            id="msg_delivery_bad_candidates",
            conversation_id=conversation.id,
            turn_id=turn.id,
            direction="OUTBOUND",
            sender_type="BOT",
            content="普通回答",
            content_type="TEXT",
            status="PENDING",
            created_at=now,
        )
        run = Run(
            id="run_delivery_bad_candidates",
            turn_id=turn.id,
            attempt_no=1,
            status="SUCCEEDED",
            outcome_type="CLARIFY",
            diagnostics={
                "selection_required": True,
                "candidates": raw_candidates,
            },
        )
        run.answer_message_id = message.id
        session.add_all([conversation, turn, message, run])
        await session.commit()

        sender = _Sender()
        service = DeliveryService(session_factory, sender, get_settings())
        sent_id = await service._send(message, "om_target")

    assert sent_id == "om_reply"
    assert len(sender.cards) == 1
    assert expected_text in str(sender.cards[0])
    assert "must_not_render" not in str(sender.cards[0])


async def test_non_owner_and_expired_token_do_not_create_turn(
    session_factory,
) -> None:
    conversation_id, token = await _conversation(session_factory)
    settings = get_settings()

    non_owner = _card_event(conversation_id, token)
    non_owner["event"]["operator"]["open_id"] = "ou_other"
    rejected = await _process_card_action(non_owner, settings)
    assert rejected is not None
    assert "只能由原提问人" in str(rejected)

    expired = _card_event(conversation_id, "expired.token")
    card = await _process_card_action(expired, settings)
    assert card is not None
    assert "失效" in str(card) or "过期" in str(card)

    async with session_factory() as session:
        turns = (await session.scalars(select(Turn))).all()
    assert len(turns) == 1
