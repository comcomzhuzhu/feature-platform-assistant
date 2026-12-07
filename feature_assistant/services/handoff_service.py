"""网页转人工与双向桥接。

流程：
1. 网页发起 handoff：创建工单、置 ``conversation.handoff_at``、向工单群发通知卡片；
2. 通知卡片发送成功后，``DeliveryService`` 把返回的 message_id 记为 ``handoff_ref``
   （``chat_id:message_id``），该消息即飞书线程根；
3. 网页消息通过 ``POST /conversations/{id}/messages`` 转投线程；
4. 线程内非发起人的消息写回网页会话，作为 ``HUMAN`` 出站消息。

桥接期间 AI 不参与：``ConversationService.ask`` 对 web 会话直接拒绝。
"""

import json

from sqlalchemy import case, false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from feature_assistant.channels.feishu.cards import handoff_card
from feature_assistant.common import metrics
from feature_assistant.common.errors import AppError
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    MessageContentType,
    MessageDirection,
    MessageStatus,
    SenderType,
    TicketCategory,
    TicketPriority,
    TicketStatus,
)
from feature_assistant.models.models import Conversation, Message, Ticket, Turn
from feature_assistant.schemas import (
    HandoffRequest,
    HandoffResponse,
    MessageDetail,
)
from feature_assistant.services.conversation_service import (
    ConversationService,
    is_conversation_owner,
)

_ACTIVE_TICKET_STATUSES = (
    TicketStatus.OPEN.value,
    TicketStatus.IN_PROGRESS.value,
    TicketStatus.WAITING_USER.value,
)


class HandoffService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self._session = session
        self._settings = settings or get_settings()

    # ------------------------------------------------------------------ 发起

    async def create(
        self,
        *,
        user_id: str,
        conversation_id: str,
        payload: HandoffRequest,
    ) -> HandoffResponse:
        conversation = await self._owned_conversation(user_id, conversation_id)
        if conversation.channel != ChannelType.WEB.value:
            raise AppError("只有网页会话支持转人工", status_code=400)
        if conversation.status != ConversationStatus.ACTIVE.value:
            raise AppError("会话当前不可转人工", status_code=409)
        if conversation.handoff_at is not None:
            return await self._existing_handoff(conversation)

        ticket = await self._active_ticket(conversation.id)
        if ticket is None:
            summary = (payload.reason or conversation.title or "网页会话转人工")[:200]
            ticket = Ticket(
                id=new_id("ticket"),
                owner_user_id=user_id,
                conversation_id=conversation.id,
                category=payload.category.value,
                priority=payload.priority.value,
                status=TicketStatus.OPEN.value,
                summary=summary,
                detail=payload.reason,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            self._session.add(ticket)

        # 手动转人工要连正在生成的轮次一起作废，避免人工接管后仍投递 AI 回答。
        await self._apply_handoff(
            conversation,
            ticket,
            reason=payload.reason,
            source="网页",
            include_running=True,
        )
        await self._session.flush()
        return HandoffResponse(
            conversation_id=conversation.id,
            ticket_id=ticket.id,
            handoff_at=conversation.handoff_at,
        )

    async def escalate(
        self,
        conversation: Conversation,
        *,
        summary: str,
        reason: str | None = None,
        category: TicketCategory = TicketCategory.OTHER,
        priority: TicketPriority = TicketPriority.HIGH,
        source: str = "会话",
    ) -> Ticket:
        """系统自动转人工：复用未关闭工单，置转人工标记并通知工单群。"""
        ticket = await self._active_ticket(conversation.id)
        if ticket is None:
            now = utcnow()
            ticket = Ticket(
                id=new_id("ticket"),
                owner_user_id=conversation.owner_user_id,
                conversation_id=conversation.id,
                category=category.value,
                priority=priority.value,
                status=TicketStatus.OPEN.value,
                summary=summary[:200],
                detail=reason,
                created_at=now,
                updated_at=now,
            )
            self._session.add(ticket)

        await self._apply_handoff(conversation, ticket, reason=reason, source=source)
        await self._session.flush()
        return ticket

    async def apply_agent_handoff(
        self,
        *,
        conversation_id: str,
        turn_id: str,
        summary: str,
        reason: str | None = None,
    ) -> Ticket:
        """幂等执行 Agent HANDOFF 副作用。

        调用方（handoff outbox）负责事务边界；本方法在同一事务内完成
        建单/复用、置 handoff_at、写用户 handoff_notice，不投递外部 API。
        """
        conversation = await self._session.get(Conversation, conversation_id)
        if conversation is None:
            raise RuntimeError("会话不存在，无法执行转人工")
        ticket = await self.escalate(
            conversation,
            summary=summary,
            reason=reason,
            source="Agent Runtime",
        )
        turn = await self._session.get(Turn, turn_id)
        if turn is not None:
            await self._add_agent_handoff_notice(conversation, turn, ticket)
        return ticket

    async def _initiator_reply_target(
        self, conversation: Conversation, turn_id: str
    ) -> str | None:
        """取该轮次入站消息里发起人的第一条作为回复目标，没有则回退任意一条。

        只对已知发起人身份生成比较条件：值为 NULL 时 ``== None`` 会编译成
        ``IS NULL``，历史消息会被全部当成「发起人」，使优先排序失效。
        """
        owner_conditions = []
        if conversation.owner_user_id:
            owner_conditions.append(Message.sender_ref == conversation.owner_user_id)
        if conversation.owner_union_id:
            owner_conditions.append(
                Message.sender_union_id == conversation.owner_union_id
            )
        owner_match = or_(*owner_conditions) if owner_conditions else false()
        return await self._session.scalar(
            select(Message.external_message_id)
            .where(
                Message.turn_id == turn_id,
                Message.direction == MessageDirection.INBOUND.value,
                Message.external_message_id.is_not(None),
            )
            .order_by(case((owner_match, 0), else_=1), Message.created_at)
            .limit(1)
        )

    async def _add_agent_handoff_notice(
        self, conversation: Conversation, turn: Turn, ticket: Ticket
    ) -> None:
        """outbox 成功后才告诉用户“已转人工”，与“建议转人工”区分。"""
        now = utcnow()
        is_web = conversation.channel == ChannelType.WEB.value
        reply_target = None
        if not is_web:
            reply_target = await self._initiator_reply_target(conversation, turn.id)
        self._session.add(
            Message(
                id=new_id("msg"),
                conversation_id=conversation.id,
                turn_id=turn.id,
                direction=MessageDirection.OUTBOUND.value,
                sender_type=SenderType.BOT.value,
                sender_ref="bot",
                sender_name="特征平台助手",
                content_type=MessageContentType.TEXT.value,
                content=(
                    "抱歉，这个问题暂时没能生成回答，已转人工跟进"
                    f"（工单 {ticket.id}）。负责的同学会尽快回复你。"
                ),
                status=(
                    MessageStatus.SENT.value if is_web else MessageStatus.PENDING.value
                ),
                reply_external_message_id=reply_target,
                raw_payload={"kind": "handoff_notice"},
                created_at=now,
                sent_at=now if is_web else None,
            )
        )

    # ------------------------------------------------------------------ 桥接

    async def relay_web_message(
        self,
        *,
        user_id: str,
        conversation_id: str,
        content: str,
    ) -> MessageDetail:
        """网页用户消息：写入会话并转投飞书线程。"""
        conversation = await self._owned_conversation(user_id, conversation_id)
        if conversation.handoff_at is None:
            raise AppError("会话未转人工", status_code=409)
        if conversation.status != ConversationStatus.ACTIVE.value:
            raise AppError("会话已结束", status_code=409)
        root_id = self._thread_root(conversation.handoff_ref)
        if root_id is None:
            raise AppError("转人工线程尚未就绪，请稍后重试", status_code=409)

        now = utcnow()
        message = Message(
            id=new_id("msg"),
            conversation_id=conversation.id,
            direction=MessageDirection.OUTBOUND.value,
            sender_type=SenderType.USER.value,
            sender_ref=user_id,
            sender_name="网页用户",
            content_type=MessageContentType.TEXT.value,
            content=f"[网页] {content}",
            reply_external_message_id=root_id,
            status=MessageStatus.PENDING.value,
            raw_payload={"kind": "bridge_web"},
            created_at=now,
        )
        self._session.add(message)
        conversation.last_active_at = now
        await self._session.flush()
        return MessageDetail.model_validate(message)

    async def relay_group_message(
        self,
        *,
        external_ref: str,
        sender_ref: str,
        sender_name: str | None,
        external_message_id: str,
        content: str,
        sender_union_id: str | None = None,
    ) -> bool:
        """飞书线程消息写回网页会话；返回是否命中转人工会话。"""
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.handoff_ref == external_ref,
                Conversation.channel == ChannelType.WEB.value,
                Conversation.status.in_(
                    (
                        ConversationStatus.ACTIVE.value,
                        ConversationStatus.RESOLVED.value,
                    )
                ),
            )
        )
        if conversation is None:
            return False
        duplicated = await self._session.scalar(
            select(Message.id).where(
                Message.conversation_id == conversation.id,
                Message.external_message_id == external_message_id,
            )
        )
        if duplicated is not None:
            return True

        now = utcnow()
        is_initiator = is_conversation_owner(
            conversation, user_id=sender_ref, union_id=sender_union_id
        )
        # 发起人自己发到群里的内容仍记为入站；其他人的回复才是人工出站。
        self._session.add(
            Message(
                id=new_id("msg"),
                conversation_id=conversation.id,
                direction=(
                    MessageDirection.INBOUND.value
                    if is_initiator
                    else MessageDirection.OUTBOUND.value
                ),
                sender_type=SenderType.USER.value if is_initiator else SenderType.HUMAN.value,
                sender_ref=sender_ref,
                sender_union_id=sender_union_id,
                sender_name=sender_name,
                external_message_id=external_message_id,
                content_type=MessageContentType.TEXT.value,
                content=content,
                status=(
                    MessageStatus.RECEIVED.value
                    if is_initiator
                    else MessageStatus.SENT.value
                ),
                sent_at=None if is_initiator else now,
                raw_payload={"kind": "bridge_feishu"},
                created_at=now,
            )
        )
        conversation.last_active_at = now
        await self._session.flush()
        return True

    # ------------------------------------------------------------------ 内部

    async def _apply_handoff(
        self,
        conversation: Conversation,
        ticket: Ticket,
        *,
        reason: str | None,
        source: str,
        include_running: bool = False,
    ) -> None:
        """置转人工标记、取消未完成的 AI 轮次并向工单群投递通知卡片。"""
        conversation.handoff_at = utcnow()
        conversation.reminder_count = 0
        conversation.next_reminder_at = None
        metrics.incr("handoffs_created", channel=conversation.channel)
        cancelled = await ConversationService(
            self._session, self._settings
        ).cancel_open_turns(conversation.id, include_running=include_running)
        self._enqueue_handoff_card(conversation, ticket, reason=reason, source=source)
        await self._notify_cancelled_turns(conversation, ticket, cancelled)

    async def _notify_cancelled_turns(
        self,
        conversation: Conversation,
        ticket: Ticket,
        turns: list[Turn],
    ) -> None:
        """转人工取消排队轮次时逐条告知用户，避免问题被静默丢弃。"""
        if not turns:
            return
        is_web = conversation.channel == ChannelType.WEB.value
        now = utcnow()
        for turn in turns:
            has_inbound = await self._session.scalar(
                select(Message.id)
                .where(
                    Message.turn_id == turn.id,
                    Message.direction == MessageDirection.INBOUND.value,
                )
                .limit(1)
            )
            if has_inbound is None:
                continue
            reply_target = None
            if not is_web:
                reply_target = await self._initiator_reply_target(
                    conversation, turn.id
                )
            self._session.add(
                Message(
                    id=new_id("msg"),
                    conversation_id=conversation.id,
                    # 不绑定已取消的 turn：投递层会按 turn 状态作废其出站消息，
                    # 这条告知必须独立发出。
                    turn_id=None,
                    direction=MessageDirection.OUTBOUND.value,
                    sender_type=SenderType.BOT.value,
                    sender_ref="bot",
                    sender_name="特征平台助手",
                    content_type=MessageContentType.TEXT.value,
                    content=(
                        "该问题已转人工跟进"
                        f"（工单 {ticket.id}），请稍候。"
                    ),
                    status=(
                        MessageStatus.SENT.value
                        if is_web
                        else MessageStatus.PENDING.value
                    ),
                    reply_external_message_id=reply_target,
                    raw_payload={"kind": "handoff_notice"},
                    created_at=now,
                    sent_at=now if is_web else None,
                )
            )

    def _enqueue_handoff_card(
        self,
        conversation: Conversation,
        ticket: Ticket,
        *,
        reason: str | None,
        source: str,
    ) -> None:
        chat_id = self._handoff_chat_id()
        if not chat_id:
            return
        # 群聊本身就在该群（工单群 external_ref=chat_id 或旧线程 ref）时不再重复发通知卡片。
        external_ref = conversation.external_ref or ""
        if conversation.channel == ChannelType.FEISHU_GROUP.value and (
            external_ref == chat_id or external_ref.startswith(f"{chat_id}:")
        ):
            return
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
                    handoff_card(
                        conversation_id=conversation.id,
                        ticket_id=ticket.id,
                        initiator=conversation.owner_user_id,
                        summary=ticket.summary,
                        reason=reason,
                        source=source,
                    ),
                    ensure_ascii=False,
                ),
                delivery_chat_id=chat_id,
                status=MessageStatus.PENDING.value,
                raw_payload={"kind": "handoff_root"},
                created_at=utcnow(),
            )
        )

    async def _existing_handoff(self, conversation: Conversation) -> HandoffResponse:
        ticket = await self._active_ticket(conversation.id)
        if ticket is None:
            raise AppError("会话处于转人工状态，但没有未关闭工单", status_code=409)
        return HandoffResponse(
            conversation_id=conversation.id,
            ticket_id=ticket.id,
            handoff_at=conversation.handoff_at,
        )

    async def _owned_conversation(self, user_id: str, conversation_id: str) -> Conversation:
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.owner_user_id == user_id,
            )
        )
        if conversation is None:
            raise AppError("会话不存在或无权访问", status_code=404)
        return conversation

    async def _active_ticket(self, conversation_id: str) -> Ticket | None:
        return await self._session.scalar(
            select(Ticket).where(
                Ticket.conversation_id == conversation_id,
                Ticket.status.in_(_ACTIVE_TICKET_STATUSES),
            )
        )

    def _handoff_chat_id(self) -> str | None:
        # 群聊转人工会在当前群提示；固定群只用于 web 会话的兜底通知。
        return self._settings.feishu_handoff_chat_id

    @staticmethod
    def _thread_root(external_ref: str | None) -> str | None:
        if not external_ref or ":" not in external_ref:
            return None
        return external_ref.split(":", 1)[1] or None
