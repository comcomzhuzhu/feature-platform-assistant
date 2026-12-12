"""目标态运行时（R6）：薄状态机 + 预算 + 租约检查点 + 六段事件。

设计依据：``docs/agent-runtime-selection.md`` §9 / §10。

- 只有「进行中 / 已结算 / 已取消」三态；阶段语义由 ExecutionPlan 表达；
- 理解 1 次 + 生成 1 次模型调用，各自独立超时；repair 只在生成层；
- 租约检查点：理解前、工具前、生成前、结算前；不可确认即停止；
- 事件 durable ack 失败即终止；事件不是第二套状态机；
- PolicySignals 必须由调用方注入真实值，不使用 fail-safe 默认。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Callable, Protocol, Sequence

from ai_service.cancellation import LeaseSnapshot
from ai_service.contracts.event import EventType
from ai_service.contracts.outcome import Outcome, OutcomeType
from ai_service.contracts.plan import ClarificationQuestion, PlanTemplate
from ai_service.contracts.request import HistoryMessage, Request
from ai_service.execution import ClaimGenerator, ExecutionEngine, ExecutionResult
from ai_service.observability import EventEmitter, EventSinkFailure, metrics
from ai_service.policy import PolicyEngine, PolicySignals
from ai_service.render import AnswerRenderer, RenderedAnswer
from ai_service.tools.base import ToolStatus
from ai_service.understanding import UnderstandingService
from ai_service.utils import utcnow
from ai_service.verification import ClaimVerifier

logger = logging.getLogger(__name__)

_CANDIDATE_CLARIFICATIONS = frozenset(
    {
        ClarificationQuestion.MULTIPLE_NAMES,
        ClarificationQuestion.AMBIGUOUS_REFERENCE,
        # 理解层没抽出主体时也召回一次：模型判“缺少主体”不等于知识库里没有相关内容，
        # 列出候选至少让用户能继续，而不是只回一句“请提供特征名”。
        ClarificationQuestion.MISSING_SUBJECT,
    }
)


class RunState(StrEnum):
    RUNNING = "RUNNING"
    SETTLED = "SETTLED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class RuntimeBudget:
    """工具调用硬上限；模型调用固定为理解 1 次 + 生成 1 次。"""

    max_tool_calls: int = 2

    def __post_init__(self) -> None:
        if self.max_tool_calls < 2:
            raise ValueError("max_tool_calls 必须 >= 2")


@dataclass(frozen=True)
class RuntimeResult:
    state: RunState
    outcome: Outcome | None = None
    rendered: RenderedAnswer | None = None
    failure_code: str | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)


class SignalProvider(Protocol):
    def for_request(self, request: Request) -> PolicySignals: ...


class LeaseChecker(Protocol):
    async def get_lease(self, run_id: str) -> LeaseSnapshot: ...


@dataclass(frozen=True)
class StaticSignalProvider:
    """真实可用性信号；布尔值必须由装配方显式提供，不设 fail-safe 默认。"""

    catalog_available: bool
    retrieval_available: bool
    precondition_gate: Callable[[Request], bool] | None = None

    def for_request(self, request: Request) -> PolicySignals:
        return PolicySignals(
            catalog_available=self.catalog_available,
            retrieval_available=self.retrieval_available,
            clarification_failures=count_clarification_failures(request.history),
            precondition_blocked=(
                bool(self.precondition_gate(request))
                if self.precondition_gate is not None
                else False
            ),
        )


class AgentRuntime:
    """一次 attempt 的确定性编排；不读数据库、不写业务副作用。"""

    def __init__(
        self,
        *,
        understanding: UnderstandingService,
        policy: PolicyEngine,
        execution: ExecutionEngine,
        generator: ClaimGenerator,
        verifier: ClaimVerifier,
        renderer: AnswerRenderer,
        signals: SignalProvider,
        budget: RuntimeBudget | None = None,
    ) -> None:
        self._understanding = understanding
        self._policy = policy
        self._execution = execution
        self._generator = generator
        self._verifier = verifier
        self._renderer = renderer
        self._signals = signals
        self._budget = budget or RuntimeBudget()

    async def run(
        self,
        request: Request,
        *,
        events: EventEmitter,
        lease_checker: LeaseChecker,
    ) -> RuntimeResult:
        stop = await self._checkpoint(request, lease_checker)
        if stop is not None:
            return await self._stopped(stop, events)

        started = time.perf_counter()
        understanding_result = await self._understanding.understand(
            request.question,
            request.history,
            run_id=request.run_id,
            turn_id=request.turn_id,
        )
        _observe("understanding", started, "ok" if understanding_result.ok else "error")
        await events.emit(
            EventType.UNDERSTANDING_FINISHED,
            {
                "status": "ok" if understanding_result.ok else "degraded",
                "error_code": understanding_result.error_code,
                "task_intent": (
                    understanding_result.understanding.task_intent.value
                    if understanding_result.understanding is not None
                    else None
                ),
                "aspects": (
                    len(understanding_result.understanding.aspects)
                    if understanding_result.understanding is not None
                    else 0
                ),
                "mentions": (
                    len(understanding_result.understanding.feature_mentions)
                    if understanding_result.understanding is not None
                    else 0
                ),
                "clarify_reason": (
                    understanding_result.understanding.clarification_reason.value
                    if understanding_result.understanding is not None
                    and understanding_result.understanding.clarification_reason is not None
                    else None
                ),
                "needs_clarification": (
                    understanding_result.understanding.needs_clarification
                    if understanding_result.understanding is not None
                    else None
                ),
                "latency_ms": understanding_result.latency_ms,
            },
        )
        if not understanding_result.ok or understanding_result.understanding is None:
            return await self._degraded(
                "UNDERSTANDING_UNAVAILABLE", events, template=None
            )

        signals = self._signals.for_request(request)
        started = time.perf_counter()
        plan = self._policy.decide(
            understanding_result.understanding,
            request,
            signals=signals,
        )
        _observe("policy", started, "ok")
        await events.emit(
            EventType.PLAN_CREATED,
            {
                "template": plan.template.value,
                "risk_tier": plan.risk_tier.value,
                "steps": len(plan.steps),
                "step_tools": [step.tool for step in plan.steps],
                "filtered_aspects": len(plan.filtered_aspects),
            },
        )

        stop = await self._checkpoint(request, lease_checker)
        if stop is not None:
            return await self._stopped(stop, events)

        # 模糊特征问题：先召回候选，由 renderer 列出供用户选择；失败不阻断澄清。
        # 这次检索在计划之外，必须同样上报事件与指标，否则轨迹里查不到这次外部调用。
        candidate_lookup = None
        if (
            plan.template is PlanTemplate.CLARIFY
            and plan.clarification_question in _CANDIDATE_CLARIFICATIONS
        ):
            query = (
                understanding_result.understanding.resolved_query or request.question
            )
            sources = (
                self._execution.candidate_sources(request) if query.strip() else None
            )
            if sources is not None:
                await events.emit(
                    EventType.TOOL_STARTED,
                    {
                        "steps": 0,
                        "template": plan.template.value,
                        "tool_calls": 1,
                        "purpose": "clarify_candidates",
                    },
                )
                started = time.perf_counter()
                candidate_lookup = await self._execution.lookup_candidates(
                    query, request, sources=sources
                )
                _observe(
                    "execution",
                    started,
                    "ok" if candidate_lookup.status.value == "OK" else "error",
                )
                metrics.incr(
                    "agent_tool_calls",
                    tool=candidate_lookup.tool,
                    status=candidate_lookup.status.value,
                )
                await events.emit(
                    EventType.TOOL_FINISHED,
                    {
                        "status": candidate_lookup.status.value,
                        "coverage": candidate_lookup.coverage.value,
                        "evidence": len(candidate_lookup.evidence),
                        "tool_calls": 1,
                        "error_code": candidate_lookup.error_code,
                        "purpose": "clarify_candidates",
                    },
                )

        if plan.steps:
            await events.emit(
                EventType.TOOL_STARTED,
                {"steps": len(plan.steps), "template": plan.template.value},
            )
            started = time.perf_counter()
            execution = await self._execution.execute(plan, request)
            _observe(
                "execution",
                started,
                "ok" if execution.status.value == "OK" else "error",
            )
            for result in execution.tool_results:
                metrics.incr(
                    "agent_tool_calls",
                    tool=result.tool,
                    status=result.status.value,
                )
            await events.emit(
                EventType.TOOL_FINISHED,
                {
                    "status": execution.status.value,
                    "coverage": execution.coverage.value,
                    "evidence": len(execution.evidence),
                    "tool_calls": len(execution.tool_results),
                    "error_code": execution.error_code,
                },
            )
        else:
            if candidate_lookup is not None:
                execution = ExecutionResult(
                    plan=plan,
                    status=candidate_lookup.status,
                    evidence=candidate_lookup.evidence,
                    coverage=candidate_lookup.coverage,
                    error_code=candidate_lookup.error_code,
                    tool_results=(candidate_lookup,),
                    diagnostics={"candidate_lookup": candidate_lookup.status.value},
                )
            else:
                execution = ExecutionResult(plan=plan, status=ToolStatus.OK)

        stop = await self._checkpoint(request, lease_checker)
        if stop is not None:
            return await self._stopped(stop, events)

        started = time.perf_counter()
        generation = await self._generator.generate(
            execution,
            request,
            run_id=request.run_id,
            turn_id=request.turn_id,
        )
        _observe(
            "generation",
            started,
            "skipped" if generation.skipped else ("ok" if generation.ok else "error"),
        )
        metrics.incr(
            "agent_generation",
            result="skipped" if generation.skipped else ("ok" if generation.ok else "error"),
        )
        model_call_payload: dict[str, object] = {
            "status": (
                "skipped" if generation.skipped else ("ok" if generation.ok else "error")
            ),
            "attempts": generation.attempts,
            "repairs": generation.repairs,
            "error_code": generation.error_code,
            "claims": len(generation.draft.claims) if generation.draft else 0,
        }
        if generation.failure_detail is not None:
            # 失败细节进事件，诊断端点无需再翻服务端日志即可定位。
            model_call_payload["error_detail"] = generation.failure_detail
            model_call_payload["error_preview"] = generation.failure_preview
            model_call_payload["error_finish_reason"] = generation.failure_finish_reason
        await events.emit(EventType.MODEL_CALL_FINISHED, model_call_payload)

        stop = await self._checkpoint(request, lease_checker)
        if stop is not None:
            return await self._stopped(stop, events)

        started = time.perf_counter()
        outcome = self._verifier.verify(execution, generation, request)
        error_code = outcome.diagnostics.get("error_code")
        _observe(
            "verification",
            started,
            "ok" if outcome.outcome_type is OutcomeType.ANSWER else "degraded",
        )
        verification_labels: dict[str, Any] = {
            "result": "ok" if outcome.outcome_type is OutcomeType.ANSWER else "degraded",
        }
        if isinstance(error_code, str):
            verification_labels["error_code"] = error_code
        metrics.incr("agent_verification", **verification_labels)
        await events.emit(
            EventType.VERIFICATION_FINISHED,
            {
                "outcome_type": outcome.outcome_type.value,
                "error_code": error_code,
                "verified": outcome.diagnostics.get("verified"),
            },
        )

        started = time.perf_counter()
        rendered = self._renderer.render(outcome, execution)
        _observe("render", started, "ok")
        metrics.observe("agent_render_citations", len(rendered.citations))
        metrics.incr("agent_dropped_claims", rendered.dropped_claims)
        metrics.incr("agent_truncated_citations", rendered.truncated_citations)
        await events.emit(
            EventType.RENDER_FINISHED,
            {
                "outcome_type": rendered.outcome_type.value,
                "citations": len(rendered.citations),
                "truncated_citations": rendered.truncated_citations,
                "dropped_claims": rendered.dropped_claims,
            },
        )

        stop = await self._checkpoint(request, lease_checker)
        if stop is not None:
            return await self._stopped(stop, events)

        metrics.incr("agent_outcome", outcome_type=outcome.outcome_type.value)
        await events.emit(
            EventType.RUN_SETTLED,
            {
                "state": RunState.SETTLED.value,
                "outcome_type": outcome.outcome_type.value,
                "error_code": error_code,
            },
        )
        return RuntimeResult(
            state=RunState.SETTLED,
            outcome=outcome,
            rendered=rendered,
            diagnostics={"template": plan.template.value},
        )

    async def _checkpoint(
        self,
        request: Request,
        lease_checker: LeaseChecker,
    ) -> str | None:
        if utcnow() >= request.deadline_at:
            return "DEADLINE_EXCEEDED"
        lease = await lease_checker.get_lease(request.run_id)
        if not lease.available:
            return "LEASE_CHECK_UNAVAILABLE"
        if not lease.active:
            return "LEASE_INVALID"
        return None

    async def _stopped(self, code: str, events: EventEmitter) -> RuntimeResult:
        if code.startswith("LEASE_"):
            # 取消事件是诊断性的；事件失败不得掩盖租约结论。
            try:
                await events.emit(
                    EventType.RUN_SETTLED,
                    {"state": RunState.CANCELLED.value, "reason": code},
                )
            except EventSinkFailure:
                logger.warning("取消事件上报失败，按租约结论停止：reason=%s", code)
            metrics.incr("agent_outcome", outcome_type="CANCELLED")
            return RuntimeResult(
                state=RunState.CANCELLED,
                failure_code=code,
                diagnostics={"reason": code},
            )
        return await self._degraded(code, events, template=None)

    async def _degraded(
        self,
        error_code: str,
        events: EventEmitter,
        *,
        template: PlanTemplate | None,
    ) -> RuntimeResult:
        outcome = Outcome(
            outcome_type=OutcomeType.DEGRADED,
            diagnostics={
                "template": template.value if template is not None else "RUNTIME",
                "error_code": error_code,
                "verified": False,
            },
        )
        rendered = self._renderer.render_degraded(error_code)
        metrics.incr(
            "agent_stage_errors",
            error_code=error_code,
            template=template.value if template is not None else "RUNTIME",
        )
        metrics.incr("agent_outcome", outcome_type=OutcomeType.DEGRADED.value)
        await events.emit(
            EventType.RUN_SETTLED,
            {
                "state": RunState.SETTLED.value,
                "outcome_type": OutcomeType.DEGRADED.value,
                "error_code": error_code,
            },
        )
        return RuntimeResult(
            state=RunState.SETTLED,
            outcome=outcome,
            rendered=rendered,
            diagnostics={"error_code": error_code},
        )


def count_clarification_failures(history: Sequence[HistoryMessage]) -> int:
    """统计历史上已经发出的服务端固定澄清问题次数。"""

    questions = {item.value for item in ClarificationQuestion}
    return sum(
        1
        for message in history
        if message.role == "assistant" and message.content.strip() in questions
    )


def _observe(stage: str, started: float, result: str) -> None:
    metrics.observe(
        "agent_stage_seconds",
        max(0.0, time.perf_counter() - started),
        stage=stage,
        result=result,
    )
