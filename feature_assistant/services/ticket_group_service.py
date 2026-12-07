"""飞书工单群绑定：待绑定工单收敛与绑定。

三路信号（建群回调、群事件、首条消息）都先按 ``chat_id`` 收敛到同一张
``PENDING`` 工单；只有带 owner 的回调才把工单推进到 ``BOUND`` 并创建会话。

- ``UNIQUE(tickets.chat_id)`` 保证并发只产生一张工单；
- ``PENDING`` 不创建 Conversation、不落消息；
- owner 绑定时写入，之后不可变；重复回调幂等，owner 冲突保留原值。
"""

import logging
from datetime import datetime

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
        requester_union_id: str | None = None,
        requester_name: str | None = None,
        oncall_union_ids: list[str] | None = None,
        group_created_at: datetime | None = None,
        source: TicketBindSource = TicketBindSource.CALLBACK,
        group_name: str | None = None,
    ) -> Ticket:
        """把工单推进到 BOUND 并创建/复用会话；重复绑定幂等。

        ``requester_union_id`` 是跨应用身份标识；旧调用方未提供时保持 NULL，
        触发判定会回退到历史 ``owner_user_id`` 的 open_id 比较。
        """
        ticket = await self.ensure_pending_ticket(
            chat_id, source=source, group_name=group_name
        )
        # 抢占式行锁 + 强制刷新：并发首绑回调串行化，后到者必须看到已提交的
        # BOUND 状态。SQLite（仅测试）会忽略 FOR UPDATE，唯一约束仍是最终保护。
        locked = await self._session.scalar(
            select(Ticket)
            .where(Ticket.id == ticket.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked is not None:
            ticket = locked

        if ticket.bind_status == TicketBindStatus.BOUND.value:
            # 重复回调只补全缺失字段，不覆盖已绑定记录：否则会出现「身份是 A 的、
            # 群名和值班名单是 B 的」混合记录。
            self._apply_group_metadata(
                ticket,
                group_name=group_name,
                requester_name=requester_name,
                oncall_union_ids=oncall_union_ids,
                group_created_at=group_created_at,
                only_missing=True,
            )
            if (
                ticket.requester_union_id
                and requester_union_id
                and ticket.requester_union_id != requester_union_id
            ):
                logger.warning(
                    "工单群重复绑定 requester_union_id 冲突，保留原发起人："
                    "chat_id=%s ticket=%s 原 union=%s 新 union=%s",
                    chat_id,
                    ticket.id,
                    ticket.requester_union_id,
                    requester_union_id,
                )
            elif requester_union_id and ticket.requester_union_id is None:
                if ticket.owner_user_id in (None, owner_open_id):
                    # 已绑定的历史工单没有 union_id：允许同一发起人的回调补全，
                    # 不改变会话归属。
                    ticket.requester_union_id = requester_union_id
                    if ticket.conversation_id:
                        conversation = await self._session.get(
                            Conversation, ticket.conversation_id
                        )
                        if (
                            conversation is not None
                            and conversation.owner_union_id is None
                            and conversation.owner_user_id in (None, owner_open_id)
                        ):
                            conversation.owner_union_id = requester_union_id
                else:
                    logger.warning(
                        "工单群重复绑定 open_id 冲突，保留原发起人，不补全 union："
                        "chat_id=%s ticket=%s 原 open_id=%s 新 open_id=%s",
                        chat_id,
                        ticket.id,
                        ticket.owner_user_id,
                        owner_open_id,
                    )
            if ticket.owner_user_id is None:
                ticket.owner_user_id = owner_open_id
            await self._session.flush()
            return ticket

        self._apply_group_metadata(
            ticket,
            group_name=group_name,
            requester_name=requester_name,
            oncall_union_ids=oncall_union_ids,
            group_created_at=group_created_at,
            only_missing=False,
        )
        conversation = await self._get_or_create_conversation(
            chat_id=chat_id,
            owner_open_id=owner_open_id,
            owner_union_id=requester_union_id,
            group_name=group_name,
        )
        now = utcnow()
        ticket.owner_user_id = owner_open_id
        ticket.requester_union_id = requester_union_id
        ticket.conversation_id = conversation.id
        ticket.bind_status = TicketBindStatus.BOUND.value
        ticket.bind_source = source.value
        ticket.bound_at = now
        ticket.updated_at = now
        await self._session.flush()
        return ticket

    @staticmethod
    def _apply_group_metadata(
        ticket: Ticket,
        *,
        group_name: str | None,
        requester_name: str | None,
        oncall_union_ids: list[str] | None,
        group_created_at: datetime | None,
        only_missing: bool,
    ) -> None:
        """写入群元数据；``only_missing`` 时只补空值，不覆盖已有记录。"""
        if group_name and (not only_missing or not ticket.group_name):
            ticket.group_name = group_name
            ticket.summary = group_name[:200]
        if requester_name and (not only_missing or not ticket.requester_name):
            ticket.requester_name = requester_name[:128]
        if oncall_union_ids is not None and (
            not only_missing or ticket.oncall_union_ids is None
        ):
            ticket.oncall_union_ids = list(
                dict.fromkeys(item for item in oncall_union_ids if item)
            )
        if group_created_at is not None and (
            not only_missing or ticket.group_created_at is None
        ):
            ticket.group_created_at = group_created_at

    async def close_by_card(
        self, conversation_id: str, *, resolved_by: str | None = None
    ) -> Ticket | None:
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
            conversation.resolved_by = (
                resolved_by or ticket.requester_union_id or ticket.owner_user_id
            )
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
        owner_union_id: str | None,
        group_name: str | None,
    ) -> Conversation:
        existing = await self._session.scalar(
            select(Conversation).where(
                Conversation.channel == ChannelType.FEISHU_GROUP.value,
                Conversation.external_ref == chat_id,
            )
        )
        if existing is not None:
            self._backfill_owner_union_id(existing, owner_open_id, owner_union_id)
            return existing

        conversation = Conversation(
            id=new_id("conv"),
            channel=ChannelType.FEISHU_GROUP.value,
            external_ref=chat_id,
            owner_user_id=owner_open_id,
            owner_union_id=owner_union_id,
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
            # 并发首绑落败者同样要补全 union，否则会话永远缺跨应用身份。
            self._backfill_owner_union_id(existing, owner_open_id, owner_union_id)
            return existing
        return conversation

    @staticmethod
    def _backfill_owner_union_id(
        conversation: Conversation, owner_open_id: str, owner_union_id: str | None
    ) -> None:
        """只补空值，且要求 open_id 与现有归属一致，避免覆盖他人身份。"""
        if (
            owner_union_id
            and conversation.owner_union_id is None
            and conversation.owner_user_id in (None, owner_open_id)
        ):
            conversation.owner_union_id = owner_union_id
