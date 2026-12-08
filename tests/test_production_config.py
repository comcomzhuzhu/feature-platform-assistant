"""生产配置模板、启动 fail-closed 校验与部署资产一致性。"""

import importlib.util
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
    assert "AUTH_MODE" not in entries
    assert "DEV_USER_ID" not in entries
    assert entries["JWT_ISSUE_ENABLED"].lower() == "false"
    assert entries["LOG_LEVEL"] == "INFO"

    required = {
        "APP_ENV",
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
        "MODEL_BASE_URL",
        "MODEL_API_KEY",
        "MODEL_NAME",
    }
    assert required <= set(entries)


def _prod_settings(**overrides):
    payload = {
        "app_env": "production",
        "internal_service_token": "real-internal-token-32-bytes-value",
        "database_url": "postgresql+asyncpg://u:strong-password@db:5432/fa",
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


def test_dev_environment_allows_empty_internal_token_but_jwt_still_required_at_startup() -> None:
    validate_production_settings(
        _prod_settings(app_env="dev", internal_service_token="", jwt_secret="")
    )
    # 非生产的空 JWT 由 lifespan 的统一启动校验拒绝，不能访问受保护接口。


def test_ai_rag_and_model_fail_closed_configuration() -> None:
    with pytest.raises(RuntimeError, match="RAG_BASE_URL"):
        validate_ai_settings(AIServiceSettings(agent_search_knowledge_enabled=True))
    with pytest.raises(RuntimeError, match="MODEL_API_KEY"):
        validate_ai_settings(
            AIServiceSettings(model_api_key="")
        )
    with pytest.raises(RuntimeError, match="RAG_RETRIEVAL_TOKEN"):
        validate_ai_settings(
            AIServiceSettings(
                app_env="production",
                internal_service_token="real-internal-token-32-bytes-value",
                agent_search_knowledge_enabled=True,
                rag_base_url="http://rag:8009",
                rag_retrieval_token="CHANGE_ME_RAG_RETRIEVAL_TOKEN",
                model_api_key="test-model-key",
            )
        )


def test_all_env_templates_have_only_jwt_and_required_model_settings() -> None:
    for relative in (".env.example", "deploy/.env.full.example"):
        entries = _parse_env_file(ROOT / relative)
        assert "AUTH_MODE" not in entries, relative
        assert "DEV_USER_ID" not in entries, relative
        assert "MODEL_PROVIDER" not in entries, relative
        assert "RETRIEVAL_PROVIDER" not in entries, relative
        assert entries["JWT_SECRET"], relative
        assert entries["MODEL_BASE_URL"], relative
        assert entries["MODEL_NAME"], relative


def test_verify_scripts_use_bearer_jwt_and_never_user_id_header() -> None:
    for relative in ("verify.sh", "deploy/verify.sh"):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert "VERIFY_BEARER_TOKEN" in text, relative
        assert "VERIFY_TOKEN_FILE" in text, relative
        assert 'Authorization: Bearer $VERIFY_BEARER_TOKEN' in text, relative
        assert "X-User-Id" not in text, relative


def test_deploy_zip_manifest_contains_observability_ci_and_no_real_env() -> None:
    spec = importlib.util.spec_from_file_location(
        "build_deploy_zip", ROOT / "deploy" / "build_deploy_zip.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert "docker-compose.prometheus.yml" in module.ROOT_FILES
    assert ".github/workflows/ci.yml" in module.ROOT_FILES
    assert ".github/workflows/eval-l1.yml" in module.ROOT_FILES
    assert "prometheus/prometheus.yml" in module.DEPLOY_FILES
    assert "expected/catalog_resolve_responses.json" in module.DATASET_FILES
    assert module._is_real_env_file(ROOT / ".env.production")
    assert module._is_real_env_file(ROOT / "deploy" / ".env.product.txt")
    assert not module._is_real_env_file(ROOT / ".env.production.example")


def test_prometheus_compose_mounts_packaged_config_and_credentials() -> None:
    compose = (ROOT / "docker-compose.prometheus.yml").read_text(encoding="utf-8")
    assert "./deploy/prometheus/prometheus.yml:/etc/prometheus/prometheus.yml:ro" in compose
    assert "127.0.0.1:9090:9090" in compose
    prometheus = (ROOT / "deploy" / "prometheus" / "prometheus.yml").read_text(
        encoding="utf-8"
    )
    assert "credentials_file: /etc/prometheus/credentials/internal_service_token" in prometheus
    assert 'targets: ["app:8000"]' in prometheus
    assert 'targets: ["ai-service:8100"]' in prometheus


def test_deploy_docs_distinguish_restart_from_recreate() -> None:
    text = (ROOT / "deploy" / "DEPLOY.flat.md").read_text(encoding="utf-8")
    assert "docker compose restart app ai-service" in text
    assert "不会重新读取 `env_file`" in text
    assert "up -d --force-recreate app ai-service" in text
    assert "不会编译新代码" in text


def test_ci_covers_python_312_and_313() -> None:
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert 'python-version: ["3.12", "3.13"]' in text
    assert text.count('python-version: ["3.12", "3.13"]') == 3


def test_current_docs_have_no_known_stale_existence_or_provider_guidance() -> None:
    stale_exact = {
        "docs/AI_SERVICE.md": [
            "`EXISTENCE` claim 只能绑定 `CATALOG_RECORD`，不能由 RAG 或用户输入证明",
        ],
        "docs/FEATURES.md": [
            "还需单独开放并验证 EXISTENCE claim/固定答案路径",
        ],
        "docs/DESIGN.md": [
            "| 模型装配 | placeholder 与 openai_compatible（缺 key 报错） |",
            "infrastructure（db / retrieval / model_client）",
        ],
        "docs/HANDOFF.md": [
            "tests/test_model_provider.py",
        ],
    }
    for relative, phrases in stale_exact.items():
        text = (ROOT / relative).read_text(encoding="utf-8")
        for phrase in phrases:
            assert phrase not in text, f"{relative}: {phrase}"


def test_ai_service_production_rejects_placeholder_token() -> None:
    validate_ai_settings(
        AIServiceSettings(
            app_env="production",
            internal_service_token="real-internal-token-32-bytes-value",
            model_api_key="test-model-key",
        )
    )
    with pytest.raises(RuntimeError, match="INTERNAL_SERVICE_TOKEN"):
        validate_ai_settings(
            AIServiceSettings(
                app_env="production",
                internal_service_token="CHANGE_ME_INTERNAL_SERVICE_TOKEN",
                model_api_key="test-model-key",
            )
        )
