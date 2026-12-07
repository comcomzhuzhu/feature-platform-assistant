"""执行 worker：维护收集窗口/租约，轮询领取 attempt，调用 AI-Service 并结算。

Worker 只负责 Session Service 侧的领取、dispatch marker、租约与 finish；
Agent 执行与事件上报全部在独立 AI-Service 进程内完成。
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from feature_assistant.agent.execution import build_agent_request
from feature_assistant.channels.feishu.delivery import (
    DeliveryService,
    build_delivery_service,
)
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.schemas.agent_runtime import ExecutionFailure
from feature_assistant.services.agent_client import (
    AgentAttemptAlreadyExecuting,
    AgentServiceError,
    AgentServiceProtocolError,
    AgentServiceRejected,
    AgentServiceUnavailable,
    HttpAgentServiceClient,
)
from feature_assistant.services.handoff_outbox_service import HandoffOutboxService
from feature_assistant.services.reminder_service import ReminderService
from feature_assistant.services.run_service import ClaimedRun, RunService

logger = logging.getLogger(__name__)


class RunWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        client: HttpAgentServiceClient | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._client = client or HttpAgentServiceClient(settings)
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

        try:
            async with self._session_factory() as session:
                applied = await HandoffOutboxService(session, self._settings).run_once()
            maintained = maintained or bool(applied)
        except Exception:
            logger.exception("handoff outbox 处理失败")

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
        await self._execute_agent(claimed, history, inputs)
        return True

    async def _execute_agent(
        self, claimed: ClaimedRun, history: list[str], inputs: list[str]
    ) -> None:
        """marker → 单次 AI-Service 请求 → finish_attempt。"""
        async with self._session_factory() as session:
            dispatched = await RunService(session, self._settings).mark_dispatched(
                claimed.run_id
            )
        if not dispatched:
            logger.info("run %s 已投递过，跳过重复执行", claimed.run_id)
            return

        request = build_agent_request(
            claimed, history=history, inputs=inputs, settings=self._settings
        )
        try:
            result = await self._client.execute(request)
        except AgentAttemptAlreadyExecuting:
            logger.warning("run %s 已在 AI-Service 执行，不重发", claimed.run_id)
            return
        except AgentServiceUnavailable as exc:
            # 超时/断线/5xx：不重发同一 run，等待租约到期后新建 attempt。
            logger.warning("run %s AI-Service 不可用，等待租约收敛：%s", claimed.run_id, exc)
            return
        except (AgentServiceRejected, AgentServiceProtocolError) as exc:
            if isinstance(exc, AgentServiceRejected):
                code = exc.error_code or "AGENT_SERVICE_REJECTED"
            else:
                code = "AGENT_SERVICE_PROTOCOL_ERROR"
            await self._finish_agent_failure(
                claimed,
                ExecutionFailure(
                    code=code,
                    message=str(exc)[:2000],
                    retryable=False,
                ),
            )
            return
        except AgentServiceError as exc:
            logger.warning("run %s AI-Service 响应异常，等待租约收敛：%s", claimed.run_id, exc)
            return

        async with self._session_factory() as session:
            service = RunService(session, self._settings)
            if result.failure is not None:
                finish_result = await service.finish_attempt(
                    run_id=claimed.run_id,
                    attempt_no=claimed.attempt_no,
                    lease_token=claimed.lease_token or "",
                    execution_failure=result.failure,
                )
                logger.info(
                    "run %s Agent 失败结算：disposition=%s turn=%s code=%s",
                    claimed.run_id,
                    finish_result.disposition,
                    finish_result.turn_status,
                    result.failure.code,
                )
                return
            assert result.outcome is not None
            finish_result = await service.finish_attempt(
                run_id=claimed.run_id,
                attempt_no=claimed.attempt_no,
                lease_token=claimed.lease_token or "",
                outcome=result.outcome,
            )
        logger.info(
            "run %s Agent 结算：disposition=%s outcome_type=%s turn=%s",
            claimed.run_id,
            finish_result.disposition,
            result.outcome.outcome_type.value,
            finish_result.turn_status,
        )

    async def _finish_agent_failure(
        self, claimed: ClaimedRun, failure: ExecutionFailure
    ) -> None:
        async with self._session_factory() as session:
            await RunService(session, self._settings).finish_attempt(
                run_id=claimed.run_id,
                attempt_no=claimed.attempt_no,
                lease_token=claimed.lease_token or "",
                execution_failure=failure,
            )

    async def _load_history(self, claimed: ClaimedRun) -> list[str]:
        async with self._session_factory() as session:
            return await RunService(session, self._settings).load_history(claimed)

    async def _load_inputs(self, claimed: ClaimedRun) -> list[str]:
        async with self._session_factory() as session:
            return await RunService(session, self._settings).load_inputs(
                claimed.turn_id
            )


def build_run_worker(settings: Settings | None = None) -> RunWorker:
    settings = settings or get_settings()
    return RunWorker(
        session_factory=SessionFactory,
        settings=settings,
        client=HttpAgentServiceClient(settings),
    )
