"""AI-Service 进程级共享 HTTP 客户端。

按网络边界拆分实例：模型、RAG、目录各自保留独立的 ``trust_env`` 配置，
Session 内部事件/租约沿用环境代理。超时仍由每次请求按 deadline 计算，
这里只负责连接池复用。实例由 FastAPI lifespan 创建和关闭。
"""

from __future__ import annotations

import httpx

from ai_service.settings import AIServiceSettings


class SharedHttpClients:
    """持有四个长生命周期 client；注入各适配器后不由适配器关闭。"""

    def __init__(self, settings: AIServiceSettings) -> None:
        self.model = httpx.AsyncClient(trust_env=settings.ai_model_trust_env_proxy)
        self.rag = httpx.AsyncClient(trust_env=settings.rag_trust_env_proxy)
        self.catalog = httpx.AsyncClient(trust_env=settings.catalog_trust_env_proxy)
        # 内部 Session 调用历史上使用 httpx 默认 trust_env=True，保持原行为。
        self.internal = httpx.AsyncClient()

    async def close(self) -> None:
        """关闭全部连接池；单个关闭异常不阻止其余客户端释放。"""
        first_error: Exception | None = None
        for client in (self.model, self.rag, self.catalog, self.internal):
            try:
                await client.aclose()
            except Exception as exc:  # noqa: BLE001 - 关闭时必须继续释放其余连接
                first_error = first_error or exc
        if first_error is not None:
            raise first_error
