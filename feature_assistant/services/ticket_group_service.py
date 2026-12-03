"""飞书工单群绑定：待绑定工单收敛与绑定。

三路信号（建群回调、群事件、首条消息）都先按 ``chat_id`` 收敛到同一张
``PENDING`` 工单；只有带 owner 的回调才把工单推进到 ``BOUND`` 并创建会话。

- ``UNIQUE(tickets.chat_id)`` 保证并发只产生一张工单；
- ``PENDING`` 不创建 Conversation、不落消息；
- owner 绑定时写入，之后不可变；重复回调幂等，owner 冲突保留原值。
"""

import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    ResolutionMode,
    TicketBindSource,
    TicketBindStatus,
    TicketStatus,
)
from feature_assistant.models.models import Conversation, Ticket
from feature_assistant.services.conversation_service import ConversationService

logger = logging.getLogger(__name__)

_PLACEHOLDER_SUMMARY = "待绑定工单"


class TicketGroupService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self._session = session
        self._settings = settings or get_settings()

    async def get_by_chat_id(self, chat_id: str) -> Ticket | None:
        return await self._session.scalar(
            select(Ticket).where(Ticket.chat_id == chat_id)
        )

    async def ensure_pending_ticket(
        self,
        chat_id: str,
        *,
        source: TicketBindSource,
        group_name: str | None = None,
    ) -> Ticket:
        """按 chat_id 落/取同一张 PENDING 工单；不创建会话、不写消息。"""
        existing = await self.get_by_chat_id(chat_id)
        if existing is not None:
            return existing

        now = utcnow()
        ticket = Ticket(
            id=new_id("ticket"),
            owner_user_id=None,
            conversation_id=None,
            chat_id=chat_id,
            group_name=group_name,
            bind_status=TicketBindStatus.PENDING.value,
            bind_source=source.value,
            status=TicketStatus.OPEN.value,
            summary=(group_name or _PLACEHOLDER_SUMMARY)[:200],
            created_at=now,
            updated_at=now,
        )
        try:
            async with self._session.begin_nested():
                self._session.add(ticket)
                await self._session.flush()
        except IntegrityError:
            existing = await self.get_by_chat_id(chat_id)
            if existing is None:
                raise
            return existing
        return ticket

    async def bind_ticket_group(
        self,
        chat_id: str,
        owner_open_id: str,
        *,
        source: TicketBindSource = TicketBindSource.CALLBACK,
        group_name: str | None = None,
    ) -> Ticket:
        """把工单推进到 BOUND 并创建/复用会话；重复绑定幂等。"""
        ticket = await self.ensure_pending_ticket(
            chat_id, source=source, group_name=group_name
        )
        if group_name and ticket.group_name != group_name:
            ticket.group_name = group_name

        if ticket.bind_status == TicketBindStatus.BOUND.value:
            if ticket.owner_user_id and ticket.owner_user_id != owner_open_id:
                logger.warning(
                    "工单群重复绑定 owner 冲突，保留原 owner：chat_id=%s ticket=%s "
                    "原 owner=%s 新 owner=%s",
                    chat_id,
                    ticket.id,
                    ticket.owner_user_id,
                    owner_open_id,
                )
            return ticket

        conversation = await self._get_or_create_conversation(
            chat_id=chat_id,
            owner_open_id=owner_open_id,
            group_name=group_name,
        )
        now = utcnow()
        ticket.owner_user_id = owner_open_id
        ticket.conversation_id = conversation.id
        ticket.bind_status = TicketBindStatus.BOUND.value
        ticket.bind_source = source.value
        ticket.bound_at = now
        ticket.updated_at = now
        # 回调不传问题内容；群名可视为真实摘要，占位值在拿到群名后覆盖。
        if group_name:
            ticket.summary = group_name[:200]
        await self._session.flush()
        return ticket

    async def close_by_card(self, conversation_id: str) -> Ticket | None:
        """空闲卡片点击「已解决」：工单 RESOLVED、会话 CLOSED、取消未执行轮次。"""
        ticket = await self._session.scalar(
            select(Ticket).where(Ticket.conversation_id == conversation_id)
        )
        if ticket is None:
            return None
        conversation = await self._session.get(Conversation, conversation_id)
        now = utcnow()

        ticket.status = TicketStatus.RESOLVED.value
        ticket.resolution = ticket.resolution or "空闲卡片确认已解决"
        ticket.resolved_at = now
        ticket.updated_at = now

        if conversation is not None:
            conversation.status = ConversationStatus.CLOSED.value
            conversation.resolution = ResolutionMode.USER_CONFIRMED.value
            conversation.resolved_at = now
            conversation.resolved_by = ticket.owner_user_id
            conversation.closed_at = now
            conversation.next_reminder_at = None
            await ConversationService(
                self._session, self._settings
            ).cancel_open_turns(conversation.id)
        await self._session.flush()
        return ticket

    async def close_ticket_group(self, chat_id: str, *, reason: str) -> bool:
        """群解散 / 助手被移出：关闭工单与会话，取消未执行轮次。"""
        ticket = await self.get_by_chat_id(chat_id)
        if ticket is None:
            return False
        now = utcnow()
        ticket.status = TicketStatus.RESOLVED.value
        ticket.resolution = reason
        ticket.resolved_at = now
        ticket.updated_at = now
        if ticket.conversation_id:
            conversation = await self._session.get(
                Conversation, ticket.conversation_id
            )
            if conversation is not None:
                conversation.status = ConversationStatus.CLOSED.value
                conversation.resolution = None
                conversation.resolved_at = now
                conversation.resolved_by = "system"
                conversation.closed_at = now
                conversation.next_reminder_at = None
                await ConversationService(
                    self._session, self._settings
                ).cancel_open_turns(conversation.id)
        logger.info(
            "工单群已关闭：chat_id=%s ticket=%s reason=%s",
            chat_id,
            ticket.id,
            reason,
        )
        await self._session.flush()
        return True

    async def _get_or_create_conversation(
        self,
        *,
        chat_id: str,
        owner_open_id: str,
        group_name: str | None,
    ) -> Conversation:
        existing = await self._session.scalar(
            select(Conversation).where(
                Conversation.channel == ChannelType.FEISHU_GROUP.value,
                Conversation.external_ref == chat_id,
            )
        )
        if existing is not None:
            return existing

        conversation = Conversation(
            id=new_id("conv"),
            channel=ChannelType.FEISHU_GROUP.value,
            external_ref=chat_id,
            owner_user_id=owner_open_id,
            status=ConversationStatus.ACTIVE.value,
            title=(group_name or None),
        )
        try:
            async with self._session.begin_nested():
                self._session.add(conversation)
                await self._session.flush()
        except IntegrityError:
            existing = await self._session.scalar(
                select(Conversation).where(
                    Conversation.channel == ChannelType.FEISHU_GROUP.value,
                    Conversation.external_ref == chat_id,
                )
            )
            if existing is None:
                raise
            return existing
        return conversation
