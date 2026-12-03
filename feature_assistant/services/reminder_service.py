"""工单群空闲「是否解决」单卡。

口径（2026-12-02 设计）：
- 最后一条群消息之后空闲满 ``effective_conversation_reminder_minutes`` 发一次卡片；
- 每个工单只发一次；新消息重置空闲计时但不重发；
- 只有点击「已解决」才关单；无点击不自动关单（不做 T2/T3、不做假定解决）；
- 开关 ``TICKET_GROUP_REMINDER_ENABLED`` 关闭时不发卡。
"""

import json
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from feature_assistant.channels.feishu.cards import resolution_check_card
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    MessageContentType,
    MessageDirection,
    MessageStatus,
    SenderType,
)
from feature_assistant.models.models import Conversation, Message


class ReminderService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self._session = session
        self._settings = settings or get_settings()

    async def run_once(
        self, *, now: datetime | None = None, limit: int = 50
    ) -> int:
        """发一批到期的空闲单卡；返回实际抢占并处理的会话数。"""
        if not self._settings.ticket_group_reminder_enabled:
            return 0

        now = now or utcnow()
        candidates = (
            await self._session.execute(
                select(Conversation.id, Conversation.next_reminder_at)
                .where(
                    Conversation.channel == ChannelType.FEISHU_GROUP.value,
                    Conversation.status == ConversationStatus.ACTIVE.value,
                    Conversation.handoff_at.is_(None),
                    Conversation.reminder_count == 0,
                    Conversation.next_reminder_at.is_not(None),
                    Conversation.next_reminder_at <= now,
                )
                .order_by(Conversation.next_reminder_at)
                .limit(limit)
            )
        ).all()
        if not candidates:
            return 0

        processed = 0
        for conversation_id, due_at in candidates:
            claimed = await self._session.execute(
                update(Conversation)
                .where(
                    Conversation.id == conversation_id,
                    Conversation.status == ConversationStatus.ACTIVE.value,
                    Conversation.handoff_at.is_(None),
                    Conversation.reminder_count == 0,
                    Conversation.next_reminder_at == due_at,
                )
                .values(next_reminder_at=None)
                .execution_options(synchronize_session=False)
            )
            if claimed.rowcount != 1:
                # 用户刚有新活动或会话状态已变化，跳过本轮。
                continue

            conversation = await self._session.get(
                Conversation, conversation_id, populate_existing=True
            )
            if conversation is None:
                continue
            target = await self._reply_target(conversation.id)
            if target is None:
                continue
            processed += 1
            conversation.reminder_count = 1
            conversation.last_reminded_at = now
            conversation.next_reminder_at = None
            self._session.add(
                Message(
                    id=new_id("msg"),
                    conversation_id=conversation.id,
                    direction=MessageDirection.OUTBOUND.value,
                    sender_type=SenderType.BOT.value,
                    sender_ref="bot",
                    sender_name="特征平台助手",
                    content_type=MessageContentType.CARD.value,
                    content=json.dumps(
                        resolution_check_card(conversation.id), ensure_ascii=False
                    ),
                    reply_external_message_id=target,
                    status=MessageStatus.PENDING.value,
                    raw_payload={"kind": "ticket_group_idle_card"},
                    created_at=now,
                )
            )

        await self._session.commit()
        return processed

    async def _reply_target(self, conversation_id: str) -> str | None:
        """回复到最后一条入站消息；工单群没有线程根，直接回复群消息。"""
        return await self._session.scalar(
            select(Message.external_message_id)
            .where(
                Message.conversation_id == conversation_id,
                Message.direction == MessageDirection.INBOUND.value,
                Message.external_message_id.is_not(None),
            )
            .order_by(
                func.coalesce(Message.event_time, Message.created_at).desc(),
                Message.created_at.desc(),
            )
            .limit(1)
        )
