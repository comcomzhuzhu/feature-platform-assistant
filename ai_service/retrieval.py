"""AI-Service 自有检索端口、HTTP RAG 适配与归一化结果。

不依赖 Session ORM/schema。RAG 返回的命中必须带有稳定版本、合法来源类型、
可见范围和信任等级；任何非法响应都按下游失败处理，不能伪装成空知识。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_service.contracts.agent import ToolStatus
from ai_service.settings import AIServiceSettings
from ai_service.telemetry import current_trace_context
from ai_service.utils import utcnow

logger = logging.getLogger(__name__)

_RAG_SOURCE_TYPES = Literal["FEISHU_DOC", "TICKET", "CODE", "SQL", "MANUAL"]

# 来源维度：与 trust 解耦。trust 表达内容可信度，origin 表达来源权威性。
# 权威类字段（存在性/状态/存储位置/负责人/版本）只认 PLATFORM_API。
RagOrigin = Literal[
    "PLATFORM_API",
    "EXPORT_SNAPSHOT",
    "FEISHU_DOC",
    "CODE_SQL",
    "TICKET",
    "SOP",
]
AUTHORITATIVE_ORIGIN = "PLATFORM_API"


class RetrievalCitation(BaseModel):
    """知识检索命中；由具体 RAG 实现填充，AI-Service 不感知 Session 表结构。

    ``trust`` 必须由检索实现按来源登记情况填写；缺少稳定版本或可信等级的
    命中不得进入正式引用（由 Claim 校验与 Adapter 共同拦截）。
    """

    model_config = ConfigDict(extra="forbid")

    source_type: str = Field(min_length=1, max_length=30)
    source_id: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=255)
    doc_version: str | None = Field(default=None, max_length=64)
    snippet: str | None = Field(default=None, max_length=12000)
    url: str | None = Field(default=None, max_length=1024)
    domain: str | None = Field(default=None, max_length=128)
    resource_id: str | None = Field(default=None, max_length=255)
    owner: str | None = Field(default=None, max_length=255)
    visibility: Literal["PUBLIC", "INTERNAL", "RESTRICTED"] = "INTERNAL"
    trust: Literal["authoritative", "trusted", "unverified"]
    observed_at: datetime | None = None
    score: float | None = None
    # 来源维度缺省为导出快照：表格类资料中的权威列只能作线索。
    origin: RagOrigin = "EXPORT_SNAPSHOT"
    feature_id: str = ""
    display_name: str = ""
    status: str = "UNKNOWN"
    feature_key: str = ""
    feature_names: list[str] = Field(default_factory=list, max_length=100)
    aliases: list[str] = Field(default_factory=list, max_length=100)


class FeatureCandidate(BaseModel):
    """真实 RAG 资料聚合出的特征候选；不含证据正文。"""

    model_config = ConfigDict(extra="ignore")

    feature_key: str = Field(min_length=1, max_length=512)
    feature_id: str = Field(default="", max_length=255)
    display_name: str = Field(default="", max_length=255)
    feature_name: str = Field(default="", max_length=255)
    domain: str | None = Field(default=None, max_length=128)
    resource_id: str | None = Field(default=None, max_length=255)
    owner: str | None = Field(default=None, max_length=255)
    status: str = Field(default="UNKNOWN", max_length=32)
    statuses: list[str] = Field(default_factory=list, max_length=10)
    source_id: str = Field(min_length=1, max_length=255)
    doc_version: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    trust: str = "trusted"
    visibility: str = "INTERNAL"
    score: float | None = None


class FeatureResolution(BaseModel):
    model_config = ConfigDict(extra="ignore")

    state: Literal["NONE", "UNIQUE", "AMBIGUOUS", "CONFLICT"] = "NONE"
    candidates: list[FeatureCandidate] = Field(default_factory=list, max_length=5)


@dataclass
class RetrievalBatch:
    """一次检索的 citations 与上游 coverage；旧 Provider 可只返回列表。"""

    citations: list[RetrievalCitation]
    coverage: dict[str, Any] = field(default_factory=dict)
    upstream_count: int | None = None
    upstream_trace_id: str | None = None
    feature_resolution: FeatureResolution = field(default_factory=FeatureResolution)


class _RagHit(BaseModel):
    """/retrieve 的 hit 必需字段；附加元数据忽略，避免服务端增量字段破坏兼容。"""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    source_type: _RAG_SOURCE_TYPES
    source_id: str = Field(min_length=1, max_length=255)
    doc_version: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    snippet: str = Field(max_length=12000)
    url: str | None = Field(default=None, max_length=1024)
    domain: str | None = Field(default=None, max_length=128)
    resource_id: str | None = Field(default=None, max_length=255)
    owner: str | None = Field(default=None, max_length=255)
    visibility: Literal["PUBLIC", "INTERNAL", "RESTRICTED"]
    trust: Literal["authoritative", "trusted", "unverified"]
    score: float | None = None
    observed_at: datetime | None = None
    origin: RagOrigin = "EXPORT_SNAPSHOT"
    feature_id: str = ""
    display_name: str = ""
    status: str = "UNKNOWN"
    feature_key: str = ""
    feature_names: list[str] = Field(default_factory=list, max_length=100)
    aliases: list[str] = Field(default_factory=list, max_length=100)


class _RagResponse(BaseModel):
    # 允许服务端增加 trace_id 等顶层字段；hits/coverage 仍做必需字段校验。
    model_config = ConfigDict(extra="ignore")

    hits: list[_RagHit] = Field(max_length=100)
    coverage: dict[str, Any]
    feature_resolution: FeatureResolution = Field(default_factory=FeatureResolution)


class RagRetrievalError(RuntimeError):
    """可映射为稳定 ToolResult 的 RAG 失败，不包含响应正文或密钥。"""

    def __init__(
        self,
        code: str,
        status: ToolStatus,
        *,
        retryable: bool = False,
        http_status: int | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.retryable = retryable
        self.http_status = http_status


class RetrievalProvider(Protocol):
    async def search(
        self,
        *,
        question: str,
        top_k: int = 5,
        filters: dict[str, str | list[str]] | None = None,
        deadline_at: datetime | None = None,
    ) -> list[RetrievalCitation] | RetrievalBatch: ...


class PlaceholderRetrieval:
    async def search(
        self,
        *,
        question: str,
        top_k: int = 5,
        filters: dict[str, str | list[str]] | None = None,
        deadline_at: datetime | None = None,
    ) -> list[RetrievalCitation]:
        return []


class HttpRagRetrieval:
    """通过 HTTP 调用独立知识服务的只读 ``/retrieve`` 接口。

    ``base_url`` 可包含路径；实际请求为 ``<base_url>/retrieve``。可注入
    ``transport`` 或 ``client`` 供测试与连接复用；注入的 client 不由本类关闭。
    """

    def __init__(
        self,
        base_url: str,
        *,
        token: str = "",
        timeout_seconds: float = 8.0,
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
        self._retrieve_url = f"{normalized}/retrieve"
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
    ) -> "HttpRagRetrieval":
        if not settings.rag_base_url or not settings.rag_base_url.strip():
            raise ValueError("启用知识检索时必须配置 RAG_BASE_URL")
        return cls(
            settings.rag_base_url,
            token=settings.rag_retrieval_token,
            timeout_seconds=settings.rag_retrieval_timeout_seconds,
            connect_timeout_seconds=settings.rag_retrieval_connect_timeout_seconds,
            max_response_bytes=settings.rag_max_response_bytes,
            trust_env_proxy=settings.rag_trust_env_proxy,
            transport=transport,
            client=client,
        )

    async def search(
        self,
        *,
        question: str,
        top_k: int = 5,
        filters: dict[str, str | list[str]] | None = None,
        deadline_at: datetime | None = None,
    ) -> RetrievalBatch:
        request_timeout = self._timeout_for_deadline(deadline_at)
        payload = self._request_payload(question=question, top_k=top_k, filters=filters)
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        trace = current_trace_context()
        if trace is not None:
            headers.update(trace.headers())

        close_client = self._client is None
        client = self._client or httpx.AsyncClient(
            transport=self._transport, timeout=self._timeout, trust_env=self._trust_env_proxy
        )
        response: httpx.Response | None = None
        started = time.monotonic()
        try:
            try:
                request = client.build_request(
                    "POST",
                    self._retrieve_url,
                    json=payload,
                    headers=headers,
                    timeout=request_timeout,
                )
                response = await client.send(request, stream=True)
            except (httpx.TimeoutException, TimeoutError) as exc:
                logger.warning(
                    "rag_http_timeout url=%s duration_ms=%s error=%s",
                    self._retrieve_url,
                    int((time.monotonic() - started) * 1000),
                    type(exc).__name__,
                )
                raise RagRetrievalError(
                    "RAG_TIMEOUT", ToolStatus.TIMEOUT, retryable=True
                ) from exc
            except httpx.TransportError as exc:
                logger.warning(
                    "rag_http_transport_error url=%s duration_ms=%s error=%s",
                    self._retrieve_url,
                    int((time.monotonic() - started) * 1000),
                    type(exc).__name__,
                )
                raise RagRetrievalError(
                    "RAG_CONNECTION_ERROR", ToolStatus.FAILED, retryable=True
                ) from exc

            if not 200 <= response.status_code < 300:
                logger.warning(
                    "rag_http_error url=%s status=%s duration_ms=%s",
                    self._retrieve_url,
                    response.status_code,
                    int((time.monotonic() - started) * 1000),
                )
                raise self._http_error(response.status_code)

            body = await self._read_limited(response)
            try:
                decoded = json.loads(body)
                validated = _RagResponse.model_validate(decoded)
            except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
                raise RagRetrievalError(
                    "RAG_INVALID_RESPONSE", ToolStatus.FAILED, retryable=False
                ) from exc
            upstream_trace_id = (
                decoded.get("trace_id") if isinstance(decoded, dict) else None
            )
            coverage = validated.coverage
            logger.info(
                "rag_http_ok url=%s status=%s hits=%s resolution=%s duration_ms=%s",
                self._retrieve_url,
                response.status_code,
                len(validated.hits),
                validated.feature_resolution.state,
                int((time.monotonic() - started) * 1000),
            )
            return RetrievalBatch(
                citations=[self._to_citation(hit) for hit in validated.hits],
                coverage=coverage,
                upstream_count=len(validated.hits),
                upstream_trace_id=(
                    upstream_trace_id[:128]
                    if isinstance(upstream_trace_id, str)
                    else None
                ),
                feature_resolution=validated.feature_resolution,
            )
        finally:
            if response is not None:
                await response.aclose()
            if close_client:
                await client.aclose()

    def _timeout_for_deadline(self, deadline_at: datetime | None) -> httpx.Timeout:
        """将单次 RAG 调用限制在 Agent 剩余预算内，并预留 0.25 秒收尾。"""
        if deadline_at is None:
            return self._timeout
        remaining = (deadline_at - utcnow()).total_seconds()
        if remaining <= 0.25:
            raise RagRetrievalError(
                "RAG_DEADLINE_EXCEEDED", ToolStatus.TIMEOUT, retryable=False
            )
        total = min(self._timeout.read or 8.0, remaining - 0.25)
        connect = min(self._timeout.connect or 3.0, max(0.05, total))
        return httpx.Timeout(max(0.05, total), connect=connect)

    @staticmethod
    def _request_payload(
        *,
        question: str,
        top_k: int,
        filters: dict[str, str | list[str]] | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"query": question, "top_k": top_k}
        filters = filters or {}
        for key in (
            "feature_ref",
            "feature_key",
            "feature_id",
            "source_types",
            "feature_domains",
            "resource_ids",
        ):
            value = filters.get(key)
            if value:
                payload[key] = value
        as_of = filters.get("as_of")
        if as_of:
            payload["as_of"] = as_of
        return payload

    async def _read_limited(self, response: httpx.Response) -> bytes:
        content_length = response.headers.get("content-length")
        if content_length:
            try:
                declared = int(content_length)
            except ValueError as exc:
                raise RagRetrievalError(
                    "RAG_INVALID_RESPONSE", ToolStatus.FAILED
                ) from exc
            if declared > self._max_response_bytes:
                raise RagRetrievalError(
                    "RESPONSE_TOO_LARGE", ToolStatus.RESPONSE_TOO_LARGE
                )
        chunks: list[bytes] = []
        total = 0
        try:
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > self._max_response_bytes:
                    raise RagRetrievalError(
                        "RESPONSE_TOO_LARGE", ToolStatus.RESPONSE_TOO_LARGE
                    )
                chunks.append(chunk)
        except RagRetrievalError:
            raise
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise RagRetrievalError(
                "RAG_TIMEOUT", ToolStatus.TIMEOUT, retryable=True
            ) from exc
        except httpx.TransportError as exc:
            raise RagRetrievalError(
                "RAG_CONNECTION_ERROR", ToolStatus.FAILED, retryable=True
            ) from exc
        return b"".join(chunks)

    @staticmethod
    def _http_error(status_code: int) -> RagRetrievalError:
        if status_code in (401, 403):
            return RagRetrievalError(
                "RAG_DENIED", ToolStatus.DENIED, http_status=status_code
            )
        if status_code in (400, 422):
            return RagRetrievalError(
                "RAG_INVALID_INPUT", ToolStatus.INVALID_INPUT, http_status=status_code
            )
        if status_code == 408:
            return RagRetrievalError(
                "RAG_TIMEOUT",
                ToolStatus.TIMEOUT,
                retryable=True,
                http_status=status_code,
            )
        if status_code == 429:
            return RagRetrievalError(
                "RAG_RATE_LIMITED",
                ToolStatus.FAILED,
                retryable=True,
                http_status=status_code,
            )
        if 500 <= status_code < 600:
            return RagRetrievalError(
                "RAG_UPSTREAM_UNAVAILABLE",
                ToolStatus.FAILED,
                retryable=True,
                http_status=status_code,
            )
        return RagRetrievalError(
            "RAG_HTTP_ERROR", ToolStatus.FAILED, http_status=status_code
        )

    @staticmethod
    def _to_citation(hit: _RagHit) -> RetrievalCitation:
        return RetrievalCitation(
            source_type=hit.source_type,
            source_id=hit.source_id,
            doc_version=hit.doc_version,
            title=hit.title,
            snippet=hit.snippet,
            url=hit.url,
            domain=hit.domain,
            resource_id=hit.resource_id,
            owner=hit.owner,
            visibility=hit.visibility,
            trust=hit.trust,
            observed_at=hit.observed_at,
            score=hit.score,
            origin=hit.origin,
            feature_id=hit.feature_id,
            display_name=hit.display_name,
            status=hit.status,
            feature_key=hit.feature_key,
            feature_names=hit.feature_names,
            aliases=hit.aliases,
        )
