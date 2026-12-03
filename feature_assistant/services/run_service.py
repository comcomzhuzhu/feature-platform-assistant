"""执行侧服务：关闭收集窗口、回收过期租约、领取 attempt、加载上下文、结算。"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from feature_assistant.common import metrics
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    MessageDirection,
    MessageStatus,
    RunStatus,
    SenderType,
    TurnStatus,
)
from feature_assistant.models.models import (
    Citation,
    Conversation,
    Message,
    Run,
    Turn,
    TurnMessage,
)
from feature_assistant.schemas import AssistantReply
from feature_assistant.services.handoff_service import HandoffService

_TERMINAL_TURN_STATUSES = (
    TurnStatus.COMPLETED.value,
    TurnStatus.FAILED.value,
    TurnStatus.SUPERSEDED.value,
    TurnStatus.CANCELLED.value,
)

_SOURCE_LABELS = {
    ChannelType.WEB.value: "网页",
    ChannelType.FEISHU_GROUP.value: "群聊",
    ChannelType.FEISHU_P2P.value: "私聊",
}

# Turn 输入摘要：每条消息截断，避免回复正文被原文淹没。
_EXCERPT_LIMIT = 80

logger = logging.getLogger(__name__)


def _excerpt(text: str) -> str:
    return text if len(text) <= _EXCERPT_LIMIT else f"{text[:_EXCERPT_LIMIT]}…"


@dataclass(frozen=True)
class ClaimedRun:
    run_id: str
    turn_id: str
    conversation_id: str
    question: str
    attempt_no: int
    turn_created_at: datetime


class RunService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self._session = session
        self._settings = settings or get_settings()

    # ------------------------------------------------------------------ 收集窗口

    async def close_collecting_turns(
        self, *, now: datetime | None = None, limit: int = 100
    ) -> int:
        """把到期的 COLLECTING 轮次合并为问题并提交执行。

        先用条件 UPDATE 抢占轮次（``COLLECTING`` 且 ``collect_until <= now``），
        只有抢占成功的轮次才读取消息并提交，保证“封口”和“消息追加”互斥：
        并发的 ``_collect`` 要么先延长窗口导致这里抢占失败，要么在这里抢占后
        拿不到 COLLECTING 状态而新建轮次。
        """
        now = now or utcnow()
        turn_ids = (
            await self._session.scalars(
                select(Turn.id)
                .where(
                    Turn.status == TurnStatus.COLLECTING.value,
                    Turn.collect_until.is_not(None),
                    Turn.collect_until <= now,
                )
                .order_by(Turn.collect_until)
                .limit(limit)
            )
        ).all()
        if not turn_ids:
            return 0

        closed = 0
        for turn_id in turn_ids:
            claimed = await self._session.execute(
                update(Turn)
                .where(
                    Turn.id == turn_id,
                    Turn.status == TurnStatus.COLLECTING.value,
                    Turn.collect_until.is_not(None),
                    Turn.collect_until <= now,
                )
                .values(
                    status=TurnStatus.QUEUED.value,
                    collect_until=None,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if claimed.rowcount != 1:
                # 已被并发的消息延期或别处处理，跳过。
                continue
            closed += 1

            messages = (
                await self._session.scalars(
                    select(Message)
                    .where(
                        Message.turn_id == turn_id,
                        Message.direction == MessageDirection.INBOUND.value,
                        # 已撤回的消息不参与合并与输入快照。
                        Message.status != MessageStatus.RECALLED.value,
                    )
                    # 乱序到达时以飞书事件时间为准；缺失时回退到落库时间。
                    .order_by(
                        func.coalesce(Message.event_time, Message.created_at),
                        Message.created_at,
                    )
                )
            ).all()
            senders = {message.sender_ref for message in messages if message.sender_ref}
            if len(senders) > 1:
                merged = "\n".join(
                    f"[{message.sender_name or message.sender_ref}] {message.content.strip()}"
                    for message in messages
                    if message.content.strip()
                )
            else:
                merged = "\n".join(
                    message.content.strip()
                    for message in messages
                    if message.content.strip()
                )
            if not merged:
                await self._session.execute(
                    update(Turn)
                    .where(Turn.id == turn_id, Turn.status == TurnStatus.QUEUED.value)
                    .values(status=TurnStatus.CANCELLED.value, updated_at=now)
                    .execution_options(synchronize_session=False)
                )
                continue

            first_at = messages[0].event_time or messages[0].created_at
            metrics.observe(
                "collect_seconds", max(0.0, (now - first_at).total_seconds())
            )

            await self._session.execute(
                update(Turn)
                .where(Turn.id == turn_id)
                .values(
                    merged_question=merged,
                    message_count=len(messages),
                    first_message_at=messages[0].event_time or messages[0].created_at,
                    last_message_at=messages[-1].event_time or messages[-1].created_at,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            # 固化本轮输入快照：与 merged_question 使用同一份消息列表。
            position = 0
            for message in messages:
                content = message.content.strip()
                if not content:
                    continue
                position += 1
                self._session.add(
                    TurnMessage(
                        id=new_id("tm"),
                        turn_id=turn_id,
                        message_id=message.id,
                        position=position,
                        sender_ref=message.sender_ref,
                        sender_name=message.sender_name,
                        excerpt=_excerpt(content),
                        created_at=now,
                    )
                )
            # 提交即应可领取：available_at 用真实当前时间，避免测试/补扫传入的未来时间阻塞领取。
            await self._create_run(turn_id, attempt_no=1, available_at=utcnow())

        await self._session.commit()
        return closed

    # ------------------------------------------------------------------ 租约回收

    async def expire_stale_runs(self, *, now: datetime | None = None) -> int:
        """回收租约过期的 RUNNING：条件 UPDATE 抢占，避免覆盖已结算的 run。"""
        now = now or utcnow()
        run_ids = (
            await self._session.scalars(
                select(Run.id).where(
                    Run.status == RunStatus.RUNNING.value,
                    Run.locked_until.is_not(None),
                    Run.locked_until < now,
                )
            )
        ).all()
        if not run_ids:
            return 0

        expired = 0
        for run_id in run_ids:
            claimed = await self._session.execute(
                update(Run)
                .where(
                    Run.id == run_id,
                    Run.status == RunStatus.RUNNING.value,
                    Run.locked_until.is_not(None),
                    Run.locked_until < now,
                )
                .values(
                    status=RunStatus.EXPIRED.value,
                    locked_until=None,
                    finished_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if claimed.rowcount != 1:
                # finish 或其他实例已结算，放弃本次回收。
                continue
            expired += 1

            run = await self._session.get(Run, run_id, populate_existing=True)
            turn = await self._session.get(
                Turn, run.turn_id, populate_existing=True
            )
            if run.last_error is None:
                run.last_error = "lease expired"
            if turn is None or turn.status in _TERMINAL_TURN_STATUSES:
                run.status = RunStatus.CANCELLED.value
                continue

            if run.attempt_no < self._settings.max_attempts:
                await self._create_run(
                    turn.id, attempt_no=run.attempt_no + 1, available_at=now
                )
                turn.status = TurnStatus.QUEUED.value
            else:
                turn.status = TurnStatus.FAILED.value
                metrics.incr("runs_failed")
                conversation = await self._session.get(
                    Conversation, turn.conversation_id
                )
                if conversation is not None:
                    # 与普通模型失败路径一致：重试耗尽后自动转人工。
                    await self._escalate_to_human(conversation, turn, now=now)
            turn.updated_at = now

        await self._session.commit()
        return expired

    # ------------------------------------------------------------------ 领取

    async def claim_next(self) -> ClaimedRun | None:
        """领取下一步可执行 attempt；同一会话已有 RUNNING 时跳过，保证会话内串行。"""
        now = utcnow()
        candidates = (
            await self._session.execute(
                select(Run, Turn)
                .join(Turn, Turn.id == Run.turn_id)
                .where(
                    Run.status == RunStatus.QUEUED.value,
                    Run.available_at <= now,
                    Turn.status == TurnStatus.QUEUED.value,
                )
                .order_by(
                    # 按用户真实首条消息时间领取，事件乱序到达时仍保持对话顺序。
                    func.coalesce(Turn.first_message_at, Turn.created_at),
                    Run.created_at,
                )
                .limit(20)
            )
        ).all()
        if not candidates:
            return None

        for run, turn in candidates:
            # 同一会话已有任何 RUNNING run（即使其轮次已被作废、租约仍在）时不再并发领取。
            running_run_id = await self._session.scalar(
                select(Run.id)
                .join(Turn, Turn.id == Run.turn_id)
                .where(
                    Turn.conversation_id == turn.conversation_id,
                    Run.status == RunStatus.RUNNING.value,
                )
                .limit(1)
            )
            if running_run_id is not None:
                continue

            try:
                claim_run = await self._session.execute(
                    update(Run)
                    .where(
                        Run.id == run.id,
                        Run.status == RunStatus.QUEUED.value,
                        Run.available_at <= now,
                    )
                    .values(
                        status=RunStatus.RUNNING.value,
                        started_at=now,
                        locked_until=now
                        + timedelta(
                            seconds=self._settings.effective_run_lease_seconds
                        ),
                    )
                    .execution_options(synchronize_session=False)
                )
                if claim_run.rowcount != 1:
                    await self._session.rollback()
                    return None

                claim_turn = await self._session.execute(
                    update(Turn)
                    .where(
                        Turn.id == turn.id,
                        Turn.status == TurnStatus.QUEUED.value,
                    )
                    .values(status=TurnStatus.RUNNING.value, updated_at=now)
                    .execution_options(synchronize_session=False)
                )
                if claim_turn.rowcount != 1:
                    await self._session.rollback()
                    return None

                metrics.observe(
                    "queue_seconds",
                    max(0.0, (now - turn.created_at).total_seconds()),
                )
                await self._session.commit()
            except IntegrityError:
                await self._session.rollback()
                return None

            return ClaimedRun(
                run_id=run.id,
                turn_id=turn.id,
                conversation_id=turn.conversation_id,
                question=turn.merged_question or "",
                attempt_no=run.attempt_no,
                turn_created_at=turn.created_at,
            )
        return None

    # ------------------------------------------------------------------ 上下文

    async def load_history(self, claimed: ClaimedRun, *, limit: int = 10) -> list[str]:
        """同一会话中当前轮次之前的已完成问答，作为模型上下文。

        被取代（SUPERSEDED）的轮次只带入问题、不带废弃回答，避免网页
        latest-wins 后追问失去指代。
        """
        turns = (
            await self._session.scalars(
                select(Turn)
                .where(
                    Turn.conversation_id == claimed.conversation_id,
                    Turn.id != claimed.turn_id,
                    Turn.status.in_(
                        (TurnStatus.COMPLETED.value, TurnStatus.SUPERSEDED.value)
                    ),
                    Turn.created_at <= claimed.turn_created_at,
                )
                .order_by(Turn.created_at.desc())
                .limit(limit)
            )
        ).all()

        history: list[str] = []
        for turn in reversed(turns):
            question = (turn.merged_question or "").strip()
            if not question:
                continue
            if turn.status == TurnStatus.SUPERSEDED.value:
                history.append(f"Q: {question}")
                continue
            answer = await self._session.scalar(
                select(Message.content)
                .where(
                    Message.turn_id == turn.id,
                    Message.direction == MessageDirection.OUTBOUND.value,
                    Message.sender_type == SenderType.BOT.value,
                )
                .order_by(Message.created_at.desc())
                .limit(1)
            )
            if answer:
                history.append(f"Q: {question}\nA: {answer}")
            else:
                history.append(f"Q: {question}")
        return history

    async def load_inputs(self, turn_id: str) -> list[str]:
        """读取本轮输入快照，供模型在回答中用 [序号] 标注依据。"""
        rows = (
            await self._session.scalars(
                select(TurnMessage)
                .where(TurnMessage.turn_id == turn_id)
                .order_by(TurnMessage.position)
            )
        ).all()
        return [
            f"[M{row.position}] "
            f"{row.sender_name or row.sender_ref or '用户'}：{row.excerpt or ''}"
            for row in rows
        ]

    # ------------------------------------------------------------------ 结算

    async def finish(
        self,
        run_id: str,
        reply: AssistantReply | None,
        error: str | None,
    ) -> None:
        run = await self._session.get(Run, run_id, populate_existing=True)
        if run is None or run.status != RunStatus.RUNNING.value:
            return

        turn = await self._session.get(Turn, run.turn_id)
        conversation = None
        if turn is not None:
            conversation = await self._session.get(Conversation, turn.conversation_id)
        now = utcnow()

        if turn is None:
            run.status = RunStatus.CANCELLED.value
            run.locked_until = None
            run.finished_at = now
            await self._session.commit()
            return

        if turn.status in (
            TurnStatus.SUPERSEDED.value,
            TurnStatus.CANCELLED.value,
            TurnStatus.FAILED.value,
        ):
            # 轮次已作废：结果整体丢弃，不写回答与引用。
            run.status = RunStatus.CANCELLED.value
            run.locked_until = None
            run.finished_at = now
            await self._session.commit()
            return

        # 结算前用条件 UPDATE 抢占 RUNNING：与 supersede/cancel 并发时只有一方成功，
        # 避免旧执行把已被作废的轮次覆盖回 COMPLETED/QUEUED。
        if error is None:
            target_status = TurnStatus.COMPLETED.value
        elif run.attempt_no < self._settings.max_attempts:
            target_status = TurnStatus.QUEUED.value
        else:
            target_status = TurnStatus.FAILED.value
        if not await self._claim_turn_for_settlement(
            turn.id, target_status, now=now
        ):
            run.status = RunStatus.CANCELLED.value
            run.locked_until = None
            run.finished_at = now
            await self._session.commit()
            return
        turn.status = target_status

        if error is not None:
            run.status = RunStatus.FAILED.value
            run.last_error = error[:2000]
            run.locked_until = None
            run.finished_at = now
            await self._session.flush()
            if run.attempt_no < self._settings.max_attempts:
                await self._create_run(
                    turn.id,
                    attempt_no=run.attempt_no + 1,
                    available_at=now
                    + timedelta(seconds=self._settings.retry_delay_seconds),
                )
                metrics.incr("runs_retried")
                if run.attempt_no == 1 and conversation is not None:
                    self._add_retry_notice(conversation, turn, run, now=now)
            else:
                metrics.incr("runs_failed")
                logger.info(
                    "run 结算 run=%s turn=%s attempt=%s status=FAILED error=%s",
                    run.id,
                    turn.id,
                    run.attempt_no,
                    error[:200],
                )
                if conversation is not None:
                    await self._escalate_to_human(conversation, turn, now=now)
            turn.updated_at = now
            await self._session.commit()
            return

        if reply is None:
            raise RuntimeError("reply 与 error 必须二选一，调用方违反约定")

        delivery_status = (
            MessageStatus.SENT.value
            if conversation is not None and conversation.channel == ChannelType.WEB.value
            else MessageStatus.PENDING.value
        )
        answer_message_id = new_id("msg")
        self._session.add(
            Message(
                id=answer_message_id,
                conversation_id=turn.conversation_id,
                turn_id=turn.id,
                direction=MessageDirection.OUTBOUND.value,
                sender_type=SenderType.BOT.value,
                sender_ref="bot",
                sender_name="特征平台助手",
                content_type="TEXT",
                content=reply.answer,
                status=delivery_status,
                created_at=now,
                sent_at=now if delivery_status == MessageStatus.SENT.value else None,
            )
        )
        for rank, citation in enumerate(reply.citations, start=1):
            self._session.add(
                Citation(
                    id=new_id("cite"),
                    run_id=run.id,
                    source_type=citation.source_type.value,
                    source_id=citation.source_id,
                    title=citation.title,
                    doc_version=citation.doc_version,
                    snippet=citation.snippet,
                    url=citation.url,
                    rank=rank,
                    score=citation.score,
                    created_at=now,
                )
            )

        run.status = RunStatus.SUCCEEDED.value
        run.answer_message_id = answer_message_id
        run.last_error = None
        run.locked_until = None
        run.finished_at = now
        run.provider = self._settings.model_provider
        metrics.incr("runs_succeeded")
        elapsed = (now - run.started_at).total_seconds() if run.started_at else 0.0
        metrics.observe("generate_seconds", elapsed)
        logger.info(
            "run 结算 run=%s turn=%s attempt=%s status=SUCCEEDED elapsed=%.2fs",
            run.id,
            turn.id,
            run.attempt_no,
            elapsed,
        )
        turn.updated_at = now
        if (
            conversation is not None
            and conversation.channel == ChannelType.FEISHU_GROUP.value
            and conversation.status == ConversationStatus.ACTIVE.value
            and conversation.handoff_at is None
            and conversation.reminder_count == 0
            and self._settings.ticket_group_reminder_enabled
        ):
            # 空闲单卡以最后一条群消息为起点；每个工单只排一次。
            idle_base = turn.last_message_at or now
            conversation.next_reminder_at = idle_base + timedelta(
                minutes=self._settings.effective_conversation_reminder_minutes
            )
        await self._session.commit()

    # ------------------------------------------------------------------ 内部

    async def _claim_turn_for_settlement(
        self, turn_id: str, target_status: str, *, now: datetime
    ) -> bool:
        """条件更新 RUNNING -> 目标状态；与 supersede/cancel 并发时只有一方成功。"""
        result = await self._session.execute(
            update(Turn)
            .where(
                Turn.id == turn_id,
                Turn.status == TurnStatus.RUNNING.value,
            )
            .values(status=target_status, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    def _add_retry_notice(
        self,
        conversation: Conversation,
        turn: Turn,
        run: Run,
        *,
        now: datetime,
    ) -> None:
        """第一次失败且还会重试时提示用户，避免长时间静默。"""
        is_web = conversation.channel == ChannelType.WEB.value
        self._session.add(
            Message(
                id=new_id("msg"),
                conversation_id=turn.conversation_id,
                turn_id=turn.id,
                direction=MessageDirection.OUTBOUND.value,
                sender_type=SenderType.BOT.value,
                sender_ref="bot",
                sender_name="特征平台助手",
                content_type="TEXT",
                content=(
                    f"第一次生成失败，正在重试（第 {run.attempt_no + 1} 次，"
                    f"最多 {self._settings.max_attempts} 次），请稍候。"
                ),
                status=(
                    MessageStatus.SENT.value if is_web else MessageStatus.PENDING.value
                ),
                raw_payload={"kind": "retry_notice"},
                created_at=now,
                sent_at=now if is_web else None,
            )
        )

    async def _escalate_to_human(
        self, conversation: Conversation, turn: Turn, *, now: datetime
    ) -> None:
        """重试耗尽：建工单、置转人工、通知工单群，并给用户一条告知消息。"""
        question = (turn.merged_question or "").strip() or "（空问题）"
        metrics.incr("handoffs_auto")
        ticket = await HandoffService(self._session, self._settings).escalate(
            conversation,
            summary=f"AI 生成失败：{question[:120]}",
            reason=f"模型连续 {self._settings.max_attempts} 次调用失败",
            source=_SOURCE_LABELS.get(conversation.channel, "会话"),
        )

        is_web = conversation.channel == ChannelType.WEB.value
        reply_target = None
        if not is_web:
            # 飞书回答要回复到用户那条入站消息所在的线程。
            reply_target = await self._session.scalar(
                select(Message.external_message_id)
                .where(
                    Message.turn_id == turn.id,
                    Message.direction == MessageDirection.INBOUND.value,
                    Message.external_message_id.is_not(None),
                )
                .order_by(Message.created_at)
                .limit(1)
            )
        self._session.add(
            Message(
                id=new_id("msg"),
                conversation_id=turn.conversation_id,
                turn_id=turn.id,
                direction=MessageDirection.OUTBOUND.value,
                sender_type=SenderType.BOT.value,
                sender_ref="bot",
                sender_name="特征平台助手",
                content_type="TEXT",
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

    async def _create_run(
        self, turn_id: str, *, attempt_no: int, available_at: datetime
    ) -> Run:
        run = Run(
            id=new_id("run"),
            turn_id=turn_id,
            attempt_no=attempt_no,
            status=RunStatus.QUEUED.value,
            available_at=available_at,
        )
        self._session.add(run)
        await self._session.flush()
        return run
