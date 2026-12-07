"""JWT 身份令牌签发：仅在 AUTH_MODE=jwt 且 JWT_ISSUE_ENABLED=true 时开放。"""

from fastapi import APIRouter

from feature_assistant.common.errors import AppError
from feature_assistant.common.settings import get_settings
from feature_assistant.schemas import AuthTokenRequest, AuthTokenResponse
from feature_assistant.services.auth import encode_user_token

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/token", response_model=AuthTokenResponse)
async def issue_token(payload: AuthTokenRequest) -> AuthTokenResponse:
    """以 user_id 换取 HS256 JWT，供本地联调或测试使用。"""
    settings = get_settings()
    if settings.auth_mode != "jwt" or not settings.jwt_issue_enabled:
        raise AppError("JWT 签发未启用", status_code=404)
    return AuthTokenResponse(
        access_token=encode_user_token(payload.user_id, settings),
        expires_in=settings.jwt_expire_seconds,
    )
