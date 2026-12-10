"""AI-Service 独立配置；不包含 Session Service 的数据库配置。"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class AIServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    ai_service_host: str = "0.0.0.0"
    ai_service_port: int = 8100
    internal_service_token: str = ""
    session_service_url: str = "http://app:8000"
    session_event_timeout_seconds: float = 10.0
    session_lease_timeout_seconds: float = 3.0
    ai_service_request_timeout_seconds: float = 30.0
    ai_service_connect_timeout_seconds: float = 3.0

    # Agent Runtime 预算与工具开关（与 Session 侧 .env 同名变量共享）。
    agent_run_budget_seconds: float = 24.0
    agent_max_model_calls: int = 2
    agent_max_tool_calls: int = 4
    agent_max_repairs: int = 1
    agent_search_knowledge_enabled: bool = False

    # 特征知识 RAG：默认无地址且工具关闭，不发起网络请求。
    rag_base_url: str | None = None
    rag_retrieval_token: str = ""
    rag_retrieval_timeout_seconds: float = 5.0
    rag_retrieval_connect_timeout_seconds: float = 3.0
    rag_max_response_bytes: int = 2_000_000
    rag_trust_env_proxy: bool = False
    # 与 knowledge_base 保持一致：仅这些两段限定名左段按库/表前缀处理。
    feature_qualifier_prefixes: str = ""

    # 权威特征目录（伪接口）：默认无地址且工具关闭，不发起网络请求。
    agent_query_feature_enabled: bool = False
    catalog_base_url: str | None = None
    catalog_read_token: str = ""
    catalog_timeout_seconds: float = 3.0
    catalog_connect_timeout_seconds: float = 1.0
    catalog_max_request_bytes: int = 16_384
    catalog_max_response_bytes: int = 1_048_576
    catalog_trust_env_proxy: bool = False

    @property
    def feature_qualifier_prefix_set(self) -> set[str]:
        return {
            item.strip().lower()
            for item in self.feature_qualifier_prefixes.split(",")
            if item.strip()
        }

    # 唯一结构化生成链路：OpenAI 兼容 Chat Completions。
    model_base_url: str = "https://api.openai.com/v1"
    model_api_key: str = ""
    model_name: str = "gpt-4o-mini"
    ai_model_timeout_seconds: float = 12.0
    ai_model_max_response_bytes: int = 200_000
    ai_model_json_mode_enabled: bool = False
    ai_model_trust_env_proxy: bool = False

    # LLM 理解 shadow：默认关闭；只记录，不参与路由。独立超时/token，不占 Agent 预算。
    agent_understand_shadow_enabled: bool = False
    # LLM 理解接线：默认关闭；开启后规则快路径优先，其余走 LLM 结构化理解，失败回退规则。
    agent_understand_routing_enabled: bool = False
    agent_understand_timeout_seconds: float = 3.0
    agent_understand_max_tokens: int = 512

    # 回答生成（结构化 claims）：独立超时/token，不与理解层共享预算。
    agent_generation_timeout_seconds: float = 12.0
    agent_generation_max_tokens: int = 1024


@lru_cache
def get_ai_settings() -> AIServiceSettings:
    return AIServiceSettings()


def _is_missing_or_placeholder(value: str | None) -> bool:
    if value is None or not value.strip():
        return True
    return "CHANGE_ME" in value.upper()


def validate_production_settings(settings: AIServiceSettings) -> None:
    """启动 fail-closed：真实 RAG/模型的必要配置不能静默退回占位实现。"""
    search_enabled = getattr(settings, "agent_search_knowledge_enabled", False)
    if search_enabled and not getattr(settings, "rag_base_url", None):
        raise RuntimeError("AGENT_SEARCH_KNOWLEDGE_ENABLED=true 时必须配置 RAG_BASE_URL")
    catalog_enabled = getattr(settings, "agent_query_feature_enabled", False)
    if catalog_enabled and not getattr(settings, "catalog_base_url", None):
        raise RuntimeError("AGENT_QUERY_FEATURE_ENABLED=true 时必须配置 CATALOG_BASE_URL")
    if _is_missing_or_placeholder(settings.model_api_key):
        raise RuntimeError("必须配置真实的 MODEL_API_KEY，不再提供 placeholder 生成兜底")
    if _is_missing_or_placeholder(settings.model_base_url):
        raise RuntimeError("必须配置 MODEL_BASE_URL")
    if _is_missing_or_placeholder(settings.model_name):
        raise RuntimeError("必须配置 MODEL_NAME")
    if settings.app_env != "production":
        return
    if _is_missing_or_placeholder(settings.internal_service_token):
        raise RuntimeError(
            "生产环境必须配置真实的 INTERNAL_SERVICE_TOKEN"
            "（不能为空或 CHANGE_ME 占位值）"
        )
    if search_enabled and _is_missing_or_placeholder(
        getattr(settings, "rag_retrieval_token", None)
    ):
        raise RuntimeError(
            "生产启用知识检索时必须配置真实的 RAG_RETRIEVAL_TOKEN"
            "（不能为空或 CHANGE_ME 占位值）"
        )
    if catalog_enabled and _is_missing_or_placeholder(
        getattr(settings, "catalog_read_token", None)
    ):
        raise RuntimeError(
            "生产启用权威目录时必须配置真实的 CATALOG_READ_TOKEN"
            "（不能为空或 CHANGE_ME 占位值）"
        )
