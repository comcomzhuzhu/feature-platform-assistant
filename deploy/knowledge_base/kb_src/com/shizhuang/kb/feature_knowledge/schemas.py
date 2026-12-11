"""特征知识的中立数据契约。

本模块不依赖 LangGraph、Milvus 或 Session Service；导入器与检索 API 共用，
避免两个项目复制字段含义。时间统一使用带时区的 ISO 8601 字符串。
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SourceType = Literal["FEISHU_DOC", "TICKET", "CODE", "SQL", "MANUAL"]
TrustLevel = Literal["authoritative", "trusted", "unverified"]
Visibility = Literal["PUBLIC", "INTERNAL", "RESTRICTED"]

_MISSING = {"", "unknown", "null", "none", "nan", "无", "未知", "空"}


def clean_text(value: Any) -> str:
    """将单元格/JSON 值转成去首尾空白的文本；常见空值统一为空串。"""
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value).strip()
    return "" if text.lower() in _MISSING else text


def content_hash(content: str | bytes) -> str:
    """返回可用于 source_version 的稳定 SHA-256 内容哈希。"""
    payload = content.encode("utf-8") if isinstance(content, str) else content
    return hashlib.sha256(payload).hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_name(value: str) -> str:
    """归一化特征名/别名，用于精确召回；不改变展示用原始名称。

    NFKC 统一全角字符，点号与连字符等边界统一为下划线。限定名的表前缀
    由 :func:`normalize_feature_ref` 处理；本函数保留完整名称，避免盲目
    删除本身含点号/业务前缀的名称。
    """
    text = unicodedata.normalize("NFKC", clean_text(value)).lower()
    normalized = re.sub(r"[^0-9a-z_\u4e00-\u9fff.]+", "_", text)
    normalized = normalized.replace(".", "_")
    return re.sub(r"_+", "_", normalized).strip("_")


def normalize_feature_ref(
    value: str, *, qualifier_prefixes: frozenset[str] | set[str] | None = None
) -> str:
    """解析可能带库表前缀的字段引用，返回字段本身的规范名。

    三段及以上 ``db.table.column`` 取最后一段；两段 ``table.column`` 只有
    左段在 ``qualifier_prefixes``（或环境 ``FEATURE_QUALIFIER_PREFIXES``）
    登记时才去前缀。未登记的 ``User.Feature`` 保留为 ``User_Feature``，
    避免误删业务前缀。
    """
    raw = unicodedata.normalize("NFKC", clean_text(value))
    parts = [part.strip() for part in raw.split(".") if part.strip()]
    known_prefixes = qualifier_prefixes
    if known_prefixes is None:
        from com.shizhuang.kb.config.config import FeatureKnowledgeConfig

        known_prefixes = FeatureKnowledgeConfig.feature_qualifier_prefixes
    if len(parts) >= 3 and all(
        re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", part) for part in parts
    ):
        raw = parts[-1]
    elif (
        len(parts) == 2
        and parts[0].lower() in {item.lower() for item in known_prefixes}
        and all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", part) for part in parts)
    ):
        raw = parts[-1]
    return normalize_name(raw)


def normalize_status(value: Any) -> str:
    """将中英文状态归一为 ACTIVE/DEPRECATED/UNKNOWN。"""
    text = clean_text(value).lower()
    if any(word in text for word in ("废弃", "下线", "停用", "deprecated", "retired", "inactive")):
        return "DEPRECATED"
    if any(word in text for word in ("启用", "在线", "生效", "active", "online", "enabled")):
        return "ACTIVE"
    return "UNKNOWN"


def derive_feature_key(feature_domain: str, normalized_name: str) -> str:
    """无权威 feature_id 时派生可读、可跨来源聚合的候选身份。"""
    domain = normalize_name(feature_domain) or "_default"
    name = normalize_name(normalized_name)
    return f"derived:{domain}:{name}" if name else ""


class FeatureKnowledgeRecord(BaseModel):
    """一条可独立检索的知识切片。

    ``source_id`` 标识来源文档/文件/工单，``chunk_id`` 标识其中的具体片段。
    同一 source 的所有 chunk 共享 source_version；版本未知时使用正文哈希。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_type: SourceType
    source_id: str = Field(min_length=1, max_length=255)
    source_version: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=512)
    content: str = Field(min_length=1, max_length=60000)
    chunk_id: str = Field(min_length=1, max_length=255)
    feature_id: str = Field(default="", max_length=255)
    display_name: str = Field(default="", max_length=255)
    status: str = Field(default="UNKNOWN", max_length=32)
    feature_key: str = Field(default="", max_length=512)
    feature_names: list[str] = Field(default_factory=list, max_length=100)
    aliases: list[str] = Field(default_factory=list, max_length=100)
    feature_domain: str = Field(default="", max_length=128)
    resource_id: str = Field(default="", max_length=255)
    owner: str = Field(default="", max_length=255)
    doc_url: str = Field(default="", max_length=1024)
    trust: TrustLevel = "trusted"
    visibility: Visibility = "INTERNAL"
    updated_at: str = Field(default_factory=utc_now_iso, max_length=64)
    observed_at: str = Field(default_factory=utc_now_iso, max_length=64)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("feature_names", "aliases")
    @classmethod
    def clean_names(cls, values: list[str]) -> list[str]:
        """去空、去重并保持原始顺序。"""
        result: list[str] = []
        seen: set[str] = set()
        for value in values:
            text = clean_text(value)
            key = normalize_name(text)
            if text and key not in seen:
                seen.add(key)
                result.append(text)
        return result

    @model_validator(mode="after")
    def validate_version_and_trust(self) -> "FeatureKnowledgeRecord":
        """未验证资料不得伪装成权威；正式引用必须具有真实版本。"""
        if not self.source_version.strip():
            raise ValueError("source_version 不能为空")
        if self.trust == "authoritative" and self.source_type not in {
            "CODE",
            "SQL",
            "MANUAL",
        }:
            raise ValueError("authoritative 仅用于已登记的代码/SQL/正式人工口径")
        self.status = normalize_status(self.status)
        if not self.feature_key and self.feature_names:
            primary = normalize_feature_ref(self.feature_names[0])
            self.feature_key = (
                f"id:{self.feature_id}"
                if self.feature_id
                else derive_feature_key(self.feature_domain, primary)
            )
        if not self.display_name and self.aliases:
            self.display_name = self.aliases[0]
        return self

    def search_text(self) -> str:
        """构造向量化文本，显式加入特征名和别名，避免代码字段被语义检索淹没。"""
        names = "、".join(dict.fromkeys(self.feature_names + self.aliases))
        prefix = f"特征名：{names}\n" if names else ""
        return f"{prefix}{self.title}\n{self.content}"

    def to_milvus_dict(self) -> dict[str, Any]:
        """转换为 Milvus 标量字段；metadata 以 JSON 字符串保存。"""
        data = self.model_dump(mode="json")
        data["feature_names"] = "\n".join(self.feature_names)
        data["aliases"] = "\n".join(self.aliases)
        data["metadata_json"] = json.dumps(
            self.metadata, ensure_ascii=False, sort_keys=True, default=str
        )
        data.pop("metadata", None)
        data["search_text"] = self.search_text()
        return data


class ImportFailure(BaseModel):
    row: int | str
    source: str
    error: str


class ImportReport(BaseModel):
    collection: str
    total: int = 0
    imported: int = 0
    skipped: int = 0
    failed: int = 0
    chunks: int = 0
    failures: list[ImportFailure] = Field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
