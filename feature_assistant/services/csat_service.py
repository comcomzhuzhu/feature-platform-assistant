"""满意度（CSAT）：发起调查、提交评分。

时机参考 Chatwoot：会话确认解决后立即发起，每个解决周期只问一次。
群聊发交互卡片；网页只记录 ``csat_requested_at``，由前端展示评价入口。
"""

import json
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from feature_assistant.channels.feishu.cards import csat_card
from feature_assistant.common import metrics
from feature_assistant.common.errors import AppError
from feature_assistant.common.settings import Settings
from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.enums import (
    ChannelType,
    MessageContentType,
    MessageDirection,
    MessageStatus,
    SenderType,
)
from feature_assistant.models.models import Conversation, Message


async def request_csat(
    session: AsyncSession,
    conversation: Conversation,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> Message | None:
    """发起满意度调查；返回新建的群聊卡片消息，网页返回 None。

    - 未开启或本解决周期已发起过时跳过；
    - 群聊回复到线程根消息，网页由前端读取 ``csat_requested_at`` 展示入口。
    """
    if not settings.csat_enabled or conversation.csat_requested_at is not None:
        return None
    # 工单群满意度本阶段关闭：关单不发起评分卡。
    if (
        conversation.channel == ChannelType.FEISHU_GROUP.value
        and not settings.ticket_group_csat_enabled
    ):
        return None

    now = now or utcnow()
    conversation.csat_requested_at = now
    if conversation.channel != ChannelType.FEISHU_GROUP.value:
        return None

    root_id = _thread_root(conversation.external_ref)
    if root_id is None:
        return None

    message = Message(
        id=new_id("msg"),
        conversation_id=conversation.id,
        direction=MessageDirection.OUTBOUND.value,
        sender_type=SenderType.BOT.value,
        sender_ref="bot",
        sender_name="特征平台助手",
        content_type=MessageContentType.CARD.value,
        content=json.dumps(csat_card(conversation.id), ensure_ascii=False),
        reply_external_message_id=root_id,
        status=MessageStatus.PENDING.value,
        raw_payload={"kind": "csat"},
        created_at=now,
    )
    session.add(message)
    return message


async def submit_csat(
    session: AsyncSession,
    *,
    conversation: Conversation,
    score: int,
    comment: str | None,
    settings: Settings,
    now: datetime | None = None,
) -> None:
    """提交满意度；已提交或超过有效期时拒绝。"""
    now = now or utcnow()
    if conversation.csat_requested_at is None:
        raise AppError("当前会话还没有可评价的服务记录", status_code=400)
    if conversation.csat_submitted_at is not None:
        raise AppError("本次会话已提交过评价", status_code=409)

    max_age = timedelta(days=settings.csat_max_age_days)
    if now - conversation.csat_requested_at > max_age:
        raise AppError("评价已超过有效期", status_code=400)

    conversation.csat_score = score
    conversation.csat_comment = comment
    conversation.csat_submitted_at = now
    metrics.incr("csat_submitted", channel=conversation.channel)
    metrics.observe("csat_score", score, channel=conversation.channel)
    await session.flush()


def _thread_root(external_ref: str | None) -> str | None:
    if not external_ref or ":" not in external_ref:
        return None
    return external_ref.split(":", 1)[1] or None
