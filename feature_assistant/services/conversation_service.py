"""会话与轮次的服务逻辑（API 侧）。

- 入站消息先落库，再决定走 COLLECTING（群聊合并窗口）还是直接 QUEUED（web / 0 秒窗口）；
- web 渠道保留 latest-wins：新提问把旧的非终态轮次置 SUPERSEDED；
- 群聊不跨用户作废，新轮次进入 QUEUED 队列，由 RUNNING 唯一索引保证串行。
"""

from datetime import timedelta
import asyncio
import logging
import weakref

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.elements import ColumnElement

from feature_assistant.common import metrics
from feature_assistant.common.errors import (
    CLOSED_CONVERSATION_GUIDANCE,
    AppError,
    ConversationClosedError,
    ConversationHandedOffError,
)
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    FailureCode,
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
from feature_assistant.services.feature_selection import (
    SelectionTokenClaims,
    candidate_dicts_from_diagnostics,
    candidate_digest,
    selection_request_ref,
    verify_selection_token,
)

FEATURE_SELECTION_QUESTION = "我选择了上述特征，请继续回答原问题"
logger = logging.getLogger(__name__)

_OPEN_TURN_STATUSES = (
    TurnStatus.COLLECTING.value,
    TurnStatus.QUEUED.value,
    TurnStatus.RUNNING.value,
)

def is_conversation_owner(
    conversation: Conversation,
    *,
    user_id: str | None,
    union_id: str | None = None,
) -> bool:
    """判断操作人是否为发起人；缺少可比的 union 信息时回退 open_id。

    新会话两侧都有 union_id 时只比较 union，避免跨应用 open_id 不同导致误判；
    历史数据或旧事件缺 union 时仍可按原 open_id 工作。
    """
    if conversation.owner_union_id and union_id:
        return conversation.owner_union_id == union_id
    return bool(user_id) and conversation.owner_user_id == user_id


def conversation_owner_filter(user_id: str) -> ColumnElement[bool]:
    """API 资源归属条件：同时兼容 SSO/open_id 与飞书 union_id。"""
    return or_(
        Conversation.owner_user_id == user_id,
        Conversation.owner_union_id == user_id,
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
        key = (
            f"{ChannelType.WEB.value}:{user_id}"
            if payload.channel == ChannelType.WEB
            else payload.external_ref
            or f"{payload.channel.value}:{payload.sender_ref or user_id}"
        )
        async with _conversation_lock(key):
            return await self._ask_locked(user_id=user_id, payload=payload)

    async def _ask_locked(self, *, user_id: str, payload: AskRequest) -> AskResponse:
        channel = payload.channel.value
        # Web 的 sender_* 同样来自请求体，不能覆盖已认证身份或用于冒充 union。
        owner_id = (
            user_id.strip()
            if payload.channel == ChannelType.WEB.value
            else (payload.sender_ref or user_id).strip()
        )
        question = payload.question.strip()
        sender_union_id = (
            payload.sender_union_id
            if payload.channel != ChannelType.WEB.value
            else None
        )

        conversation = await self._resolve_conversation(
            owner_id=owner_id,
            owner_union_id=sender_union_id,
            conversation_id=payload.conversation_id,
            channel=channel,
            external_ref=payload.external_ref,
            question=question,
            allow_non_owner=payload.feature_selection is not None,
        )
        if (
            channel != ChannelType.FEISHU_GROUP.value
            and sender_union_id
            and conversation.owner_union_id is None
            and is_conversation_owner(
                conversation, user_id=owner_id, union_id=sender_union_id
            )
        ):
            conversation.owner_union_id = sender_union_id
        if conversation.handoff_at is not None:
            raise ConversationHandedOffError()

        selection = payload.feature_selection
        if selection is None and payload.raw_payload:
            # raw_payload 是客户端可提交的审计数据，绝不能注入服务端选择上下文。
            safe_raw = {
                key: value
                for key, value in payload.raw_payload.items()
                if key not in {"feature_selection", "selection_token"}
            }
            if len(safe_raw) != len(payload.raw_payload):
                payload = payload.model_copy(update={"raw_payload": safe_raw})
        if selection is not None:
            # 无论 Web 是否自带请求号，同一 token 都使用稳定幂等键。
            payload = payload.model_copy(
                update={
                    "client_request_id": selection_request_ref(
                        selection.selection_token
                    )
                }
            )

        turn_question = question
        message_question = question
        if selection is not None:
            # 先验签并核对候选，再处理幂等返回；旧 client_request_id 不能绕过校验。
            turn_question, claims, effective_status = await self._validate_feature_selection(
                conversation=conversation,
                owner_id=owner_id,
                union_id=sender_union_id,
                payload=payload,
            )
            # Turn 保留原问题供 Agent 理解指代；入站 Message 是控制消息，
            # 只保存不含 token 的受控选择，供 Worker 构造 AgentRequest。
            message_question = FEATURE_SELECTION_QUESTION
            safe_raw = {
                key: value
                for key, value in (payload.raw_payload or {}).items()
                if key not in {"feature_selection", "selection_token"}
            }
            payload = payload.model_copy(
                update={
                    "raw_payload": {
                        **safe_raw,
                        "feature_selection": {
                            "feature_key": selection.feature_key,
                            "resource_id": selection.resource_id,
                            "status": effective_status,
                            "source_turn_id": claims.source_turn_id,
                            "selection_ref": payload.client_request_id,
                        },
                    },
                }
            )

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
                    selection is not None
                    or channel == ChannelType.WEB.value
                    or self._settings.group_collect_seconds <= 0
                ):
                    turn, message, run = await self._submit_immediately(
                        conversation=conversation,
                        owner_id=owner_id,
                        question=turn_question,
                        message_content=message_question,
                        payload=payload,
                        now=now,
                        supersede=channel == ChannelType.WEB.value,
                    )
                else:
                    turn, message, run = await self._collect(
                        conversation=conversation,
                        owner_id=owner_id,
                        question=turn_question,
                        message_content=message_question,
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
        logger.info(
            "question_accepted channel=%s conversation=%s turn=%s run=%s "
            "turn_status=%s question_chars=%s feature_selection=%s",
            channel,
            conversation.id,
            turn.id,
            run.id if run is not None else None,
            turn.status,
            len(turn_question),
            selection is not None,
        )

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
                .where(conversation_owner_filter(user_id))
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
                conversation_owner_filter(user_id),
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
                conversation_owner_filter(user_id),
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
                conversation_owner_filter(user_id),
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
                conversation_owner_filter(user_id),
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
        union_id: str | None = None,
    ) -> ConversationSummary:
        """发起人确认已解决：写归属、取消未执行轮次、关闭工单并进入评价。

        Args:
            csat_in_place: 为 True 时只记录 ``csat_requested_at``，不新建满意度卡片
                消息；调用方（飞书卡片回调）负责把原卡片原地替换成评价卡。
        """
        conversation = await self._session.get(Conversation, conversation_id)
        if conversation is None or not is_conversation_owner(
            conversation, user_id=user_id, union_id=union_id
        ):
            raise AppError("会话不存在或无权访问", status_code=404)
        if conversation.status == ConversationStatus.CLOSED.value:
            raise AppError(CLOSED_CONVERSATION_GUIDANCE, status_code=409)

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
        union_id: str | None = None,
    ) -> ConversationSummary:
        conversation = await self._session.get(Conversation, conversation_id)
        if conversation is None or not is_conversation_owner(
            conversation, user_id=user_id, union_id=union_id
        ):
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
        sender_union_id: str | None = None,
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
                sender_union_id=sender_union_id,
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
                content=CLOSED_CONVERSATION_GUIDANCE,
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
        sender_union_id: str | None = None,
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
                sender_union_id=sender_union_id,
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
        sender_union_id: str | None = None,
        raw_payload: dict | None = None,
    ) -> bool:
        """非文本消息：落库一条入站消息并提示只支持文本，不创建轮次。"""
        title = f"[暂不支持的消息类型：{message_type}]"
        conversation = await self._resolve_conversation(
            owner_id=user_id,
            owner_union_id=sender_union_id,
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
                sender_union_id=sender_union_id,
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
        union_id: str | None = None,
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
                owner_union_id=union_id,
                status=ConversationStatus.ACTIVE.value,
            )
            self._session.add(conversation)
            await self._session.flush()
            return True
        if (
            not is_conversation_owner(
                conversation, user_id=user_id, union_id=union_id
            )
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
        self,
        *,
        external_ref: str,
        sender_ref: str,
        sender_union_id: str | None = None,
    ) -> bool:
        """会话 ACTIVE 且发送者是发起人时，非 @ 消息也收集。

        值班同学即使在 Ticket.oncall_union_ids 中也不享有免 @；
        他们与其他成员一样必须 @ 机器人。
        """
        conversation = await self._session.scalar(
            select(Conversation).where(
                Conversation.channel == ChannelType.FEISHU_GROUP.value,
                Conversation.external_ref == external_ref,
            )
        )
        return (
            conversation is not None
            and conversation.status == ConversationStatus.ACTIVE.value
            and is_conversation_owner(
                conversation,
                user_id=sender_ref,
                union_id=sender_union_id,
            )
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
        owner_union_id: str | None = None,
        conversation_id: str | None,
        channel: str,
        external_ref: str | None,
        question: str,
        allow_non_owner: bool = False,
    ) -> Conversation:
        if conversation_id:
            conversation = await self._session.get(Conversation, conversation_id)
            if conversation is None:
                raise AppError("会话不存在或无权访问", status_code=404)
            if not allow_non_owner and not is_conversation_owner(
                conversation, user_id=owner_id, union_id=owner_union_id
            ):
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
            owner_union_id=owner_union_id,
            channel=channel,
            external_ref=external_ref,
            question=question,
        )
        return self._ensure_open(conversation)

    async def _create_conversation(
        self,
        *,
        owner_id: str,
        owner_union_id: str | None = None,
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
                owner_union_id=owner_union_id,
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

    async def _validate_feature_selection(
        self,
        *,
        conversation: Conversation,
        owner_id: str,
        union_id: str | None,
        payload: AskRequest,
    ) -> tuple[str, SelectionTokenClaims, str | None]:
        """验签并核对原澄清轮次中的候选摘要，返回原问题与可信选择。"""
        selection = payload.feature_selection
        assert selection is not None
        claims = verify_selection_token(
            selection.selection_token,
            secret=self._settings.internal_service_token,
            conversation_id=conversation.id,
            user_id=owner_id,
            union_id=union_id,
        )
        if claims.feature_key != selection.feature_key or (
            claims.resource_id != selection.resource_id
        ):
            raise AppError("特征选择与签发内容不一致", status_code=400)
        # 旧 Web/飞书请求可能省略新增的 status；采用已验签 token 中的值。
        effective_status = selection.status or claims.status
        if selection.status is not None and selection.status != claims.status:
            raise AppError("特征状态与签发内容不一致", status_code=400)
        selection = selection.model_copy(update={"status": effective_status})

        source_turn = await self._session.scalar(
            select(Turn).where(
                Turn.id == claims.source_turn_id,
                Turn.conversation_id == conversation.id,
            )
        )
        if source_turn is None:
            raise AppError("原特征澄清轮次不存在，请重新提问", status_code=400)
        source_run = await self._session.scalar(
            select(Run)
            .where(Run.turn_id == source_turn.id)
            .order_by(Run.attempt_no.desc())
            .limit(1)
        )
        diagnostics = source_run.diagnostics if source_run is not None else None
        candidates = candidate_dicts_from_diagnostics(diagnostics)
        matched = next(
            (
                item
                for item in candidates
                if item.get("feature_key") == claims.feature_key
                and item.get("resource_id") == claims.resource_id
                and (
                    claims.status is None
                    or item.get("status") == claims.status
                )
            ),
            None,
        )
        if matched is None or candidate_digest(matched) != claims.candidate_digest:
            raise AppError("特征候选已变化，请重新提问", status_code=400)
        question = (source_turn.merged_question or "").strip()
        if not question:
            raise AppError("原问题为空，请重新提问", status_code=400)
        return question[:4000], claims, effective_status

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
        message_content: str,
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
            question=message_content,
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
        metrics.incr("turns_created", channel=conversation.channel)
        return turn, message, run

    async def _collect(
        self,
        *,
        conversation: Conversation,
        owner_id: str,
        question: str,
        message_content: str,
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
            question=message_content,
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
                metrics.incr("turns_created", channel=conversation.channel)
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
            sender_union_id=payload.sender_union_id,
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

        cancel_reason = (
            "TURN_SUPERSEDED"
            if target_status == TurnStatus.SUPERSEDED.value
            else "TURN_CANCELLED"
        )
        queued_runs = (
            await self._session.scalars(
                select(Run).where(
                    Run.turn_id.in_([turn.id for turn in closed]),
                    Run.status == RunStatus.QUEUED.value,
                )
            )
        ).all()
        for run in queued_runs:
            await self._session.execute(
                update(Run)
                .where(
                    Run.id == run.id,
                    Run.status == RunStatus.QUEUED.value,
                )
                .values(
                    status=RunStatus.CANCELLED.value,
                    locked_until=None,
                    diagnostics={
                        **(run.diagnostics or {}),
                        "error_code": FailureCode.RUN_CANCELLED.value,
                        "cancel_reason": cancel_reason,
                    },
                )
                .execution_options(synchronize_session=False)
            )
        return closed
