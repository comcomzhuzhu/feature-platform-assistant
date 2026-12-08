"""出站消息投递：把 PENDING/FAILED 消息回复到飞书线程或发送到指定群。

支持两类目标：
- ``reply_external_message_id``：回复某条飞书消息（线程追问、卡片、桥接）；
- ``delivery_chat_id``：主动发到某个群（网页转人工通知）。

卡片消息 ``content_type=CARD``，``content`` 为卡片 JSON。
"""

import json
import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import case, false, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from feature_assistant.channels.feishu.cards import answer_card, feature_clarification_card
from feature_assistant.channels.feishu.client import ChannelSender
from feature_assistant.channels.feishu.events import build_feishu_client
from feature_assistant.common import metrics
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.enums import MessageDirection, MessageStatus, TurnStatus
from feature_assistant.models.models import Conversation, Message, Run, Turn, TurnMessage
from feature_assistant.services.feature_selection import candidate_dicts_from_diagnostics

logger = logging.getLogger(__name__)

# 发送中租约：进程在发送途中崩溃时，超时后允许其他实例/下一轮重新领取。
_SENDING_LEASE = timedelta(minutes=2)


@dataclass(frozen=True)
class _TargetResolution:
    """发送前的短事务查询结果；HTTP 调用本身不占用数据库事务。"""

    target_id: str | None = None
    cancelled: bool = False
    failed_reason: str | None = None


class DeliveryService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        sender: ChannelSender,
        settings: Settings,
    ) -> None:
        self._session_factory = session_factory
        self._sender = sender
        self._settings = settings

    async def deliver_pending(self, *, limit: int = 20) -> int:
        """尝试投递一批出站消息；返回处理条数。

        事务边界：抢占与状态回写各自是短事务，飞书 HTTP 调用在事务之外执行，
        避免慢请求长期占用数据库连接。
        """
        now = utcnow()
        async with self._session_factory() as session:
            # 最后一次发送中进程崩溃：租约过期且已达上限，直接置 FAILED，避免永久卡在 SENDING。
            recovered = await session.execute(
                update(Message)
                .where(
                    Message.direction == MessageDirection.OUTBOUND.value,
                    Message.status == MessageStatus.SENDING.value,
                    Message.next_delivery_at.is_not(None),
                    Message.next_delivery_at <= now,
                    Message.delivery_attempts
                    >= self._settings.max_delivery_attempts,
                )
                .values(
                    status=MessageStatus.FAILED.value,
                    error=func.coalesce(
                        Message.error, "发送中进程退出，已达最大投递次数"
                    ),
                    next_delivery_at=None,
                )
                .execution_options(synchronize_session=False)
            )
            if recovered.rowcount:
                metrics.incr("delivery_failed", channel="feishu")
                logger.warning(
                    "回收发送中崩溃的消息：count=%s", recovered.rowcount
                )

            messages = (
                await session.execute(
                    select(Message, Turn.status)
                    .outerjoin(Turn, Turn.id == Message.turn_id)
                    .where(
                        Message.direction == MessageDirection.OUTBOUND.value,
                        Message.status.in_(
                            (
                                MessageStatus.PENDING.value,
                                MessageStatus.FAILED.value,
                                MessageStatus.SENDING.value,
                            )
                        ),
                        Message.delivery_attempts < self._settings.max_delivery_attempts,
                        or_(
                            Message.next_delivery_at.is_(None),
                            Message.next_delivery_at <= now,
                        ),
                    )
                    .order_by(Message.created_at)
                    .limit(limit)
                )
            ).all()
            if not messages:
                await session.commit()
                return 0

            claimed: list[Message] = []
            for message, turn_status in messages:
                # 轮次已作废（网页被新提问取代 / 会话关闭）：旧回答不再发出。
                if turn_status in (
                    TurnStatus.SUPERSEDED.value,
                    TurnStatus.CANCELLED.value,
                ):
                    message.status = MessageStatus.CANCELLED.value
                    message.next_delivery_at = None
                    metrics.incr("delivery_cancelled", channel="feishu")
                    continue

                grabbed = await session.execute(
                    update(Message)
                    .where(
                        Message.id == message.id,
                        Message.status.in_(
                            (
                                MessageStatus.PENDING.value,
                                MessageStatus.FAILED.value,
                                MessageStatus.SENDING.value,
                            )
                        ),
                        Message.delivery_attempts
                        < self._settings.max_delivery_attempts,
                        or_(
                            Message.next_delivery_at.is_(None),
                            Message.next_delivery_at <= now,
                        ),
                    )
                    .values(
                        status=MessageStatus.SENDING.value,
                        delivery_attempts=Message.delivery_attempts + 1,
                        next_delivery_at=now + _SENDING_LEASE,
                    )
                    .execution_options(synchronize_session=False)
                )
                if grabbed.rowcount != 1:
                    continue
                refreshed = await session.get(
                    Message, message.id, populate_existing=True
                )
                if refreshed is not None:
                    claimed.append(refreshed)

            # 先提交抢占结果并释放连接；后续发送不再持有事务。
            await session.commit()

        for message in claimed:
            resolution = await self._resolve_target(message)
            if resolution.cancelled:
                await self._mark_cancelled(message.id)
                continue
            if resolution.failed_reason is not None:
                await self._mark_failed(message, resolution.failed_reason)
                continue

            try:
                sent_id = await self._send(message, resolution.target_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "飞书消息投递失败：message=%s error=%s", message.id, exc
                )
                await self._mark_failed(message, str(exc))
            else:
                await self._mark_sent(message, sent_id)

        return len(messages)

    async def _send(self, message: Message, target_id: str | None) -> str | None:
        """按消息类型选择文本/卡片与回复/主动发送。"""
        if message.content_type == "CARD":
            card = json.loads(message.content)
            if message.delivery_chat_id:
                return await self._sender.send_card(
                    chat_id=message.delivery_chat_id,
                    card=card,
                )
            return await self._sender.reply_card(message_id=target_id or "", card=card)

        run = await self._load_run(message)
        inputs = await self._load_input_messages(message.turn_id)
        if run is not None:
            diagnostics = run.diagnostics
            candidates = candidate_dicts_from_diagnostics(diagnostics)
            selection_required = bool(
                isinstance(diagnostics, dict) and diagnostics.get("selection_required")
            )
            selectable_candidates = [
                item
                for item in candidates
                if item.get("feature_key") and item.get("selection_token")
            ]
            if (
                run.outcome_type == "CLARIFY"
                and selection_required
                and selectable_candidates
                and message.turn_id
            ):
                card = feature_clarification_card(
                    conversation_id=message.conversation_id,
                    source_turn_id=message.turn_id,
                    candidates=selectable_candidates,
                )
            else:
                # 普通 AI 回答：摘要 + 正文 + 引用 + 反馈按钮。
                card = answer_card(
                    answer=message.content,
                    summary=self._render_input_summary(inputs),
                    citations=self._render_citations(run),
                    message_id=message.id,
                    conversation_id=message.conversation_id,
                )
            return await self._sender.reply_card(
                message_id=target_id or "", card=card
            )

        text = self._render_text(message.content, run, inputs)
        await self._sender.reply_text(message_id=target_id or "", text=text)
        return None

    async def _load_input_messages(self, turn_id: str | None) -> list[TurnMessage]:
        """读取 Turn 封口时的输入消息快照，用于在回答前说明覆盖范围。"""
        if turn_id is None:
            return []
        async with self._session_factory() as session:
            return list(
                (
                    await session.scalars(
                        select(TurnMessage)
                        .where(TurnMessage.turn_id == turn_id)
                        .order_by(TurnMessage.position)
                    )
                ).all()
            )

    async def _load_run(self, message: Message) -> Run | None:
        if message.turn_id is None:
            return None
        async with self._session_factory() as session:
            return await session.scalar(
                select(Run)
                .options(selectinload(Run.citations))
                .where(Run.answer_message_id == message.id)
                .limit(1)
            )

    async def _resolve_target(self, message: Message) -> _TargetResolution:
        """短事务内确认轮次状态并解析回复目标；返回后关闭事务。"""
        async with self._session_factory() as session:
            if message.turn_id is not None:
                turn_status = await session.scalar(
                    select(Turn.status).where(Turn.id == message.turn_id)
                )
                if turn_status in (
                    TurnStatus.SUPERSEDED.value,
                    TurnStatus.CANCELLED.value,
                ):
                    return _TargetResolution(cancelled=True)

            target_id = message.reply_external_message_id
            if target_id is None and message.turn_id is not None:
                conversation = await session.get(
                    Conversation, message.conversation_id
                )
                owner_union_id = (
                    conversation.owner_union_id if conversation is not None else None
                )
                owner_open_id = (
                    conversation.owner_user_id if conversation is not None else None
                )
                # 只对已知发起人身份生成比较条件：值为 NULL 时 ``== None`` 会
                # 编译成 ``IS NULL``，历史消息（列全为 NULL）会被全部排到
                # 「发起人」位，使优先排序在老会话上失效。
                owner_conditions = []
                if owner_open_id:
                    owner_conditions.append(Message.sender_ref == owner_open_id)
                if owner_union_id:
                    owner_conditions.append(
                        Message.sender_union_id == owner_union_id
                    )
                owner_match = or_(*owner_conditions) if owner_conditions else false()
                target = await session.scalar(
                    select(Message)
                    .where(
                        Message.turn_id == message.turn_id,
                        Message.direction == MessageDirection.INBOUND.value,
                        Message.external_message_id.is_not(None),
                    )
                    # 多人线程优先 reply 发起人的最后一条；没有则回退全局最后一条。
                    .order_by(
                        case((owner_match, 0), else_=1),
                        func.coalesce(Message.event_time, Message.created_at).desc(),
                        Message.created_at.desc(),
                    )
                    .limit(1)
                )
                target_id = target.external_message_id if target is not None else None

            if target_id is None and message.delivery_chat_id is None:
                return _TargetResolution(failed_reason="没有可投递的飞书目标")
            return _TargetResolution(target_id=target_id)

    async def _mark_cancelled(self, message_id: str) -> None:
        async with self._session_factory() as session:
            stored = await session.get(Message, message_id)
            if stored is None:
                return
            stored.status = MessageStatus.CANCELLED.value
            stored.next_delivery_at = None
            await session.commit()
        metrics.incr("delivery_cancelled", channel="feishu")

    async def _mark_sent(self, message: Message, sent_id: str | None) -> None:
        async with self._session_factory() as session:
            stored = await session.get(Message, message.id)
            if stored is None:
                return
            stored.status = MessageStatus.SENT.value
            stored.sent_at = utcnow()
            stored.error = None
            stored.next_delivery_at = None
            if sent_id:
                stored.external_message_id = sent_id
            raw_payload = stored.raw_payload
            if (
                isinstance(raw_payload, dict)
                and raw_payload.get("kind") == "handoff_root"
                and sent_id
                and stored.delivery_chat_id
            ):
                conversation = await session.get(Conversation, stored.conversation_id)
                if conversation is not None:
                    conversation.handoff_ref = f"{stored.delivery_chat_id}:{sent_id}"
            await session.commit()
        metrics.incr("delivery_sent", channel="feishu")
        logger.info(
            "飞书消息已投递：message=%s reply_to=%s sent_id=%s",
            message.id,
            message.reply_external_message_id or message.delivery_chat_id,
            sent_id,
        )

    async def _mark_failed(self, message: Message, error: str) -> None:
        now = utcnow()
        async with self._session_factory() as session:
            stored = await session.get(Message, message.id)
            if stored is None:
                return
            stored.status = MessageStatus.FAILED.value
            stored.error = error[:2000]
            if stored.delivery_attempts < self._settings.max_delivery_attempts:
                stored.next_delivery_at = now + timedelta(
                    seconds=self._settings.delivery_retry_delay_seconds
                    * stored.delivery_attempts
                )
            else:
                stored.next_delivery_at = None
            await session.commit()
        metrics.incr("delivery_failed", channel="feishu")
        logger.warning("飞书消息投递失败：message=%s error=%s", message.id, error)

    @staticmethod
    def _render_text(
        answer: str, run: Run | None, inputs: list[TurnMessage]
    ) -> str:
        parts: list[str] = []
        # 只有 AI 回答（有对应 run）才展示输入摘要；告知/提醒消息保持原样。
        if run is not None and inputs:
            summary = DeliveryService._render_input_summary(inputs)
            if summary:
                parts.append(summary)
        parts.append(answer.strip())
        citations = DeliveryService._render_citations(run)
        if citations:
            parts.append(citations)
        text = "\n".join(parts)
        return text[:8000]

    @staticmethod
    def _render_citations(run: Run | None) -> str:
        if run is None or not run.citations:
            return ""
        lines = ["引用："]
        for citation in run.citations:
            if citation.url:
                lines.append(
                    f"- [{citation.title}]({citation.url})（{citation.doc_version}）"
                )
            else:
                lines.append(f"- {citation.title}（{citation.doc_version}）")
        return "\n".join(lines)

    @staticmethod
    def _render_input_summary(inputs: list[TurnMessage]) -> str:
        """多条输入才展示覆盖摘要；单条由 reply 直接定位，不重复。"""
        if len(inputs) <= 1:
            return ""

        senders = {item.sender_ref or item.sender_name or "" for item in inputs}
        multi_sender = len(senders) > 1
        lines = [f"已综合你的 {len(inputs)} 条消息："]
        shown = 0
        for item in inputs:
            excerpt = (item.excerpt or "").strip()
            if not excerpt:
                continue
            shown += 1
            if shown > 5:
                break
            prefix = ""
            if multi_sender:
                prefix = f"{item.sender_name or item.sender_ref or '用户'}："
            lines.append(f"{shown}. {prefix}{excerpt}")
        if shown == 0:
            return ""
        if len(inputs) > shown:
            lines.append(f"……等共 {len(inputs)} 条")
        return "\n".join(lines)


def build_delivery_service(settings: Settings | None = None) -> DeliveryService | None:
    settings = settings or get_settings()
    sender = build_feishu_client(settings)
    if sender is None:
        return None
    return DeliveryService(SessionFactory, sender, settings)
