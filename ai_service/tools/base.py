"""只读工具结果契约（R4 内部类型，不进入跨服务契约）。

设计依据：``docs/agent-runtime-selection.md`` §7。

- ``CoverageState`` 是 RAG 的三态：COMPLETE / INCOMPLETE / NOT_REPORTED；
- 空结果与上游失败必须可由 ``status`` + ``error_code`` 区分；
- 目录覆盖另用 ``CatalogCoverage`` 携带完整性、缺失分区与快照版本。
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from ai_service.contracts.evidence import Evidence


class ToolStatus(StrEnum):
    OK = "OK"
    EMPTY = "EMPTY"
    FAILED = "FAILED"
    DENIED = "DENIED"
    TIMEOUT = "TIMEOUT"
    INVALID_INPUT = "INVALID_INPUT"
    RESPONSE_TOO_LARGE = "RESPONSE_TOO_LARGE"
    NOT_CONFIGURED = "NOT_CONFIGURED"


class CoverageState(StrEnum):
    COMPLETE = "COMPLETE"
    INCOMPLETE = "INCOMPLETE"
    NOT_REPORTED = "NOT_REPORTED"


@dataclass(frozen=True)
class CatalogCoverage:
    """权威目录的覆盖声明；只有 complete 且无缺失分区才允许否定结论。"""

    complete: bool
    missing_partitions: tuple[str, ...] = ()
    queried_scopes: tuple[str, ...] = ()
    snapshot_version: str | None = None
    as_of: datetime | None = None

    @property
    def state(self) -> CoverageState:
        if self.complete and not self.missing_partitions:
            return CoverageState.COMPLETE
        return CoverageState.INCOMPLETE


@dataclass(frozen=True)
class RagCoverage:
    """RAG 覆盖三态；NOT_REPORTED 不能当作完整覆盖。"""

    state: CoverageState
    missing_partitions: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToolResult:
    """一次只读工具调用的归一化结果。"""

    tool: Literal["catalog", "rag"]
    status: ToolStatus
    evidence: tuple[Evidence, ...] = ()
    coverage: CoverageState = CoverageState.NOT_REPORTED
    error_code: str | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)
    catalog_coverage: CatalogCoverage | None = None
    not_found: bool = False
