"""特征知识只读检索：精确名称召回 + 稠密/稀疏混合召回。

不生成答案、不调用 HyDE/联网/图谱、不写会话历史。当前集合只保存每个
source 的最新版本，因此 as_of 仅做资料更新时间过滤，不是完整历史快照。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pymilvus import WeightedRanker

from com.shizhuang.kb.feature_knowledge.schemas import (
    derive_feature_key,
    normalize_feature_ref,
    normalize_name,
    normalize_status,
)
from com.shizhuang.kb.feature_knowledge.storage import (
    FeatureCollectionNotConfigured,
    feature_collection_name,
)
from com.shizhuang.kb.tool import milvus_client as milvus_tool
from com.shizhuang.kb.tool.json_format import json_format
from com.shizhuang.kb.tool.logger import logger

OUTPUT_FIELDS = [
    "source_type", "source_id", "source_version", "title", "content", "chunk_id",
    "feature_id", "display_name", "status", "feature_key",
    "feature_name", "feature_names", "aliases", "feature_domain", "resource_id",
    "owner", "doc_url", "trust", "visibility", "updated_at", "observed_at",
    "metadata_json",
]
MAX_TOP_K = 20
_CANDIDATE_LIMIT = 20


class RetrieveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=MAX_TOP_K)
    feature_ref: str | None = Field(default=None, max_length=256)
    feature_key: str | None = Field(default=None, max_length=512)
    feature_id: str | None = Field(default=None, max_length=255)
    source_types: list[str] | None = Field(default=None, max_length=20)
    feature_domains: list[str] | None = Field(default=None, max_length=50)
    resource_ids: list[str] | None = Field(default=None, max_length=100)
    as_of: datetime | None = None

    @field_validator("query")
    @classmethod
    def query_not_blank(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("query 不能为空白")
        return text

    @field_validator("as_of")
    @classmethod
    def normalize_as_of(cls, value: datetime | None) -> datetime | None:
        """不带时区的输入按 UTC 解释，避免与资料时间比较时类型不一致。"""
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    @field_validator("source_types")
    @classmethod
    def validate_source_types(cls, values: list[str] | None) -> list[str] | None:
        allowed = {"FEISHU_DOC", "TICKET", "CODE", "SQL", "MANUAL"}
        if values:
            invalid = set(values) - allowed
            if invalid:
                raise ValueError(f"不支持的 source_types：{sorted(invalid)}")
        return values


class RetrievalHit(BaseModel):
    source_type: str
    source_id: str
    doc_version: str = Field(min_length=1, max_length=64)
    title: str
    snippet: str
    url: str | None = None
    domain: str | None = None
    resource_id: str | None = None
    visibility: str = "INTERNAL"
    trust: str
    score: float | None = None
    chunk_id: str | None = None
    feature_id: str = ""
    display_name: str = ""
    status: str = "UNKNOWN"
    feature_key: str = ""
    feature_names: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    owner: str | None = None
    observed_at: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class Coverage(BaseModel):
    complete: bool = False
    queried_scope: dict[str, Any] = Field(default_factory=dict)
    missing_partitions: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class FeatureCandidate(BaseModel):
    """按 feature_key+resource 聚合的真实资料候选，不含 snippet。"""

    feature_key: str
    feature_id: str = ""
    display_name: str = ""
    feature_name: str = ""
    domain: str | None = None
    resource_id: str | None = None
    owner: str | None = None
    status: str = "UNKNOWN"
    statuses: list[str] = Field(default_factory=list)
    source_id: str
    doc_version: str
    title: str
    trust: str
    visibility: str
    score: float | None = None


class FeatureResolution(BaseModel):
    state: str = "NONE"  # NONE/UNIQUE/AMBIGUOUS/CONFLICT
    candidates: list[FeatureCandidate] = Field(default_factory=list, max_length=5)


class RetrieveResponse(BaseModel):
    hits: list[RetrievalHit]
    coverage: Coverage
    feature_resolution: FeatureResolution = Field(default_factory=FeatureResolution)


class RetrievalUpstreamError(RuntimeError):
    """向量模型或 Milvus 不可用；不能被当作空结果。"""


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')


def _in_expr(field: str, values: list[str] | None) -> str | None:
    if not values:
        return None
    escaped = [_escape(value) for value in values if value]
    return f"{field} in {json_format(escaped)}" if escaped else None


def build_filter(request: RetrieveRequest) -> str | None:
    """构造 Milvus 标量过滤；非空 scope 不会被忽略。"""
    clauses = [
        _in_expr("source_type", request.source_types),
        _in_expr("feature_domain", request.feature_domains),
        _in_expr("resource_id", request.resource_ids),
    ]
    if request.feature_key:
        clauses.append(f"feature_key == '{_escape(request.feature_key)}'")
    if request.feature_id:
        clauses.append(f"feature_id == '{_escape(request.feature_id)}'")
    # as_of 不在 Milvus 中做字符串比较：资料更新时间可能是哈希或任意文本，
    # 统一在召回后按可解析的 ISO 时间严格过滤。
    actual = [clause for clause in clauses if clause]
    return " and ".join(f"({clause})" for clause in actual) if actual else None


def _requested_names(request: RetrieveRequest) -> list[str]:
    raw = f"{request.feature_ref or ''} {request.query}"
    candidates = re.findall(r"[A-Za-z_][A-Za-z0-9_.]{2,128}|[\u4e00-\u9fff]{2,32}", raw)
    normalized = [normalize_feature_ref(item) for item in candidates]
    return list(dict.fromkeys(item for item in normalized if item))


def _hit_from_entity(entity: dict[str, Any], score: float | None) -> RetrievalHit:
    metadata: dict[str, Any] = {}
    try:
        import json

        raw_metadata = entity.get("metadata_json") or "{}"
        parsed = json.loads(raw_metadata)
        if isinstance(parsed, dict):
            metadata = parsed
    except (ValueError, TypeError):
        metadata = {}
    feature_names = [item for item in str(entity.get("feature_names") or "").splitlines() if item]
    aliases = [item for item in str(entity.get("aliases") or "").splitlines() if item]
    return RetrievalHit(
        source_type=entity.get("source_type") or "MANUAL",
        source_id=str(entity.get("source_id") or entity.get("id")),
        doc_version=entity.get("source_version") or "",
        title=(entity.get("title") or entity.get("feature_name") or "特征资料")[:255],
        snippet=(entity.get("content") or "")[:12000],
        url=(entity.get("doc_url") or None),
        domain=(entity.get("feature_domain") or None),
        resource_id=(entity.get("resource_id") or None),
        visibility=entity.get("visibility") or "INTERNAL",
        trust=entity.get("trust") or "unverified",
        score=score,
        chunk_id=entity.get("chunk_id"),
        feature_id=str(entity.get("feature_id") or ""),
        display_name=str(entity.get("display_name") or ""),
        status=normalize_status(entity.get("status") or "UNKNOWN"),
        feature_key=str(
            entity.get("feature_key")
            or (
                f"id:{entity.get('feature_id')}"
                if entity.get("feature_id")
                else derive_feature_key(
                    str(entity.get("feature_domain") or ""),
                    normalize_feature_ref(str(entity.get("feature_name") or "")),
                )
            )
        ),
        feature_names=feature_names,
        aliases=aliases,
        owner=entity.get("owner") or None,
        observed_at=entity.get("observed_at") or None,
        metadata=metadata,
    )


def aggregate_feature_candidates(hits: list[RetrievalHit]) -> FeatureResolution:
    """按 feature_key+resource 聚合 hits；状态冲突单独标记。"""
    grouped: dict[tuple[str, str], list[RetrievalHit]] = {}
    for hit in hits:
        key = hit.feature_key or derive_feature_key(
            hit.domain or "", normalize_feature_ref(hit.title)
        )
        if not key:
            continue
        identity = (key, hit.resource_id or "")
        grouped.setdefault(identity, []).append(hit)

    candidates: list[FeatureCandidate] = []
    conflict = False
    for (key, resource_id), items in grouped.items():
        statuses = list(dict.fromkeys(item.status for item in items))
        if "ACTIVE" in statuses and "DEPRECATED" in statuses:
            status = "CONFLICT"
            conflict = True
        else:
            status = items[0].status
        representative = max(
            items,
            key=lambda item: (
                item.status == "ACTIVE",
                item.trust == "authoritative",
                item.trust == "trusted",
                item.score or 0.0,
            ),
        )
        primary_names = [
            name for item in items for name in item.feature_names if name
        ]
        candidates.append(
            FeatureCandidate(
                feature_key=key,
                feature_id=representative.feature_id,
                display_name=representative.display_name,
                feature_name=primary_names[0] if primary_names else representative.title,
                domain=representative.domain,
                resource_id=resource_id or None,
                owner=representative.owner,
                status=status,
                statuses=statuses,
                source_id=representative.source_id,
                doc_version=representative.doc_version,
                title=representative.title,
                trust=representative.trust,
                visibility=representative.visibility,
                score=representative.score,
            )
        )

    candidates.sort(
        key=lambda item: (
            item.status == "ACTIVE",
            item.trust == "authoritative",
            item.trust == "trusted",
            item.score or 0.0,
        ),
        reverse=True,
    )
    candidates = candidates[:5]
    if conflict:
        state = "CONFLICT"
    elif len(candidates) == 1:
        state = "UNIQUE"
    elif len(candidates) > 1:
        state = "AMBIGUOUS"
    else:
        state = "NONE"
    return FeatureResolution(state=state, candidates=candidates)


def _parse_time(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (ValueError, AttributeError):
        return None


def retrieve(
    request: RetrieveRequest,
    *,
    embedding_fn: Callable[[list[str]], dict[str, list[Any]]] | None = None,
    client=None,
    collection_name: str | None = None,
) -> RetrieveResponse:
    """执行同步检索；外部异常向上抛出，由 API 映射为 5xx/504。"""
    collection = collection_name or feature_collection_name()
    if embedding_fn is None:
        from com.shizhuang.kb.tool.get_bge_embeddings import get_bge_embedding

        embedding_fn = get_bge_embedding
    try:
        if client is None:
            client = milvus_tool.get_milvus_client()
        collection_exists = client.has_collection(collection)
    except Exception as exc:
        raise RetrievalUpstreamError("无法检查特征集合或连接 Milvus") from exc
    if not collection_exists:
        raise FeatureCollectionNotConfigured(f"特征集合不存在：{collection}")

    expr = build_filter(request)
    query_text = request.query if request.feature_ref is None else f"{request.feature_ref} {request.query}"
    requested_names = _requested_names(request)
    exact_entities: list[dict[str, Any]] = []
    if requested_names and hasattr(client, "query"):
        # 名称直查不依赖向量候选，避免下划线字段在语义召回中漏检。
        name_clauses = []
        for name in requested_names[:3]:
            escaped = _escape(name)
            name_clauses.append(f"feature_name_norm == '{escaped}'")
            name_clauses.append(f"alias_norms like '%{escaped}%'")
        exact_expr = " or ".join(name_clauses)
        # feature_ref 是召回增强信号，不是权威目录查询；即使名称抽取有噪声，
        # 也不能把向量路的其他真实命中过滤掉。标量 scope 过滤仍同时生效。
        if expr:
            exact_expr = f"({expr}) and ({exact_expr})"
        try:
            exact_entities = client.query(
                collection_name=collection,
                filter=exact_expr,
                output_fields=OUTPUT_FIELDS + ["updated_at", "id"],
                limit=MAX_TOP_K,
            )
        except Exception as exc:  # noqa: BLE001 - 名称路是增强召回，失败时降级到向量路
            # 名称查询失败不能拖垮可用的向量路；记录类型后继续混合召回。
            logger.warning("[feature-retrieve] 名称直查失败：%s", type(exc).__name__)

    try:
        encoded = embedding_fn([query_text])
        reqs = milvus_tool.get_search_reqs(
            dense_data=[encoded["dense"][0]],
            sparse_data=[encoded["sparse"][0]],
            dense_anns_field="dense_vector",
            sparse_anns_field="sparse_vector",
            limit=_CANDIDATE_LIMIT,
            expr=expr,
        )
        raw_results = client.hybrid_search(
            collection_name=collection,
            reqs=reqs,
            output_fields=OUTPUT_FIELDS + ["updated_at"],
            ranker=WeightedRanker(0.6, 0.4),
            limit=_CANDIDATE_LIMIT,
        )
    except Exception as exc:
        raise RetrievalUpstreamError(f"特征检索上游失败：{type(exc).__name__}") from exc

    fused: dict[str, tuple[dict[str, Any], float]] = {}
    for entity in exact_entities:
        key = str(entity.get("id") or f"{entity.get('source_id')}:{entity.get('chunk_id')}")
        fused[key] = (entity, 0.5)
    for rank, item in enumerate(raw_results[0], start=1):
        entity = {**(item.get("entity") or {}), "id": item.get("id") or (item.get("entity") or {}).get("id")}
        key = str(entity.get("id") or f"{entity.get('source_id')}:{entity.get('chunk_id')}")
        # 排名融合：向量距离只用于同一路结果，RRF 避免依赖不同分数尺度。
        rrf = 1.0 / (60 + rank)
        if key in fused:
            old_entity, old_score = fused[key]
            fused[key] = (old_entity, old_score + rrf)
        else:
            fused[key] = (entity, rrf)

    # 显式特征名精确命中加权；名称归一化后比较，支持大小写/连字符差异。
    requested = set(_requested_names(request))
    normalized_query = normalize_name(query_text)
    for key, (entity, score) in list(fused.items()):
        names = {
            normalize_name(value)
            for value in [
                entity.get("feature_name", ""),
                *(str(entity.get("feature_names") or "").splitlines()),
                *(str(entity.get("aliases") or "").splitlines()),
            ]
            if value
        }
        exact = requested & names
        substring = {name for name in names if name and name in normalized_query}
        matched = exact | substring
        if matched:
            fused[key] = (entity, score + 0.25 + 0.05 * min(len(matched), 3))

    ordered = sorted(fused.values(), key=lambda pair: pair[1], reverse=True)
    hits: list[RetrievalHit] = []
    # 先用完整候选集做身份聚合，再按请求 top_k 截断 hits；否则同一 key 的
    # 多个 chunk 可能占满 top5，让其他域/资源在消歧前隐形。
    for entity, score in ordered:
        source_id = str(entity.get("source_id") or entity.get("id") or "")
        if not str(entity.get("source_version") or "").strip():
            logger.warning("[feature-retrieve] 跳过无版本证据 source=%s", source_id)
            continue
        # as_of 的标量比较对 ISO 字符串有效；无法解析的时间不能冒充历史事实。
        if request.as_of is not None:
            updated = _parse_time(str(entity.get("updated_at") or ""))
            if updated is None or updated > request.as_of:
                continue
        hit = _hit_from_entity(entity, score)
        hits.append(hit)

    notes = ["当前仅保存每个 source 的最新版本；as_of 是更新时间过滤，不是完整历史快照。"]
    resolution = aggregate_feature_candidates(hits)
    hits = hits[: request.top_k]
    return RetrieveResponse(
        hits=hits,
        feature_resolution=resolution,
        coverage=Coverage(
            complete=False,
            queried_scope={
                "top_k": request.top_k,
                "source_types": request.source_types or [],
                "feature_domains": request.feature_domains or [],
                "resource_ids": request.resource_ids or [],
                "as_of": request.as_of.isoformat() if request.as_of else None,
                "collection": collection,
            },
            missing_partitions=[],
            notes=notes,
        ),
    )
