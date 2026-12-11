"""权威特征目录工具（R4）：只读 resolve，返回目录证据。

设计依据：``docs/agent-runtime-selection.md`` §7。

- 否定结论的唯一合法来源是「HTTP 200 + resolved 为空 + coverage.complete=true +
  无缺失分区 + 快照版本存在」；
- ``not_found``（平台确认无此特征）与 ``insufficient_coverage``（覆盖不完整）严格区分；
- 权限与范围过滤前置：空范围、来源不允许、多资源/业务域限制都直接拒绝，不发起 HTTP；
- 404 / 401 / 403 / 超时都不得解释为“特征不存在”。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_service.contracts.evidence import Evidence, EvidenceKind, SourceType, Trust, Visibility
from ai_service.policy.scope import KnowledgeScope
from ai_service.settings import AIServiceSettings
from ai_service.observability.trace import current_trace_context
from ai_service.tools.base import (
    CatalogCoverage,
    CoverageState,
    ToolResult,
    ToolStatus,
)
from ai_service.utils import utcnow

CATALOG_RESOLVE_PATH = "/api/v1/catalog/features/resolve"
INSUFFICIENT_COVERAGE = "INSUFFICIENT_COVERAGE"


class CatalogStorage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str = Field(default="OTHER", max_length=32)
    offline_table: str | None = Field(default=None, max_length=255)
    online_index: str | None = Field(default=None, max_length=255)


class CatalogLineage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    upstream: list[str] = Field(default_factory=list, max_length=100)
    downstream: list[str] = Field(default_factory=list, max_length=100)


class CatalogRecord(BaseModel):
    """权威目录记录；新增字段全部可选，真实后端缺失时不影响既有判定。"""

    model_config = ConfigDict(extra="ignore")

    feature_id: str = Field(min_length=1, max_length=255)
    feature_name: str = Field(min_length=1, max_length=255)
    display_name: str = Field(default="", max_length=255)
    aliases: list[str] = Field(default_factory=list, max_length=100)
    status: str = Field(default="UNKNOWN", max_length=32)
    version: str | None = Field(default=None, max_length=64)
    owner: str | None = Field(default=None, max_length=255)
    domain: str | None = Field(default=None, max_length=128)
    storage: CatalogStorage = Field(default_factory=CatalogStorage)
    lineage: CatalogLineage = Field(default_factory=CatalogLineage)
    # S1 目录契约扩展：特征含义 / 统计属性 / 资源与文档。
    description: str | None = Field(default=None, max_length=2000)
    feature_set: str | None = Field(default=None, max_length=255)
    qps: int | None = Field(default=None, ge=0)
    resource_id: str | None = Field(default=None, max_length=255)
    granularity: str | None = Field(default=None, max_length=64)
    window: str | None = Field(default=None, max_length=64)
    data_type: str | None = Field(default=None, max_length=64)
    unit: str | None = Field(default=None, max_length=32)
    doc_url: str | None = Field(default=None, max_length=512)
    # 可信等级/可见范围来自目录；Evidence 仍按 R1 契约固定 authoritative/INTERNAL。
    trust: str | None = Field(default=None, max_length=32)
    visibility: str | None = Field(default=None, max_length=32)


class _CatalogCoveragePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    complete: bool = False
    queried_scopes: list[str] = Field(default_factory=list, max_length=50)
    missing_partitions: list[str] = Field(default_factory=list, max_length=100)
    snapshot_version: str | None = Field(default=None, max_length=64)
    as_of: datetime | None = None


class _CatalogResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    resolved: list[CatalogRecord] = Field(default_factory=list, max_length=20)
    coverage: _CatalogCoveragePayload = Field(default_factory=_CatalogCoveragePayload)


@dataclass
class _ScopeDenied(Exception):
    code: str


class CatalogTool:
    """只读目录解析；不写副作用、不伪造记录。"""

    def __init__(
        self,
        base_url: str,
        *,
        token: str = "",
        timeout_seconds: float = 3.0,
        connect_timeout_seconds: float = 1.0,
        max_request_bytes: int = 16_384,
        max_response_bytes: int = 1_048_576,
        trust_env_proxy: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        normalized = base_url.strip().rstrip("/")
        parsed = httpx.URL(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.host:
            raise ValueError("目录 base_url 必须是包含 host 的 http(s) URL")
        if timeout_seconds <= 0 or connect_timeout_seconds <= 0:
            raise ValueError("目录超时必须为正数")
        if max_request_bytes <= 0 or max_response_bytes <= 0:
            raise ValueError("目录字节上限必须为正数")
        self._resolve_url = f"{normalized}{CATALOG_RESOLVE_PATH}"
        self._token = token.strip()
        self._timeout = httpx.Timeout(timeout_seconds, connect=connect_timeout_seconds)
        self._max_request_bytes = max_request_bytes
        self._max_response_bytes = max_response_bytes
        self._trust_env_proxy = trust_env_proxy
        self._transport = transport
        self._client = client

    @classmethod
    def from_settings(
        cls,
        settings: AIServiceSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> "CatalogTool":
        base_url = (settings.catalog_base_url or "").strip()
        if not base_url:
            raise ValueError("启用权威目录时必须配置 CATALOG_BASE_URL")
        return cls(
            base_url,
            token=settings.catalog_read_token,
            timeout_seconds=settings.catalog_timeout_seconds,
            connect_timeout_seconds=settings.catalog_connect_timeout_seconds,
            max_request_bytes=settings.catalog_max_request_bytes,
            max_response_bytes=settings.catalog_max_response_bytes,
            trust_env_proxy=settings.catalog_trust_env_proxy,
            transport=transport,
            client=client,
        )

    async def resolve(
        self,
        feature_ref: str,
        scope: KnowledgeScope,
        *,
        deadline_at: datetime | None = None,
    ) -> ToolResult:
        denial = self._scope_denial(scope)
        if denial is not None:
            return ToolResult(
                tool="catalog",
                status=ToolStatus.DENIED,
                coverage=CatalogCoverage(complete=False).state,
                error_code=denial,
                diagnostics={"reason": denial},
            )

        payload = {
            "refs": [feature_ref],
            "resource_id": scope.resource_ids[0] if scope.resource_ids else None,
            "as_of": scope.as_of.isoformat() if scope.as_of is not None else None,
            "include_similar": False,
            "top_k": 5,
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(body) > self._max_request_bytes:
            return ToolResult(
                tool="catalog",
                status=ToolStatus.INVALID_INPUT,
                error_code="CATALOG_REQUEST_TOO_LARGE",
            )

        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        trace = current_trace_context()
        if trace is not None:
            headers.update(trace.headers())

        close_client = self._client is None
        client = self._client or httpx.AsyncClient(
            transport=self._transport,
            timeout=self._timeout,
            trust_env=self._trust_env_proxy,
        )
        response: httpx.Response | None = None
        try:
            try:
                request = client.build_request(
                    "POST",
                    self._resolve_url,
                    content=body,
                    headers=headers,
                    timeout=self._timeout_for_deadline(deadline_at),
                )
                response = await client.send(request, stream=True)
            except (httpx.TimeoutException, TimeoutError):
                return ToolResult(
                    tool="catalog",
                    status=ToolStatus.TIMEOUT,
                    error_code="CATALOG_TIMEOUT",
                )
            except httpx.TransportError:
                return ToolResult(
                    tool="catalog",
                    status=ToolStatus.FAILED,
                    error_code="CATALOG_CONNECTION_ERROR",
                )

            if not 200 <= response.status_code < 300:
                status, code = self._http_error(response.status_code)
                return ToolResult(
                    tool="catalog",
                    status=status,
                    error_code=code,
                    diagnostics={"http_status": response.status_code},
                )

            try:
                raw = await self._read_limited(response)
                decoded = json.loads(raw)
                validated = _CatalogResponse.model_validate(decoded)
            except (httpx.TimeoutException, TimeoutError):
                return ToolResult(
                    tool="catalog",
                    status=ToolStatus.TIMEOUT,
                    error_code="CATALOG_TIMEOUT",
                )
            except httpx.HTTPError:
                return ToolResult(
                    tool="catalog",
                    status=ToolStatus.FAILED,
                    error_code="CATALOG_CONNECTION_ERROR",
                )
            except _ResponseTooLarge:
                return ToolResult(
                    tool="catalog",
                    status=ToolStatus.RESPONSE_TOO_LARGE,
                    error_code="CATALOG_RESPONSE_TOO_LARGE",
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValidationError):
                return ToolResult(
                    tool="catalog",
                    status=ToolStatus.FAILED,
                    error_code="CATALOG_INVALID_RESPONSE",
                )

            snapshot = (validated.coverage.snapshot_version or "").strip()
            coverage = CatalogCoverage(
                complete=validated.coverage.complete,
                missing_partitions=tuple(validated.coverage.missing_partitions[:20]),
                queried_scopes=tuple(validated.coverage.queried_scopes[:20]),
                snapshot_version=snapshot or None,
                as_of=validated.coverage.as_of,
            )
            if not snapshot:
                return ToolResult(
                    tool="catalog",
                    status=ToolStatus.FAILED,
                    coverage=coverage.state,
                    error_code="CATALOG_MISSING_SNAPSHOT",
                    catalog_coverage=coverage,
                    diagnostics={"resolved_count": len(validated.resolved)},
                )

            records = list(validated.resolved)
            evidence: list[Evidence] = [
                self._record_evidence(index, record, snapshot)
                for index, record in enumerate(records, start=1)
            ]
            evidence.append(self._coverage_evidence(coverage))
            not_found = (
                not records
                and coverage.complete
                and not coverage.missing_partitions
            )
            if records:
                status = ToolStatus.OK
                error_code = None
            elif not_found:
                status = ToolStatus.EMPTY
                error_code = None
            else:
                status = ToolStatus.FAILED
                error_code = INSUFFICIENT_COVERAGE
            return ToolResult(
                tool="catalog",
                status=status,
                evidence=tuple(evidence),
                coverage=coverage.state,
                error_code=error_code,
                catalog_coverage=coverage,
                not_found=not_found,
                diagnostics={
                    "resolved_count": len(records),
                    "not_found": not_found,
                    "insufficient_coverage": coverage.state is CoverageState.INCOMPLETE,
                    "snapshot_version": snapshot,
                },
            )
        finally:
            if response is not None:
                await response.aclose()
            if close_client:
                await client.aclose()

    @staticmethod
    def _scope_denial(scope: KnowledgeScope) -> str | None:
        if scope.is_empty:
            return "SCOPE_EMPTY"
        if scope.source_types and SourceType.PLATFORM_API not in scope.source_types:
            return "CATALOG_SCOPE_DENIED"
        if len(scope.resource_ids) > 1 or scope.feature_domains:
            return "CATALOG_SCOPE_UNSUPPORTED"
        return None

    def _timeout_for_deadline(self, deadline_at: datetime | None) -> httpx.Timeout:
        if deadline_at is None:
            return self._timeout
        remaining = (deadline_at - utcnow()).total_seconds()
        if remaining <= 0.25:
            raise httpx.TimeoutException("catalog deadline exceeded")
        total = min(self._timeout.read or 3.0, remaining - 0.25)
        connect = min(self._timeout.connect or 1.0, max(0.05, total))
        return httpx.Timeout(max(0.05, total), connect=connect)

    async def _read_limited(self, response: httpx.Response) -> bytes:
        content_length = response.headers.get("content-length")
        if content_length:
            try:
                declared = int(content_length)
            except ValueError as exc:
                raise _ResponseTooLarge("invalid content-length") from exc
            if declared > self._max_response_bytes:
                raise _ResponseTooLarge("declared too large")
        chunks: list[bytes] = []
        total = 0
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > self._max_response_bytes:
                raise _ResponseTooLarge("stream too large")
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    def _http_error(status_code: int) -> tuple[ToolStatus, str]:
        if status_code in (401, 403):
            return ToolStatus.DENIED, "CATALOG_DENIED"
        if status_code in (400, 413, 422):
            return ToolStatus.INVALID_INPUT, "CATALOG_INVALID_INPUT"
        if status_code == 404:
            # 端点或资源不存在，不是“特征不存在”。
            return ToolStatus.FAILED, "CATALOG_NOT_FOUND"
        if status_code == 429:
            return ToolStatus.FAILED, "CATALOG_RATE_LIMITED"
        if 500 <= status_code < 600:
            return ToolStatus.FAILED, "CATALOG_UPSTREAM_UNAVAILABLE"
        return ToolStatus.FAILED, "CATALOG_HTTP_ERROR"

    @staticmethod
    def _record_evidence(
        index: int,
        record: CatalogRecord,
        snapshot: str,
    ) -> Evidence:
        return Evidence(
            evidence_id=f"ev_catalog_{index}",
            kind=EvidenceKind.CATALOG_RECORD,
            source_type=SourceType.PLATFORM_API,
            source_id=record.feature_id,
            source_version=snapshot,
            visibility=Visibility.INTERNAL,
            trust=Trust.AUTHORITATIVE,
            observed_at=utcnow(),
            snippet=record_summary(record),
        )

    @staticmethod
    def _coverage_evidence(coverage: CatalogCoverage) -> Evidence:
        snapshot = coverage.snapshot_version or ""
        lines = [
            f"目录覆盖：{'完整' if coverage.complete else '不完整'}",
            f"快照版本：{snapshot}",
        ]
        if coverage.missing_partitions:
            lines.append("缺失分区：" + "、".join(coverage.missing_partitions))
        if coverage.queried_scopes:
            lines.append("查询范围：" + "、".join(coverage.queried_scopes))
        if coverage.as_of is not None:
            lines.append("数据时间：" + coverage.as_of.isoformat())
        return Evidence(
            evidence_id="ev_catalog_coverage",
            kind=EvidenceKind.CATALOG_COVERAGE,
            source_type=SourceType.PLATFORM_API,
            source_id=f"catalog:coverage:{snapshot}"[:255],
            source_version=snapshot,
            visibility=Visibility.INTERNAL,
            trust=Trust.AUTHORITATIVE,
            observed_at=utcnow(),
            snippet="\n".join(lines)[:12000],
        )


class _ResponseTooLarge(Exception):
    pass


def record_summary(record: CatalogRecord) -> str:
    """把权威记录渲染为可核对摘要；字段值来自接口，不做推断。"""

    lines = [
        f"特征ID：{record.feature_id}",
        f"特征名：{record.feature_name}",
        f"状态：{record.status}",
    ]
    if record.display_name:
        lines.append(f"中文名：{record.display_name}")
    if record.description:
        lines.append(f"特征含义：{record.description}")
    if record.version:
        lines.append(f"版本：{record.version}")
    if record.owner:
        lines.append(f"负责人：{record.owner}")
    if record.domain:
        lines.append(f"业务域：{record.domain}")
    if record.data_type:
        lines.append(f"数据类型：{record.data_type}")
    if record.unit:
        lines.append(f"单位：{record.unit}")
    if record.granularity:
        lines.append(f"统计粒度：{record.granularity}")
    if record.window:
        lines.append(f"统计窗口：{record.window}")
    if record.resource_id:
        lines.append(f"资源ID：{record.resource_id}")
    if record.feature_set:
        lines.append(f"特征集：{record.feature_set}（SYNTHETIC）")
    if record.qps is not None:
        lines.append(f"QPS：{record.qps}（SYNTHETIC）")
    if record.doc_url:
        lines.append(f"文档链接：{record.doc_url}")
    lines.append(f"存储类型：{record.storage.type}")
    if record.storage.offline_table:
        lines.append(f"离线表：{record.storage.offline_table}")
    if record.storage.online_index:
        lines.append(f"在线索引：{record.storage.online_index}")
    if record.lineage.upstream:
        lines.append("上游：" + "、".join(record.lineage.upstream[:20]))
    if record.lineage.downstream:
        lines.append("下游：" + "、".join(record.lineage.downstream[:20]))
    return "\n".join(lines)[:12000]
