"""执行侧服务：关闭收集窗口、回收过期租约、领取 attempt、加载上下文、结算。"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ai_service.contracts.claims import (
    ClaimVerificationError,
    render_outcome,
    verify_outcome,
)
from ai_service.telemetry import PROMPT_VERSION
from feature_assistant.schemas.agent_runtime import (
    AgentOutcome,
    EvidenceKind,
    ExecutionFailure,
    FeatureSelection,
    ReplyType,
)
from feature_assistant.common import metrics
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    FailureCode,
    KnowledgeSourceType,
    MessageDirection,
    MessageStatus,
    RunStatus,
    SenderType,
    TurnStatus,
)
from feature_assistant.models.models import (
    AnswerClaim,
    Citation,
    ClaimCitation,
    Conversation,
    HandoffOutbox,
    Message,
    Run,
    Turn,
    TurnMessage,
)
from feature_assistant.services.feature_selection import (
    candidate_digest,
    issue_selection_token,
)
from feature_assistant.services.run_event_service import RunEventService

_TERMINAL_TURN_STATUSES = (
    TurnStatus.COMPLETED.value,
    TurnStatus.FAILED.value,
    TurnStatus.SUPERSEDED.value,
    TurnStatus.CANCELLED.value,
)

# Turn 输入摘要：每条消息截断，避免回复正文被原文淹没。
_EXCERPT_LIMIT = 80

# citations.source_type 的数据库列宽；Evidence.source_type 允许更长，必须在写库前校验。
_CITATION_SOURCE_TYPE_MAX_LENGTH = 20
_ALLOWED_CITATION_SOURCE_TYPES = frozenset(
    item.value for item in KnowledgeSourceType
)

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
    lease_token: str | None = None
    trace_id: str | None = None
    owner_user_id: str | None = None
    feature_selection: FeatureSelection | None = None


class FinishDisposition(StrEnum):
    APPLIED = "APPLIED"
    STALE = "STALE"
    ALREADY_FINISHED = "ALREADY_FINISHED"


@dataclass(frozen=True)
class FinishResult:
    disposition: FinishDisposition
    run_id: str
    turn_id: str | None
    run_status: str | None
    turn_status: str | None
    next_run_id: str | None = None
    handoff_effect_id: str | None = None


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
        due_turns = (
            await self._session.execute(
                select(Turn.id, Turn.conversation_id)
                .where(
                    Turn.status == TurnStatus.COLLECTING.value,
                    Turn.collect_until.is_not(None),
                    Turn.collect_until <= now,
                )
                .order_by(Turn.collect_until)
                .limit(limit)
            )
        ).all()
        if not due_turns:
            return 0

        # 整批取一次渠道，避免逐轮次为指标维度再查一次会话。
        channels = dict(
            (
                await self._session.execute(
                    select(Conversation.id, Conversation.channel).where(
                        Conversation.id.in_(
                            {conversation_id for _, conversation_id in due_turns}
                        )
                    )
                )
            ).all()
        )

        closed = 0
        for turn_id, conversation_id in due_turns:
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
                "collect_seconds",
                max(0.0, (now - first_at).total_seconds()),
                channel=channels.get(conversation_id),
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
                        sender_union_id=message.sender_union_id,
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
                # 终态取消：补齐可归因的 error_code，保留既有 diagnostics 键。
                run.diagnostics = {
                    **(run.diagnostics or {}),
                    "error_code": FailureCode.LEASE_EXPIRED.value,
                    "cancel_reason": "TURN_TERMINAL",
                }
                run.status = RunStatus.CANCELLED.value
                await RunEventService(self._session).append_session_event(
                    turn_id=run.turn_id,
                    run_id=run.id,
                    attempt_no=run.attempt_no,
                    event_type="RUN_CANCELLED",
                    payload={"reason_code": "TURN_TERMINAL", "attempt_no": run.attempt_no},
                )
                continue

            will_retry = run.attempt_no < self._settings.max_attempts
            if will_retry:
                # 重试中的 attempt 也要可归因，但不改变既有重试行为。
                run.diagnostics = {
                    **(run.diagnostics or {}),
                    "error_code": FailureCode.LEASE_EXPIRED_RETRYING.value,
                    "cancel_reason": "RETRY_SCHEDULED",
                }
                await self._create_run(
                    turn.id, attempt_no=run.attempt_no + 1, available_at=now
                )
                turn.status = TurnStatus.QUEUED.value
            else:
                # 重试耗尽：租约过期进入失败层归因。
                run.diagnostics = {
                    **(run.diagnostics or {}),
                    "error_code": FailureCode.LEASE_EXPIRED.value,
                }
                turn.status = TurnStatus.FAILED.value
                metrics.incr(
                    "runs_failed",
                    channel=await self._channel_of(turn.conversation_id),
                )
                if self._settings.agent_handoff_enabled:
                    # 与普通失败路径一致：只写 outbox 意图，不在此直接建单。
                    question = (turn.merged_question or "").strip() or "（空问题）"
                    await self._enqueue_handoff_outbox(
                        run,
                        turn,
                        None,
                        now=now,
                        reason="执行租约过期，重试次数已耗尽",
                        summary=f"AI 执行超时：{question[:120]}",
                    )
            turn.updated_at = now
            error_code = (
                FailureCode.LEASE_EXPIRED_RETRYING.value
                if will_retry
                else FailureCode.LEASE_EXPIRED.value
            )
            await RunEventService(self._session).append_session_event(
                turn_id=run.turn_id,
                run_id=run.id,
                attempt_no=run.attempt_no,
                event_type="RUN_FAILED",
                payload={
                    "error_code": error_code,
                    "attempt_no": run.attempt_no,
                    "will_retry": will_retry,
                },
            )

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

            lease_token = new_id("lease")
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
                        lease_token=lease_token,
                        trace_id=run.trace_id or turn.id,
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
                    channel=await self._channel_of(turn.conversation_id),
                )
                await self._session.commit()
            except IntegrityError:
                await self._session.rollback()
                return None

            owner_user_id = await self._session.scalar(
                select(Conversation.owner_user_id).where(
                    Conversation.id == turn.conversation_id
                )
            )
            feature_selection = await self._load_feature_selection(turn.id)
            return ClaimedRun(
                run_id=run.id,
                turn_id=turn.id,
                conversation_id=turn.conversation_id,
                question=turn.merged_question or "",
                attempt_no=run.attempt_no,
                turn_created_at=turn.created_at,
                lease_token=lease_token,
                trace_id=run.trace_id or turn.id,
                owner_user_id=owner_user_id,
                feature_selection=feature_selection,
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

    async def _channel_of(self, conversation_id: str) -> str | None:
        """读取会话渠道，作为 run 相关指标的维度值；缺失时由 metrics 归一为 unknown。"""
        return await self._session.scalar(
            select(Conversation.channel).where(Conversation.id == conversation_id)
        )

    async def _load_feature_selection(self, turn_id: str) -> FeatureSelection | None:
        """只读取 ConversationService 验签后写入的受控选择字段。"""
        rows = (
            await self._session.scalars(
                select(Message.raw_payload)
                .where(
                    Message.turn_id == turn_id,
                    Message.direction == MessageDirection.INBOUND.value,
                )
                .order_by(Message.created_at)
            )
        ).all()
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            value = raw.get("feature_selection")
            if not isinstance(value, dict):
                continue
            try:
                return FeatureSelection.model_validate(value)
            except Exception:  # noqa: BLE001 - 审计 JSON 损坏时按无选择处理
                logger.warning("忽略损坏的特征选择快照：turn=%s", turn_id)
                return None
        return None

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

    async def mark_dispatched(self, run_id: str, *, now: datetime | None = None) -> bool:
        """在发起 AgentRequest 前写入 at-most-once dispatch marker。

        返回 True 表示本次调用方获得了投递权；marker 已存在时返回 False，
        Session Service 不得对同一 run_id 再次投递。
        """
        now = now or utcnow()
        result = await self._session.execute(
            update(Run)
            .where(
                Run.id == run_id,
                Run.status == RunStatus.RUNNING.value,
                Run.execution_dispatched_at.is_(None),
            )
            .values(execution_dispatched_at=now, execution_request_id=run_id)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            await self._session.rollback()
            return False
        await self._session.commit()
        return True

    async def finish_attempt(
        self,
        *,
        run_id: str,
        attempt_no: int,
        lease_token: str,
        outcome: AgentOutcome | None = None,
        execution_failure: ExecutionFailure | None = None,
    ) -> FinishResult:
        """Agent Runtime 结算：outcome 与 execution_failure 必须且只能提供一个。

        事务内完成 assistant message、citations、claims、claim-citations、Run/Turn
        状态、权威终态事件与 HANDOFF outbox 意图；事务外才执行转人工副作用。
        """
        if (outcome is None) == (execution_failure is None):
            raise ValueError("outcome 与 execution_failure 必须且只能提供一个")

        run = await self._session.scalar(
            select(Run)
            .where(Run.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if run is None:
            return FinishResult(FinishDisposition.STALE, run_id, None, None, None)
        now = utcnow()
        if run.status in (
            RunStatus.SUCCEEDED.value,
            RunStatus.FAILED.value,
            RunStatus.CANCELLED.value,
        ):
            turn = await self._session.get(Turn, run.turn_id, populate_existing=True)
            return FinishResult(
                FinishDisposition.ALREADY_FINISHED,
                run.id,
                run.turn_id,
                run.status,
                turn.status if turn else None,
            )
        if (
            run.status != RunStatus.RUNNING.value
            or run.attempt_no != attempt_no
            or run.lease_token != lease_token
            or run.locked_until is None
            or run.locked_until <= now
        ):
            turn = await self._session.get(Turn, run.turn_id, populate_existing=True)
            return FinishResult(
                FinishDisposition.STALE,
                run.id,
                run.turn_id,
                run.status,
                turn.status if turn else None,
            )

        turn = await self._session.get(Turn, run.turn_id, populate_existing=True)
        conversation = (
            await self._session.get(Conversation, turn.conversation_id)
            if turn is not None
            else None
        )
        if turn is None:
            return await self._cancel_active_run(run, now, reason_code="TURN_NOT_FOUND")

        # 锁 Turn 行：settle 与 supersede/cancel 串行，避免旧执行覆盖终态。
        await self._session.execute(
            select(Turn.id).where(Turn.id == turn.id).with_for_update()
        )
        if turn.status in (
            TurnStatus.SUPERSEDED.value,
            TurnStatus.CANCELLED.value,
            TurnStatus.FAILED.value,
        ):
            return await self._cancel_active_run(run, now, reason_code="TURN_TERMINAL")

        if outcome is not None:
            result = await self._settle_outcome(
                run, turn, conversation, outcome, now=now
            )
        else:
            assert execution_failure is not None
            result = await self._settle_failure(
                run, turn, conversation, execution_failure, now=now
            )
        await self._session.commit()
        return result

    async def _cancel_active_run(
        self, run: Run, now: datetime, *, reason_code: str
    ) -> FinishResult:
        run.status = RunStatus.CANCELLED.value
        run.locked_until = None
        run.lease_token = None
        run.finished_at = now
        # 取消不是失败，但需要可归因的稳定码；具体原因保留在 cancel_reason。
        run.diagnostics = {
            **(run.diagnostics or {}),
            "error_code": FailureCode.RUN_CANCELLED.value,
            "cancel_reason": reason_code,
        }
        await RunEventService(self._session).append_session_event(
            turn_id=run.turn_id,
            run_id=run.id,
            attempt_no=run.attempt_no,
            event_type="RUN_CANCELLED",
            payload={"reason_code": reason_code, "attempt_no": run.attempt_no},
        )
        await self._session.commit()
        return FinishResult(
            FinishDisposition.APPLIED,
            run.id,
            run.turn_id,
            run.status,
            None,
        )

    async def _settle_outcome(
        self,
        run: Run,
        turn: Turn,
        conversation: Conversation | None,
        outcome: AgentOutcome,
        *,
        now: datetime,
    ) -> FinishResult:
        try:
            verify_outcome(outcome)
            rendered = render_outcome(outcome)
            self._validate_citation_source_types(rendered.cited_evidence)
        except ClaimVerificationError as exc:
            await RunEventService(self._session).append_session_event(
                turn_id=turn.id,
                run_id=run.id,
                attempt_no=run.attempt_no,
                event_type="VALIDATION_FINISHED",
                payload={
                    "check_name": "session_settlement",
                    "error_code": exc.code,
                    "result": "DEGRADED",
                    "attempt_no": run.attempt_no,
                    "repair_index": 0,
                    "duration_ms": 0,
                    "side": "session_settlement",
                    **(
                        {"claim_id": exc.claim_id}
                        if exc.claim_id
                        else {}
                    ),
                    **(
                        {"evidence_ids": list(exc.evidence_ids)}
                        if exc.evidence_ids
                        else {}
                    ),
                },
            )
            failure = ExecutionFailure(
                code=exc.code,
                message=str(exc),
                retryable=False,
                diagnostics={
                    "error_code": exc.code,
                    "side": "session_settlement",
                },
            )
            return await self._settle_failure(
                run, turn, conversation, failure, now=now
            )

        if not rendered.text.strip():
            return await self._settle_failure(
                run,
                turn,
                conversation,
                ExecutionFailure(
                    code="EMPTY_RENDERED_ANSWER",
                    message="渲染结果为空",
                    retryable=False,
                ),
                now=now,
            )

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
                content=rendered.text,
                status=delivery_status,
                created_at=now,
                sent_at=now if delivery_status == MessageStatus.SENT.value else None,
            )
        )

        citation_ids: dict[str, str] = {}
        for rank, evidence in enumerate(rendered.cited_evidence, start=1):
            existing = await self._session.get(Citation, evidence.evidence_id)
            citation_id = evidence.evidence_id if existing is None else new_id("cite")
            citation_ids[evidence.evidence_id] = citation_id
            self._session.add(
                Citation(
                    id=citation_id,
                    run_id=run.id,
                    source_type=(
                        evidence.source_type
                        or self._citation_source_type(evidence.kind)
                    ),
                    source_id=evidence.source_id,
                    title=evidence.title,
                    doc_version=evidence.source_version or "",
                    snippet=evidence.snippet,
                    url=evidence.url,
                    rank=rank,
                    score=None,
                    evidence_kind=evidence.kind.value,
                    visibility=evidence.visibility,
                    trust=evidence.trust.upper(),
                    observed_at=evidence.observed_at,
                    tool_call_id=evidence.tool_call_id,
                    created_at=now,
                )
            )
        # citation 没有 relationship，需显式 flush 后再写 claim_citations 外键。
        if citation_ids:
            await self._session.flush()

        if outcome.draft is not None:
            for position, claim in enumerate(outcome.draft.claims, start=1):
                claim_row_id = new_id("claim")
                self._session.add(
                    AnswerClaim(
                        id=claim_row_id,
                        run_id=run.id,
                        claim_id=claim.claim_id,
                        kind=claim.kind.value,
                        text=claim.text,
                        position=position,
                        created_at=now,
                    )
                )
                await self._session.flush()
                for evidence_id in dict.fromkeys(claim.evidence_ids):
                    citation_id = citation_ids.get(evidence_id)
                    if citation_id is None:
                        continue
                    self._session.add(
                        ClaimCitation(
                            id=new_id("cc"),
                            answer_claim_id=claim_row_id,
                            citation_id=citation_id,
                            created_at=now,
                        )
                    )

        run.status = RunStatus.SUCCEEDED.value
        run.answer_message_id = answer_message_id
        run.outcome_type = outcome.outcome_type.value
        run.handoff_reason = outcome.handoff_reason
        diagnostics = await self._with_feature_selection_tokens(
            conversation=conversation,
            turn=turn,
            outcome=outcome,
            diagnostics=outcome.diagnostics,
        )
        run.diagnostics = diagnostics
        run.last_error = None
        run.locked_until = None
        run.lease_token = None
        run.finished_at = now
        run.provider = run.provider or "openai_compatible"
        turn.status = TurnStatus.COMPLETED.value
        turn.updated_at = now

        handoff_effect_id = None
        if outcome.outcome_type is ReplyType.HANDOFF and self._settings.agent_handoff_enabled:
            handoff_effect_id = await self._enqueue_handoff_outbox(
                run, turn, outcome, now=now
            )

        await RunEventService(self._session).append_session_event(
            turn_id=turn.id,
            run_id=run.id,
            attempt_no=run.attempt_no,
            event_type="RUN_COMPLETED",
            payload={
                "outcome_type": outcome.outcome_type.value,
                "answer_message_id": answer_message_id,
            },
        )

        elapsed = (now - run.started_at).total_seconds() if run.started_at else 0.0
        outcome_labels = {
            "channel": conversation.channel if conversation is not None else None,
            "outcome_type": outcome.outcome_type.value,
            "model": run.model,
            "prompt_version": PROMPT_VERSION,
        }
        metrics.incr("runs_succeeded", **outcome_labels)
        metrics.observe("generate_seconds", elapsed, **outcome_labels)
        logger.info(
            "agent 结算 trace_id=%s run=%s turn=%s attempt=%s outcome_type=%s elapsed=%.2fs",
            run.trace_id or turn.id,
            run.id,
            turn.id,
            run.attempt_no,
            outcome.outcome_type.value,
            elapsed,
        )
        self._schedule_reminder(conversation, turn, now=now)
        return FinishResult(
            FinishDisposition.APPLIED,
            run.id,
            turn.id,
            run.status,
            turn.status,
            handoff_effect_id=handoff_effect_id,
        )

    async def _with_feature_selection_tokens(
        self,
        *,
        conversation: Conversation | None,
        turn: Turn,
        outcome: AgentOutcome,
        diagnostics: dict | None,
    ) -> dict | None:
        """给真实候选签发绑定原轮次/用户的 token，供 Web/飞书下一轮选择。"""
        if (
            outcome.outcome_type is not ReplyType.CLARIFY
            or not diagnostics
            or not diagnostics.get("selection_required")
            or conversation is None
        ):
            return diagnostics
        candidates = diagnostics.get("candidates")
        if not isinstance(candidates, list):
            return diagnostics
        initiator = await self._session.scalar(
            select(Message)
            .where(
                Message.turn_id == turn.id,
                Message.direction == MessageDirection.INBOUND.value,
                Message.status != MessageStatus.RECALLED.value,
            )
            .order_by(Message.created_at.asc(), Message.id.asc())
            .limit(1)
        )
        enriched = dict(diagnostics)
        signed: list[dict] = []
        for item in candidates[:5]:
            if not isinstance(item, dict) or not item.get("feature_key"):
                continue
            token = issue_selection_token(
                item,
                conversation_id=conversation.id,
                source_turn_id=turn.id,
                user_id=(
                    initiator.sender_ref
                    if initiator is not None and initiator.sender_ref
                    else conversation.owner_user_id
                ),
                union_id=initiator.sender_union_id if initiator is not None else None,
                secret=self._settings.internal_service_token,
                ttl_seconds=self._settings.feature_selection_ttl_seconds,
            )
            signed.append(
                {
                    **item,
                    "candidate_digest": candidate_digest(item),
                    "selection_token": token,
                }
            )
        enriched["candidates"] = signed
        return enriched

    async def _settle_failure(
        self,
        run: Run,
        turn: Turn,
        conversation: Conversation | None,
        failure: ExecutionFailure,
        *,
        now: datetime,
    ) -> FinishResult:
        run.status = RunStatus.FAILED.value
        run.last_error = failure.message[:2000]
        # 公开 TurnDetail 只读取结构化 error_code；原始 message 留在 last_error 供内部排障。
        run.diagnostics = {**(failure.diagnostics or {}), "error_code": failure.code}
        run.locked_until = None
        run.lease_token = None
        run.finished_at = now
        will_retry = (
            failure.retryable
            and run.attempt_no < self._settings.max_attempts
        )
        next_run_id = None
        if will_retry:
            turn.status = TurnStatus.QUEUED.value
            next_run = await self._create_run(
                turn.id,
                attempt_no=run.attempt_no + 1,
                available_at=now + timedelta(seconds=self._settings.retry_delay_seconds),
            )
            next_run_id = next_run.id
            metrics.incr(
                "runs_retried",
                channel=conversation.channel if conversation is not None else None,
            )
            if run.attempt_no == 1 and conversation is not None:
                self._add_retry_notice(conversation, turn, run, now=now)
        else:
            turn.status = TurnStatus.FAILED.value
            metrics.incr(
                "runs_failed",
                channel=conversation.channel if conversation is not None else None,
            )
        turn.updated_at = now

        handoff_effect_id = None
        if not will_retry and self._settings.agent_handoff_enabled:
            question = (turn.merged_question or "").strip() or "（空问题）"
            handoff_effect_id = await self._enqueue_handoff_outbox(
                run,
                turn,
                outcome=None,
                now=now,
                reason=failure.message,
                summary=f"AI 生成失败：{question[:120]}",
            )

        await RunEventService(self._session).append_session_event(
            turn_id=turn.id,
            run_id=run.id,
            attempt_no=run.attempt_no,
            event_type="RUN_FAILED",
            payload={
                "error_code": failure.code,
                "attempt_no": run.attempt_no,
                "will_retry": will_retry,
            },
        )
        logger.info(
            "agent 结算 trace_id=%s run=%s turn=%s attempt=%s "
            "status=FAILED code=%s will_retry=%s",
            run.trace_id or turn.id,
            run.id,
            turn.id,
            run.attempt_no,
            failure.code,
            will_retry,
        )
        return FinishResult(
            FinishDisposition.APPLIED,
            run.id,
            turn.id,
            run.status,
            turn.status,
            next_run_id=next_run_id,
            handoff_effect_id=handoff_effect_id,
        )

    async def _enqueue_handoff_outbox(
        self,
        run: Run,
        turn: Turn,
        outcome: AgentOutcome | None,
        *,
        now: datetime,
        reason: str | None = None,
        summary: str | None = None,
    ) -> str | None:
        """在 finish 事务内写入 HANDOFF 意图；实际转人工在事务外由 outbox 执行。"""
        existing = await self._session.scalar(
            select(HandoffOutbox).where(HandoffOutbox.run_id == run.id)
        )
        if existing is not None:
            return existing.id
        summary = summary or (turn.merged_question or "").strip() or "（空问题）"
        outbox = HandoffOutbox(
            id=new_id("houtbox"),
            idempotency_key=f"handoff:{run.id}",
            run_id=run.id,
            turn_id=turn.id,
            conversation_id=turn.conversation_id,
            payload={
                "reason": outcome.handoff_reason if outcome else reason,
                "summary": summary[:200],
                "turn_id": turn.id,
                "run_id": run.id,
            },
            status="PENDING",
            attempts=0,
            available_at=now,
            created_at=now,
            updated_at=now,
        )
        self._session.add(outbox)
        return outbox.id

    @staticmethod
    def _validate_citation_source_types(evidence_items) -> None:
        """来源类型必须是既有枚举值且不超过 citations.source_type 列宽。"""
        for evidence in evidence_items:
            source_type = evidence.source_type
            if source_type is None:
                continue
            if (
                source_type not in _ALLOWED_CITATION_SOURCE_TYPES
                or len(source_type) > _CITATION_SOURCE_TYPE_MAX_LENGTH
            ):
                raise ClaimVerificationError(
                    "INVALID_SOURCE_TYPE",
                    f"来源类型不合法：{source_type[:40]}",
                )

    @staticmethod
    def _citation_source_type(kind: EvidenceKind) -> str:
        """保留既有 source_type 语义；Agent 证据类型写入 evidence_kind 列。"""
        return {
            EvidenceKind.RAG_CHUNK: KnowledgeSourceType.MANUAL.value,
            EvidenceKind.CATALOG_RECORD: KnowledgeSourceType.PLATFORM_API.value,
            EvidenceKind.CATALOG_COVERAGE: KnowledgeSourceType.PLATFORM_API.value,
            EvidenceKind.HTTP_RECORD: KnowledgeSourceType.MANUAL.value,
            EvidenceKind.USER_INPUT: KnowledgeSourceType.MANUAL.value,
        }[kind]

    def _schedule_reminder(
        self,
        conversation: Conversation | None,
        turn: Turn,
        *,
        now: datetime,
    ) -> None:
        if (
            conversation is not None
            and conversation.channel == ChannelType.FEISHU_GROUP.value
            and conversation.status == ConversationStatus.ACTIVE.value
            and conversation.handoff_at is None
            and conversation.reminder_count == 0
            and self._settings.ticket_group_reminder_enabled
        ):
            idle_base = turn.last_message_at or now
            conversation.next_reminder_at = idle_base + timedelta(
                minutes=self._settings.effective_conversation_reminder_minutes
            )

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

    async def _create_run(
        self, turn_id: str, *, attempt_no: int, available_at: datetime
    ) -> Run:
        run = Run(
            id=new_id("run"),
            turn_id=turn_id,
            attempt_no=attempt_no,
            status=RunStatus.QUEUED.value,
            available_at=available_at,
            # execution_id 就是 turn_id；trace 跨 attempt 稳定。
            trace_id=turn_id,
        )
        self._session.add(run)
        await self._session.flush()
        return run
