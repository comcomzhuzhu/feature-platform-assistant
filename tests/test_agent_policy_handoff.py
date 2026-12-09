"""driver 策略层 handoff 一等命令：显式转人工产出 HANDOFF，其他行为不变。"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from ai_service.contracts.agent import (
    AgentRequest,
    PrincipalContext,
    ReplyType,
)
from ai_service.runtime.driver import AgentDriver
from ai_service.runtime.policy import HANDOFF_EXPLICIT, PolicyEngine
from ai_service.runtime.tools import ToolRegistry
from ai_service.runtime.workflows import WorkflowId, WorkflowRegistry, WorkflowSpec
from ai_service.utils import utcnow


class _Sink:
    def __init__(self) -> None:
        self.events = []

    async def emit(self, event) -> None:
        self.events.append(event)


def _request(question: str) -> AgentRequest:
    return AgentRequest(
        request_id="run-1",
        trace_id="trace-1",
        turn_id="turn-1",
        run_id="run-1",
        attempt_no=1,
        conversation_id="conv-1",
        question=question,
        principal=PrincipalContext(principal_id="u-1", principal_type="user"),
        deadline_at=utcnow() + timedelta(seconds=30),
        cancellation_ref="lease-1",
    )


def _driver(workflows: WorkflowRegistry | None = None) -> AgentDriver:
    settings = SimpleNamespace(
        agent_run_budget_seconds=20.0,
        agent_max_model_calls=1,
        agent_max_tool_calls=2,
        agent_max_repairs=1,
    )
    return AgentDriver(
        settings=settings,
        workflows=workflows or WorkflowRegistry({}),
        tools=ToolRegistry(),
        draft_builder=object(),
        policy=PolicyEngine(),
    )


async def test_explicit_handoff_request_produces_handoff_outcome() -> None:
    sink = _Sink()
    outcome = await _driver().run(_request("请帮我转人工"), sink)

    assert outcome.outcome_type is ReplyType.HANDOFF
    assert outcome.handoff_reason == HANDOFF_EXPLICIT
    assert outcome.diagnostics["reason_code"] == "POLICY_HANDOFF"
    assert outcome.draft is None
    phases = [
        event.payload.get("to_phase")
        for event in sink.events
        if event.event_type.value == "PHASE_CHANGED"
    ]
    assert "GATHER" not in phases


async def test_non_handoff_smalltalk_behavior_is_unchanged() -> None:
    workflows = WorkflowRegistry(
        {
            WorkflowId.SMALLTALK: WorkflowSpec(
                WorkflowId.SMALLTALK, enabled=True, requires_knowledge=False
            )
        }
    )
    outcome = await _driver(workflows).run(_request("你好"), _Sink())

    assert outcome.outcome_type is ReplyType.ANSWER
    assert outcome.handoff_reason is None
