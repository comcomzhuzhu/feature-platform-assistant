"""JWT 身份：签发、解码与鉴权失败分支。"""

from datetime import timedelta

import jwt
from httpx import AsyncClient

from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow


def _enable_jwt(monkeypatch, *, issue_enabled: bool = True) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_mode", "jwt")
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret-0123456789abcdef")
    monkeypatch.setattr(settings, "jwt_issue_enabled", issue_enabled)


async def test_jwt_token_identifies_user_and_ignores_header_spoof(
    client: AsyncClient, monkeypatch
) -> None:
    _enable_jwt(monkeypatch)
    issued = await client.post(
        "/api/v1/auth/token", json={"user_id": "jwt-user"}
    )
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == get_settings().jwt_expire_seconds

    headers = {
        "Authorization": f"Bearer {body['access_token']}",
        # JWT 模式下不得回退到可伪造的请求头身份。
        "X-User-Id": "spoof-user",
    }
    asked = await client.post(
        "/api/v1/chat/messages",
        json={"question": "user_gender 的定义？"},
        headers=headers,
    )
    assert asked.status_code == 202, asked.text

    conversations = await client.get("/api/v1/chat/conversations", headers=headers)
    assert conversations.status_code == 200
    assert {item["owner_user_id"] for item in conversations.json()} == {"jwt-user"}


async def test_jwt_requires_bearer_token(client: AsyncClient, monkeypatch) -> None:
    _enable_jwt(monkeypatch)
    missing = await client.get("/api/v1/chat/conversations")
    assert missing.status_code == 401

    invalid = await client.get(
        "/api/v1/chat/conversations",
        headers={"Authorization": "Bearer not-a-jwt"},
    )
    assert invalid.status_code == 401

    malformed = await client.get(
        "/api/v1/chat/conversations",
        headers={"Authorization": "Token something"},
    )
    assert malformed.status_code == 401


async def test_expired_jwt_is_rejected(client: AsyncClient, monkeypatch) -> None:
    _enable_jwt(monkeypatch)
    settings = get_settings()
    expired = jwt.encode(
        {"sub": "jwt-user", "exp": utcnow() - timedelta(seconds=1)},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    response = await client.get(
        "/api/v1/chat/conversations",
        headers={"Authorization": f"Bearer {expired}"},
    )
    assert response.status_code == 401


async def test_token_issue_can_be_disabled(client: AsyncClient, monkeypatch) -> None:
    _enable_jwt(monkeypatch, issue_enabled=False)
    response = await client.post(
        "/api/v1/auth/token", json={"user_id": "jwt-user"}
    )
    assert response.status_code == 404


async def test_token_issue_requires_jwt_mode(client: AsyncClient) -> None:
    # conftest 默认 AUTH_MODE=dev_header。
    response = await client.post(
        "/api/v1/auth/token", json={"user_id": "jwt-user"}
    )
    assert response.status_code == 404


async def test_jwt_mode_without_secret_returns_503(
    client: AsyncClient, monkeypatch
) -> None:
    _enable_jwt(monkeypatch)
    monkeypatch.setattr(get_settings(), "jwt_secret", "")
    response = await client.post(
        "/api/v1/auth/token", json={"user_id": "jwt-user"}
    )
    assert response.status_code == 503
