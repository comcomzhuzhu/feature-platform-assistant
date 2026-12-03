"""飞书开放平台客户端：仅实现回复消息所需的最小能力。

未配置 app_id / app_secret 时不创建该客户端，出站消息保持 PENDING。
"""

import json
import time
from typing import Protocol

import httpx


class ChannelSender(Protocol):
    async def reply_text(self, *, message_id: str, text: str) -> None: ...

    async def reply_card(self, *, message_id: str, card: dict) -> str | None: ...

    async def send_card(self, *, chat_id: str, card: dict) -> str | None: ...


class FeishuClient:
    def __init__(
        self,
        *,
        app_id: str,
        app_secret: str,
        base_url: str = "https://open.feishu.cn/open-apis",
        timeout: float = 10.0,
    ) -> None:
        self._app_id = app_id
        self._app_secret = app_secret
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._token: str | None = None
        self._token_expire_at: float = 0.0

    async def _tenant_token(self) -> str:
        if self._token and time.time() < self._token_expire_at - 60:
            return self._token

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(
                f"{self._base_url}/auth/v3/tenant_access_token/internal",
                json={"app_id": self._app_id, "app_secret": self._app_secret},
            )
        payload = response.json()
        if response.status_code != 200 or payload.get("code") != 0:
            raise RuntimeError(f"获取 tenant_access_token 失败：{payload}")
        self._token = payload["tenant_access_token"]
        self._token_expire_at = time.time() + int(payload.get("expire", 7200))
        return self._token

    async def reply_text(self, *, message_id: str, text: str) -> None:
        await self._reply(
            message_id=message_id,
            msg_type="text",
            content={"text": text},
        )

    async def reply_card(self, *, message_id: str, card: dict) -> str | None:
        payload = await self._reply(
            message_id=message_id,
            msg_type="interactive",
            content=card,
        )
        return ((payload.get("data") or {}).get("message_id")) or None

    async def send_card(self, *, chat_id: str, card: dict) -> str | None:
        token = await self._tenant_token()
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(
                f"{self._base_url}/im/v1/messages",
                params={"receive_id_type": "chat_id"},
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "receive_id": chat_id,
                    "msg_type": "interactive",
                    "content": json.dumps(card, ensure_ascii=False),
                },
            )
        payload = response.json()
        if response.status_code != 200 or payload.get("code") != 0:
            raise RuntimeError(f"飞书发送卡片失败：{payload}")
        return ((payload.get("data") or {}).get("message_id")) or None

    async def add_reaction(self, *, message_id: str, emoji_type: str = "Typing") -> None:
        """给消息加表情回复，作为“已收到”回执；失败由调用方静默处理。"""
        token = await self._tenant_token()
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(
                f"{self._base_url}/im/v1/messages/{message_id}/reactions",
                headers={"Authorization": f"Bearer {token}"},
                json={"reaction_type": {"emoji_type": emoji_type}},
            )
        payload = response.json()
        if response.status_code != 200 or payload.get("code") != 0:
            raise RuntimeError(f"飞书添加表情回复失败：{payload}")

    async def get_user_name(self, *, open_id: str) -> str | None:
        """查通讯录姓名；未授权或失败返回 None，调用方回退 open_id。"""
        token = await self._tenant_token()
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(
                f"{self._base_url}/contact/v3/users/{open_id}",
                params={"user_id_type": "open_id"},
                headers={"Authorization": f"Bearer {token}"},
            )
        if response.status_code != 200:
            return None
        payload = response.json()
        if payload.get("code") != 0:
            return None
        user = (payload.get("data") or {}).get("user") or {}
        name = user.get("name")
        return str(name) if name else None

    async def _reply(self, *, message_id: str, msg_type: str, content: dict) -> dict:
        token = await self._tenant_token()
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(
                f"{self._base_url}/im/v1/messages/{message_id}/reply",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "msg_type": msg_type,
                    "content": json.dumps(content, ensure_ascii=False),
                },
            )
        payload = response.json()
        if response.status_code != 200 or payload.get("code") != 0:
            raise RuntimeError(f"飞书回复失败：{payload}")
        return payload
