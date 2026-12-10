"""只读工具适配器（R4）：catalog / rag；SOP 走 rag 受控查询。

不得承担：写副作用、产任意 URL/SQL。
"""

from ai_service.tools.base import (
    CatalogCoverage,
    CoverageState,
    RagCoverage,
    ToolResult,
    ToolStatus,
)
from ai_service.tools.catalog import CatalogTool
from ai_service.tools.rag import (
    SOP_COLLECTION_PLACEHOLDER,
    SOP_DOCUMENT_PLACEHOLDER,
    RagTool,
    normalize_rag_coverage,
)

__all__ = [
    "SOP_COLLECTION_PLACEHOLDER",
    "SOP_DOCUMENT_PLACEHOLDER",
    "CatalogCoverage",
    "CatalogTool",
    "CoverageState",
    "RagCoverage",
    "RagTool",
    "ToolResult",
    "ToolStatus",
    "normalize_rag_coverage",
]
