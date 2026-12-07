"""测试用 Fake AI-Service 客户端：把旧 AnswerService 结果适配成契约 outcome。

生产 Worker 只能通过 HTTP 客户端调用独立 AI-Service；本文件仅用于测试，
不进入 feature_assistant 生产代码。
"""

from __future__ import annotations

from feature_assistant.common.utils import utcnow
from feature_assistant.schemas import AssistantReply
from feature_assistant.schemas.agent_runtime import (
    AgentExecutionResult,
    AgentOutcome,
    AnswerClaim,
    AnswerDraft,
    ClaimKind,
    Evidence,
    EvidenceKind,
    ExecutionFailure,
    IntentResult,
    ReplyType,
)
from feature_assistant.services.answer_service import AnswerService


def _intent() -> IntentResult:
    return IntentResult(
        task_intent="knowledge_qa",
        confidence=0.8,
        provenance="rule",
    )


class FakeAgentServiceClient:
    def __init__(self, answer_service: AnswerService) -> None:
        self._answer_service = answer_service

    async def execute(self, request) -> AgentExecutionResult:
        try:
            reply = await self._answer_service.answer(
                question=request.question,
                history=[item.content for item in request.history],
                inputs=request.inputs,
            )
        except Exception as exc:  # noqa: BLE001 - 模拟 AI-Service 结构化失败
            return AgentExecutionResult(
                failure=ExecutionFailure(
                    code="MODEL_UNAVAILABLE",
                    message=f"{type(exc).__name__}: {exc}"[:2000],
                    retryable=True,
                )
            )
        return AgentExecutionResult(outcome=self._to_outcome(reply))

    @staticmethod
    def _to_outcome(reply: AssistantReply) -> AgentOutcome:
        if not reply.citations:
            return AgentOutcome(
                outcome_type=ReplyType.DEGRADED,
                intent=_intent(),
                diagnostics={"message": reply.answer, "error_code": "NO_EVIDENCE"},
            )
        evidence = [
            Evidence(
                evidence_id=f"ev{index}",
                kind=EvidenceKind.RAG_CHUNK,
                source_id=citation.source_id,
                source_version=citation.doc_version or "UNVERSIONED",
                title=citation.title,
                snippet=citation.snippet,
                url=citation.url,
                observed_at=utcnow(),
                trust="trusted",
            )
            for index, citation in enumerate(reply.citations, start=1)
        ]
        return AgentOutcome(
            outcome_type=ReplyType.ANSWER,
            intent=_intent(),
            draft=AnswerDraft(
                claims=[
                    AnswerClaim(
                        claim_id="claim-1",
                        kind=ClaimKind.DEFINITION,
                        text=reply.answer,
                        evidence_ids=[item.evidence_id for item in evidence],
                    )
                ]
            ),
            evidence=evidence,
        )
