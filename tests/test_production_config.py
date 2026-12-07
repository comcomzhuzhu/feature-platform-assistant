"""生产配置模板与启动 fail-closed 校验。"""

from pathlib import Path

import pytest

from ai_service.settings import AIServiceSettings
from ai_service.settings import validate_production_settings as validate_ai_settings
from feature_assistant.common.settings import (
    get_settings,
    validate_production_settings,
)

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_ENV = ROOT / ".env.production.example"


def _parse_env_file(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        assert "=" in line, f"第 {line_no} 行不是 KEY=VALUE：{line}"
        key, _, value = line.partition("=")
        key = key.strip()
        assert key, f"第 {line_no} 行缺少键名"
        assert key not in entries, f"重复配置键：{key}"
        entries[key] = value.strip()
    return entries


def test_production_template_has_single_valid_section() -> None:
    entries = _parse_env_file(PRODUCTION_ENV)
    assert "实际配置" not in PRODUCTION_ENV.read_text(encoding="utf-8")
    assert entries["APP_ENV"] == "production"
    assert entries["AUTH_MODE"] == "jwt"
    assert entries["JWT_ISSUE_ENABLED"].lower() == "false"
    assert entries["LOG_LEVEL"] == "INFO"

    required = {
        "APP_ENV",
        "AUTH_MODE",
        "JWT_SECRET",
        "JWT_ISSUE_ENABLED",
        "INTERNAL_SERVICE_TOKEN",
        "DATABASE_URL",
        "SESSION_SERVICE_URL",
        "AI_SERVICE_URL",
        "AGENT_DEFAULT_PERMISSION_CODES",
        "AGENT_ALLOWED_SOURCE_TYPES",
        "AGENT_FEATURE_DOMAINS",
        "AGENT_RESOURCE_IDS",
        "HANDOFF_OUTBOX_MAX_ATTEMPTS",
    }
    assert required <= set(entries)


def _prod_settings(**overrides):
    payload = {
        "app_env": "production",
        "internal_service_token": "real-internal-token-32-bytes-value",
        "database_url": "postgresql+asyncpg://u:strong-password@db:5432/fa",
        "auth_mode": "jwt",
        "jwt_secret": "real-jwt-secret-0123456789abcdef",
        "jwt_issue_enabled": False,
    }
    payload.update(overrides)
    return get_settings().model_copy(update=payload)


def test_production_settings_accept_real_values() -> None:
    validate_production_settings(_prod_settings())


@pytest.mark.parametrize("token", ["", "CHANGE_ME_INTERNAL_SERVICE_TOKEN"])
def test_production_rejects_empty_or_placeholder_internal_token(token: str) -> None:
    with pytest.raises(RuntimeError, match="INTERNAL_SERVICE_TOKEN"):
        validate_production_settings(_prod_settings(internal_service_token=token))


@pytest.mark.parametrize("secret", ["", "CHANGE_ME_JWT_SECRET"])
def test_production_rejects_empty_or_placeholder_jwt_secret(secret: str) -> None:
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        validate_production_settings(_prod_settings(jwt_secret=secret))


def test_production_rejects_jwt_issue_enabled() -> None:
    with pytest.raises(RuntimeError, match="JWT_ISSUE_ENABLED"):
        validate_production_settings(_prod_settings(jwt_issue_enabled=True))


def test_production_rejects_placeholder_database_url() -> None:
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        validate_production_settings(
            _prod_settings(
                database_url=(
                    "postgresql+asyncpg://u:CHANGE_ME_STRONG_PASSWORD@db:5432/fa"
                )
            )
        )


def test_dev_environment_keeps_placeholders_usable() -> None:
    validate_production_settings(
        _prod_settings(app_env="dev", internal_service_token="", jwt_secret="")
    )


def test_ai_rag_and_model_fail_closed_configuration() -> None:
    with pytest.raises(RuntimeError, match="RAG_BASE_URL"):
        validate_ai_settings(AIServiceSettings(agent_search_knowledge_enabled=True))
    with pytest.raises(RuntimeError, match="MODEL_API_KEY"):
        validate_ai_settings(
            AIServiceSettings(model_provider="openai_compatible", model_api_key="")
        )
    with pytest.raises(RuntimeError, match="RAG_RETRIEVAL_TOKEN"):
        validate_ai_settings(
            AIServiceSettings(
                app_env="production",
                internal_service_token="real-internal-token-32-bytes-value",
                agent_search_knowledge_enabled=True,
                rag_base_url="http://rag:8009",
                rag_retrieval_token="CHANGE_ME_RAG_RETRIEVAL_TOKEN",
            )
        )


def test_ai_service_production_rejects_placeholder_token() -> None:
    validate_ai_settings(
        AIServiceSettings(
            app_env="production",
            internal_service_token="real-internal-token-32-bytes-value",
        )
    )
    with pytest.raises(RuntimeError, match="INTERNAL_SERVICE_TOKEN"):
        validate_ai_settings(
            AIServiceSettings(
                app_env="production",
                internal_service_token="CHANGE_ME_INTERNAL_SERVICE_TOKEN",
            )
        )
