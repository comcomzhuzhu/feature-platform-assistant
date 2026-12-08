"""具名只读工具：静态注册表、授权校验与 Fake Adapter。

安全边界：
- 模型不能提供 URL / method / header / 任意 query；
- 调用前校验 enabled、risk_level、required_permissions、resource policy 与 deadline；
- 401/403 不得降级成空结果；超时、超限、schema 非法均有稳定 ToolStatus。
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel

from ai_service.contracts.agent import (
    Coverage,
    Evidence,
    EvidenceKind,
    QueryFeatureInput,
    QueryFeatureOutput,
    SearchKnowledgeInput,
    SearchKnowledgeOutput,
    ToolContext,
    ToolResult,
    ToolRiskLevel,
    ToolSpec,
    ToolStatus,
    ToolUsage,
)
from ai_service.catalog import (
    INSUFFICIENT_COVERAGE,
    CatalogError,
    CatalogProvider,
    HttpCatalogClient,
    PlaceholderCatalog,
    catalog_record_summary,
    catalog_result_digest,
)
from ai_service.retrieval import (
    HttpRagRetrieval,
    PlaceholderRetrieval,
    RagRetrievalError,
    RetrievalBatch,
    RetrievalCitation,
    RetrievalProvider,
)
from ai_service.settings import AIServiceSettings, get_ai_settings
from ai_service.utils import new_id, utcnow


class ToolAdapter(Protocol):
    spec: ToolSpec

    async def execute(self, tool_input: BaseModel, context: ToolContext) -> ToolResult: ...


class CancellationChecker(Protocol):
    async def is_cancelled(self, cancellation_ref: str) -> bool: ...


class ToolNotAvailableError(RuntimeError):
    """工具未注册或未启用；Driver 必须停止后续调用。"""


@dataclass
class ToolRegistry:
    _adapters: dict[str, ToolAdapter] = field(default_factory=dict)
    _policies: dict[str, Callable[[ToolContext], bool]] = field(default_factory=dict)

    def register(self, adapter: ToolAdapter) -> None:
        spec = adapter.spec
        if spec.risk_level is not ToolRiskLevel.LOW:
            raise ValueError(f"MVP 只允许 LOW 风险工具：{spec.name}")
        self._adapters[spec.name] = adapter

    def get(self, name: str) -> ToolAdapter | None:
        return self._adapters.get(name)

    def register_policy(
        self, policy_id: str, predicate: Callable[[ToolContext], bool]
    ) -> None:
        self._policies[policy_id] = predicate

    def authorize_policy(self, policy_id: str, context: ToolContext) -> bool:
        predicate = self._policies.get(policy_id)
        return bool(predicate and predicate(context))

    def names(self) -> list[str]:
        return sorted(self._adapters)


class ToolExecutor:
    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    async def execute(
        self,
        tool_name: str,
        tool_input: BaseModel | dict,
        context: ToolContext,
        *,
        cancellation: CancellationChecker | None = None,
        tool_call_id: str | None = None,
    ) -> ToolResult:
        tool_call_id = tool_call_id or new_id("tc")
        adapter = self._registry.get(tool_name)
        if adapter is None or not adapter.spec.enabled:
            return self._error(
                tool_call_id,
                tool_name,
                ToolStatus.DENIED,
                "TOOL_DISABLED",
            )
        spec = adapter.spec
        if spec.risk_level is not ToolRiskLevel.LOW:
            return self._error(tool_call_id, tool_name, ToolStatus.DENIED, "TOOL_RISK_DENIED")
        if not set(spec.required_permissions).issubset(context.principal.permission_codes):
            return self._error(
                tool_call_id, tool_name, ToolStatus.DENIED, "PERMISSION_DENIED"
            )
        if not self._registry.authorize_policy(spec.resource_policy_id, context):
            return self._error(
                tool_call_id, tool_name, ToolStatus.DENIED, "RESOURCE_POLICY_DENIED"
            )
        if not isinstance(tool_input, BaseModel):
            return self._error(
                tool_call_id, tool_name, ToolStatus.INVALID_INPUT, "INVALID_TOOL_INPUT"
            )
        if context.deadline_at <= utcnow():
            return self._error(tool_call_id, tool_name, ToolStatus.TIMEOUT, "DEADLINE_EXCEEDED")
        if cancellation is not None and await cancellation.is_cancelled(
            context.cancellation_ref
        ):
            return self._error(tool_call_id, tool_name, ToolStatus.DENIED, "CANCELLED")

        started = time.monotonic()
        try:
            result = await adapter.execute(tool_input, context)
        except TimeoutError:
            return self._error(
                tool_call_id, tool_name, ToolStatus.TIMEOUT, "TOOL_TIMEOUT", retryable=True
            )
        except Exception:  # noqa: BLE001 - 工具失败必须转稳定状态，不冒泡成 500
            return self._error(
                tool_call_id, tool_name, ToolStatus.FAILED, "TOOL_EXCEPTION", retryable=True
            )

        evidence_ids = [item.evidence_id for item in result.evidence]
        if len(evidence_ids) != len(set(evidence_ids)):
            return self._error(
                tool_call_id,
                tool_name,
                ToolStatus.FAILED,
                "DUPLICATE_EVIDENCE_ID",
            )
        if result.status is ToolStatus.OK and not result.evidence:
            return self._error(
                tool_call_id, tool_name, ToolStatus.FAILED, "EMPTY_OK_RESULT"
            )
        duration_ms = int((time.monotonic() - started) * 1000)
        evidence = [
            item
            if item.tool_call_id
            else item.model_copy(update={"tool_call_id": tool_call_id})
            for item in result.evidence
        ]
        return result.model_copy(
            update={
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "evidence": evidence,
                "usage": result.usage
                or ToolUsage(duration_ms=duration_ms),
            }
        )

    @staticmethod
    def _error(
        tool_call_id: str,
        tool_name: str,
        status: ToolStatus,
        error_code: str,
        *,
        retryable: bool = False,
    ) -> ToolResult:
        return ToolResult(
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            status=status,
            error_code=error_code,
            retryable=retryable,
        )


def map_http_status(
    status_code: int, *, not_found_is_empty: bool = False
) -> tuple[ToolStatus, bool]:
    """HTTP 状态码 → (ToolStatus, retryable)，遵循契约 13.6 的映射表。"""
    if 200 <= status_code < 300:
        return ToolStatus.OK, False
    if status_code in (400, 422):
        return ToolStatus.INVALID_INPUT, False
    if status_code in (401, 403):
        return ToolStatus.DENIED, False
    if status_code == 404:
        return (ToolStatus.EMPTY, False) if not_found_is_empty else (ToolStatus.FAILED, False)
    if status_code in (408, 429):
        return ToolStatus.FAILED, True
    if 500 <= status_code < 600:
        return ToolStatus.FAILED, True
    return ToolStatus.FAILED, False


# ---------------------------------------------------------------- Adapter

# 单次检索可接受的最大命中数；超过即视为下游响应超限，不能伪装成完整结果。
_MAX_RETRIEVAL_ITEMS = 20


def normalize_rag_coverage(raw: object) -> dict:
    """把上游 RAG coverage 归一化为可审计的三态判定。

    - ``COMPLETE``：明确 ``complete=True``、无缺失分片、无部分失败；只表示
      当前检索范围足以支持“未检索到证据”，绝不证明特征不存在。
    - ``INCOMPLETE``：明确不完整、存在缺失分片、部分失败或字段非法。
    - ``NOT_REPORTED``：旧适配器完全未提供 coverage；不能当作完整覆盖。

    非 dict 或类型错误按 ``INCOMPLETE`` 处理，避免损坏数据被解释成空结果。
    """
    if raw is None or raw == {}:
        state = "NOT_REPORTED"
        complete = False
        missing: list[str] = []
        reasons = ["coverage_not_reported"]
        partial_failure = False
    elif not isinstance(raw, dict):
        state = "INCOMPLETE"
        complete = False
        missing = []
        reasons = ["coverage_invalid"]
        partial_failure = True
    else:
        raw_complete = raw.get("complete")
        missing_raw = raw.get("missing_partitions", [])
        missing = (
            [str(item)[:200] for item in missing_raw[:20] if isinstance(item, (str, int))]
            if isinstance(missing_raw, list)
            else []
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
        elif partial_raw is None:
            partial_failure = False
        else:
            partial_failure = True
        valid_complete = isinstance(raw_complete, bool)
        valid_missing = isinstance(missing_raw, list) and all(
            isinstance(item, (str, int)) and not isinstance(item, bool)
            for item in missing_raw
        )
        invalid = not valid_complete or not valid_missing
        complete = raw_complete is True and not invalid
        reasons = []
        if not valid_complete:
            reasons.append("complete_invalid")
        elif not raw_complete:
            reasons.append("complete_false")
        if not valid_missing:
            reasons.append("missing_partitions_invalid")
        elif missing_raw:
            reasons.append("missing_partitions")
        if partial_failure:
            reasons.append("partial_failure")
        state = (
            "COMPLETE"
            if complete and not missing and not partial_failure
            else "INCOMPLETE"
        )
    return {
        "state": state,
        "complete": state == "COMPLETE",
        "missing_partitions": missing,
        "partial_failure": partial_failure,
        "reasons": reasons,
    }


def _filter_values(value: str | list[str] | None) -> set[str]:
    """把服务端注入的 filter 归一化为集合；空值表示不限制。"""
    if isinstance(value, str):
        return {value} if value else set()
    if isinstance(value, list):
        return {str(item) for item in value if str(item)}
    return set()


class SearchKnowledgeAdapter:
    """把现有 RetrievalProvider 的 Citation 归一化为 Evidence。"""

    spec = ToolSpec(
        name="search_knowledge",
        version="1",
        input_schema_ref="SearchKnowledgeInput",
        output_schema_ref="SearchKnowledgeOutput",
        required_permissions=[],
        resource_policy_id="kb_read_v1",
        risk_level=ToolRiskLevel.LOW,
        authority_scope=[],
        principal_mode="delegated_user",
        allowed_hosts=[],
        enabled=False,
    )

    def __init__(
        self,
        retrieval: RetrievalProvider | None = None,
        *,
        enabled: bool = False,
    ) -> None:
        self._retrieval = retrieval or PlaceholderRetrieval()
        self.spec = self.spec.model_copy(update={"enabled": enabled})

    async def execute(
        self, tool_input: BaseModel, context: ToolContext
    ) -> ToolResult:
        payload = SearchKnowledgeInput.model_validate(tool_input)
        started = time.monotonic()
        try:
            retrieved = await self._retrieval.search(
                question=payload.query,
                top_k=payload.top_k,
                filters=payload.filters,
                deadline_at=context.deadline_at,
            )
        except RagRetrievalError as exc:
            return ToolResult(
                tool_call_id="",
                tool_name=self.spec.name,
                status=exc.status,
                error_code=exc.code,
                retryable=exc.retryable,
                diagnostics={
                    "duration_ms": self._elapsed_ms(started),
                    "upstream_count": None,
                    "returned_count": 0,
                    "candidates": [],
                },
            )
        except Exception:
            # 非 RAG 适配器异常交给 ToolExecutor 统一映射；补充耗时供其失败诊断。
            raise
        batch = (
            retrieved
            if isinstance(retrieved, RetrievalBatch)
            else RetrievalBatch(citations=list(retrieved))
        )
        filters = payload.filters
        allowed_source_types = _filter_values(filters.get("source_types"))
        allowed_domains = _filter_values(filters.get("feature_domains"))
        allowed_resources = _filter_values(filters.get("resource_ids"))
        can_read_restricted = "knowledge:restricted" in context.principal.permission_codes

        kept: list[RetrievalCitation] = []
        candidates: list[dict] = []
        filter_counts = {
            "source_type_filtered": 0,
            "domain_filtered": 0,
            "resource_filtered": 0,
            "visibility_filtered": 0,
        }
        for citation in batch.citations:
            disposition = self._disposition(
                citation,
                allowed_source_types=allowed_source_types,
                allowed_domains=allowed_domains,
                allowed_resources=allowed_resources,
                can_read_restricted=can_read_restricted,
            )
            if disposition == "RETURNED":
                kept.append(citation)
            else:
                filter_counts[disposition.lower()] += 1
            if len(candidates) < 10:
                candidates.append(self._candidate_summary(citation, disposition))

        if len(kept) > _MAX_RETRIEVAL_ITEMS:
            return ToolResult(
                tool_call_id="",
                tool_name=self.spec.name,
                status=ToolStatus.RESPONSE_TOO_LARGE,
                error_code="RESPONSE_TOO_LARGE",
                diagnostics={
                    "duration_ms": self._elapsed_ms(started),
                    "upstream_count": len(batch.citations),
                    "returned_count": 0,
                    "filtered_count": sum(filter_counts.values()),
                    "over_limit": len(kept),
                    "rejected_count": len(kept),
                    **filter_counts,
                    "candidates": candidates,
                    "coverage": self._safe_coverage(batch.coverage),
                },
            )
        evidence = [self._to_evidence(item) for item in kept]
        citation_payloads = [
            {
                **item.model_dump(mode="json"),
                "evidence_id": evidence[index].evidence_id,
            }
            for index, item in enumerate(kept)
        ]
        status = ToolStatus.OK if evidence else ToolStatus.EMPTY
        coverage_state = normalize_rag_coverage(batch.coverage)
        output = SearchKnowledgeOutput(
            status=status,
            items=evidence,
            coverage=Coverage(
                complete=coverage_state["complete"],
                queried_scope={
                    "top_k": payload.top_k,
                    "filters": payload.filters,
                    "coverage_state": coverage_state["state"],
                    "degraded_reasons": coverage_state["reasons"],
                },
                missing_partitions=coverage_state["missing_partitions"],
            ),
            error_code=(
                "INSUFFICIENT_COVERAGE"
                if not evidence and coverage_state["state"] == "INCOMPLETE"
                else None
            ),
        )
        diagnostics = {
            "duration_ms": self._elapsed_ms(started),
            "upstream_count": (
                batch.upstream_count
                if batch.upstream_count is not None
                else len(batch.citations)
            ),
            "returned_count": len(evidence),
            "filtered_count": len(batch.citations) - len(kept),
            "over_limit": 0,
            "rejected_count": 0,
            **filter_counts,
            "candidates": candidates,
            "coverage": {
                **self._safe_coverage(batch.coverage),
                **coverage_state,
            },
            "coverage_state": coverage_state["state"],
            "top_scores": [item.score for item in batch.citations[:5]],
            "upstream_trace_id": batch.upstream_trace_id,
        }
        return ToolResult(
            tool_call_id="",
            tool_name=self.spec.name,
            status=status,
            output=output.model_dump(mode="json"),
            evidence=evidence,
            citations=citation_payloads,
            coverage=output.coverage,
            error_code=output.error_code,
            usage=ToolUsage(duration_ms=diagnostics["duration_ms"]),
            diagnostics=diagnostics,
        )

    @staticmethod
    def _elapsed_ms(started: float) -> int:
        return max(0, int((time.monotonic() - started) * 1000))

    @staticmethod
    def _disposition(
        citation: RetrievalCitation,
        *,
        allowed_source_types: set[str],
        allowed_domains: set[str],
        allowed_resources: set[str],
        can_read_restricted: bool,
    ) -> str:
        """按固定优先级给出首个过滤原因；顺序与历史过滤链一致。"""
        if allowed_source_types and citation.source_type not in allowed_source_types:
            return "SOURCE_TYPE_FILTERED"
        if allowed_domains and citation.domain not in allowed_domains:
            return "DOMAIN_FILTERED"
        if allowed_resources and citation.resource_id not in allowed_resources:
            return "RESOURCE_FILTERED"
        if citation.visibility == "RESTRICTED" and not can_read_restricted:
            return "VISIBILITY_FILTERED"
        return "RETURNED"

    @staticmethod
    def _candidate_summary(citation: RetrievalCitation, disposition: str) -> dict:
        snippet = citation.snippet or ""
        return {
            "source_id": citation.source_id,
            "source_type": citation.source_type,
            "title": citation.title,
            "doc_version": citation.doc_version,
            "score": citation.score,
            "trust": citation.trust,
            "visibility": citation.visibility,
            "disposition": disposition,
            # 身份/状态字段必须与导出器白名单同名，否则评测样本看不到召回对象。
            "feature_key": citation.feature_key,
            "feature_id": citation.feature_id,
            "display_name": citation.display_name,
            "domain": citation.domain,
            "resource_id": citation.resource_id,
            "status": citation.status,
            "owner": citation.owner,
            "snippet_chars": len(snippet),
            "snippet_sha256_16": hashlib.sha256(snippet.encode("utf-8")).hexdigest()[:16],
        }

    @staticmethod
    def _safe_coverage(coverage: dict) -> dict:
        """只保留可 JSON 持久化的 coverage 摘要，限制集合/备注长度。"""
        if not isinstance(coverage, dict):
            return {}
        scope = coverage.get("queried_scope")
        if not isinstance(scope, dict):
            scope = {}
        return {
            "complete": bool(coverage.get("complete", False)),
            "queried_scope": {
                str(key)[:80]: str(value)[:200]
                for key, value in list(scope.items())[:20]
                if isinstance(key, (str, int, float, bool))
            },
            "missing_partitions": [
                str(item)[:200] for item in coverage.get("missing_partitions", [])[:20]
            ]
            if isinstance(coverage.get("missing_partitions"), list)
            else [],
        }

    @staticmethod
    def _to_evidence(citation: RetrievalCitation) -> Evidence:
        return Evidence(
            evidence_id=new_id("ev"),
            kind=EvidenceKind.RAG_CHUNK,
            source_id=citation.source_id,
            source_version=citation.doc_version,
            title=citation.title,
            snippet=citation.snippet,
            url=citation.url,
            source_type=citation.source_type,
            visibility=citation.visibility,
            observed_at=citation.observed_at or utcnow(),
            trust=citation.trust,
        )


class StaticSearchKnowledgeAdapter:
    """契约测试用：返回固定 Evidence，不访问网络或真实知识库。"""

    spec = SearchKnowledgeAdapter.spec.model_copy(update={"enabled": True})

    def __init__(
        self,
        items: Sequence[Evidence],
        *,
        status: ToolStatus | None = None,
        error_code: str | None = None,
        retryable: bool = False,
        spec: ToolSpec | None = None,
    ) -> None:
        self.items = list(items)
        self.status = status or (ToolStatus.OK if items else ToolStatus.EMPTY)
        self.error_code = error_code
        self.retryable = retryable
        if spec is not None:
            self.spec = spec

    async def execute(
        self, tool_input: BaseModel, context: ToolContext
    ) -> ToolResult:
        SearchKnowledgeInput.model_validate(tool_input)
        return ToolResult(
            tool_call_id="",
            tool_name=self.spec.name,
            status=self.status,
            evidence=self.items,
            coverage=Coverage(complete=False),
            error_code=self.error_code,
            retryable=self.retryable,
        )


class DisabledQueryFeatureAdapter:
    """query_feature 契约占位：MVP 永远返回 NOT_IMPLEMENTED，不伪造目录数据。"""

    spec = ToolSpec(
        name="query_feature",
        version="1",
        input_schema_ref="QueryFeatureInput",
        output_schema_ref="QueryFeatureOutput",
        required_permissions=[],
        resource_policy_id="NONE",
        risk_level=ToolRiskLevel.LOW,
        authority_scope=[],
        principal_mode="service",
        allowed_hosts=[],
        enabled=False,
    )

    async def execute(
        self, tool_input: BaseModel, context: ToolContext
    ) -> ToolResult:
        QueryFeatureInput.model_validate(tool_input)
        output = QueryFeatureOutput(
            status=ToolStatus.NOT_IMPLEMENTED,
            coverage=Coverage(complete=False),
            error_code="FEATURE_CATALOG_NOT_AVAILABLE",
        )
        return ToolResult(
            tool_call_id="",
            tool_name=self.spec.name,
            status=ToolStatus.NOT_IMPLEMENTED,
            output=output.model_dump(mode="json"),
            coverage=output.coverage,
            error_code=output.error_code,
        )


class QueryFeatureAdapter:
    """权威特征目录查询：命中产出 CATALOG_RECORD 证据，不伪造目录数据。

    ``not_found``（平台确认无此特征）与 ``insufficient_coverage``（覆盖不完整）
    都返回 EMPTY，但只有后者带 ``INSUFFICIENT_COVERAGE`` 错误码，
    上层据此禁止否定结论并降级或转人工。
    """

    spec = ToolSpec(
        name="query_feature",
        version="1",
        input_schema_ref="QueryFeatureInput",
        output_schema_ref="QueryFeatureOutput",
        required_permissions=[],
        resource_policy_id="NONE",
        risk_level=ToolRiskLevel.LOW,
        authority_scope=[],
        principal_mode="service",
        allowed_hosts=[],
        enabled=False,
    )

    def __init__(
        self,
        catalog: CatalogProvider | None = None,
        *,
        enabled: bool = False,
    ) -> None:
        self._catalog = catalog or PlaceholderCatalog()
        self.spec = self.spec.model_copy(update={"enabled": enabled})

    async def execute(
        self, tool_input: BaseModel, context: ToolContext
    ) -> ToolResult:
        payload = QueryFeatureInput.model_validate(tool_input)
        started = time.monotonic()
        try:
            result = await self._catalog.resolve(
                refs=[payload.feature_ref],
                resource_id=payload.scope,
                as_of=payload.as_of,
                include_similar=True,
                deadline_at=context.deadline_at,
            )
        except CatalogError as exc:
            coverage = Coverage(complete=False)
            output = QueryFeatureOutput(
                status=exc.status, coverage=coverage, error_code=exc.code
            )
            return ToolResult(
                tool_call_id="",
                tool_name=self.spec.name,
                status=exc.status,
                output=output.model_dump(mode="json"),
                coverage=coverage,
                error_code=exc.code,
                retryable=exc.retryable,
                diagnostics={"duration_ms": self._elapsed_ms(started)},
            )

        snapshot_version = result.coverage.snapshot_version
        evidence = [
            self._to_evidence(record, snapshot_version=snapshot_version)
            for record in result.resolved
        ]
        coverage = Coverage(
            complete=result.coverage.complete,
            queried_scope={
                "refs": [payload.feature_ref],
                "resource_id": payload.scope,
                "queried_scopes": list(result.coverage.queried_scopes),
                "snapshot_version": snapshot_version,
                "as_of": (
                    result.coverage.as_of.isoformat()
                    if result.coverage.as_of is not None
                    else None
                ),
            },
            missing_partitions=list(result.coverage.missing_partitions),
        )
        error_code = INSUFFICIENT_COVERAGE if result.insufficient_coverage else None
        status = ToolStatus.OK if evidence else ToolStatus.EMPTY
        output = QueryFeatureOutput(
            status=status, items=evidence, coverage=coverage, error_code=error_code
        )
        diagnostics = {
            "duration_ms": self._elapsed_ms(started),
            **catalog_result_digest(result),
            "resolved": [
                {
                    "feature_id": item.feature_id,
                    "feature_name": item.feature_name,
                    "display_name": item.display_name,
                    "aliases": item.aliases[:10],
                    "status": item.status,
                    "version": item.version,
                }
                for item in result.resolved[:20]
            ],
            "similar": [
                {
                    "feature_id": item.feature_id,
                    "feature_name": item.feature_name,
                    "display_name": item.display_name,
                    "status": item.status,
                    "similarity": item.similarity,
                    "reason": item.reason,
                }
                for item in result.similar[:5]
            ],
        }
        return ToolResult(
            tool_call_id="",
            tool_name=self.spec.name,
            status=status,
            output=output.model_dump(mode="json"),
            evidence=evidence,
            coverage=coverage,
            error_code=error_code,
            usage=ToolUsage(duration_ms=diagnostics["duration_ms"]),
            diagnostics=diagnostics,
        )

    @staticmethod
    def _elapsed_ms(started: float) -> int:
        return max(0, int((time.monotonic() - started) * 1000))

    @staticmethod
    def _to_evidence(record, *, snapshot_version: str | None = None) -> Evidence:
        return Evidence(
            evidence_id=new_id("ev"),
            kind=EvidenceKind.CATALOG_RECORD,
            source_id=record.feature_id,
            source_version=record.version or snapshot_version,
            title=record.feature_name,
            snippet=catalog_record_summary(record),
            url=None,
            source_type="PLATFORM_API",
            visibility="INTERNAL",
            observed_at=record.updated_at or utcnow(),
            trust="authoritative",
        )


def build_default_tool_registry(
    settings: AIServiceSettings | None = None,
    *,
    retrieval: RetrievalProvider | None = None,
    catalog: CatalogProvider | None = None,
) -> ToolRegistry:
    settings = settings or get_ai_settings()
    if retrieval is None and settings.agent_search_knowledge_enabled:
        retrieval = HttpRagRetrieval.from_settings(settings)
    catalog_enabled = bool(getattr(settings, "agent_query_feature_enabled", False))
    if catalog is None and catalog_enabled:
        catalog = HttpCatalogClient.from_settings(settings)
    registry = ToolRegistry()
    registry.register(
        SearchKnowledgeAdapter(
            retrieval, enabled=settings.agent_search_knowledge_enabled
        )
    )
    if catalog_enabled:
        registry.register(QueryFeatureAdapter(catalog, enabled=True))
    else:
        registry.register(DisabledQueryFeatureAdapter())
    registry.register_policy(
        "kb_read_v1",
        lambda context: "knowledge:read" in context.principal.permission_codes,
    )
    # 权威目录使用服务身份只读调用，不做用户级资源策略；网络与 token 负责访问控制。
    registry.register_policy("NONE", lambda _context: True)
    return registry
