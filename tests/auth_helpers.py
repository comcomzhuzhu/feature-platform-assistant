"""测试用 Bearer JWT 构造；不提供任何应用层身份后门。"""

import os

TEST_JWT_SECRET = "test-jwt-secret-with-at-least-32-characters"
os.environ.setdefault("JWT_SECRET", TEST_JWT_SECRET)

from feature_assistant.common.settings import get_settings  # noqa: E402
from feature_assistant.services.auth import encode_user_token  # noqa: E402


def auth_headers(user_id: str) -> dict[str, str]:
    """为指定测试用户签发短期 JWT，并返回请求头。"""
    settings = get_settings()
    if not settings.jwt_secret:
        # 独立 --noconftest 模块可能已先构造空配置；仅修改当前测试进程的配置对象。
        settings.jwt_secret = TEST_JWT_SECRET
    token = encode_user_token(user_id, settings)
    return {"Authorization": f"Bearer {token}"}
