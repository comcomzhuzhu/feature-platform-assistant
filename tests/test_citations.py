"""合法 Agent 证据的引用落库；伪造 evidence 由 AI-Service claims 测试覆盖。"""

from httpx import AsyncClient

from ai_service.contracts.claim import AnswerDraft, Claim, ClaimKind
from ai_service.contracts.evidence import (
    Evidence,
    EvidenceKind,
    SourceType,
    Trust,
    Visibility,
)
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.schemas.agent_runtime import AgentOutcome, OutcomeType
from feature_assistant.worker.run_worker import RunWorker
from tests.auth_helpers import auth_headers
from tests.fake_agent_service import FakeAgentServiceClient


def _answer_outcome() -> AgentOutcome:
    evidence = Evidence(
        evidence_id="ev-doc-1",
        kind=EvidenceKind.RAG_CHUNK,
        source_type=SourceType.FEISHU_DOC,
        source_id="doc_1",
        source_version="v3",
        visibility=Visibility.INTERNAL,
        trust=Trust.TRUSTED,
        snippet="user_gender 取值 0/1/2",
        observed_at=utcnow(),
    )
    return AgentOutcome(
        outcome_type=OutcomeType.ANSWER,
        draft=AnswerDraft(
            claims=[
                Claim(
                    claim_id="claim-1",
                    kind=ClaimKind.DEFINITION,
                    text="user_gender 取值 0/1/2，详见用户画像特征口径 v3。",
                    evidence_ids=[evidence.evidence_id],
                )
            ]
        ),
        evidence=[evidence],
    )


async def test_valid_citation_is_persisted(client: AsyncClient, ask) -> None:
    worker = RunWorker(
        SessionFactory,
        get_settings(),
        FakeAgentServiceClient(
            _answer_outcome(),
            answer_text="user_gender 取值 0/1/2，详见用户画像特征口径 v3。[S1]",
        ),
    )
    asked = await ask("user_gender 的取值？")
    assert await worker.run_once() is True

    turn = (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers=auth_headers("algo-a"),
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
