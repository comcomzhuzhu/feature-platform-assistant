"""会话与轮次的服务逻辑（API 侧）。

- 入站消息先落库，再决定走 COLLECTING（群聊合并窗口）还是直接 QUEUED（web / 0 秒窗口）；
- web 渠道保留 latest-wins：新提问把旧的非终态轮次置 SUPERSEDED；
- 群聊不跨用户作废，新轮次进入 QUEUED 队列，由 RUNNING 唯一索引保证串行。
"""

from datetime import timedelta
import asyncio
import weakref

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from feature_assistant.common import metrics
from feature_assistant.common.errors import (
    AppError,
    ConversationClosedError,
    ConversationHandedOffError,
)
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    MessageDirection,
    MessageStatus,
    ResolutionMode,
    RunStatus,
    SenderType,
    TicketStatus,
    TurnStatus,
)
from feature_assistant.models.models import (
    Conversation,
    Message,
    Run,
    Ticket,
    Turn,
    TurnMessage,
)
from feature_assistant.schemas import (
    AskRequest,
    AskResponse,
    ConversationDetail,
    ConversationResolveRequest,
    ConversationSummary,
    CsatSubmitRequest,
    TraceDetail,
    TurnDetail,
)
from feature_assistant.services.csat_service import request_csat, submit_csat

_OPEN_TURN_STATUSES = (
    TurnStatus.COLLECTING.value,
    TurnStatus.QUEUED.value,
    TurnStatus.RUNNING.value,
)

_ALLOWED_CONVERSATION_TRANSITIONS: dict[str, set[str]] = {
    ConversationStatus.ACTIVE.value: {
        ConversationStatus.RESOLVED.value,
        ConversationStatus.CLOSED.value,
    },
    ConversationStatus.RESOLVED.value: {
        ConversationStatus.ACTIVE.value,
        ConversationStatus.CLOSED.value,
    },
    ConversationStatus.CLOSED.value: set(),
}

# 单实例内的会话级串行锁：SQLite 下避免「两个读事务同时升级写锁」死锁；
# 多实例仍由 DB 行锁 / 条件 UPDATE 兜底。按事件循环存放，测试切换 loop 时不串扰。
_SESSION_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]]" = (
    weakref.WeakKeyDictionary()
)


def _conversation_lock(key: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    locks = _SESSION_LOCKS.get(loop)
    if locks is None:
        locks = {}
        _SESSION_LOCKS[loop] = locks
    lock = locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        locks[key] = lock
    return lock


class ConversationService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self._session = session
        self._settings = settings or get_settings()

    async def ask(self, *, user_id: str, payload: AskRequest) -> AskResponse:
        """提交提问；同一会话在进程内串行，避免并发读升级写锁互相等待。"""
        key = payload.external_ref or f"{payload.channel.value}:{payload.sender_ref or user_id}"
        async with _conversation_lock(key):
            return await self._ask_locked(user_id=user_id, payload=payload)

    async def _ask_locked(self, *, user_id: str, payload: AskRequest) -> AskResponse:
        channel = payload.channel.value
        owner_id = (payload.sender_ref or user_id).strip()
        question = payload.question.strip()

        conversation = await self._resolve_conversation(
            owner_id=owner_id,
            conversation_id=payload.conversation_id,
            channel=channel,
            external_ref=payload.external_ref,
            question=question,
        )
        if conversation.handoff_at is not None:
            raise ConversationHandedOffError()

        duplicated = await self._find_duplicate(
            conversation_id=conversation.id,
            external_message_id=payload.external_message_id,
            client_request_id=payload.client_request_id,
        )
        if duplicated is not None:
            return duplicated

        now = utcnow()
        if channel == ChannelType.WEB.value:
            # 会话行锁：SQLite/PG 通用的条件 UPDATE，并发 web 提问在此串行，
            # 保证 latest-wins 的 supersede 能看到对方已提交的轮次。
            await self._session.execute(
                update(Conversation)
                .where(Conversation.id == conversation.id)
                .values(last_active_at=now)
                .execution_options(synchronize_session=False)
            )

        try:
            async with self._session.begin_nested():
                if (
                    channel == ChannelType.WEB.value
                    or self._settings.group_collect_seconds <= 0
                ):
                    turn, message, run = await self._submit_immediately(
                        conversation=conversation,
                        owner_id=owner_id,
                        question=question,
                        payload=payload,
                        now=now,
                        supersede=channel == ChannelType.WEB.value,
                    )
                else:
                    turn, message, run = await self._collect(
                        conversation=conversation,
                        owner_id=owner_id,
                        question=question,
                        payload=payload,
                        now=now,
                    )
                await self._session.flush()
        except IntegrityError:
            # 并发重复投递：回滚本次插入，返回已落库的结果；查不到说明是别的冲突。
            duplicated = await self._find_duplicate(
                conversation_id=conversation.id,
                external_message_id=payload.external_message_id,
                client_request_id=payload.client_request_id,
            )
            if duplicated is None:
                raise
            return duplicated

        conversation.last_active_at = now
        if conversation.status == ConversationStatus.RESOLVED.value:
            self._reactivate(conversation)
        # 新消息重置空闲计时，回答完成后再重新计时；
        # 工单群卡片只发一次，已提醒过（reminder_count>0）不再重发。
        conversation.next_reminder_at = None
        if channel != ChannelType.FEISHU_GROUP.value:
            conversation.reminder_count = 0
            conversation.last_reminded_at = None
        await self._session.flush()

        return AskResponse(
            conversation_id=conversation.id,
            turn_id=turn.id,
            message_id=message.id,
            run_id=run.id if run is not None else None,
            turn_status=turn.status,
        )

    async def list_conversations(self, *, user_id: str) -> list[ConversationSummary]:
        conversations = (
            await self._session.scalars(
                select(Conversation)
                .where(Conversation.owner_user_id == user_id)
                .order_by(Conversation.last_active_at.desc())
            )
        ).all()
        return [ConversationSummary.model_validate(item) for item in conversations]

    async def get_conversation(self, *, user_id: str, conversation_id: str) -> ConversationDetail:
        conversation = await self._session.scalar(
            select(Conversation)
            .options(
                selectinload(Conversation.messages),
                selectinload(Conversation.turns).selectinload(Turn.messages),
                selectinload(Conversation.turns).selectinload(Turn.input_messages),
                selectinload(Conversation.turns)
                .selectinload(Turn.runs)
                .selectinload(Run.citations),
            )
            .where(
                Conversation.id == conversation_id,
                Conversation.owner_user_id == user_id,
            )
        )
        if conversation is None:
            raise AppError("会话不存在或无权访问", status_code=404)
        return ConversationDetail.model_validate(conversation)

    async def get_turn(self, *, user_id: str, turn_id: str) -> TurnDetail:
        turn = await self._session.scalar(
            select(Turn)
            .join(Conversation, Conversation.id == Turn.conversation_id)
            .options(
                selectinload(Turn.messages),
                selectinload(Turn.input_messages),
                selectinload(Turn.runs).selectinload(Run.citations),
            )
            .where(
                Turn.id == turn_id,
                Conversation.owner_user_id == user_id,
            )
        )
        if turn is None:
            raise AppError("轮次不存在或无权访问", status_code=404)
        return TurnDetail.model_validate(turn)

    async def get_trace(self, *, user_id: str, message_id: str) -> TraceDetail:
        """按飞书 message_id 或内部消息 id 追溯：message → turn → run。"""
        message = await self._session.scalar(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                or_(
                    Message.id == message_id,
                    Message.external_message_id == message_id,
                ),
                Conversation.owner_user_id == user_id,
            )
            .limit(1)
        )
        if message is None:
            raise AppError("消息不存在或无权访问", status_code=404)

        turn = (
            await self._session.get(Turn, message.turn_id)
            if message.turn_id
            else None
        )
        run_ids: list[str] = []
        answer_message_id: str | None = None
        input_message_ids: list[str] = []
        if turn is not None:
            run_ids = list(
                (
                    await self._session.scalars(
                        select(Run.id)
                        .where(Run.turn_id == turn.id)
                        .order_by(Run.attempt_no)
                    )
                ).all()
            )
            answer_message_id = await self._session.scalar(
                select(Run.answer_message_id)
                .where(
                    Run.turn_id == turn.id,
                    Run.answer_message_id.is_not(None),
                )
                .order_by(Run.attempt_no.desc())
                .limit(1)
            )
            input_message_ids = list(
                (
                    await self._session.scalars(
                        select(TurnMessage.message_id)
                        .where(TurnMessage.turn_id == turn.id)
                        .order_by(TurnMessage.position)
                    )
                ).all()
            )

        return TraceDetail(
            message_id=message.id,
            external_message_id=message.external_message_id,
            conversation_id=message.conversation_id,
            turn_id=message.turn_id,
            turn_status=turn.status if turn is not None else None,
            run_ids=run_ids,
            answer_message_id=answer_message_id,
            input_message_ids=input_message_ids,
        )

    async def update_status(
        self, *, user_id: str, conversation_id: str, status: ConversationStatus
    ) -> ConversationSummary:
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.owner_user_id == user_id,
            )
        )
        if conversation is None:
            raise AppError("会话不存在或无权访问", status_code=404)

        target = status.value
        if target != conversation.status:
            allowed = _ALLOWED_CONVERSATION_TRANSITIONS.get(conversation.status, set())
            if target not in allowed:
                raise AppError(
                    f"不允许的会话状态流转：{conversation.status} -> {target}",
                    status_code=400,
                )
            if target == ConversationStatus.RESOLVED.value:
                await self._mark_resolved(
                    conversation,
                    mode=ResolutionMode.USER_CONFIRMED,
                    resolved_by=user_id,
                )
            elif target == ConversationStatus.CLOSED.value:
                conversation.status = target
                conversation.closed_at = utcnow()
                await self.cancel_open_turns(conversation.id)
            else:
                self._reactivate(conversation)
        await self._session.flush()
        return ConversationSummary.model_validate(conversation)

    async def resolve(
        self,
        *,
        user_id: str,
        conversation_id: str,
        payload: ConversationResolveRequest,
        csat_in_place: bool = False,
    ) -> ConversationSummary:
        """发起人确认已解决：写归属、取消未执行轮次、关闭工单并进入评价。

        Args:
            csat_in_place: 为 True 时只记录 ``csat_requested_at``，不新建满意度卡片
                消息；调用方（飞书卡片回调）负责把原卡片原地替换成评价卡。
        """
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.owner_user_id == user_id,
            )
        )
        if conversation is None:
            raise AppError("会话不存在或无权访问", status_code=404)
        if conversation.status == ConversationStatus.CLOSED.value:
            raise AppError("会话已关闭", status_code=409)

        if conversation.status == ConversationStatus.ACTIVE.value:
            await self._mark_resolved(
                conversation,
                mode=ResolutionMode.USER_CONFIRMED,
                resolved_by=user_id,
                csat_in_place=csat_in_place,
            )
        elif conversation.resolution == ResolutionMode.ASSUMED_TIMEOUT.value:
            # 超时假定解决后，发起人补点已解决：视为确认，修正归属。
            conversation.resolution = ResolutionMode.USER_CONFIRMED.value
            conversation.resolved_at = utcnow()
            conversation.resolved_by = user_id

        if payload.close_ticket:
            await self._resolve_active_ticket(
                conversation.id,
                resolution="发起人确认已解决",
            )

        if payload.csat_score is not None:
            if conversation.csat_requested_at is None:
                conversation.csat_requested_at = utcnow()
            await submit_csat(
                self._session,
                conversation=conversation,
                score=payload.csat_score,
                comment=payload.csat_comment,
                settings=self._settings,
            )
        elif csat_in_place:
            if conversation.csat_requested_at is None:
                conversation.csat_requested_at = utcnow()
        else:
            await request_csat(self._session, conversation, self._settings)
        await self._session.flush()
        return ConversationSummary.model_validate(conversation)

    async def submit_csat(
        self,
        *,
        user_id: str,
        conversation_id: str,
        payload: CsatSubmitRequest,
    ) -> ConversationSummary:
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.owner_user_id == user_id,
            )
        )
        if conversation is None:
            raise AppError("会话不存在或无权访问", status_code=404)
        await submit_csat(
            self._session,
            conversation=conversation,
            score=payload.score,
            comment=payload.comment,
            settings=self._settings,
        )
        return ConversationSummary.model_validate(conversation)

    async def record_closed_notice(
        self,
        *,
        channel: ChannelType,
        external_ref: str | None,
        sender_ref: str,
        external_message_id: str | None,
        content: str,
        raw_payload: dict | None = None,
    ) -> bool:
        """CLOSED 会话拒绝问答后：落库原消息与一条 BOT 提示，便于追踪并告知用户。"""
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.channel == channel.value,
                Conversation.external_ref == external_ref,
            )
        )
        if (
            conversation is None
            or conversation.status != ConversationStatus.CLOSED.value
        ):
            return False
        if external_message_id:
            existed = await self._session.scalar(
                select(Message.id).where(
                    Message.conversation_id == conversation.id,
                    Message.external_message_id == external_message_id,
                )
            )
            if existed is not None:
                return False

        now = utcnow()
        self._session.add(
            Message(
                id=new_id("msg"),
                conversation_id=conversation.id,
                direction=MessageDirection.INBOUND.value,
                sender_type=SenderType.USER.value,
                sender_ref=sender_ref,
                external_message_id=external_message_id,
                content_type="TEXT",
                content=content,
                raw_payload=raw_payload,
                status=MessageStatus.RECEIVED.value,
                created_at=now,
            )
        )
        self._session.add(
            Message(
                id=new_id("msg"),
                conversation_id=conversation.id,
                direction=MessageDirection.OUTBOUND.value,
                sender_type=SenderType.BOT.value,
                sender_ref="bot",
                sender_name="特征平台助手",
                content_type="TEXT",
                content=(
                    "会话已关闭，无法继续自动应答；"
                    "请在新线程中 @机器人 重新提问，或联系值班同学。"
                ),
                reply_external_message_id=external_message_id,
                status=MessageStatus.PENDING.value,
                raw_payload={"kind": "closed_notice"},
                created_at=now,
            )
        )
        conversation.last_active_at = now
        await self._session.flush()
        return True

    async def record_handoff_notice(
        self,
        *,
        channel: ChannelType,
        external_ref: str | None,
        sender_ref: str,
        external_message_id: str | None,
        content: str,
        raw_payload: dict | None = None,
    ) -> bool:
        """已转人工会话拒绝 AI 后：落库原消息与提示，避免飞书侧 500 重试。"""
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.channel == channel.value,
                Conversation.external_ref == external_ref,
            )
        )
        if conversation is None or conversation.handoff_at is None:
            return False
        if external_message_id:
            existed = await self._session.scalar(
                select(Message.id).where(
                    Message.conversation_id == conversation.id,
                    Message.external_message_id == external_message_id,
                )
            )
            if existed is not None:
                return False

        now = utcnow()
        self._session.add(
            Message(
                id=new_id("msg"),
                conversation_id=conversation.id,
                direction=MessageDirection.INBOUND.value,
                sender_type=SenderType.USER.value,
                sender_ref=sender_ref,
                external_message_id=external_message_id,
                content_type="TEXT",
                content=content,
                raw_payload=raw_payload,
                status=MessageStatus.RECEIVED.value,
                created_at=now,
            )
        )
        self._session.add(
            Message(
                id=new_id("msg"),
                conversation_id=conversation.id,
                direction=MessageDirection.OUTBOUND.value,
                sender_type=SenderType.BOT.value,
                sender_ref="bot",
                sender_name="特征平台助手",
                content_type="TEXT",
                content=(
                    "会话已转人工，AI 暂停回答；请等待值班同学回复，"
                    "发送 /收集 可恢复 AI。"
                ),
                reply_external_message_id=external_message_id,
                status=MessageStatus.PENDING.value,
                raw_payload={"kind": "handoff_paused_notice"},
                created_at=now,
            )
        )
        conversation.last_active_at = now
        await self._session.flush()
        return True

    async def record_unsupported_message(
        self,
        *,
        user_id: str,
        channel: ChannelType,
        external_ref: str | None,
        external_message_id: str | None,
        message_type: str,
        raw_payload: dict | None = None,
    ) -> bool:
        """非文本消息：落库一条入站消息并提示只支持文本，不创建轮次。"""
        title = f"[暂不支持的消息类型：{message_type}]"
        conversation = await self._resolve_conversation(
            owner_id=user_id,
            conversation_id=None,
            channel=channel.value,
            external_ref=external_ref,
            question=title,
        )
        if external_message_id:
            existed = await self._session.scalar(
                select(Message.id).where(
                    Message.conversation_id == conversation.id,
                    Message.external_message_id == external_message_id,
                )
            )
            if existed is not None:
                return False

        now = utcnow()
        self._session.add(
            Message(
                id=new_id("msg"),
                conversation_id=conversation.id,
                direction=MessageDirection.INBOUND.value,
                sender_type=SenderType.USER.value,
                sender_ref=user_id,
                external_message_id=external_message_id,
                content_type="TEXT",
                content=title,
                raw_payload=raw_payload,
                status=MessageStatus.RECEIVED.value,
                created_at=now,
            )
        )
        self._session.add(
            Message(
                id=new_id("msg"),
                conversation_id=conversation.id,
                direction=MessageDirection.OUTBOUND.value,
                sender_type=SenderType.BOT.value,
                sender_ref="bot",
                sender_name="特征平台助手",
                content_type="TEXT",
                content="目前只支持文本消息，请用文字描述问题。",
                reply_external_message_id=external_message_id,
                status=MessageStatus.PENDING.value,
                raw_payload={"kind": "unsupported"},
                created_at=now,
            )
        )
        conversation.last_active_at = now
        await self._session.flush()
        return True

    async def start_session(
        self,
        *,
        user_id: str,
        channel: ChannelType,
        external_ref: str,
        allow_create: bool = True,
    ) -> bool:
        """显式开启/重开 AI 会话（/收集）；不产生消息与轮次。"""
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.channel == channel.value,
                Conversation.external_ref == external_ref,
            )
        )
        if conversation is None:
            if not allow_create:
                return False
            conversation = Conversation(
                id=new_id("conv"),
                channel=channel.value,
                external_ref=external_ref,
                owner_user_id=user_id,
                status=ConversationStatus.ACTIVE.value,
            )
            self._session.add(conversation)
            await self._session.flush()
            return True
        if (
            conversation.owner_user_id != user_id
            or conversation.status == ConversationStatus.CLOSED.value
        ):
            return False
        if conversation.status == ConversationStatus.RESOLVED.value:
            self._reactivate(conversation)
        # /收集 显式恢复 AI：清掉转人工标记，否则会一直被 handoff 拦住。
        if conversation.handoff_at is not None:
            conversation.handoff_at = None
            conversation.handoff_ref = None
            conversation.reminder_count = 0
            conversation.next_reminder_at = None
        await self._session.flush()
        return True

    async def should_collect_owner_message(
        self, *, external_ref: str, sender_ref: str
    ) -> bool:
        """线程级窗口：会话 ACTIVE 且发送者是发起人时，非 @ 消息也收集。"""
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.channel == ChannelType.FEISHU_GROUP.value,
                Conversation.external_ref == external_ref,
            )
        )
        return (
            conversation is not None
            and conversation.status == ConversationStatus.ACTIVE.value
            and conversation.owner_user_id == sender_ref
        )

    # ------------------------------------------------------------------ 解决与评价

    async def _mark_resolved(
        self,
        conversation: Conversation,
        *,
        mode: ResolutionMode,
        resolved_by: str,
        csat_in_place: bool = False,
    ) -> None:
        """置 RESOLVED、写解决归属、取消未执行轮次，并按需发起满意度。"""
        now = utcnow()
        conversation.status = ConversationStatus.RESOLVED.value
        conversation.resolution = mode.value
        conversation.resolved_at = now
        conversation.resolved_by = resolved_by
        conversation.next_reminder_at = None
        await self.cancel_open_turns(conversation.id)
        if mode == ResolutionMode.USER_CONFIRMED:
            if csat_in_place:
                if conversation.csat_requested_at is None:
                    conversation.csat_requested_at = now
            else:
                await request_csat(self._session, conversation, self._settings, now=now)

    async def _resolve_active_ticket(self, conversation_id: str, *, resolution: str) -> None:
        ticket = await self._session.scalar(
            select(Ticket).where(
                Ticket.conversation_id == conversation_id,
                Ticket.status.in_(
                    (
                        TicketStatus.OPEN.value,
                        TicketStatus.IN_PROGRESS.value,
                        TicketStatus.WAITING_USER.value,
                    )
                ),
            )
        )
        if ticket is not None:
            ticket.status = TicketStatus.RESOLVED.value
            ticket.resolution = resolution
            ticket.resolved_at = utcnow()

    @staticmethod
    def _reactivate(conversation: Conversation) -> None:
        """重新打开：清空本解决周期的归属、提醒与评价，保留历史消息。"""
        conversation.status = ConversationStatus.ACTIVE.value
        conversation.closed_at = None
        conversation.resolution = None
        conversation.resolved_at = None
        conversation.resolved_by = None
        conversation.handoff_at = None
        conversation.handoff_ref = None
        conversation.reminder_count = 0
        conversation.last_reminded_at = None
        conversation.next_reminder_at = None
        conversation.csat_requested_at = None
        conversation.csat_score = None
        conversation.csat_comment = None
        conversation.csat_submitted_at = None

    # ------------------------------------------------------------------ 内部

    async def _resolve_conversation(
        self,
        *,
        owner_id: str,
        conversation_id: str | None,
        channel: str,
        external_ref: str | None,
        question: str,
    ) -> Conversation:
        if conversation_id:
            conversation = await self._session.get(Conversation, conversation_id)
            if conversation is None or conversation.owner_user_id != owner_id:
                raise AppError("会话不存在或无权访问", status_code=404)
            return self._ensure_open(conversation)

        if channel == ChannelType.WEB.value:
            conversation = await self._session.scalar(
                select(Conversation)
                .where(
                    Conversation.channel == channel,
                    Conversation.owner_user_id == owner_id,
                    Conversation.status == ConversationStatus.ACTIVE.value,
                )
                .order_by(Conversation.last_active_at.desc())
                .limit(1)
            )
            if conversation is not None:
                return conversation
        else:
            conversation = await self._session.scalar(
                select(Conversation).where(
                    Conversation.channel == channel,
                    Conversation.external_ref == external_ref,
                )
            )
            if conversation is not None:
                return self._ensure_open(conversation)
            if channel == ChannelType.FEISHU_GROUP.value:
                # 工单群必须有绑定工单才创建会话；事件入口已做闸门，这里是兜底。
                raise AppError("工单群尚未绑定，暂不能进入 AI", status_code=409)

        conversation = await self._create_conversation(
            owner_id=owner_id,
            channel=channel,
            external_ref=external_ref,
            question=question,
        )
        return self._ensure_open(conversation)

    async def _create_conversation(
        self,
        *,
        owner_id: str,
        channel: str,
        external_ref: str | None,
        question: str,
    ) -> Conversation:
        """新建会话；并发首条消息撞唯一索引时回退到已创建的会话。"""
        for _ in range(2):
            conversation = Conversation(
                id=new_id("conv"),
                channel=channel,
                external_ref=external_ref,
                owner_user_id=owner_id,
                status=ConversationStatus.ACTIVE.value,
                title=question[:200] or None,
            )
            try:
                async with self._session.begin_nested():
                    self._session.add(conversation)
                    await self._session.flush()
                return conversation
            except IntegrityError:
                existing = await self._find_existing_conversation(
                    owner_id=owner_id, channel=channel, external_ref=external_ref
                )
                if existing is not None:
                    return existing
        raise AppError("会话创建冲突，请重试", status_code=409)

    async def _find_existing_conversation(
        self, *, owner_id: str, channel: str, external_ref: str | None
    ) -> Conversation | None:
        if channel == ChannelType.WEB.value:
            return await self._session.scalar(
                select(Conversation)
                .where(
                    Conversation.channel == channel,
                    Conversation.owner_user_id == owner_id,
                    Conversation.status == ConversationStatus.ACTIVE.value,
                )
                .order_by(Conversation.last_active_at.desc())
                .limit(1)
            )
        return await self._session.scalar(
            select(Conversation).where(
                Conversation.channel == channel,
                Conversation.external_ref == external_ref,
            )
        )

    @staticmethod
    def _ensure_open(conversation: Conversation) -> Conversation:
        if conversation.status == ConversationStatus.CLOSED.value:
            raise ConversationClosedError()
        return conversation

    async def _find_duplicate(
        self,
        *,
        conversation_id: str,
        external_message_id: str | None,
        client_request_id: str | None,
    ) -> AskResponse | None:
        message: Message | None = None
        turn: Turn | None = None
        if external_message_id:
            message = await self._session.scalar(
                select(Message).where(
                    Message.conversation_id == conversation_id,
                    Message.external_message_id == external_message_id,
                )
            )
            if message is not None and message.turn_id:
                turn = await self._session.get(Turn, message.turn_id)
        elif client_request_id:
            turn = await self._session.scalar(
                select(Turn).where(
                    Turn.conversation_id == conversation_id,
                    Turn.client_request_id == client_request_id,
                )
            )
            if turn is not None:
                message = await self._session.scalar(
                    select(Message)
                    .where(Message.turn_id == turn.id)
                    .order_by(Message.created_at)
                    .limit(1)
                )
        if message is None or turn is None:
            return None

        run = await self._session.scalar(
            select(Run)
            .where(Run.turn_id == turn.id)
            .order_by(Run.attempt_no.desc())
            .limit(1)
        )
        return AskResponse(
            conversation_id=conversation_id,
            turn_id=turn.id,
            message_id=message.id,
            run_id=run.id if run is not None else None,
            turn_status=turn.status,
        )

    async def _submit_immediately(
        self,
        *,
        conversation: Conversation,
        owner_id: str,
        question: str,
        payload: AskRequest,
        now,
        supersede: bool,
    ) -> tuple[Turn, Message, Run]:
        turn_id = new_id("turn")
        if supersede:
            await self._supersede_open_turns(conversation.id, turn_id)

        turn = Turn(
            id=turn_id,
            conversation_id=conversation.id,
            status=TurnStatus.QUEUED.value,
            merged_question=question,
            message_count=1,
            first_message_at=now,
            last_message_at=now,
            client_request_id=payload.client_request_id,
            created_at=now,
            updated_at=now,
        )
        message = self._build_message(
            conversation_id=conversation.id,
            turn_id=turn_id,
            owner_id=owner_id,
            question=question,
            payload=payload,
            now=now,
        )
        run = Run(
            id=new_id("run"),
            turn_id=turn_id,
            attempt_no=1,
            status=RunStatus.QUEUED.value,
            available_at=now,
            created_at=now,
        )
        self._session.add_all([turn, message, run])
        metrics.incr("turns_created")
        return turn, message, run

    async def _collect(
        self,
        *,
        conversation: Conversation,
        owner_id: str,
        question: str,
        payload: AskRequest,
        now,
    ) -> tuple[Turn, Message, Run | None]:
        """把消息追加到群聊收集窗口。

        先对 COLLECTING 轮次做条件 UPDATE 延期，成功才追加消息；若窗口已被
        worker 封口（不在 COLLECTING），则新建轮次。唯一索引冲突时回退到
        并发创建出来的轮次，保证消息不会“挂上但未合并”。
        """
        turn = await self._touch_collecting_turn(conversation.id, now)
        if turn is None:
            turn = await self._create_collecting_turn(
                conversation=conversation, payload=payload, now=now
            )

        message = self._build_message(
            conversation_id=conversation.id,
            turn_id=turn.id,
            owner_id=owner_id,
            question=question,
            payload=payload,
            now=now,
        )
        self._session.add(message)
        return turn, message, None

    async def _touch_collecting_turn(
        self, conversation_id: str, now
    ) -> Turn | None:
        """延期已有收集窗口；返回 None 表示当前没有可追加的 COLLECTING 轮次。"""
        turn_id = await self._session.scalar(
            select(Turn.id)
            .where(
                Turn.conversation_id == conversation_id,
                Turn.status == TurnStatus.COLLECTING.value,
            )
            .order_by(Turn.created_at.desc())
            .limit(1)
        )
        if turn_id is None:
            return None

        collect_until = now + timedelta(seconds=self._settings.group_collect_seconds)
        touched = await self._session.execute(
            update(Turn)
            .where(
                Turn.id == turn_id,
                Turn.status == TurnStatus.COLLECTING.value,
            )
            .values(
                message_count=Turn.message_count + 1,
                last_message_at=now,
                collect_until=collect_until,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if touched.rowcount != 1:
            return None
        return await self._session.get(Turn, turn_id, populate_existing=True)

    async def _create_collecting_turn(
        self, *, conversation: Conversation, payload: AskRequest, now
    ) -> Turn:
        """新建收集窗口；并发冲突时改为追加到已存在的窗口。"""
        for _ in range(2):
            turn = Turn(
                id=new_id("turn"),
                conversation_id=conversation.id,
                status=TurnStatus.COLLECTING.value,
                merged_question="",
                message_count=1,
                first_message_at=now,
                last_message_at=now,
                collect_until=now + timedelta(seconds=self._settings.group_collect_seconds),
                client_request_id=payload.client_request_id,
                created_at=now,
                updated_at=now,
            )
            try:
                async with self._session.begin_nested():
                    self._session.add(turn)
                    await self._session.flush()
                metrics.incr("turns_created")
                return turn
            except IntegrityError:
                existing = await self._touch_collecting_turn(conversation.id, now)
                if existing is not None:
                    return existing
        raise AppError("群聊轮次创建冲突，请重试", status_code=409)

    def _build_message(
        self,
        *,
        conversation_id: str,
        turn_id: str,
        owner_id: str,
        question: str,
        payload: AskRequest,
        now,
    ) -> Message:
        return Message(
            id=new_id("msg"),
            conversation_id=conversation_id,
            turn_id=turn_id,
            direction=MessageDirection.INBOUND.value,
            sender_type=SenderType.USER.value,
            sender_ref=owner_id,
            sender_name=payload.sender_name,
            external_message_id=payload.external_message_id,
            event_time=payload.event_time,
            content_type=payload.content_type.value,
            content=question,
            raw_payload=payload.raw_payload,
            status=MessageStatus.RECEIVED.value,
            created_at=now,
        )

    async def _supersede_open_turns(self, conversation_id: str, new_turn_id: str) -> None:
        await self._close_turns(
            conversation_id,
            source_statuses=_OPEN_TURN_STATUSES,
            target_status=TurnStatus.SUPERSEDED.value,
            superseded_by=new_turn_id,
        )

    async def cancel_open_turns(
        self, conversation_id: str, *, include_running: bool = False
    ) -> list[Turn]:
        statuses = [TurnStatus.COLLECTING.value, TurnStatus.QUEUED.value]
        if include_running:
            statuses.append(TurnStatus.RUNNING.value)
        return await self._close_turns(
            conversation_id,
            source_statuses=tuple(statuses),
            target_status=TurnStatus.CANCELLED.value,
        )

    async def _close_turns(
        self,
        conversation_id: str,
        *,
        source_statuses: tuple[str, ...],
        target_status: str,
        superseded_by: str | None = None,
    ) -> list[Turn]:
        turns = (
            await self._session.scalars(
                select(Turn).where(
                    Turn.conversation_id == conversation_id,
                    Turn.status.in_(source_statuses),
                )
            )
        ).all()
        if not turns:
            return []

        # 条件 UPDATE：与 finish 结算并发时只有一方能改成功，
        # 避免把已经 COMPLETED 的轮次覆盖成 SUPERSEDED/CANCELLED。
        closed: list[Turn] = []
        now = utcnow()
        for turn in turns:
            result = await self._session.execute(
                update(Turn)
                .where(
                    Turn.id == turn.id,
                    Turn.status.in_(source_statuses),
                )
                .values(
                    status=target_status,
                    superseded_by_turn_id=(
                        superseded_by
                        if superseded_by is not None
                        else turn.superseded_by_turn_id
                    ),
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                continue
            turn.status = target_status
            if superseded_by is not None:
                turn.superseded_by_turn_id = superseded_by
            turn.updated_at = now
            closed.append(turn)

        if not closed:
            return []

        await self._session.execute(
            update(Run)
            .where(
                Run.turn_id.in_([turn.id for turn in closed]),
                Run.status == RunStatus.QUEUED.value,
            )
            .values(status=RunStatus.CANCELLED.value, locked_until=None)
            .execution_options(synchronize_session=False)
        )
        return closed
