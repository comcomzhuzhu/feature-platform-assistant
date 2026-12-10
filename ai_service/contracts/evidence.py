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

    @field_validator("observed_at", mode="after")
    @classmethod
    def _normalize_observed_at(cls, value: datetime) -> datetime:
        return normalize_naive_utc(value)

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
        return self
