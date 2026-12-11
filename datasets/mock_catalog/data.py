"""从 ``datasets/feature_csv/*.csv`` 加载 mock 目录记录并做 token 匹配。

数据只读；``feature_set`` 与 ``qps`` 由 ``feature_id`` 哈希确定性生成，
响应中标注 ``SYNTHETIC``，不得当作真实业务口径。
"""

from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

MOCK_SNAPSHOT_VERSION = "mock-catalog-20261210"
DATA_DIR = Path(__file__).resolve().parents[1] / "feature_csv"

_TOKEN_SPLIT = re.compile(r"[_./\-\s]+")
_ALIAS_SPLIT = re.compile(r"[,，、;；]+")


@dataclass(frozen=True)
class CatalogEntry:
    """一条 mock 目录记录；权威事实字段全部来自 CSV。"""

    feature_id: str
    feature_name: str
    display_name: str = ""
    aliases: tuple[str, ...] = ()
    status: str = "UNKNOWN"
    version: str = ""
    owner: str = ""
    domain: str = ""
    description: str = ""
    unit: str = ""
    data_type: str = ""
    granularity: str = ""
    window: str = ""
    source_table: str = ""
    resource_id: str = ""
    trust: str = ""
    visibility: str = ""
    doc_url: str = ""
    feature_set: str = ""
    qps: int = 0
    synthetic_fields: tuple[str, ...] = field(
        default=("feature_set", "qps"), compare=False
    )

    def to_response(self) -> dict[str, object]:
        """转换为目录接口记录；SYNTHETIC 字段显式列出。"""

        return {
            "feature_id": self.feature_id,
            "feature_name": self.feature_name,
            "display_name": self.display_name,
            "aliases": list(self.aliases),
            "status": self.status,
            "version": self.version or None,
            "owner": self.owner or None,
            "domain": self.domain or None,
            "description": self.description or None,
            "feature_set": self.feature_set or None,
            "qps": self.qps,
            "resource_id": self.resource_id or None,
            "granularity": self.granularity or None,
            "window": self.window or None,
            "data_type": self.data_type or None,
            "unit": self.unit or None,
            "doc_url": self.doc_url or None,
            "trust": self.trust or None,
            "visibility": self.visibility or None,
            "storage": {
                "type": "OFFLINE_TABLE" if self.source_table else "OTHER",
                "offline_table": self.source_table or None,
                "online_index": None,
            },
            "synthetic_fields": list(self.synthetic_fields),
        }


def _text(row: dict[str, str], key: str) -> str:
    return (row.get(key) or "").strip()


def _split_aliases(value: str) -> tuple[str, ...]:
    return tuple(
        item.strip() for item in _ALIAS_SPLIT.split(value) if item.strip()
    )


def _synthetic_feature_set(feature_id: str) -> str:
    digest = hashlib.sha256(feature_id.encode("utf-8")).hexdigest()[:10]
    return f"SYNTHETIC_FS_{digest.upper()}"


def _synthetic_qps(feature_id: str) -> int:
    digest = hashlib.sha256(feature_id.encode("utf-8")).hexdigest()
    return 1 + int(digest[:8], 16) % 5000


def _entry_from_row(row: dict[str, str]) -> CatalogEntry | None:
    feature_id = _text(row, "特征ID")
    feature_name = _text(row, "特征名")
    if not feature_id or not feature_name:
        return None
    return CatalogEntry(
        feature_id=feature_id[:255],
        feature_name=feature_name[:255],
        display_name=_text(row, "中文名")[:255],
        aliases=_split_aliases(_text(row, "别名")),
        status=_text(row, "状态")[:32] or "UNKNOWN",
        version=_text(row, "资料版本")[:64],
        owner=_text(row, "负责人")[:255],
        domain=_text(row, "业务域")[:128],
        description=_text(row, "特征含义")[:2000],
        unit=_text(row, "单位")[:32],
        data_type=_text(row, "数据类型")[:64],
        granularity=_text(row, "统计粒度")[:64],
        window=_text(row, "统计窗口")[:64],
        source_table=_text(row, "来源表")[:255],
        resource_id=_text(row, "资源ID")[:255],
        trust=_text(row, "可信等级")[:32],
        visibility=_text(row, "可见范围")[:32],
        doc_url=_text(row, "文档链接")[:512],
        feature_set=_synthetic_feature_set(feature_id),
        qps=_synthetic_qps(feature_id),
    )


def load_entries(data_dir: Path | None = None) -> list[CatalogEntry]:
    """读取全部 CSV；文件缺失返回空列表，由调用方决定如何处理。"""

    directory = data_dir or DATA_DIR
    if not directory.exists():
        return []
    entries: list[CatalogEntry] = []
    seen: set[str] = set()
    for path in sorted(directory.glob("*.csv")):
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                entry = _entry_from_row(row)
                if entry is None or entry.feature_id in seen:
                    continue
                seen.add(entry.feature_id)
                entries.append(entry)
    return entries


def tokenize(value: str) -> tuple[str, ...]:
    """按 ``_`` / ``.`` / ``-`` / 空白分词；中文别名保持整词。"""

    return tuple(
        token for token in _TOKEN_SPLIT.split(value.strip().lower()) if token
    )


def _score(ref: str, entry: CatalogEntry, *, exact_only: bool = False) -> int:
    query = ref.strip().lower()
    if not query:
        return 0
    candidates = (entry.feature_name, entry.feature_id, *entry.aliases)
    if any(query == candidate.strip().lower() for candidate in candidates):
        return 100
    if exact_only:
        return 0
    query_tokens = set(tokenize(ref))
    if not query_tokens:
        return 0
    best = 0
    for candidate in candidates:
        candidate_tokens = set(tokenize(candidate))
        if not candidate_tokens:
            continue
        if query_tokens <= candidate_tokens:
            # 全 token 命中：候选越短越精确。
            best = max(best, 50 + len(query_tokens) * 10 // len(candidate_tokens))
            continue
        overlap = len(query_tokens & candidate_tokens)
        if overlap:
            best = max(best, overlap)
    return best


def match_entries(
    entries: list[CatalogEntry],
    refs: list[str],
    *,
    resource_ids: tuple[str, ...] = (),
    feature_domains: tuple[str, ...] = (),
    limit: int = 20,
    exact_only: bool = False,
) -> list[CatalogEntry]:
    """按 token 匹配多个 refs；同一 feature_id 去重，按分数降序。

    ``exact_only=True`` 只接受 feature_name / feature_id / 别名的全等命中，
    是权威核验的默认口径：模糊命中不得被当作「目录命中」。
    """

    allowed_resources = set(resource_ids)
    allowed_domains = set(feature_domains)
    scored: dict[str, tuple[int, CatalogEntry]] = {}
    for ref in refs:
        for entry in entries:
            if allowed_resources and entry.resource_id not in allowed_resources:
                continue
            if allowed_domains and entry.domain not in allowed_domains:
                continue
            score = _score(ref, entry, exact_only=exact_only)
            if score <= 0:
                continue
            current = scored.get(entry.feature_id)
            if current is None or score > current[0]:
                scored[entry.feature_id] = (score, entry)
    ordered = sorted(
        scored.values(),
        key=lambda item: (-item[0], item[1].feature_name),
    )
    return [entry for _, entry in ordered[: max(1, limit)]]
