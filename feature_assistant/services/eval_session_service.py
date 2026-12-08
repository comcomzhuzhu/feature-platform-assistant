"""评测通道：预建 feishu_group 会话并复用生产 ask 链路。

设计约束（docs/EVAL_SYSTEM.md §4）：

- 不复制会话语义：粘性合并、串行、run 领取、结算全部走 ``ConversationService.ask``；
- 通过预建会话绕开「群必须有工单绑定」的闸门，不修改生产分支；
- 出站抑制依赖评测环境不配置飞书应用凭据（``client.py`` 此时不建客户端）。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.enums import ChannelType, ConversationStatus
from feature_assistant.models.models import Conversation, Run, Turn
from feature_assistant.schemas import AskRequest, AskResponse
from feature_assistant.schemas.eval_channel import (
    EvalMessageResponse,
    EvalRunItem,
    EvalSessionResponse,
    EvalSessionSnapshot,
    EvalTurnItem,
)
from feature_assistant.services.conversation_service import ConversationService

EVAL_OWNER = "eval_user"
EVAL_EXTERNAL_PREFIX = "eval:"


def eval_external_ref(eval_session_id: str) -> str:
    return f"{EVAL_EXTERNAL_PREFIX}{eval_session_id}"


def _naive_utc(value: datetime | None) -> datetime | None:
    """评测输入可能带时区；补齐为 naive UTC，与库内时间口径一致。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


class EvalSessionNotFound(LookupError):
    """评测会话不存在。"""


class EvalSessionService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def ensure_session(self, eval_session_id: str) -> EvalSessionResponse:
        """幂等创建评测会话；已存在直接返回。"""
        external_ref = eval_external_ref(eval_session_id)
        existing = await self._find(external_ref)
        if existing is not None:
            return EvalSessionResponse(
                conversation_id=existing.id, external_ref=existing.external_ref or ""
            )

        conversation = Conversation(
            id=new_id("conv"),
            channel=ChannelType.FEISHU_GROUP.value,
            external_ref=external_ref,
            owner_user_id=EVAL_OWNER,
            status=ConversationStatus.ACTIVE.value,
            title=f"评测会话 {eval_session_id}"[:200],
            last_active_at=utcnow(),
        )
        try:
            async with self._session.begin_nested():
                self._session.add(conversation)
                await self._session.flush()
        except IntegrityError:
            # 并发建同一评测会话：回退到已存在的那条。
            existing = await self._find(external_ref)
            if existing is None:
                raise
            return EvalSessionResponse(
                conversation_id=existing.id, external_ref=existing.external_ref or ""
            )
        return EvalSessionResponse(
            conversation_id=conversation.id, external_ref=external_ref
        )

    async def submit(
        self,
        *,
        eval_session_id: str,
        question: str,
        event_time: datetime | None = None,
        client_message_id: str | None = None,
    ) -> EvalMessageResponse:
        """提交一条评测消息；语义与飞书工单群消息完全一致。"""
        await self.ensure_session(eval_session_id)
        normalized_time = _naive_utc(event_time)
        payload = AskRequest(
            question=question,
            channel=ChannelType.FEISHU_GROUP,
            external_ref=eval_external_ref(eval_session_id),
            external_message_id=client_message_id,
            client_request_id=client_message_id,
            event_time=normalized_time,
            sender_ref=EVAL_OWNER,
            sender_name="评测",
        )
        asked: AskResponse = await ConversationService(self._session).ask(
            user_id=EVAL_OWNER, payload=payload
        )
        return EvalMessageResponse(
            conversation_id=asked.conversation_id,
            turn_id=asked.turn_id,
            message_id=asked.message_id,
            run_id=asked.run_id,
            turn_status=asked.turn_status,
        )

    async def snapshot(self, eval_session_id: str) -> EvalSessionSnapshot:
        external_ref = eval_external_ref(eval_session_id)
        conversation = await self._find(external_ref)
        if conversation is None:
            raise EvalSessionNotFound(eval_session_id)

        turns = list(
            (
                await self._session.execute(
                    select(Turn)
                    .where(Turn.conversation_id == conversation.id)
                    .order_by(Turn.created_at)
                )
            )
            .scalars()
            .all()
        )
        runs_by_turn: dict[str, list[EvalRunItem]] = {}
        if turns:
            runs = (
                (
                    await self._session.execute(
                        select(Run)
                        .where(Run.turn_id.in_([turn.id for turn in turns]))
                        .order_by(Run.turn_id, Run.attempt_no)
                    )
                )
                .scalars()
                .all()
            )
            for run in runs:
                runs_by_turn.setdefault(run.turn_id, []).append(
                    EvalRunItem(
                        run_id=run.id,
                        attempt_no=run.attempt_no,
                        status=run.status,
                        outcome_type=run.outcome_type,
                        last_error=run.last_error,
                    )
                )

        return EvalSessionSnapshot(
            conversation_id=conversation.id,
            external_ref=external_ref,
            turns=[
                EvalTurnItem(
                    turn_id=turn.id,
                    status=turn.status,
                    merged_question=turn.merged_question or "",
                    message_count=turn.message_count or 0,
                    created_at=turn.created_at,
                    runs=runs_by_turn.get(turn.id, []),
                )
                for turn in turns
            ],
        )

    async def _find(self, external_ref: str) -> Conversation | None:
        return await self._session.scalar(
            select(Conversation).where(
                Conversation.channel == ChannelType.FEISHU_GROUP.value,
                Conversation.external_ref == external_ref,
            )
        )
