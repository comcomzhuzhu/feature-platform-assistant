"""测试用 Fake AI-Service 客户端。

生产 Worker 只能通过 HTTP 客户端调用独立 AI-Service；本文件仅用于测试。
默认返回无证据降级，也可注入固定 outcome 或异常。
"""

from __future__ import annotations

from collections.abc import Callable

from ai_service.contracts.response import Citation
from feature_assistant.schemas.agent_runtime import (
    AgentExecutionResult,
    AgentOutcome,
    ExecutionFailure,
    OutcomeType,
)


def degraded_outcome(message: str = "当前资料未能核实这个问题。") -> AgentOutcome:
    """构造可正常结算的确定性 DEGRADED outcome。"""
    return AgentOutcome(
        outcome_type=OutcomeType.DEGRADED,
        diagnostics={"message": message, "error_code": "NO_EVIDENCE"},
    )


def _citations_for(outcome: AgentOutcome) -> list[Citation]:
    return [
        Citation(
            marker=f"S{rank}",
            evidence_id=item.evidence_id,
            source_type=item.source_type.value,
            source_id=item.source_id,
            source_version=item.source_version,
        )
        for rank, item in enumerate(outcome.evidence, start=1)
    ]


class FakeAgentServiceClient:
    def __init__(
        self,
        outcome: AgentOutcome | None = None,
        *,
        outcome_factory: Callable[[object], AgentOutcome] | None = None,
        failure: ExecutionFailure | None = None,
        error: Exception | None = None,
        answer_text: str | None = None,
        citations: list[Citation] | None = None,
    ) -> None:
        self._outcome = outcome or degraded_outcome()
        self._outcome_factory = outcome_factory
        self._failure = failure
        self._error = error
        self._answer_text = answer_text
        self._citations = citations

    async def execute(self, request) -> AgentExecutionResult:
        if self._error is not None:
            raise self._error
        if self._failure is not None:
            return AgentExecutionResult(failure=self._failure)
        outcome = (
            self._outcome_factory(request)
            if self._outcome_factory is not None
            else self._outcome
        )
        answer_text = self._answer_text
        if answer_text is None:
            answer_text = str(
                outcome.diagnostics.get("message") or "（测试回答）"
            )
        return AgentExecutionResult(
            outcome=outcome,
            answer_text=answer_text,
            citations=(
                self._citations
                if self._citations is not None
                else _citations_for(outcome)
            ),
        )


def unavailable_failure() -> ExecutionFailure:
    """构造 AI-Service 结构化执行失败。"""
    return ExecutionFailure(
        code="MODEL_UNAVAILABLE",
        message="fake model unavailable",
        retryable=True,
    )
