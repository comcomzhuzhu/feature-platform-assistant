"""Evidence 契约：所有可被 claim 引用的证据。

设计依据：``docs/agent-runtime-selection.md`` §4.3 / §7。

- 目录证据（``CATALOG_RECORD`` / ``CATALOG_COVERAGE``）必须来自权威目录
  （``PLATFORM_API``）且 ``trust=authoritative``，并携带快照版本；
- SOP 走 RAG 受控查询，证据种类固定为 ``SOP_RECORD``、来源类型固定为 ``SOP``；
- RAG 候选不得混入目录证据，``RAG_CHUNK`` 不允许 ``PLATFORM_API`` 来源；
- 时间统一 naive UTC。
"""

from datetime import datetime
from enum import StrEnum

from pydantic import Field, field_validator, model_validator

from ai_service.contracts.common import ContractModel, normalize_naive_utc


class EvidenceKind(StrEnum):
    RAG_CHUNK = "RAG_CHUNK"
    CATALOG_RECORD = "CATALOG_RECORD"
    CATALOG_COVERAGE = "CATALOG_COVERAGE"
    SOP_RECORD = "SOP_RECORD"
    USER_INPUT = "USER_INPUT"


class SourceType(StrEnum):
    """受控知识来源；工具与 principal 只能用该封闭集合。"""

    FEISHU_DOC = "FEISHU_DOC"
    TICKET = "TICKET"
    CODE = "CODE"
    SQL = "SQL"
    MANUAL = "MANUAL"
    PLATFORM_API = "PLATFORM_API"
    SOP = "SOP"


class Visibility(StrEnum):
    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    RESTRICTED = "RESTRICTED"


class Trust(StrEnum):
    AUTHORITATIVE = "authoritative"
    TRUSTED = "trusted"
    UNVERIFIED = "unverified"


class Evidence(ContractModel):
    """一条可被 claim 引用的证据；字段越界或来源不合规即校验失败。"""

    evidence_id: str = Field(min_length=1, max_length=64)
    kind: EvidenceKind
    source_type: SourceType
    source_id: str = Field(min_length=1, max_length=255)
    # 快照/文档版本必填：没有版本的证据不能支撑可追责的 claim。
    source_version: str = Field(min_length=1, max_length=64)
    visibility: Visibility
    trust: Trust
    observed_at: datetime
    snippet: str = Field(min_length=1, max_length=12000)
    # 可选标题：仅 SOP_RECORD 使用；缺失时渲染回退 snippet 解析。
    title: str | None = Field(default=None, max_length=255)
    # 结构化 SOP 字段：仅 SOP_RECORD 可用；snippet 保留以兼容既有渲染。
    sop_scenario: str | None = Field(default=None, max_length=64)
    owner_role: str | None = Field(default=None, max_length=255)
    entry_url: str | None = Field(default=None, max_length=512)
    required_fields: list[str] = Field(default_factory=list, max_length=50)
    steps: list[str] = Field(default_factory=list, max_length=50)
    prerequisites: list[str] = Field(default_factory=list, max_length=50)
    sop_status: str | None = Field(default=None, max_length=32)
    sop_trust: str | None = Field(default=None, max_length=32)

    @field_validator("observed_at", mode="after")
    @classmethod
    def _normalize_observed_at(cls, value: datetime) -> datetime:
        return normalize_naive_utc(value)

    @field_validator("entry_url")
    @classmethod
    def _check_entry_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith(("http://", "https://")):
            raise ValueError("entry_url 必须是 http(s) 链接")
        return value

    @field_validator("required_fields", "steps", "prerequisites")
    @classmethod
    def _check_sop_items(cls, value: list[str]) -> list[str]:
        for item in value:
            if not item.strip():
                raise ValueError("SOP 结构化条目不得为空")
            if len(item) > 500:
                raise ValueError("SOP 结构化条目不得超过 500 字符")
        return value

    @model_validator(mode="after")
    def _check_kind_source_matrix(self) -> "Evidence":
        if self.kind in (EvidenceKind.CATALOG_RECORD, EvidenceKind.CATALOG_COVERAGE):
            if self.source_type is not SourceType.PLATFORM_API:
                raise ValueError("目录证据的 source_type 必须是 PLATFORM_API")
            if self.trust is not Trust.AUTHORITATIVE:
                raise ValueError("目录证据的 trust 必须是 authoritative")
        if self.kind is EvidenceKind.SOP_RECORD and self.source_type is not SourceType.SOP:
            raise ValueError("SOP 证据的 source_type 必须是 SOP")
        if (
            self.kind is EvidenceKind.RAG_CHUNK
            and self.source_type is SourceType.PLATFORM_API
        ):
            raise ValueError("RAG_CHUNK 不得使用目录来源 PLATFORM_API")
        has_sop_fields = any(
            item is not None
            for item in (
                self.title,
                self.sop_scenario,
                self.owner_role,
                self.entry_url,
                self.sop_status,
                self.sop_trust,
            )
        ) or bool(self.required_fields or self.steps or self.prerequisites)
        if self.kind is not EvidenceKind.SOP_RECORD and has_sop_fields:
            raise ValueError("只有 SOP_RECORD 才能携带结构化 SOP 字段")
        return self
