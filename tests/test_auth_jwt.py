"""JWT 身份：签发、解码与鉴权失败分支。"""

from datetime import timedelta

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from feature_assistant.app import app_error_handler, lifespan
from feature_assistant.common.errors import AppError
from feature_assistant.common.settings import get_settings
from feature_assistant.dependencies import CurrentUserDep
from feature_assistant.services.auth import encode_user_token
from feature_assistant.common.utils import utcnow


def _enable_jwt(monkeypatch, *, issue_enabled: bool = True) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret-0123456789abcdef")
    monkeypatch.setattr(settings, "jwt_issue_enabled", issue_enabled)


async def test_empty_jwt_secret_is_rejected_at_startup(monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "jwt_secret", "")
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        # 校验位于 init_db 之前；通过即说明启动校验缺失。
        async with lifespan(None):  # type: ignore[arg-type]
            pass


async def test_bearer_only_dependency_without_database(monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret-0123456789abcdef")
    application = FastAPI()
    application.add_exception_handler(AppError, app_error_handler)

    @application.get("/protected")
    async def protected(user: CurrentUserDep) -> dict[str, str]:
        return {"user_id": user.user_id}

    transport = ASGITransport(app=application)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        assert (await http.get("/protected")).status_code == 401
        assert (
            await http.get("/protected", headers={"X-User-Id": "spoof"})
        ).status_code == 401
        assert (
            await http.get(
                "/protected", headers={"Authorization": "Bearer invalid"}
            )
        ).status_code == 401
        token = encode_user_token("jwt-user", settings)
        response = await http.get(
            "/protected",
            headers={
                "Authorization": f"Bearer {token}",
                "X-User-Id": "spoof",
            },
        )
        assert response.status_code == 200
        assert response.json() == {"user_id": "jwt-user"}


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
        # 不得回退到可伪造的请求头身份。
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

    spoofed_header_only = await client.get(
        "/api/v1/chat/conversations",
        headers={"X-User-Id": "spoof-user"},
    )
    assert spoofed_header_only.status_code == 401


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


async def test_token_issue_can_be_enabled(client: AsyncClient, monkeypatch) -> None:
    _enable_jwt(monkeypatch, issue_enabled=True)
    response = await client.post(
        "/api/v1/auth/token", json={"user_id": "jwt-user"}
    )
    assert response.status_code == 200


async def test_jwt_mode_without_secret_returns_503(
    client: AsyncClient, monkeypatch
) -> None:
    _enable_jwt(monkeypatch)
    monkeypatch.setattr(get_settings(), "jwt_secret", "")
    response = await client.post(
        "/api/v1/auth/token", json={"user_id": "jwt-user"}
    )
    assert response.status_code == 503
