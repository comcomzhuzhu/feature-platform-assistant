"""RAG 工具（R4）：口径与 SOP 的只读证据检索。

设计依据：``docs/agent-runtime-selection.md`` §7。

- coverage 三态：COMPLETE / INCOMPLETE / NOT_REPORTED；空结果不代表不存在；
- 401/403/超时/5xx 与空结果严格区分；
- 目录证据不混入 RAG：``PLATFORM_API`` 来源直接拒绝，未请求的来源与 RESTRICTED
  可见性命中在聚合前过滤；
- SOP 走受控查询：``source_types=[SOP]``，集合名与目标文档先用占位字符串。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Sequence

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_service.contracts.evidence import (
    Evidence,
    EvidenceKind,
    SourceType,
    Trust,
    Visibility,
)
from ai_service.policy.scope import KnowledgeScope
from ai_service.settings import AIServiceSettings
from ai_service.observability.trace import current_trace_context
from ai_service.tools.base import (
    CoverageState,
    RagCoverage,
    ToolResult,
    ToolStatus,
)
from ai_service.utils import utcnow

RAG_RETRIEVE_PATH = "/retrieve"
INSUFFICIENT_COVERAGE = "INSUFFICIENT_COVERAGE"

# SOP 真实知识库接入前使用占位集合与目标文档，避免伪造 SOP 内容。
SOP_COLLECTION_PLACEHOLDER = "kb_sop_chunks_placeholder"
SOP_DOCUMENT_PLACEHOLDER = "sop:register_feature:placeholder"


class _RagHit(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source_type: SourceType
    source_id: str = Field(min_length=1, max_length=255)
    doc_version: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    snippet: str = Field(min_length=1, max_length=12000)
    visibility: Visibility
    trust: Trust
    observed_at: datetime | None = None


class _RagResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    hits: list[_RagHit] = Field(default_factory=list, max_length=100)
    coverage: dict[str, Any] | None = None


def normalize_rag_coverage(raw: object) -> RagCoverage:
    """把上游 coverage 归一为三态；缺失或不合法一律不得当作 COMPLETE。"""

    if raw is None or raw == {}:
        return RagCoverage(
            state=CoverageState.NOT_REPORTED,
            reasons=("coverage_not_reported",),
        )
    if not isinstance(raw, dict):
        return RagCoverage(
            state=CoverageState.INCOMPLETE,
            reasons=("coverage_invalid",),
        )

    raw_complete = raw.get("complete")
    missing_raw = raw.get("missing_partitions", [])
    missing = (
        tuple(str(item)[:200] for item in missing_raw[:20])
        if isinstance(missing_raw, list)
        else ()
    )
    partial_raw = raw.get(
        "partial_failure", raw.get("degraded_reasons", raw.get("partial_failures"))
    )
    if isinstance(partial_raw, bool):
        partial_failure = partial_raw
    elif isinstance(partial_raw, list):
        partial_failure = bool(partial_raw)
    elif isinstance(partial_raw, str):
        partial_failure = bool(partial_raw.strip())
    else:
        partial_failure = partial_raw is not None

    valid_complete = isinstance(raw_complete, bool)
    valid_missing = isinstance(missing_raw, list) and all(
        isinstance(item, (str, int)) and not isinstance(item, bool)
        for item in missing_raw
    )
    reasons: list[str] = []
    if not valid_complete:
        reasons.append("complete_invalid")
    elif not raw_complete:
        reasons.append("complete_false")
    if not valid_missing:
        reasons.append("missing_partitions_invalid")
    elif missing:
        reasons.append("missing_partitions")
    if partial_failure:
        reasons.append("partial_failure")

    complete = (
        valid_complete
        and raw_complete is True
        and valid_missing
        and not missing
        and not partial_failure
    )
    return RagCoverage(
        state=CoverageState.COMPLETE if complete else CoverageState.INCOMPLETE,
        missing_partitions=missing,
        reasons=tuple(reasons),
    )


class RagTool:
    """只读检索；混合检索 + RRF + rerank 在知识服务内部完成。"""

    def __init__(
        self,
        base_url: str,
        *,
        token: str = "",
        timeout_seconds: float = 5.0,
        connect_timeout_seconds: float = 3.0,
        max_response_bytes: int = 2_000_000,
        trust_env_proxy: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        normalized = base_url.strip().rstrip("/")
        parsed = httpx.URL(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.host:
            raise ValueError("RAG base_url 必须是包含 host 的 http(s) URL")
        if timeout_seconds <= 0 or connect_timeout_seconds <= 0:
            raise ValueError("RAG 超时必须为正数")
        if max_response_bytes <= 0:
            raise ValueError("RAG 响应字节上限必须为正数")
        self._retrieve_url = f"{normalized}{RAG_RETRIEVE_PATH}"
        self._token = token.strip()
        self._timeout = httpx.Timeout(timeout_seconds, connect=connect_timeout_seconds)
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
    ) -> "RagTool":
        base_url = (settings.rag_base_url or "").strip()
        if not base_url:
            raise ValueError("启用知识检索时必须配置 RAG_BASE_URL")
        return cls(
            base_url,
            token=settings.rag_retrieval_token,
            timeout_seconds=settings.rag_retrieval_timeout_seconds,
            connect_timeout_seconds=settings.rag_retrieval_connect_timeout_seconds,
            max_response_bytes=settings.rag_max_response_bytes,
            trust_env_proxy=settings.rag_trust_env_proxy,
            transport=transport,
            client=client,
        )

    async def retrieve(
        self,
        query: str,
        source_types: Sequence[SourceType],
        scope: KnowledgeScope,
        *,
        top_k: int = 5,
        deadline_at: datetime | None = None,
    ) -> ToolResult:
        sources = _unique(source_types)
        if not query.strip():
            return ToolResult(
                tool="rag",
                status=ToolStatus.INVALID_INPUT,
                error_code="RAG_EMPTY_QUERY",
            )
        if not sources:
            return ToolResult(
                tool="rag",
                status=ToolStatus.INVALID_INPUT,
                error_code="RAG_EMPTY_SOURCES",
            )
        if SourceType.PLATFORM_API in sources:
            return ToolResult(
                tool="rag",
                status=ToolStatus.INVALID_INPUT,
                error_code="RAG_CATALOG_SOURCE_FORBIDDEN",
            )
        if SourceType.SOP in sources and len(sources) > 1:
            return ToolResult(
                tool="rag",
                status=ToolStatus.INVALID_INPUT,
                error_code="RAG_SOP_MIXED_SOURCES",
            )

        denial = self._scope_denial(sources, scope)
        if denial is not None:
            return ToolResult(
                tool="rag",
                status=ToolStatus.DENIED,
                error_code=denial,
                diagnostics={"reason": denial},
            )

        sop_mode = sources == (SourceType.SOP,)
        payload: dict[str, Any] = {
            "query": query,
            "top_k": top_k,
            "source_types": [item.value for item in sources],
        }
        if sop_mode:
            payload["collection"] = SOP_COLLECTION_PLACEHOLDER
        if scope.resource_ids:
            payload["resource_ids"] = list(scope.resource_ids)
        if scope.feature_domains:
            payload["feature_domains"] = list(scope.feature_domains)
        if scope.as_of is not None:
            payload["as_of"] = scope.as_of.isoformat()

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
                    self._retrieve_url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout_for_deadline(deadline_at),
                )
                response = await client.send(request, stream=True)
            except (httpx.TimeoutException, TimeoutError):
                return ToolResult(
                    tool="rag",
                    status=ToolStatus.TIMEOUT,
                    error_code="RAG_TIMEOUT",
                )
            except httpx.TransportError:
                return ToolResult(
                    tool="rag",
                    status=ToolStatus.FAILED,
                    error_code="RAG_CONNECTION_ERROR",
                )

            if not 200 <= response.status_code < 300:
                status, code = self._http_error(response.status_code)
                return ToolResult(
                    tool="rag",
                    status=status,
                    error_code=code,
                    diagnostics={"http_status": response.status_code},
                )

            try:
                raw = await self._read_limited(response)
                decoded = json.loads(raw)
                validated = _RagResponse.model_validate(decoded)
            except (httpx.TimeoutException, TimeoutError):
                return ToolResult(
                    tool="rag",
                    status=ToolStatus.TIMEOUT,
                    error_code="RAG_TIMEOUT",
                )
            except httpx.HTTPError:
                return ToolResult(
                    tool="rag",
                    status=ToolStatus.FAILED,
                    error_code="RAG_CONNECTION_ERROR",
                )
            except _ResponseTooLarge:
                return ToolResult(
                    tool="rag",
                    status=ToolStatus.RESPONSE_TOO_LARGE,
                    error_code="RAG_RESPONSE_TOO_LARGE",
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValidationError):
                return ToolResult(
                    tool="rag",
                    status=ToolStatus.FAILED,
                    error_code="RAG_INVALID_RESPONSE",
                )

            coverage = normalize_rag_coverage(validated.coverage)
            evidence: list[Evidence] = []
            source_type_filtered = 0
            restricted_filtered = 0
            for hit in validated.hits:
                if hit.source_type not in sources:
                    source_type_filtered += 1
                    continue
                if hit.visibility is Visibility.RESTRICTED:
                    restricted_filtered += 1
                    continue
                evidence.append(
                    _to_evidence(
                        len(evidence) + 1,
                        hit,
                        sop_mode=sop_mode,
                    )
                )

            diagnostics: dict[str, Any] = {
                "upstream_count": len(validated.hits),
                "returned_count": len(evidence),
                "source_type_filtered": source_type_filtered,
                "restricted_filtered": restricted_filtered,
                "coverage_state": coverage.state.value,
                "coverage_reasons": list(coverage.reasons),
                "missing_partitions": list(coverage.missing_partitions),
            }
            if sop_mode:
                diagnostics["collection"] = SOP_COLLECTION_PLACEHOLDER
                diagnostics["target_document"] = SOP_DOCUMENT_PLACEHOLDER

            if evidence:
                status = ToolStatus.OK
                error_code = None
            elif coverage.state is CoverageState.INCOMPLETE:
                status = ToolStatus.FAILED
                error_code = INSUFFICIENT_COVERAGE
            else:
                status = ToolStatus.EMPTY
                error_code = (
                    "COVERAGE_NOT_REPORTED"
                    if coverage.state is CoverageState.NOT_REPORTED
                    else None
                )
            return ToolResult(
                tool="rag",
                status=status,
                evidence=tuple(evidence),
                coverage=coverage.state,
                error_code=error_code,
                diagnostics=diagnostics,
            )
        finally:
            if response is not None:
                await response.aclose()
            if close_client:
                await client.aclose()

    @staticmethod
    def _scope_denial(
        sources: tuple[SourceType, ...],
        scope: KnowledgeScope,
    ) -> str | None:
        if scope.is_empty:
            return "SCOPE_EMPTY"
        if scope.source_types and any(item not in scope.source_types for item in sources):
            return "RAG_SCOPE_DENIED"
        return None

    def _timeout_for_deadline(self, deadline_at: datetime | None) -> httpx.Timeout:
        if deadline_at is None:
            return self._timeout
        remaining = (deadline_at - utcnow()).total_seconds()
        if remaining <= 0.25:
            raise httpx.TimeoutException("rag deadline exceeded")
        total = min(self._timeout.read or 5.0, remaining - 0.25)
        connect = min(self._timeout.connect or 3.0, max(0.05, total))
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
            return ToolStatus.DENIED, "RAG_DENIED"
        if status_code in (400, 422):
            return ToolStatus.INVALID_INPUT, "RAG_INVALID_INPUT"
        if status_code == 408:
            return ToolStatus.TIMEOUT, "RAG_TIMEOUT"
        if status_code == 404:
            return ToolStatus.FAILED, "RAG_NOT_FOUND"
        if status_code == 429:
            return ToolStatus.FAILED, "RAG_RATE_LIMITED"
        if 500 <= status_code < 600:
            return ToolStatus.FAILED, "RAG_UPSTREAM_UNAVAILABLE"
        return ToolStatus.FAILED, "RAG_HTTP_ERROR"


class _ResponseTooLarge(Exception):
    pass


def _unique(source_types: Sequence[SourceType]) -> tuple[SourceType, ...]:
    ordered: list[SourceType] = []
    for item in source_types:
        if item not in ordered:
            ordered.append(item)
    return tuple(ordered)


def _to_evidence(index: int, hit: _RagHit, *, sop_mode: bool) -> Evidence:
    return Evidence(
        evidence_id=f"ev_rag_{index}",
        kind=EvidenceKind.SOP_RECORD if sop_mode else EvidenceKind.RAG_CHUNK,
        source_type=hit.source_type,
        source_id=hit.source_id,
        source_version=hit.doc_version,
        visibility=hit.visibility,
        trust=hit.trust,
        observed_at=hit.observed_at or utcnow(),
        snippet=hit.snippet,
    )
