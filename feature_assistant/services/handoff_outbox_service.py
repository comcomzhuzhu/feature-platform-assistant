"""HANDOFF 副作用 outbox：事务外可靠执行转人工。

finish 事务只写 PENDING 意图；本服务按 available_at 领取并调用 HandoffService。
幂等键固定 ``handoff:{run_id}``，重复消费看到 SUCCEEDED 即跳过，不重复建单。
PROCESSING 租约到期后重新领取；attempts 达上限则置 FAILED，避免永久卡死。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from feature_assistant.common import metrics
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.models.models import HandoffOutbox
from feature_assistant.services.handoff_service import HandoffService

logger = logging.getLogger(__name__)


class HandoffOutboxService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self._session = session
        self._settings = settings or get_settings()

    async def run_once(self, *, now: datetime | None = None, limit: int = 5) -> int:
        """领取并处理到期 outbox；返回成功处理条数。"""
        now = now or utcnow()
        await self._fail_exhausted_leases(now)
        processed = 0
        for _ in range(limit):
            outbox = await self._claim(now)
            if outbox is None:
                break
            if await self._apply(outbox, now=now):
                processed += 1
        return processed

    # ------------------------------------------------------------------ 内部

    async def _claim(self, now: datetime) -> HandoffOutbox | None:
        """领取 PENDING 或租约已过期的 PROCESSING，置 PROCESSING 并递增 attempts。"""
        claimable = or_(
            and_(
                HandoffOutbox.status == "PENDING",
                HandoffOutbox.available_at <= now,
            ),
            and_(
                HandoffOutbox.status == "PROCESSING",
                HandoffOutbox.locked_until.is_not(None),
                HandoffOutbox.locked_until < now,
                HandoffOutbox.attempts < self._settings.handoff_outbox_max_attempts,
            ),
        )
        candidates = (
            await self._session.scalars(
                select(HandoffOutbox.id)
                .where(claimable)
                .order_by(HandoffOutbox.available_at)
                .limit(10)
            )
        ).all()
        for outbox_id in candidates:
            result = await self._session.execute(
                update(HandoffOutbox)
                .where(HandoffOutbox.id == outbox_id, claimable)
                .values(
                    status="PROCESSING",
                    locked_until=now
                    + timedelta(seconds=self._settings.handoff_outbox_lease_seconds),
                    attempts=HandoffOutbox.attempts + 1,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                continue
            await self._session.commit()
            return await self._session.get(
                HandoffOutbox, outbox_id, populate_existing=True
            )
        return None

    async def _fail_exhausted_leases(self, now: datetime) -> None:
        """PROCESSING 租约过期且 attempts 已达上限：置 FAILED，避免永久卡死。"""
        result = await self._session.execute(
            update(HandoffOutbox)
            .where(
                HandoffOutbox.status == "PROCESSING",
                HandoffOutbox.locked_until.is_not(None),
                HandoffOutbox.locked_until < now,
                HandoffOutbox.attempts >= self._settings.handoff_outbox_max_attempts,
            )
            .values(
                status="FAILED",
                locked_until=None,
                last_error="lease expired; max attempts reached",
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount:
            await self._session.commit()
            metrics.incr("handoff_outbox_lease_exhausted")
            logger.warning(
                "handoff outbox 租约耗尽置 FAILED：count=%s", result.rowcount
            )

    async def _still_owner(
        self, outbox_id: str, attempts: int, *, now: datetime
    ) -> bool:
        """以 status=PROCESSING + 本次 attempts 作为所有权条件做一次确认。"""
        result = await self._session.execute(
            update(HandoffOutbox)
            .where(
                HandoffOutbox.id == outbox_id,
                HandoffOutbox.status == "PROCESSING",
                HandoffOutbox.attempts == attempts,
            )
            .values(updated_at=now)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    async def _apply(self, outbox: HandoffOutbox, *, now: datetime) -> bool:
        if outbox.status == "SUCCEEDED":
            return False
        outbox_id = outbox.id
        run_id = outbox.run_id
        claimed_attempts = outbox.attempts
        if not await self._still_owner(outbox_id, claimed_attempts, now=now):
            await self._session.rollback()
            logger.warning(
                "handoff outbox 所有权已丢失，跳过执行：outbox=%s attempts=%s",
                outbox_id,
                claimed_attempts,
            )
            return False
        try:
            payload = outbox.payload if isinstance(outbox.payload, dict) else {}
            ticket = await HandoffService(
                self._session, self._settings
            ).apply_agent_handoff(
                conversation_id=outbox.conversation_id,
                turn_id=outbox.turn_id,
                summary=str(payload.get("summary") or "Agent 建议转人工"),
                reason=str(payload.get("reason") or "Agent HANDOFF"),
            )
            result = await self._session.execute(
                update(HandoffOutbox)
                .where(
                    HandoffOutbox.id == outbox_id,
                    HandoffOutbox.status == "PROCESSING",
                    HandoffOutbox.attempts == claimed_attempts,
                )
                .values(
                    status="SUCCEEDED",
                    ticket_id=ticket.id,
                    locked_until=None,
                    last_error=None,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                # 业务副作用已在当前事务内产生；不回滚/删除，只放弃 outbox 状态更新。
                await self._session.commit()
                logger.warning(
                    "handoff outbox 完成状态被拒绝：所有权已丢失 outbox=%s attempts=%s",
                    outbox_id,
                    claimed_attempts,
                )
                return False
            await self._session.commit()
            metrics.incr("handoff_outbox_succeeded")
            logger.info(
                "handoff outbox 完成：outbox=%s run=%s ticket=%s",
                outbox_id,
                run_id,
                ticket.id,
            )
            return True
        except Exception as exc:  # noqa: BLE001 - 失败要落状态并由租约重试
            await self._session.rollback()
            await self._mark_failed(
                outbox_id,
                str(exc),
                claimed_attempts=claimed_attempts,
                now=now,
            )
            return False

    async def _mark_failed(
        self,
        outbox_id: str,
        error: str,
        *,
        claimed_attempts: int,
        now: datetime,
    ) -> None:
        exhausted = claimed_attempts >= self._settings.handoff_outbox_max_attempts
        result = await self._session.execute(
            update(HandoffOutbox)
            .where(
                HandoffOutbox.id == outbox_id,
                HandoffOutbox.status == "PROCESSING",
                HandoffOutbox.attempts == claimed_attempts,
            )
            .values(
                status="FAILED" if exhausted else "PENDING",
                locked_until=None,
                last_error=error[:2000],
                available_at=now + timedelta(seconds=30),
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            await self._session.rollback()
            logger.warning(
                "handoff outbox 失败状态被拒绝：所有权已丢失 outbox=%s attempts=%s",
                outbox_id,
                claimed_attempts,
            )
            return
        await self._session.commit()
        metrics.incr("handoff_outbox_failed")
        logger.warning(
            "handoff outbox 执行失败：outbox=%s status=%s error=%s",
            outbox_id,
            "FAILED" if exhausted else "PENDING",
            error[:200],
        )
