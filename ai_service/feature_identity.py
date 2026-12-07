"""特征引用规范化的轻量共享逻辑。

与 knowledge_base ``schemas.normalize_feature_ref`` 保持相同的确定性规则；
AI-Service 不依赖另一个项目的包路径，避免部署时跨仓库 import。
"""

from __future__ import annotations

import re
import unicodedata

# 与 knowledge_base ``schemas._MISSING`` 保持一致：这些字面量表示「没有值」，
# 不能当作特征名参与精确召回，否则两个仓库对同一输入会得到不同规范值。
_MISSING = {"", "unknown", "null", "none", "nan", "无", "未知", "空"}


def clean_text(value: str | None) -> str:
    """去首尾空白；常见空值字面量统一为空串（对齐 knowledge_base）。"""
    text = (value or "").strip()
    return "" if text.lower() in _MISSING else text


def normalize_feature_ref(
    value: str, *, qualifier_prefixes: frozenset[str] | set[str] | None = None
) -> str:
    """统一全角/大小写/分隔符；仅三段限定名或已登记两段表名去前缀。"""
    raw = unicodedata.normalize("NFKC", clean_text(value))
    parts = [part.strip() for part in raw.split(".") if part.strip()]
    known_prefixes = qualifier_prefixes or set()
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
    normalized = raw.lower().replace(".", "_")
    normalized = re.sub(r"[^0-9a-z_\u4e00-\u9fff]+", "_", normalized)
    return re.sub(r"_+", "_", normalized).strip("_")
