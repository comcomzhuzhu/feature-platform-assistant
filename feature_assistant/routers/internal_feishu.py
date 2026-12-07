"""内部服务回调：特征平台机器人建群后绑定工单群。

鉴权走服务间 HMAC 签名，不使用用户身份头：

    X-Service-Name / X-Service-Timestamp / X-Service-Nonce / X-Service-Signature
    signature = hex(HMAC-SHA256(secret, timestamp + "\\n" + nonce + "\\n" + raw_body))

时间戳偏差超过上限拒绝；nonce 在有效期内重复拒绝（进程内缓存，单实例约束）。
"""

import hashlib
import hmac
import json
import logging
import time

from fastapi import APIRouter, Request, status
from pydantic import ValidationError

from feature_assistant.common.errors import AppError
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.dependencies import SessionDep
from feature_assistant.models.enums import TicketBindSource, TicketBindStatus
from feature_assistant.schemas import TicketGroupBindRequest, TicketGroupBindResponse
from feature_assistant.services.ticket_group_service import TicketGroupService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/internal/feishu", tags=["internal"])

# nonce -> 过期时间（Unix 秒）；进程内单实例缓存。
_NONCE_EXPIRY: dict[str, float] = {}


def _consume_nonce(key: str, *, ttl: int, now: float) -> bool:
    """登记 nonce；已存在且未过期时返回 False。顺带清理过期项。"""
    for stale in [item for item, expire in _NONCE_EXPIRY.items() if expire <= now]:
        _NONCE_EXPIRY.pop(stale, None)
    if _NONCE_EXPIRY.get(key, 0) > now:
        return False
    _NONCE_EXPIRY[key] = now + ttl
    return True


def _verify_signature(
    request: Request, raw_body: bytes, settings: Settings
) -> str:
    secret = settings.feishu_platform_callback_secret
    if not secret:
        raise AppError("工单群回调未配置服务间密钥", status_code=401)

    service_name = request.headers.get("X-Service-Name")
    timestamp = request.headers.get("X-Service-Timestamp")
    nonce = request.headers.get("X-Service-Nonce")
    signature = request.headers.get("X-Service-Signature")
    if not service_name or not timestamp or not nonce or not signature:
        raise AppError("缺少服务鉴权头", status_code=401)

    try:
        ts = int(timestamp)
    except ValueError as exc:
        raise AppError("服务时间戳非法", status_code=401) from exc
    now = time.time()
    if abs(now - ts) > settings.feishu_platform_callback_max_skew_seconds:
        raise AppError("服务时间戳超出允许偏差", status_code=401)

    expected = hmac.new(
        secret.encode("utf-8"),
        timestamp.encode("utf-8") + b"\n" + nonce.encode("utf-8") + b"\n" + raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise AppError("服务间签名校验失败", status_code=401)

    if not _consume_nonce(
        f"{service_name}:{nonce}",
        ttl=settings.feishu_platform_callback_nonce_ttl_seconds,
        now=now,
    ):
        raise AppError("重复的 nonce", status_code=401)
    return service_name


@router.post(
    "/ticket-groups/bind",
    response_model=TicketGroupBindResponse,
    status_code=status.HTTP_200_OK,
    description="特征平台机器人建群回调：按 chat_id 绑定工单、会话与 owner",
)
async def bind_ticket_group_endpoint(
    request: Request,
    session: SessionDep,
) -> TicketGroupBindResponse:
    settings = get_settings()
    raw_body = await request.body()
    service_name = _verify_signature(request, raw_body, settings)

    try:
        payload = TicketGroupBindRequest.model_validate(json.loads(raw_body))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise AppError("回调参数不合法", status_code=400) from exc

    ticket = await TicketGroupService(session, settings).bind_ticket_group(
        payload.chat_id,
        payload.initiator_open_id,
        requester_union_id=payload.initiator_union_id,
        requester_name=payload.requester_name,
        oncall_union_ids=payload.oncall_union_ids,
        group_created_at=payload.group_created_at,
        source=TicketBindSource.CALLBACK,
        group_name=payload.group_name,
    )
    await session.commit()
    logger.info(
        "工单群绑定回调：service=%s chat_id=%s ticket=%s conversation=%s",
        service_name,
        payload.chat_id,
        ticket.id,
        ticket.conversation_id,
    )
    if ticket.bind_status != TicketBindStatus.BOUND.value or not ticket.conversation_id:
        raise AppError("工单群绑定未完成", status_code=500)
    return TicketGroupBindResponse(
        ticket_id=ticket.id,
        conversation_id=ticket.conversation_id,
        bind_status=ticket.bind_status,
        owner_user_id=ticket.owner_user_id or payload.initiator_open_id,
        requester_union_id=ticket.requester_union_id or payload.initiator_union_id,
    )
