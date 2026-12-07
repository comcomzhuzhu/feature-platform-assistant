"""生成后校验与引用落库。"""

import pytest
from httpx import AsyncClient

from feature_assistant.common.settings import get_settings
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.enums import KnowledgeSourceType
from feature_assistant.schemas import AssistantReply, Citation
from feature_assistant.services.answer_service import AnswerService
from feature_assistant.worker.run_worker import RunWorker
from tests.fake_agent_service import FakeAgentServiceClient


class _StaticRetrieval:
    async def search(self, *, question: str, top_k: int = 5) -> list[Citation]:
        return [
            Citation(
                source_type=KnowledgeSourceType.FEISHU_DOC,
                source_id="doc_1",
                title="用户画像特征口径 v3",
                doc_version="v3",
                snippet="user_gender 取值 0/1/2",
            )
        ]


class _FabricatingModel:
    async def answer(self, *, question, history, citations, inputs=None) -> AssistantReply:
        return AssistantReply(
            answer="引用了一个不存在的来源",
            citations=[
                Citation(
                    source_type=KnowledgeSourceType.FEISHU_DOC,
                    source_id="doc_999",
                    title="不存在的文档",
                    doc_version="v1",
                )
            ],
            generated_by="model",
        )


class _ValidModel:
    async def answer(self, *, question, history, citations, inputs=None) -> AssistantReply:
        return AssistantReply(
            answer="user_gender 取值 0/1/2，详见用户画像特征口径 v3。",
            citations=list(citations),
            generated_by="model",
        )


async def test_fabricated_citation_rejected() -> None:
    service = AnswerService(_StaticRetrieval(), _FabricatingModel())
    with pytest.raises(ValueError, match="未检索到的引用"):
        await service.answer(question="user_gender 的取值？", history=[])


async def test_valid_citation_is_persisted(client: AsyncClient, ask) -> None:
    worker = RunWorker(
        SessionFactory,
        get_settings(),
        FakeAgentServiceClient(AnswerService(_StaticRetrieval(), _ValidModel())),
    )
    asked = await ask("user_gender 的取值？")
    assert await worker.run_once() is True

    turn = (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers={"X-User-Id": "algo-a"},
        )
    ).json()
    assert turn["status"] == "COMPLETED"
    run = turn["runs"][0]
    assert run["status"] == "SUCCEEDED"
    assert len(run["citations"]) == 1
    citation = run["citations"][0]
    assert citation["source_id"] == "doc_1"
    assert citation["doc_version"] == "v3"
    assert citation["rank"] == 1
    assert citation["snippet"] == "user_gender 取值 0/1/2"
