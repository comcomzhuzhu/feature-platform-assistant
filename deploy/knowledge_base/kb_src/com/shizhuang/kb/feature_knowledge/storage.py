"""特征知识的 Milvus 集合与幂等写入。

与现有 kb_chunks_parenting 完全隔离；未显式配置 FEATURE_CHUNKS_COLLECTION
时直接失败，不回退到任何通用知识集合。
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Callable

from pymilvus import DataType

from com.shizhuang.kb.config.config import FeatureKnowledgeConfig
from com.shizhuang.kb.feature_knowledge.schemas import (
    FeatureKnowledgeRecord,
    normalize_name,
)
from com.shizhuang.kb.tool.logger import logger
from com.shizhuang.kb.tool.milvus_client import ensure_collection

EMBED_BATCH_SIZE = 3
_SCALAR_FIELDS: dict[str, int] = {
    "source_type": 32,
    "source_id": 512,
    "source_version": 128,
    "title": 2048,
    "content": 65535,
    "chunk_id": 255,
    "feature_id": 512,
    "display_name": 1024,
    "status": 32,
    "feature_key": 1024,
    "feature_name": 512,
    "feature_name_norm": 512,
    "alias_norms": 16384,
    "feature_names": 16384,
    "aliases": 16384,
    "feature_domain": 128,
    "resource_id": 512,
    "owner": 512,
    "doc_url": 1024,
    "trust": 32,
    "visibility": 32,
    "updated_at": 64,
    "observed_at": 64,
    "metadata_json": 65535,
    "search_text": 65535,
}


class FeatureCollectionNotConfigured(RuntimeError):
    """未配置独立特征集合。"""


def feature_collection_name() -> str:
    name = FeatureKnowledgeConfig.chunks_collection
    if not name:
        raise FeatureCollectionNotConfigured(
            "FEATURE_CHUNKS_COLLECTION 未配置；禁止回退到 CHUNKS_COLLECTION"
        )
    return name


def _clip(value: Any, max_bytes: int) -> str:
    """按 UTF-8 字节截断，避免中文超过 Milvus VARCHAR 上限。"""
    text = "" if value is None else str(value)
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes - 2:
        return text
    return encoded[: max_bytes - 2].decode("utf-8", errors="ignore")


def build_schema(client):
    schema = client.create_schema(auto_id=True)
    schema.add_field(field_name="id", datatype=DataType.INT64, is_primary=True)
    for name, max_length in _SCALAR_FIELDS.items():
        schema.add_field(
            field_name=name, datatype=DataType.VARCHAR, max_length=max_length
        )
    schema.add_field(
        field_name="dense_vector", datatype=DataType.FLOAT_VECTOR, dim=1024
    ).add_field(
        field_name="sparse_vector", datatype=DataType.SPARSE_FLOAT_VECTOR
    )
    return schema


def build_index_params(client):
    params = client.prepare_index_params()
    params.add_index(
        field_name="dense_vector",
        index_name="feature_dense_vector_index",
        index_type="IVF_FLAT",
        metric_type="COSINE",
        params={"nlist": 128, "nprobe": 10},
    )
    params.add_index(
        field_name="sparse_vector",
        index_name="feature_sparse_vector_index",
        index_type="SPARSE_INVERTED_INDEX",
        metric_type="IP",
    )
    return params


def _record_to_row(record: FeatureKnowledgeRecord) -> dict[str, Any]:
    data = record.to_milvus_dict()
    data["feature_name"] = record.feature_names[0] if record.feature_names else ""
    data["feature_name_norm"] = normalize_name(data["feature_name"])
    data["alias_norms"] = "\n".join(normalize_name(item) for item in record.aliases)
    data["search_text"] = record.search_text()
    for field, max_length in _SCALAR_FIELDS.items():
        data[field] = _clip(data.get(field, ""), max_length)
    return data


def _escape_expr(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')


def source_filter(source_id: str) -> str:
    return f"source_id == '{_escape_expr(source_id)}'"


def import_records(
    records: list[FeatureKnowledgeRecord],
    *,
    embedding_fn: Callable[[list[str]], dict[str, list[Any]]] | None = None,
    client=None,
    collection_name: str | None = None,
) -> int:
    """按 source_id 删除当前切片后写入新版本，返回写入 chunk 数。

    向量编码在删除前完成，避免模型失败时先清掉旧数据。Milvus 删除与插入
    不是跨 source 事务，导入报告需如实反映可能的部分失败。
    """
    if not records:
        return 0
    collection = collection_name or feature_collection_name()
    if embedding_fn is None:
        from com.shizhuang.kb.tool.get_bge_embeddings import get_bge_embedding

        embedding_fn = get_bge_embedding
    if client is None:
        client = ensure_collection(collection, build_schema, build_index_params)

    by_source: dict[str, list[FeatureKnowledgeRecord]] = defaultdict(list)
    for record in records:
        by_source[record.source_id].append(record)

    rows: list[dict[str, Any]] = []
    for source_id, source_records in by_source.items():
        vectors = {"dense": [], "sparse": []}
        for start in range(0, len(source_records), EMBED_BATCH_SIZE):
            batch = source_records[start : start + EMBED_BATCH_SIZE]
            encoded = embedding_fn([item.search_text() for item in batch])
            if len(encoded["dense"]) != len(batch) or len(encoded["sparse"]) != len(batch):
                raise ValueError(f"embedding 返回数量与批次不一致：source={source_id}")
            vectors["dense"].extend(encoded["dense"])
            vectors["sparse"].extend(encoded["sparse"])

        source_rows = []
        for index, record in enumerate(source_records):
            row = _record_to_row(record)
            row["dense_vector"] = vectors["dense"][index]
            row["sparse_vector"] = vectors["sparse"][index]
            source_rows.append(row)

        # 先编码再替换；同一 source 的所有 chunk 共享版本。
        client.delete(collection_name=collection, filter=source_filter(source_id))
        client.insert(collection_name=collection, data=source_rows)
        rows.extend(source_rows)
        logger.info(
            "[feature-import] source=%s version=%s chunks=%s",
            source_id,
            source_records[0].source_version[:16],
            len(source_rows),
        )
    return len(rows)


def records_from_json(path: str) -> list[FeatureKnowledgeRecord]:
    """测试/调试用：从 JSON 数组恢复记录，不读取或写入真实向量。"""
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    return [FeatureKnowledgeRecord.model_validate(item) for item in payload]
