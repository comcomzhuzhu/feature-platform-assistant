"""Request 契约：AI-Service 单次 attempt 的输入快照。

设计依据：``docs/agent-runtime-selection.md`` §2 / §6。

- ``principal`` 是策略层解析知识范围的唯一身份依据；范围为空时 fail-closed；
- ``question`` 是原始输入，任何 ``resolved_query`` 都不得覆盖它；
- ``history`` 只用于指代消解，不进入检索 query；
- ``feature_selection`` 是 Session 已验签的候选回调，不在这里重新验签。
"""

import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, field_validator

from ai_service.contracts.common import ContractModel, normalize_naive_utc
from ai_service.contracts.evidence import SourceType

BoundedId = Annotated[str, Field(min_length=1, max_length=128)]
BoundedResourceId = Annotated[str, Field(min_length=1, max_length=255)]

# channel_context 只用于服务端门控，禁止携带密钥/凭据。
_SENSITIVE_CONTEXT = re.compile(
    r"(?i)(bearer\s+\S+|sk-[A-Za-z0-9]{8,}|"
    r"(?:api[_-]?key|password|secret|token)\s*[:=])"
)


class ChannelType(StrEnum):
    """渠道枚举；用于确定性前置门控，不由模型决定。"""

    FEISHU_GROUP = "feishu_group"
    FEISHU_P2P = "feishu_p2p"
    WEB = "web"
    INTERNAL_EVAL = "internal_eval"


class HistoryMessage(ContractModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)
    turn_id: str | None = Field(default=None, max_length=64)


class PrincipalScope(ContractModel):
    """principal 的可检索范围；空集表示不限制，由策略层决定是否 fail-closed。"""

    feature_domains: list[BoundedId] = Field(default_factory=list, max_length=50)
    resource_ids: list[BoundedResourceId] = Field(default_factory=list, max_length=100)
    as_of: datetime | None = None

    @field_validator("as_of", mode="after")
    @classmethod
    def _normalize_as_of(cls, value: datetime | None) -> datetime | None:
        return None if value is None else normalize_naive_utc(value)


class PrincipalContext(ContractModel):
    principal_id: str = Field(min_length=1, max_length=128)
    principal_type: Literal["user", "service"]
    tenant_id: str | None = Field(default=None, max_length=128)
    permission_codes: list[BoundedId] = Field(default_factory=list, max_length=100)
    allowed_source_types: list[SourceType] = Field(default_factory=list, max_length=20)
    scope: PrincipalScope = Field(default_factory=PrincipalScope)
    delegation_ref: str | None = Field(default=None, max_length=512)
    credential_ref: str | None = Field(default=None, max_length=512)


class FeatureSelection(ContractModel):
    """Session 已验证的用户候选选择；AI-Service 直接消费，不重复验签。"""

    feature_key: str = Field(min_length=1, max_length=512)
    resource_id: str | None = Field(default=None, max_length=255)
    status: Literal["ACTIVE", "DEPRECATED", "UNKNOWN"] | None = None
    source_turn_id: str = Field(min_length=1, max_length=64)
    selection_ref: str = Field(min_length=1, max_length=1024)


class Request(ContractModel):
    """一次 attempt 的完整输入；attempt 防重由 run_id + attempt_no 承担。"""

    request_id: str = Field(min_length=1, max_length=64)
    trace_id: str = Field(min_length=1, max_length=64)
    turn_id: str = Field(min_length=1, max_length=64)
    run_id: str = Field(min_length=1, max_length=64)
    attempt_no: int = Field(ge=1)
    conversation_id: str = Field(min_length=1, max_length=64)
    # 渠道/人群/附加上下文：仅用于服务端确定性门控；缺失时行为与旧请求一致。
    channel: ChannelType | None = None
    audience: str | None = Field(default=None, max_length=128)
    channel_context: str | None = Field(default=None, max_length=512)
    question: str = Field(min_length=1, max_length=4000)
    history: list[HistoryMessage] = Field(default_factory=list, max_length=20)
    principal: PrincipalContext
    feature_selection: FeatureSelection | None = None
    locale: str = Field(default="zh-CN", min_length=2, max_length=20)
    deadline_at: datetime
    cancellation_ref: str = Field(min_length=1, max_length=512)

    @field_validator("deadline_at", mode="after")
    @classmethod
    def _normalize_deadline(cls, value: datetime) -> datetime:
        return normalize_naive_utc(value)

    @field_validator("channel_context")
    @classmethod
    def _check_channel_context(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _SENSITIVE_CONTEXT.search(value):
            raise ValueError("channel_context 不得包含密钥或凭据")
        return value
