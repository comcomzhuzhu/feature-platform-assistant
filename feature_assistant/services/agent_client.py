"""Session Service → AI-Service 的跨服务执行客户端。"""

from __future__ import annotations

import logging
import time

import httpx

from feature_assistant.common.settings import Settings
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas.agent_runtime import AgentExecutionResult, AgentRequest

logger = logging.getLogger(__name__)


class AgentServiceError(RuntimeError):
    """AI-Service 调用失败；由 Worker 决定是否结算失败还是等待租约。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


class AgentServiceRejected(AgentServiceError):
    """参数/鉴权/权限类 4xx：不可重试，直接结算失败。"""


class AgentAttemptAlreadyExecuting(AgentServiceError):
    """AI-Service 进程内已有同 run_id 在执行；不重发。"""


class AgentServiceProtocolError(AgentServiceError):
    """200 但响应不符合契约：确定性协议错误，按不可重试故障结算。"""


class AgentServiceUnavailable(AgentServiceError):
    """连接、超时或 5xx：不重发同一 attempt，等待租约收敛。"""


class HttpAgentServiceClient:
    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._client = client

    @staticmethod
    def _error_code(response: httpx.Response) -> str | None:
        """解析 ``{"error_code": ...}`` 或 ``{"detail": {"error_code": ...}}``。"""
        try:
            payload = response.json()
        except ValueError:
            return None
        if not isinstance(payload, dict):
            return None
        code = payload.get("error_code")
        if isinstance(code, str):
            return code
        detail = payload.get("detail")
        if isinstance(detail, dict):
            code = detail.get("error_code")
            if isinstance(code, str):
                return code
        return None

    async def execute(self, request: AgentRequest) -> AgentExecutionResult:
        remaining = max(
            5.0, (request.deadline_at - utcnow()).total_seconds() + 5.0
        )
        timeout = httpx.Timeout(
            min(self._settings.ai_service_request_timeout_seconds, remaining),
            connect=self._settings.ai_service_connect_timeout_seconds,
        )
        url = f"{self._settings.ai_service_url.rstrip('/')}/v1/agent/execute"
        headers = {
            "Authorization": f"Bearer {self._settings.internal_service_token}",
            "Content-Type": "application/json",
        }
        started = time.monotonic()
        logger.info(
            "ai_service_request_start run=%s turn=%s attempt=%s trace=%s "
            "timeout_s=%s url=%s",
            request.run_id,
            request.turn_id,
            request.attempt_no,
            request.trace_id,
            timeout.read,
            url,
        )
        try:
            client = self._client or httpx.AsyncClient()
            close_client = self._client is None
            try:
                response = await client.post(
                    url,
                    content=request.model_dump_json(),
                    headers=headers,
                    timeout=timeout,
                )
            finally:
                if close_client:
                    await client.aclose()
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            logger.warning(
                "ai_service_request_error run=%s attempt=%s duration_ms=%s "
                "error_type=%s",
                request.run_id,
                request.attempt_no,
                int((time.monotonic() - started) * 1000),
                type(exc).__name__,
            )
            raise AgentServiceUnavailable(str(exc)) from exc

        logger.info(
            "ai_service_http_response run=%s attempt=%s http_status=%s duration_ms=%s",
            request.run_id,
            request.attempt_no,
            response.status_code,
            int((time.monotonic() - started) * 1000),
        )
        if response.status_code == 200:
            try:
                return AgentExecutionResult.model_validate_json(response.text)
            except ValueError as exc:
                raise AgentServiceProtocolError(
                    f"AI-Service 响应不符合契约：{exc}", status_code=502
                ) from exc
        error_code = self._error_code(response)
        if response.status_code == 409:
            raise AgentAttemptAlreadyExecuting(
                "ATTEMPT_ALREADY_EXECUTING", status_code=409, error_code=error_code
            )
        if response.status_code in (401, 403, 422):
            raise AgentServiceRejected(
                f"AI-Service 拒绝请求：status={response.status_code}",
                status_code=response.status_code,
                error_code=error_code,
            )
        if response.status_code >= 500:
            raise AgentServiceUnavailable(
                f"AI-Service 不可用：status={response.status_code}",
                status_code=response.status_code,
                error_code=error_code,
            )
        raise AgentServiceRejected(
            f"AI-Service 未知 4xx：status={response.status_code}",
            status_code=response.status_code,
            error_code=error_code,
        )
