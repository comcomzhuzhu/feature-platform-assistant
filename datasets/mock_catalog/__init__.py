"""Mock 权威特征目录（仅联调；feature_set / QPS 为 SYNTHETIC）。

真实目录接入前，用本包验证 ``CatalogTool`` 的 HTTP 契约与否定语义。
不得把本包数据当作真实业务口径对外。
"""

from datasets.mock_catalog.data import (
    MOCK_SNAPSHOT_VERSION,
    CatalogEntry,
    load_entries,
    match_entries,
)

__all__ = [
    "MOCK_SNAPSHOT_VERSION",
    "CatalogEntry",
    "load_entries",
    "match_entries",
]
