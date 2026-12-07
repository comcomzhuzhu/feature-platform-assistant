"""渠道事件入口：飞书事件回调与 URL 校验。

支持两种 body：
- 明文事件（Encrypt Key 未配置）；
- 加密事件：校验 ``X-Lark-Signature`` 后用 AES-256-CBC 解密（需配置 ``FEISHU_ENCRYPT_KEY``）。
长连接模式不经过本接口。
"""

import base64
import hashlib
import hmac
import json
import logging
import time

from Crypto.Cipher import AES
from fastapi import APIRouter, Request

from feature_assistant.channels.feishu.cards import card_action_response
from feature_assistant.channels.feishu.events import process_feishu_event
from feature_assistant.common import metrics
from feature_assistant.common.errors import AppError
from feature_assistant.common.settings import get_settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/channels", tags=["channels"])

_HEADER_TIMESTAMP = "X-Lark-Request-Timestamp"
_HEADER_NONCE = "X-Lark-Request-Nonce"
_HEADER_SIGNATURE = "X-Lark-Signature"


def _verify_signature(request: Request, raw_body: bytes, encrypt_key: str) -> None:
    """校验飞书事件签名：sha256(timestamp + nonce + encrypt_key + body)。"""
    timestamp = request.headers.get(_HEADER_TIMESTAMP)
    nonce = request.headers.get(_HEADER_NONCE)
    signature = request.headers.get(_HEADER_SIGNATURE)
    if not timestamp or not nonce or not signature:
        raise AppError("缺少飞书签名头", status_code=401)
    expected = hashlib.sha256(
        (timestamp + nonce + encrypt_key).encode("utf-8") + raw_body
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise AppError("飞书事件签名校验失败", status_code=401)


def _decrypt_payload(encrypt_key: str, encrypted: str) -> dict:
    """按飞书规则解密：key=sha256(encrypt_key)，IV 为密文前 16 字节，PKCS7。"""
    key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
    raw = base64.b64decode(encrypted)
    if len(raw) <= 16:
        raise ValueError("密文长度非法")
    cipher = AES.new(key, AES.MODE_CBC, raw[:16])
    padded = cipher.decrypt(raw[16:])
    pad = padded[-1]
    if pad < 1 or pad > 16:
        raise ValueError("PKCS7 padding 非法")
    payload = json.loads(padded[:-pad].decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("解密结果不是 JSON 对象")
    return payload


@router.post(
    "/feishu/events",
    description="飞书事件回调：先落库再 ACK；处理失败返回 5xx 由飞书重试",
)
async def feishu_events(request: Request) -> dict:
    started = time.perf_counter()
    try:
        settings = get_settings()
        raw_body = await request.body()
        try:
            payload = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise AppError("飞书事件 body 不是合法 JSON", status_code=400) from exc
        if not isinstance(payload, dict):
            raise AppError("飞书事件 body 必须是 JSON 对象", status_code=400)

        if payload.get("encrypt"):
            if not settings.feishu_encrypt_key:
                raise AppError(
                    "收到加密事件但未配置 FEISHU_ENCRYPT_KEY", status_code=400
                )
            _verify_signature(request, raw_body, settings.feishu_encrypt_key)
            try:
                payload = _decrypt_payload(
                    settings.feishu_encrypt_key, str(payload["encrypt"])
                )
            except Exception as exc:  # noqa: BLE001
                raise AppError("飞书事件解密失败", status_code=400) from exc

        if "challenge" in payload:
            return {"challenge": payload["challenge"]}

        header = payload.get("header") or {}
        token = header.get("token") or payload.get("token")
        if (
            settings.feishu_verification_token
            and token != settings.feishu_verification_token
        ):
            raise AppError("飞书事件校验失败", status_code=401)

        # 同步处理到落库为止：持久化失败时返回非 2xx，让飞书按自己的策略重试；
        # 重复投递由 (conversation_id, external_message_id) 唯一约束保证幂等。
        try:
            result = await process_feishu_event(payload, settings)
        except Exception as exc:
            metrics.incr("events_failed", channel="feishu")
            logger.exception("飞书事件落库失败，返回 500 等待重试")
            raise AppError("飞书事件处理失败，请重试", status_code=500) from exc
        return card_action_response(result) if result is not None else {"code": 0}
    finally:
        metrics.observe(
            "feishu_ack_seconds", time.perf_counter() - started, channel="feishu"
        )
