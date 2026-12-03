"""执行 worker：维护收集窗口/租约，轮询领取 attempt，调用回答服务并结算。

单进程轮询实现；后续可换消息队列，领取与结算语义不变。
"""

import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from feature_assistant.channels.feishu.delivery import (
    DeliveryService,
    build_delivery_service,
)
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.services.answer_service import AnswerService, build_answer_service
from feature_assistant.services.reminder_service import ReminderService
from feature_assistant.services.run_service import ClaimedRun, RunService

logger = logging.getLogger(__name__)


class RunWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        answer_service: AnswerService,
        settings: Settings,
    ) -> None:
        self._session_factory = session_factory
        self._answer_service = answer_service
        self._settings = settings
        self._delivery: DeliveryService | None = build_delivery_service(settings)
        self._stop = asyncio.Event()

    def request_stop(self) -> None:
        self._stop.set()

    async def run_forever(self) -> None:
        logger.info(
            "运行 worker 已启动（poll=%.2fs, lease=%ss, max_attempts=%s）",
            self._settings.worker_poll_interval_seconds,
            self._settings.effective_run_lease_seconds,
            self._settings.max_attempts,
        )
        while not self._stop.is_set():
            try:
                processed = await self.run_once()
            except Exception:
                logger.exception("worker 处理运行记录时出现未捕获异常")
                processed = False

            if processed:
                continue
            try:
                await asyncio.wait_for(
                    self._stop.wait(),
                    timeout=self._settings.worker_poll_interval_seconds,
                )
            except asyncio.TimeoutError:
                pass
        logger.info("运行 worker 已停止")

    async def run_once(self) -> bool:
        """执行一轮维护 + 领取；返回是否做了任何工作。"""
        maintained = False
        async with self._session_factory() as session:
            service = RunService(session, self._settings)
            closed = await service.close_collecting_turns()
            expired = await service.expire_stale_runs()
            reminded = await ReminderService(session, self._settings).run_once()
            maintained = bool(closed or expired or reminded)

        if self._delivery is not None:
            try:
                delivered = await self._delivery.deliver_pending()
                maintained = maintained or bool(delivered)
            except Exception:
                logger.exception("出站消息投递失败")

        async with self._session_factory() as session:
            claimed = await RunService(session, self._settings).claim_next()
        if claimed is None:
            return maintained

        logger.info(
            "worker 领取执行：turn=%s run=%s attempt=%s",
            claimed.turn_id,
            claimed.run_id,
            claimed.attempt_no,
        )
        history = await self._load_history(claimed)
        inputs = await self._load_inputs(claimed)

        reply = None
        error: str | None = None
        try:
            reply = await self._answer_service.answer(
                question=claimed.question,
                history=history,
                inputs=inputs,
            )
        except Exception as exc:
            logger.exception("轮次 %s 生成回答失败", claimed.turn_id)
            error = f"{type(exc).__name__}: {exc}"

        if reply is not None:
            logger.info(
                "轮次 %s 生成完成：引用=%s 回答字数=%s",
                claimed.turn_id,
                len(reply.citations),
                len(reply.answer),
            )
        else:
            logger.warning("轮次 %s 未生成回答：%s", claimed.turn_id, error)

        async with self._session_factory() as session:
            await RunService(session, self._settings).finish(claimed.run_id, reply, error)
        return True

    async def _load_history(self, claimed: ClaimedRun) -> list[str]:
        async with self._session_factory() as session:
            return await RunService(session, self._settings).load_history(claimed)

    async def _load_inputs(self, claimed: ClaimedRun) -> list[str]:
        async with self._session_factory() as session:
            return await RunService(session, self._settings).load_inputs(claimed.turn_id)


def build_run_worker(settings: Settings | None = None) -> RunWorker:
    settings = settings or get_settings()
    return RunWorker(
        session_factory=SessionFactory,
        answer_service=build_answer_service(settings),
        settings=settings,
    )
