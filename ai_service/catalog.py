"""权威特征目录端口与 HTTP 适配器。

权威层只回答「有没有、现在是否在线、存在哪、谁负责、能否复用」，与口径证据 RAG 分层共存：
目录字段不写入向量库，向量库中的同名列仅作召回线索。

否定结论的唯一合法来源是「HTTP 200 + resolved 为空 + coverage.complete=true」。
任何非 200（含 404）、超时、complete=false 或 missing_partitions 非空都必须标记为
``insufficient_coverage``，由上层降级或转人工，禁止推断「特征不存在」。

当前后端为伪接口：字段名与语义待真实特征平台接口确认后替换。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_service.contracts.agent import ToolStatus
from ai_service.settings import AIServiceSettings
from ai_service.telemetry import current_trace_context
from ai_service.utils import utcnow

CATALOG_RESOLVE_PATH = "/api/v1/catalog/features/resolve"
INSUFFICIENT_COVERAGE = "INSUFFICIENT_COVERAGE"

StorageType = Literal["HIVE_TABLE", "REDIS", "ES", "HBASE", "OTHER"]
CatalogStatus = Literal["ACTIVE", "DEPRECATED", "OFFLINE", "UNKNOWN"]


class CatalogStorage(BaseModel):
    """存储位置：离线表与在线索引可分别为空。"""

    model_config = ConfigDict(extra="ignore")

    type: StorageType = "OTHER"
    offline_table: str | None = Field(default=None, max_length=255)
    online_index: str | None = Field(default=None, max_length=255)


class CatalogLineage(BaseModel):
    """上下游标识；无血缘时必须是空数组而不是缺字段。"""

    model_config = ConfigDict(extra="ignore")

    upstream: list[str] = Field(default_factory=list, max_length=100)
    downstream: list[str] = Field(default_factory=list, max_length=100)


class CatalogRecord(BaseModel):
    """权威特征元数据。"""

    model_config = ConfigDict(extra="ignore")

    feature_id: str = Field(min_length=1, max_length=255)
    feature_name: str = Field(min_length=1, max_length=255)
    display_name: str = Field(default="", max_length=255)
    aliases: list[str] = Field(default_factory=list, max_length=100)
    status: CatalogStatus = "UNKNOWN"
    version: str | None = Field(default=None, max_length=64)
    owner: str | None = Field(default=None, max_length=255)
    domain: str | None = Field(default=None, max_length=128)
    storage: CatalogStorage = Field(default_factory=CatalogStorage)
    lineage: CatalogLineage = Field(default_factory=CatalogLineage)
    updated_at: datetime | None = None


class CatalogSimilar(BaseModel):
    """相似特征候选，仅用于「未查询到相似特征」的提醒。"""

    model_config = ConfigDict(extra="ignore")

    feature_id: str = Field(min_length=1, max_length=255)
    feature_name: str = Field(min_length=1, max_length=255)
    display_name: str = Field(default="", max_length=255)
    status: CatalogStatus = "UNKNOWN"
    similarity: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = Field(default="", max_length=64)


class CatalogCoverage(BaseModel):
    """目录覆盖声明；只有 complete=true 才允许否定结论。"""

    model_config = ConfigDict(extra="ignore")

    complete: bool = False
    queried_scopes: list[str] = Field(default_factory=list, max_length=50)
    missing_partitions: list[str] = Field(default_factory=list, max_length=100)
    as_of: datetime | None = None
    snapshot_version: str | None = Field(default=None, max_length=64)


class _CatalogResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    resolved: list[CatalogRecord] = Field(default_factory=list, max_length=20)
    similar: list[CatalogSimilar] = Field(default_factory=list, max_length=20)
    coverage: CatalogCoverage = Field(default_factory=CatalogCoverage)


@dataclass
class CatalogResult:
    """一次目录解析的归一化结果。"""

    resolved: list[CatalogRecord] = field(default_factory=list)
    similar: list[CatalogSimilar] = field(default_factory=list)
    coverage: CatalogCoverage = field(default_factory=CatalogCoverage)
    upstream_trace_id: str | None = None

    @property
    def not_found(self) -> bool:
        """平台确认无此特征：唯一合法否定来源。"""
        return not self.resolved and self.coverage.complete and not self.coverage.missing_partitions

    @property
    def insufficient_coverage(self) -> bool:
        """覆盖不完整：禁止否定结论。"""
        return not self.coverage.complete or bool(self.coverage.missing_partitions)


class CatalogError(RuntimeError):
    """目录调用失败；不得被解释为「特征不存在」。"""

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


class CatalogProvider(Protocol):
    async def resolve(
        self,
        *,
        refs: list[str],
        resource_id: str | None = None,
        as_of: datetime | None = None,
        include_similar: bool = True,
        top_k: int = 5,
        deadline_at: datetime | None = None,
    ) -> CatalogResult: ...


class PlaceholderCatalog:
    """未配置目录地址时的占位实现：永远不可用，不伪造目录数据。"""

    async def resolve(
        self,
        *,
        refs: list[str],
        resource_id: str | None = None,
        as_of: datetime | None = None,
        include_similar: bool = True,
        top_k: int = 5,
        deadline_at: datetime | None = None,
    ) -> CatalogResult:
        raise CatalogError(
            "FEATURE_CATALOG_NOT_AVAILABLE", ToolStatus.NOT_IMPLEMENTED, retryable=False
        )


class HttpCatalogClient:
    """调用权威目录只读解析接口。

    ``base_url`` 可包含路径；实际请求为 ``<base_url>/api/v1/catalog/features/resolve``。
    可注入 ``transport`` 或 ``client`` 供测试与连接复用；注入的 client 不由本类关闭。
    """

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
    ) -> "HttpCatalogClient":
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
        *,
        refs: list[str],
        resource_id: str | None = None,
        as_of: datetime | None = None,
        include_similar: bool = True,
        top_k: int = 5,
        deadline_at: datetime | None = None,
    ) -> CatalogResult:
        payload = {
            "refs": list(refs),
            "resource_id": resource_id,
            "as_of": as_of.isoformat() if as_of is not None else None,
            "include_similar": include_similar,
            "top_k": top_k,
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(body) > self._max_request_bytes:
            raise CatalogError(
                "CATALOG_REQUEST_TOO_LARGE", ToolStatus.INVALID_INPUT, retryable=False
            )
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
            except (httpx.TimeoutException, TimeoutError) as exc:
                raise CatalogError(
                    "CATALOG_TIMEOUT", ToolStatus.TIMEOUT, retryable=True
                ) from exc
            except httpx.TransportError as exc:
                raise CatalogError(
                    "CATALOG_CONNECTION_ERROR", ToolStatus.FAILED, retryable=True
                ) from exc

            if not 200 <= response.status_code < 300:
                raise self._http_error(response.status_code)

            raw = await self._read_limited(response)
            try:
                decoded = json.loads(raw)
                validated = _CatalogResponse.model_validate(decoded)
            except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
                raise CatalogError(
                    "CATALOG_INVALID_RESPONSE", ToolStatus.FAILED, retryable=False
                ) from exc
            upstream_trace_id = (
                decoded.get("trace_id") if isinstance(decoded, dict) else None
            )
            return CatalogResult(
                resolved=list(validated.resolved),
                similar=list(validated.similar),
                coverage=validated.coverage,
                upstream_trace_id=(
                    upstream_trace_id[:128] if isinstance(upstream_trace_id, str) else None
                ),
            )
        finally:
            if response is not None:
                await response.aclose()
            if close_client:
                await client.aclose()

    def _timeout_for_deadline(self, deadline_at: datetime | None) -> httpx.Timeout:
        """把单次目录调用限制在 Agent 剩余预算内，并预留 0.25 秒收尾。"""
        if deadline_at is None:
            return self._timeout
        remaining = (deadline_at - utcnow()).total_seconds()
        if remaining <= 0.25:
            raise CatalogError(
                "CATALOG_DEADLINE_EXCEEDED", ToolStatus.TIMEOUT, retryable=False
            )
        total = min(self._timeout.read or 3.0, remaining - 0.25)
        connect = min(self._timeout.connect or 1.0, max(0.05, total))
        return httpx.Timeout(max(0.05, total), connect=connect)

    async def _read_limited(self, response: httpx.Response) -> bytes:
        content_length = response.headers.get("content-length")
        if content_length:
            try:
                declared = int(content_length)
            except ValueError as exc:
                raise CatalogError(
                    "CATALOG_INVALID_RESPONSE", ToolStatus.FAILED
                ) from exc
            if declared > self._max_response_bytes:
                raise CatalogError("CATALOG_RESPONSE_TOO_LARGE", ToolStatus.RESPONSE_TOO_LARGE)
        chunks: list[bytes] = []
        total = 0
        try:
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > self._max_response_bytes:
                    raise CatalogError(
                        "CATALOG_RESPONSE_TOO_LARGE", ToolStatus.RESPONSE_TOO_LARGE
                    )
                chunks.append(chunk)
        except CatalogError:
            raise
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise CatalogError("CATALOG_TIMEOUT", ToolStatus.TIMEOUT, retryable=True) from exc
        except httpx.TransportError as exc:
            raise CatalogError(
                "CATALOG_CONNECTION_ERROR", ToolStatus.FAILED, retryable=True
            ) from exc
        return b"".join(chunks)

    @staticmethod
    def _http_error(status_code: int) -> CatalogError:
        if status_code in (401, 403):
            return CatalogError("CATALOG_DENIED", ToolStatus.DENIED, http_status=status_code)
        if status_code in (400, 422):
            return CatalogError(
                "CATALOG_INVALID_INPUT", ToolStatus.INVALID_INPUT, http_status=status_code
            )
        if status_code == 404:
            # 端点或资源不存在，不是「特征不存在」；必须按不可用处理。
            return CatalogError(
                "CATALOG_NOT_FOUND", ToolStatus.FAILED, http_status=status_code
            )
        if status_code == 413:
            return CatalogError(
                "CATALOG_REQUEST_TOO_LARGE",
                ToolStatus.INVALID_INPUT,
                http_status=status_code,
            )
        if status_code == 429:
            return CatalogError(
                "CATALOG_RATE_LIMITED",
                ToolStatus.FAILED,
                retryable=True,
                http_status=status_code,
            )
        if 500 <= status_code < 600:
            return CatalogError(
                "CATALOG_UPSTREAM_UNAVAILABLE",
                ToolStatus.FAILED,
                retryable=True,
                http_status=status_code,
            )
        return CatalogError("CATALOG_HTTP_ERROR", ToolStatus.FAILED, http_status=status_code)


def catalog_record_summary(record: CatalogRecord) -> str:
    """把权威记录渲染为可核对的结构化摘要；字段值来自接口，不做推断。"""
    lines = [
        f"特征ID：{record.feature_id}",
        f"特征名：{record.feature_name}",
        f"状态：{record.status}",
    ]
    if record.display_name:
        lines.append(f"中文名：{record.display_name}")
    if record.version:
        lines.append(f"版本：{record.version}")
    if record.owner:
        lines.append(f"负责人：{record.owner}")
    if record.domain:
        lines.append(f"业务域：{record.domain}")
    storage = record.storage
    lines.append(f"存储类型：{storage.type}")
    if storage.offline_table:
        lines.append(f"离线表：{storage.offline_table}")
    if storage.online_index:
        lines.append(f"在线索引：{storage.online_index}")
    if record.lineage.upstream:
        lines.append("上游：" + "、".join(record.lineage.upstream))
    if record.lineage.downstream:
        lines.append("下游：" + "、".join(record.lineage.downstream))
    return "\n".join(lines)


def catalog_result_digest(result: CatalogResult) -> dict[str, Any]:
    """诊断用摘要：只保留定位与计数，不含完整元数据正文。"""
    return {
        "resolved_count": len(result.resolved),
        "similar_count": len(result.similar),
        "coverage_complete": result.coverage.complete,
        "missing_partitions": list(result.coverage.missing_partitions),
        "not_found": result.not_found,
        "insufficient_coverage": result.insufficient_coverage,
        "snapshot_version": result.coverage.snapshot_version,
        "upstream_trace_id": result.upstream_trace_id,
    }
