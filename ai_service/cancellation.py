"""AI-Service 通过 Session Service 内部租约端点检查 attempt 是否仍有效。"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from ai_service.settings import AIServiceSettings


@dataclass(frozen=True)
class LeaseSnapshot:
    """租约端点快照：可用性与归属字段。

    ``available=False`` 表示端点不可用/响应不可解析，不能据此判定 attempt 有效。
    """

    available: bool
    active: bool
    reason: str
    run_id: str | None = None
    turn_id: str | None = None
    conversation_id: str | None = None
    attempt_no: int | None = None


class HttpLeaseChecker:
    def __init__(
        self,
        settings: AIServiceSettings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self.reason = "LEASE_INVALID"

    async def get_lease(self, run_id: str) -> LeaseSnapshot:
        """读取租约快照；网络/协议异常返回 ``available=False``。"""
        url = (
            f"{self._settings.session_service_url.rstrip('/')}"
            f"/internal/v1/agent/runs/{run_id}/lease"
        )
        timeout = httpx.Timeout(
            self._settings.session_lease_timeout_seconds,
            connect=min(1.0, self._settings.session_lease_timeout_seconds),
        )
        headers = {
            "Authorization": f"Bearer {self._settings.internal_service_token}"
        }
        try:
            client = self._client or httpx.AsyncClient()
            close_client = self._client is None
            try:
                response = await client.get(url, headers=headers, timeout=timeout)
            finally:
                if close_client:
                    await client.aclose()
        except (httpx.TransportError, httpx.TimeoutException):
            # 无法确认有效性时按不可用处理，停止后续模型/工具调用。
            return LeaseSnapshot(False, False, "LEASE_CHECK_UNAVAILABLE")

        if response.status_code == 404:
            return LeaseSnapshot(True, False, "LEASE_INVALID", run_id=run_id)
        if response.status_code != 200:
            return LeaseSnapshot(False, False, "LEASE_CHECK_UNAVAILABLE")
        try:
            payload = response.json()
            active = bool(payload["active"])
        except (ValueError, KeyError, TypeError):
            return LeaseSnapshot(False, False, "LEASE_CHECK_UNAVAILABLE")
        attempt_no = payload.get("attempt_no")
        return LeaseSnapshot(
            available=True,
            active=active,
            reason="LEASE_INVALID",
            run_id=payload.get("run_id"),
            turn_id=payload.get("turn_id"),
            conversation_id=payload.get("conversation_id"),
            attempt_no=attempt_no if isinstance(attempt_no, int) else None,
        )

    async def is_cancelled(self, cancellation_ref: str) -> bool:
        run_id = (
            cancellation_ref[4:]
            if cancellation_ref.startswith("run:")
            else cancellation_ref
        )
        snapshot = await self.get_lease(run_id)
        if not snapshot.available:
            self.reason = "LEASE_CHECK_UNAVAILABLE"
            return True
        self.reason = "LEASE_INVALID"
        return not snapshot.active
