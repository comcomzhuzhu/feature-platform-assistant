"""
应用配置。

所有配置项都有默认值，未创建 .env 也能启动；环境变量优先于 .env。
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = BASE_DIR / ".env"


class Settings(BaseSettings):
    app_name: str = "dewu 特征平台助手"
    app_env: Literal["dev", "test", "production"] = "dev"
    # 关键链路日志级别；生产排障可临时改为 DEBUG，恢复 INFO 后重建容器。
    log_level: str = "INFO"
    api_host: str = "127.0.0.1"
    api_port: int = 8000

    # 运行时统一 PostgreSQL；本地与生产都通过 DATABASE_URL 指向实际实例。
    # pytest 会在导入应用前覆盖为临时 SQLite（仅测试使用）。
    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/feature_assistant",
        description="PostgreSQL SQLAlchemy 异步连接串",
    )
    sql_echo: bool = False

    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"],
        description="允许跨域的前端来源，不能与 allow_credentials=True 一起使用通配符 *",
    )

    # 本地开发身份来源；生产替换为 SSO / JWT 校验，见 services/auth.py。
    auth_mode: Literal["dev_header", "disabled", "jwt"] = "dev_header"
    dev_user_id: str = "dev-user"
    # JWT（HS256）身份令牌：本地联调可开启签发，生产应由 SSO 签发。
    jwt_secret: str = ""
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_expire_seconds: int = 3600
    jwt_issue_enabled: bool = False

    worker_enabled: bool = True
    worker_poll_interval_seconds: float = 1.0
    run_lease_seconds: int = 60
    max_attempts: int = 3
    retry_delay_seconds: int = 2
    # 群聊静默合并窗口：窗口内同一线程的碎片消息合并为一轮；<=0 时立即提交。
    group_collect_seconds: int = 30

    # Agent Runtime：默认关闭，模型结构化输出门禁与真实 RAG 就绪后再开启。
    # 服务间鉴权：AI-Service 与 Session Service 共用同一 Bearer token。
    internal_service_token: str = ""
    # 特征候选按钮/ Web 选择的短时 HMAC token；复用 internal token 派生独立用途密钥。
    feature_selection_ttl_seconds: int = 600
    ai_service_url: str = "http://ai-service:8100"
    ai_service_connect_timeout_seconds: float = 3.0
    ai_service_request_timeout_seconds: float = 30.0
    # HANDOFF 自动副作用默认关闭：只保存建议，不创建工单/outbox。
    agent_handoff_enabled: bool = False
    agent_run_budget_seconds: float = 20.0
    agent_max_model_calls: int = 2
    agent_max_tool_calls: int = 4
    agent_max_repairs: int = 1
    # search_knowledge 工具在真实 RAG 接入前保持 disabled。
    agent_search_knowledge_enabled: bool = False
    # MVP 内部员工默认具备知识读取权限；接入 SSO/ACL 后由真实权限覆盖。
    agent_default_permission_codes: list[str] = ["knowledge:read"]
    # 传入 AI-Service 的来源范围；空列表表示不限制。
    agent_allowed_source_types: list[str] = [
        "FEISHU_DOC",
        "TICKET",
        "CODE",
        "SQL",
        "MANUAL",
    ]
    # 业务域/资源范围；空列表表示不限制，非空时检索侧 fail closed。
    agent_feature_domains: list[str] = []
    agent_resource_ids: list[str] = []
    handoff_outbox_max_attempts: int = 5
    handoff_outbox_lease_seconds: int = 60

    @property
    def effective_run_lease_seconds(self) -> int:
        """执行租约必须长于单次模型调用，避免正常生成期间被误判过期并重复执行。"""
        return max(self.run_lease_seconds, int(self.model_timeout_seconds) + 30)

    # 出站消息投递重试
    max_delivery_attempts: int = 3
    delivery_retry_delay_seconds: int = 5

    # 会话超时：T1 提醒 -> T2 关闭确认 -> 宽限期后假定解决。
    conversation_reminder_minutes: int = 180
    conversation_auto_close_hours: int = 24
    conversation_close_grace_minutes: int = 120

    @property
    def effective_conversation_reminder_minutes(self) -> int:
        """首次提醒不得早于回答后 2 小时，默认 3 小时。"""
        return max(120, self.conversation_reminder_minutes)

    # 满意度：解决后发起，超过有效期拒绝提交。
    csat_enabled: bool = True
    csat_max_age_days: int = 7

    # 网页转人工通知群；未配置时只建工单，不发群通知卡片。
    # 群聊转人工不受此配置影响，直接在当前群提示用户。
    feishu_handoff_chat_id: str | None = None

    # 工单群：特征平台机器人建群后回调本服务的服务间签名密钥。
    feishu_platform_callback_secret: str | None = None
    feishu_platform_callback_max_skew_seconds: int = 300
    feishu_platform_callback_nonce_ttl_seconds: int = 600
    # 网页建群名称前缀（P2 使用）；本阶段只登记配置。
    feishu_ticket_group_name_prefix: str = "工单-"
    # 工单群空闲「是否解决」单卡：每工单一次，点击才关单。
    ticket_group_reminder_enabled: bool = True
    # 工单群满意度总开关；本阶段关闭，关单不发起评分卡。
    ticket_group_csat_enabled: bool = False

    # 飞书应用（未配置时事件接口仍可接收，但无法主动回复）
    feishu_app_id: str | None = None
    feishu_app_secret: str | None = None
    feishu_verification_token: str | None = None
    # HTTP 回调加密事件：配置后校验签名并解密；长连接模式不需要。
    feishu_encrypt_key: str | None = None
    feishu_bot_open_id: str | None = None
    feishu_api_base: str = "https://open.feishu.cn/open-apis"
    # 收到消息后加一个表情回执，让用户知道机器人已收到（失败静默）。
    feishu_receipt_reaction_enabled: bool = True
    # 事件接收方式：false=HTTP 回调（需公网 Request URL）；true=长连接（WebSocket，
    # 应用主动外连飞书网关，无需公网入口）。两种方式共用同一套事件处理逻辑。
    feishu_long_connection_enabled: bool = False

    # 模型 provider：placeholder 或 openai_compatible
    model_provider: Literal["placeholder", "openai_compatible"] = "placeholder"
    model_base_url: str = "https://api.openai.com/v1"
    model_api_key: str | None = None
    model_name: str = "gpt-4o-mini"
    model_timeout_seconds: float = 60.0
    retrieval_provider: Literal["placeholder"] = "placeholder"

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


def _is_missing_or_placeholder(value: str | None) -> bool:
    """空值或生产模板占位值（至少 CHANGE_ME_*）视为未配置。"""
    if value is None or not value.strip():
        return True
    return "CHANGE_ME" in value.upper()


def validate_production_settings(settings: Settings) -> None:
    """生产启动 fail-closed 校验；非生产环境直接返回。

    Raises:
        RuntimeError: 必填密钥为空/占位，或生产误开 JWT 签发。
    """
    if settings.app_env != "production":
        return
    if _is_missing_or_placeholder(settings.internal_service_token):
        raise RuntimeError(
            "生产环境必须配置真实的 INTERNAL_SERVICE_TOKEN（不能为空或 CHANGE_ME 占位值）"
        )
    if settings.auth_mode == "jwt":
        if _is_missing_or_placeholder(settings.jwt_secret):
            raise RuntimeError(
                "生产环境 AUTH_MODE=jwt 必须配置真实的 JWT_SECRET"
                "（不能为空或 CHANGE_ME 占位值）"
            )
        if settings.jwt_issue_enabled:
            raise RuntimeError(
                "生产环境必须设置 JWT_ISSUE_ENABLED=false，禁止匿名签发身份令牌"
            )
    if _is_missing_or_placeholder(settings.database_url):
        raise RuntimeError(
            "生产环境 DATABASE_URL 不能为空或包含 CHANGE_ME 占位值"
        )
