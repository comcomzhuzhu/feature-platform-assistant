"""知识检索（占位实现）。

后续替换点：实现 RetrievalProvider，把飞书文档、历史工单、人工答疑记录、
代码实现、接口文档接入 RAG；返回的每条 Citation 必须带 doc_version，
占位阶段返回空列表，绝不编造来源。
"""

from typing import Protocol

from feature_assistant.schemas import Citation


class RetrievalProvider(Protocol):
    async def search(self, *, question: str, top_k: int = 5) -> list[Citation]: ...


class PlaceholderRetrieval:
    async def search(self, *, question: str, top_k: int = 5) -> list[Citation]:
        return []
