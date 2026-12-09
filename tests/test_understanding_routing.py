"""理解层接线：快路径、LLM、fallback、开关关闭等价性与运行时 handoff 信号。"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from ai_service.contracts.agent import (
    AgentRequest,
    Aspect,
    HistoryMessage,
    IntentResult,
    PrincipalContext,
    ReplyType,
    TaskIntent,
)
from ai_service.contracts.claims import DECLINE_TEXT
from ai_service.runtime.driver import (
    _CLARIFY_MISSING_SUBJECT_EXISTENCE,
    AgentDriver,
)
from ai_service.runtime.policy import HANDOFF_CLARIFY_FAILED, PolicyEngine
from ai_service.runtime.tools import ToolRegistry
from ai_service.runtime.understanding import (
    ClarificationReason,
    ConversationUnderstanding,
    ShadowFallbackReason,
    ShadowResult,
)
from ai_service.runtime.workflows import WorkflowId, WorkflowRegistry, WorkflowSpec
from ai_service.utils import utcnow


class _Sink:
    def __init__(self) -> None:
        self.events = []

    async def emit(self, event) -> None:
        self.events.append(event)


class _FakeClassifier:
    def __init__(self, intent: IntentResult) -> None:
        self._intent = intent

    def classify(self, question: str) -> IntentResult:
        return self._intent


class _FakeUnderstanding:
    def __init__(self, result: ShadowResult | None = None, error=None) -> None:
        self._result = result
        self._error = error
        self.calls = 0
        self.records = 0

    async def understand(self, question: str, history=()):
        self.calls += 1
        if self._error is not None:
            raise self._error
        return self._result

    def record(self, result, *, run_id: str, turn_id: str) -> None:
        self.records += 1


def _result(understanding: ConversationUnderstanding | None, reason=None) -> ShadowResult:
    return ShadowResult(
        understanding=understanding,
        fallback_reason=reason,
        latency_ms=10,
        prompt_tokens=5,
        completion_tokens=3,
        model="fake",
    )


def _understanding(
    *,
    task: TaskIntent = TaskIntent.KNOWLEDGE_QA,
    aspects: list[Aspect] | None = None,
    out_of_scope: bool = False,
    needs_clarification: bool = False,
    reason: ClarificationReason | None = None,
) -> ConversationUnderstanding:
    return ConversationUnderstanding(
        task_intent=task,
        aspects=aspects or [],
        out_of_scope=out_of_scope,
        needs_clarification=needs_clarification,
        clarification_reason=reason,
        confidence=0.9,
    )


def _knowledge_intent() -> IntentResult:
    # 非快路径：knowledge_qa 无 existence / greeting / requirement 信号。
    return IntentResult(
        task_intent=TaskIntent.KNOWLEDGE_QA,
        confidence=0.4,
        provenance="rule",
        signals=["fallback"],
    )


def _request(question: str, history: list[HistoryMessage] | None = None) -> AgentRequest:
    return AgentRequest(
        request_id="run-1",
        trace_id="trace-1",
        turn_id="turn-1",
        run_id="run-1",
        attempt_no=1,
        conversation_id="conv-1",
        question=question,
        history=history or [],
        principal=PrincipalContext(principal_id="u-1", principal_type="user"),
        deadline_at=utcnow() + timedelta(seconds=30),
        cancellation_ref="lease-1",
    )


def _driver(
    *,
    routing: bool,
    understanding=None,
    classifier=None,
    workflows: WorkflowRegistry | None = None,
    catalog_available: bool = False,
) -> AgentDriver:
    settings = SimpleNamespace(
        agent_run_budget_seconds=20.0,
        agent_max_model_calls=1,
        agent_max_tool_calls=2,
        agent_max_repairs=1,
        agent_understand_routing_enabled=routing,
        agent_query_feature_enabled=catalog_available,
        catalog_base_url="http://catalog" if catalog_available else None,
        feature_qualifier_prefix_set=frozenset(),
    )
    return AgentDriver(
        settings=settings,
        classifier=classifier,
        workflows=workflows or WorkflowRegistry({}),
        tools=ToolRegistry(),
        draft_builder=object(),
        understanding_shadow=understanding,
        policy=PolicyEngine(),
    )


def _finished_payload(sink: _Sink) -> dict:
    events = [
        event
        for event in sink.events
        if event.event_type.value == "EXECUTION_FINISHED"
    ]
    assert events
    return events[-1].payload


def _smalltalk_registry() -> WorkflowRegistry:
    return WorkflowRegistry(
        {
            WorkflowId.SMALLTALK: WorkflowSpec(
                WorkflowId.SMALLTALK, enabled=True, requires_knowledge=False
            )
        }
    )


async def test_routing_disabled_never_calls_understanding() -> None:
    # 默认配置：routing 与 shadow 均关闭，因此不注入 UnderstandingShadow。
    driver = _driver(routing=False, understanding=None, workflows=_smalltalk_registry())
    sink = _Sink()
    outcome = await driver.run(_request("你好"), sink)

    assert outcome.outcome_type is ReplyType.ANSWER
    assert outcome.intent.provenance == "rule"
    # 开关关闭时事件 payload 与卡 D 逐字节一致（不新增字段）。
    assert "intent_provenance" not in _finished_payload(sink)


async def test_routing_fastpath_greeting_skips_llm() -> None:
    fake = _FakeUnderstanding(_result(_understanding(task=TaskIntent.SMALLTALK)))
    driver = _driver(
        routing=True, understanding=fake, workflows=_smalltalk_registry()
    )
    sink = _Sink()
    outcome = await driver.run(_request("你好"), sink)

    assert fake.calls == 0
    assert outcome.outcome_type is ReplyType.ANSWER
    assert _finished_payload(sink)["intent_provenance"] == "rule_fastpath"


async def test_routing_uses_llm_understanding() -> None:
    fake = _FakeUnderstanding(_result(_understanding(task=TaskIntent.SMALLTALK)))
    driver = _driver(
        routing=True,
        understanding=fake,
        classifier=_FakeClassifier(_knowledge_intent()),
        workflows=_smalltalk_registry(),
    )
    sink = _Sink()
    outcome = await driver.run(_request("谢谢"), sink)

    assert fake.calls == 1
    assert fake.records == 1
    assert outcome.outcome_type is ReplyType.ANSWER
    assert outcome.intent.provenance == "llm"
    payload = _finished_payload(sink)
    assert payload["intent_provenance"] == "llm"
    assert payload["understanding_fallback_reason"] is None


async def test_routing_timeout_falls_back_to_rule() -> None:
    fake = _FakeUnderstanding(
        _result(None, ShadowFallbackReason.TIMEOUT)
    )
    driver = _driver(
        routing=True,
        understanding=fake,
        classifier=_FakeClassifier(_knowledge_intent()),
    )
    sink = _Sink()
    outcome = await driver.run(_request("谢谢"), sink)

    assert fake.calls == 1
    assert outcome.outcome_type is ReplyType.DECLINE
    assert outcome.intent.provenance == "rule"
    payload = _finished_payload(sink)
    assert payload["intent_provenance"] == "rule_fallback"
    assert payload["understanding_fallback_reason"] == "TIMEOUT"


async def test_routing_forbidden_content_falls_back_to_rule() -> None:
    fake = _FakeUnderstanding(
        _result(None, ShadowFallbackReason.FORBIDDEN_CONTENT)
    )
    driver = _driver(
        routing=True,
        understanding=fake,
        classifier=_FakeClassifier(_knowledge_intent()),
    )
    sink = _Sink()
    await driver.run(_request("谢谢"), sink)

    payload = _finished_payload(sink)
    assert payload["intent_provenance"] == "rule_fallback"
    assert payload["understanding_fallback_reason"] == "FORBIDDEN_CONTENT"


async def test_routing_llm_out_of_scope_declines() -> None:
    fake = _FakeUnderstanding(
        _result(_understanding(task=TaskIntent.KNOWLEDGE_QA, out_of_scope=True))
    )
    driver = _driver(
        routing=True,
        understanding=fake,
        classifier=_FakeClassifier(_knowledge_intent()),
    )
    sink = _Sink()
    outcome = await driver.run(_request("总结一下公司组织架构"), sink)

    assert outcome.outcome_type is ReplyType.DECLINE
    assert _finished_payload(sink)["intent_provenance"] == "llm"
    from ai_service.contracts.claims import render_outcome

    assert render_outcome(outcome).text == DECLINE_TEXT


async def test_routing_llm_missing_subject_uses_service_fixed_question() -> None:
    fake = _FakeUnderstanding(
        _result(
            _understanding(
                task=TaskIntent.FEATURE_CONSULTATION,
                aspects=[Aspect.DEFINITION],
                needs_clarification=True,
                reason=ClarificationReason.MISSING_SUBJECT,
            )
        )
    )
    driver = _driver(
        routing=True,
        understanding=fake,
        classifier=_FakeClassifier(_knowledge_intent()),
    )
    outcome = await driver.run(_request("我想了解这个特征"), _Sink())

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.intent.clarification_question == "请提供具体特征名。"


async def test_routing_llm_existence_missing_subject_uses_existence_question() -> None:
    fake = _FakeUnderstanding(
        _result(
            _understanding(
                task=TaskIntent.FEATURE_CONSULTATION,
                aspects=[Aspect.EXISTENCE],
                needs_clarification=True,
                reason=ClarificationReason.MISSING_SUBJECT,
            )
        )
    )
    driver = _driver(
        routing=True,
        understanding=fake,
        classifier=_FakeClassifier(_knowledge_intent()),
        catalog_available=True,
    )
    outcome = await driver.run(_request("这个特征在不在"), _Sink())

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert (
        outcome.intent.clarification_question == _CLARIFY_MISSING_SUBJECT_EXISTENCE
    )


async def test_routing_clarification_failures_trigger_handoff() -> None:
    history = [
        HistoryMessage(role="assistant", content="请提供具体特征名。"),
        HistoryMessage(role="assistant", content="请提供具体特征名。"),
    ]
    fake = _FakeUnderstanding(_result(_understanding(task=TaskIntent.SMALLTALK)))
    driver = _driver(
        routing=True, understanding=fake, workflows=_smalltalk_registry()
    )
    outcome = await driver.run(_request("你好", history), _Sink())

    assert outcome.outcome_type is ReplyType.HANDOFF
    assert outcome.handoff_reason == HANDOFF_CLARIFY_FAILED
    assert fake.calls == 0


async def test_routing_disabled_ignores_clarification_failure_signal() -> None:
    history = [
        HistoryMessage(role="assistant", content="请提供具体特征名。"),
        HistoryMessage(role="assistant", content="请提供具体特征名。"),
    ]
    driver = _driver(
        routing=False, understanding=None, workflows=_smalltalk_registry()
    )
    outcome = await driver.run(_request("你好", history), _Sink())

    assert outcome.outcome_type is ReplyType.ANSWER
