"""身份解析：dev_header 本地身份与 JWT（HS256）身份令牌。

- dev_header：读取 X-User-Id 请求头，缺省使用 DEV_USER_ID；
- disabled：固定使用 DEV_USER_ID；
- jwt：从 ``Authorization: Bearer <token>`` 解码 ``sub`` 作为 user_id。

JWT 只解决身份识别，不做角色/资源限制；角色映射与 ACL 仍待 SSO 接入。
"""

from __future__ import annotations

from datetime import timedelta

import jwt

from feature_assistant.common.errors import AppError
from feature_assistant.common.settings import Settings
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas import CurrentUser


def resolve_current_user(
    *,
    x_user_id: str | None,
    default_user_id: str,
) -> CurrentUser:
    user_id = (x_user_id or default_user_id).strip()
    if not user_id:
        raise AppError("缺少用户身份", status_code=401)
    return CurrentUser(user_id=user_id)


def resolve_bearer_token(authorization: str | None) -> str:
    """从 Authorization 头提取 Bearer token。"""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AppError("缺少 Bearer 身份令牌", status_code=401)
    return token.strip()


def encode_user_token(user_id: str, settings: Settings) -> str:
    """签发 HS256 JWT；只承载用户标识与过期时间。"""
    if not settings.jwt_secret:
        raise AppError("服务未配置 JWT_SECRET", status_code=503)
    now = utcnow()
    payload = {
        "sub": user_id,
        "iat": now,
        "exp": now + timedelta(seconds=settings.jwt_expire_seconds),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_user_token(token: str, settings: Settings) -> CurrentUser:
    """校验签名/过期时间并返回用户身份；失败统一 401。"""
    if not settings.jwt_secret:
        raise AppError("服务未配置 JWT_SECRET", status_code=503)
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise AppError("身份令牌无效或已过期", status_code=401) from exc
    user_id = str(payload.get("sub") or "").strip()
    if not user_id:
        raise AppError("身份令牌缺少用户标识", status_code=401)
    return CurrentUser(user_id=user_id)
