"""回答编排：检索 → 生成 → 生成后校验。

接入真实能力时替换构造参数中的检索实现与模型实现：
    RetrievalProvider  -> 飞书文档 / 历史工单 / 代码 / SQL 的混合检索
    ChatModel          -> 真实大模型客户端（必须返回 AssistantReply）

生成后校验（P0）：
- 回答不能为空或纯空白；
- 模型返回的每条引用必须来自本次检索结果，防止编造来源。
"""

from collections.abc import Sequence

from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.infrastructure.model_client import (
    ChatModel,
    OpenAICompatibleChatModel,
    PlaceholderChatModel,
)
from feature_assistant.infrastructure.retrieval import PlaceholderRetrieval, RetrievalProvider
from feature_assistant.schemas import AssistantReply, Citation


class AnswerService:
    def __init__(self, retrieval: RetrievalProvider, model: ChatModel) -> None:
        self._retrieval = retrieval
        self._model = model

    async def answer(
        self,
        *,
        question: str,
        history: Sequence[str],
        inputs: Sequence[str] | None = None,
    ) -> AssistantReply:
        citations = await self._retrieval.search(question=question, top_k=5)
        reply = await self._model.answer(
            question=question,
            history=history,
            citations=citations,
            inputs=inputs,
        )
        self._validate(reply, retrieved=citations)
        return reply

    @staticmethod
    def _validate(reply: AssistantReply, *, retrieved: Sequence[Citation]) -> None:
        if not isinstance(reply, AssistantReply):
            raise TypeError("模型实现必须返回 schemas.AssistantReply")
        if not reply.answer.strip():
            raise ValueError("模型返回了空回答")

        allowed = {(item.source_id, item.doc_version) for item in retrieved}
        for citation in reply.citations:
            if (citation.source_id, citation.doc_version) not in allowed:
                raise ValueError(
                    f"模型返回了未检索到的引用：{citation.source_type} / {citation.source_id}"
                )


def build_answer_service(settings: Settings | None = None) -> AnswerService:
    settings = settings or get_settings()
    if settings.retrieval_provider != "placeholder":
        raise ValueError("当前仅实现了 placeholder retrieval，请先补充对应实现类")

    model: ChatModel
    if settings.model_provider == "placeholder":
        model = PlaceholderChatModel()
    elif settings.model_provider == "openai_compatible":
        if not settings.model_api_key:
            raise ValueError("MODEL_PROVIDER=openai_compatible 时必须配置 MODEL_API_KEY")
        model = OpenAICompatibleChatModel(
            base_url=settings.model_base_url,
            api_key=settings.model_api_key,
            model=settings.model_name,
            timeout=settings.model_timeout_seconds,
        )
    else:
        raise ValueError(f"未知 MODEL_PROVIDER：{settings.model_provider}")
    return AnswerService(PlaceholderRetrieval(), model)
