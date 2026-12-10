"""Phase Driver：单次 attempt 内的分层意图 → Workflow → 工具 → 证据 → 结果。

约束：
- 单 worker、单 attempt 串行；不引入 Multi-Agent 或自由 ReAct 控制器；
- GATHER 自环最多一次、REPAIR 最多一次，并受工具/模型/耗时预算约束；
- 工具与模型调用均在事务外；预算不足或 deadline 到达时转 DEGRADED；
- EventSink 持久化失败立即停止执行，不继续消耗预算。
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ai_service import metrics
from ai_service.contracts.claims import (
    _CLARIFICATION_TEXTS,
    DISCOVERY_CLOSING,
    ClaimVerificationError,
    build_existence_template,
    coverage_source_id,
    render_not_found_reminder,
    render_outcome,
    verify_outcome,
)
from ai_service.contracts.agent import (
    AgentEvent,
    AgentEventType,
    AgentOutcome,
    AgentRequest,
    AnswerClaim,
    AnswerDraft,
    Aspect,
    ClaimKind,
    Evidence,
    EvidenceKind,
    FeatureRoute,
    FeatureSelection,
    IntentResult,
    QueryFeatureInput,
    ReplyType,
    SearchKnowledgeInput,
    TaskIntent,
    ToolContext,
    ToolResult,
    ToolStatus,
)
from ai_service.feature_identity import normalize_feature_ref
from ai_service.runtime.intent import (
    RuleBasedIntentClassifier,
    validate_compatibility,
)
from ai_service.runtime.phases import Phase, assert_transition, validate_phase_graph
from ai_service.runtime.policy import (
    CLARIFY_MISSING_SUBJECT,
    CLARIFY_MIXED_ASPECTS,
    CLARIFY_MULTIPLE_NAMES,
    PolicyDecision,
    PolicyEngine,
)
from ai_service.runtime.tools import (
    CancellationChecker,
    ToolExecutor,
    ToolRegistry,
    build_default_tool_registry,
)
from ai_service.runtime.understanding import (
    ConversationUnderstanding,
    ShadowResult,
    UnderstandingShadow,
)
from ai_service.runtime.workflows import WorkflowId, WorkflowRegistry, build_default_registry
from ai_service.settings import AIServiceSettings, get_ai_settings
from ai_service.telemetry import (
    ModelCallMetadata,
    TraceContext,
    bound_event_payload,
    reset_trace_context,
    set_trace_context,
)
from ai_service.utils import new_id, utcnow

logger = logging.getLogger(__name__)

_DECLINE_MESSAGE = (
    "抱歉，这个问题超出当前 MVP 能力范围。"
    "当前只支持文档口径知识问答、澄清与需求草拟。"
)
# policy 的缺主体问题不在 claims 的固定集合中；driver 只能映射到既有服务端固定问题。
_CLARIFY_MISSING_SUBJECT_EXISTENCE = (
    "请提供唯一、完整的字段名（如 user_click_cnt_1d）；"
    "代词、中文泛称或多个名称不能用于判定是否存在。"
)
_CLARIFY_MISSING_SUBJECT_SERVICE = "请提供具体特征名。"
# 具体字段名（ASCII 标识符）才走权威目录存在性核验；
# 中文短语/类目问法转“相似特征发现”，不代表存在性结论。
_CONCRETE_FEATURE_REF = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
# 与 policy._handoff_reason 的显式转人工提示保持一致；显式命令走规则快路径。
_EXPLICIT_ROUTING_COMMANDS = (
    "转人工",
    "转接人工",
    "人工客服",
    "真人客服",
    "找人工",
    "要人工",
    "叫人工",
    "人工介入",
    "human agent",
    "human handoff",
    "handoff",
)


class EventSinkFailure(RuntimeError):
    """事件持久化失败：必须停止后续 Agent 工作，不能假装已记录。"""


class AgentCancelledError(RuntimeError):
    """attempt 已被取消或租约失效；不提交成功结果。"""


class AgentExecutionError(RuntimeError):
    """无法安全构造 AgentOutcome 的执行故障，交给 Session Service 走失败/重试。"""

    def __init__(self, code: str, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class DraftBuildError(RuntimeError):
    """模型构建失败的稳定诊断；由具体模型适配器定义并抛出。"""

    def __init__(
        self,
        code: str,
        *,
        retryable: bool = False,
        metadata: ModelCallMetadata | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.metadata = metadata


class DraftBuilder:
    """结构化 AnswerDraft 生成端口；真实模型门禁通过后替换实现。"""

    async def build(
        self,
        *,
        request: AgentRequest,
        intent: IntentResult,
        evidence: list[Evidence],
    ) -> AnswerDraft | None:  # pragma: no cover - 协议默认实现
        raise NotImplementedError


@dataclass
class RunBudget:
    deadline_at: datetime
    max_model_calls: int
    max_tool_calls: int
    max_repairs: int
    model_calls: int = 0
    tool_calls: int = 0
    repairs: int = 0
    gather_rounds: int = 0

    def remaining_seconds(self, now: datetime | None = None) -> float:
        now = now or utcnow()
        return (self.deadline_at - now).total_seconds()

    def exhausted(self, now: datetime | None = None) -> bool:
        return self.remaining_seconds(now) <= 0.0

    def can_call_tool(self) -> bool:
        return self.tool_calls < self.max_tool_calls

    def can_call_model(self) -> bool:
        return self.model_calls < self.max_model_calls

    def can_repair(self) -> bool:
        return self.repairs < self.max_repairs


@dataclass
class _RunState:
    request: AgentRequest
    budget: RunBudget
    client_seq: int = 0
    phase: Phase = Phase.RECEIVED
    events: list[AgentEvent] = field(default_factory=list)
    cancellation: CancellationChecker | None = None
    intent_provenance: str | None = None
    understanding_fallback_reason: str | None = None


@dataclass(frozen=True)
class _Routing:
    intent: IntentResult
    policy: PolicyDecision
    provenance: str
    fallback_reason: str | None = None


class AgentDriver:
    def __init__(
        self,
        settings: AIServiceSettings | None = None,
        *,
        classifier: RuleBasedIntentClassifier | None = None,
        workflows: WorkflowRegistry | None = None,
        tools: ToolRegistry | None = None,
        draft_builder: DraftBuilder | None = None,
        understanding_shadow: UnderstandingShadow | None = None,
        policy: PolicyEngine | None = None,
    ) -> None:
        self._settings = settings or get_ai_settings()
        self._classifier = classifier or RuleBasedIntentClassifier()
        self._workflows = workflows or build_default_registry(self._settings)
        self._tools = tools or build_default_tool_registry(self._settings)
        self._executor = ToolExecutor(self._tools)
        self._policy = policy or PolicyEngine()
        self._understanding_shadow = understanding_shadow
        if draft_builder is None:
            from ai_service.runtime.model_builder import (
                OpenAICompatibleStructuredDraftBuilder,
            )

            draft_builder = OpenAICompatibleStructuredDraftBuilder.from_settings(
                self._settings
            )
        self._draft_builder = draft_builder
        validate_phase_graph()

    async def run(
        self,
        request: AgentRequest,
        sink,
        *,
        cancellation: CancellationChecker | None = None,
    ) -> AgentOutcome:
        budget = RunBudget(
            deadline_at=min(
                request.deadline_at,
                utcnow() + timedelta(seconds=self._settings.agent_run_budget_seconds),
            ),
            max_model_calls=self._settings.agent_max_model_calls,
            max_tool_calls=self._settings.agent_max_tool_calls,
            max_repairs=self._settings.agent_max_repairs,
        )
        state = _RunState(request=request, budget=budget, cancellation=cancellation)
        trace_token = set_trace_context(
            TraceContext(
                trace_id=request.trace_id,
                run_id=request.run_id,
                turn_id=request.turn_id,
                attempt_no=request.attempt_no,
            )
        )
        started = time.monotonic()
        logger.info(
            "agent_start run=%s turn=%s attempt=%s trace=%s question_chars=%s "
            "selection=%s allowed_sources=%s domains=%s resources=%s",
            request.run_id,
            request.turn_id,
            request.attempt_no,
            request.trace_id,
            len(request.question),
            bool(request.feature_selection),
            request.scope.allowed_source_types,
            request.scope.feature_domains,
            request.scope.resource_ids,
        )
        try:
            outcome = await self._drive(state, sink, cancellation)
            logger.info(
                "agent_end run=%s turn=%s attempt=%s outcome=%s duration_ms=%s",
                request.run_id,
                request.turn_id,
                request.attempt_no,
                outcome.outcome_type.value,
                int((time.monotonic() - started) * 1000),
            )
            return outcome
        except AgentCancelledError:
            # 非权威诊断事件；事件通道不可用时静默失败，由 Session 租约收敛。
            try:
                reason = getattr(cancellation, "reason", "LEASE_INVALID")
                await self._emit(
                    state,
                    sink,
                    AgentEventType.EXECUTION_FAILED,
                    {"error_code": reason, "retryable": True},
                )
            except Exception:  # noqa: BLE001 - 诊断事件失败不得掩盖取消
                pass
            raise
        except EventSinkFailure:
            raise
        except Exception as exc:  # noqa: BLE001 - 未捕获异常必须转稳定降级或执行故障
            logger.warning("Agent 执行异常：%s", exc)
            try:
                outcome = self._degraded_outcome(
                    state,
                    intent=None,
                    code="UNEXPECTED_EXCEPTION",
                    retryable=True,
                )
                return await self._finalize(state, sink, outcome)
            except (EventSinkFailure, AgentCancelledError):
                raise
            except Exception as nested:  # noqa: BLE001
                raise AgentExecutionError(
                    "AGENT_EXECUTION_FAILED", str(nested)
                ) from exc
        finally:
            reset_trace_context(trace_token)

    # ------------------------------------------------------------------ 主流程

    async def _drive(
        self,
        state: _RunState,
        sink,
        cancellation: CancellationChecker | None,
    ) -> AgentOutcome:
        request = state.request
        await self._check_cancelled(state, cancellation)

        rule_intent = self._classifier.classify(request.question)
        logger.info(
            "intent run=%s task=%s route=%s feature_ref=%r aspects=%s "
            "confidence=%.2f needs_clarification=%s",
            request.run_id,
            rule_intent.task_intent.value,
            rule_intent.feature_route.value if rule_intent.feature_route else None,
            rule_intent.feature_ref,
            [item.value for item in rule_intent.aspects],
            rule_intent.confidence,
            rule_intent.needs_clarification,
        )
        routing_enabled = bool(
            getattr(self._settings, "agent_understand_routing_enabled", False)
        )
        policy_decision: PolicyDecision | None = None
        if routing_enabled and self._understanding_shadow is not None:
            await self._change_phase(state, sink, Phase.UNDERSTAND, "RECEIVED")
            routing = await self._route_intent(request, rule_intent)
            intent = routing.intent
            policy_decision = routing.policy
            state.intent_provenance = routing.provenance
            state.understanding_fallback_reason = routing.fallback_reason
        else:
            intent = rule_intent
            if routing_enabled:
                logger.warning(
                    "understanding_routing_unavailable run=%s", request.run_id
                )
                state.intent_provenance = "rule_fallback"
                state.understanding_fallback_reason = "NO_UNDERSTANDING_CLIENT"
            else:
                state.intent_provenance = "rule_fastpath"
            await self._run_understanding_shadow(request)
            await self._change_phase(state, sink, Phase.UNDERSTAND, "RECEIVED")

        invalid = validate_compatibility(intent)
        if invalid:
            return await self._finalize(
                state,
                sink,
                self._degraded_outcome(
                    state, intent=intent, code=invalid, retryable=False
                ),
            )
        await self._change_phase(state, sink, Phase.ROUTE, "INTENT_VALID")

        if policy_decision is None:
            # 开关关闭时保持卡 D 行为：ROUTE 后再调用策略层，且不传运行时 handoff 信号。
            policy_decision = self._policy.decide(
                intent=intent,
                question=request.question,
                catalog_available=self._catalog_available(),
                clarification_failures=(
                    self._clarification_failures(request) if routing_enabled else 0
                ),
            )
        logger.info(
            "policy run=%s workflow=%s risk=%s handoff=%s deny=%s filtered_aspects=%s "
            "provenance=%s fallback=%s",
            request.run_id,
            policy_decision.workflow_id.value
            if policy_decision.workflow_id
            else None,
            policy_decision.risk_tier.value,
            policy_decision.handoff,
            policy_decision.deny_reason.value
            if policy_decision.deny_reason
            else None,
            [
                (item.aspect.value, item.reason.value)
                for item in policy_decision.filtered_aspects
            ],
            state.intent_provenance,
            state.understanding_fallback_reason,
        )
        if policy_decision.handoff:
            outcome = AgentOutcome(
                outcome_type=ReplyType.HANDOFF,
                intent=intent,
                handoff_reason=policy_decision.handoff_reason,
                diagnostics={
                    "reason_code": "POLICY_HANDOFF",
                    "risk_tier": policy_decision.risk_tier.value,
                },
            )
            return await self._finalize(state, sink, outcome)

        if state.intent_provenance == "llm" and policy_decision.deny_reason is not None:
            outcome = AgentOutcome(
                outcome_type=ReplyType.DECLINE,
                intent=intent,
                diagnostics={
                    "message": _DECLINE_MESSAGE,
                    "reason_code": policy_decision.deny_reason.value,
                },
            )
            return await self._finalize(state, sink, outcome)

        if intent.needs_clarification:
            outcome = AgentOutcome(
                outcome_type=ReplyType.CLARIFY,
                intent=intent,
                diagnostics={
                    "clarification_question": intent.clarification_question,
                    "reason_code": "INTENT_NEEDS_CLARIFICATION",
                },
            )
            return await self._finalize(state, sink, outcome)

        if state.intent_provenance == "llm" and policy_decision.workflow_id:
            # LLM 路径按策略层 workflow_id 取静态 registry，并保留 enabled 校验。
            workflow = self._workflows.get(policy_decision.workflow_id)
            if workflow is not None and not workflow.enabled:
                workflow = None
        else:
            workflow = self._workflows.resolve(intent)
        if workflow is None or workflow.id in (
            WorkflowId.BUSINESS_QUERY,
            WorkflowId.UNSUPPORTED,
        ):
            outcome = AgentOutcome(
                outcome_type=ReplyType.DECLINE,
                intent=intent,
                diagnostics={
                    "message": _DECLINE_MESSAGE,
                    "reason_code": "WORKFLOW_DISABLED",
                },
            )
            return await self._finalize(state, sink, outcome)

        if workflow.id is WorkflowId.SMALLTALK:
            outcome = self._smalltalk_outcome(request, intent)
            return await self._finalize(state, sink, outcome)

        discovery = self._is_discovery_intent(intent) and not self._catalog_available()
        if discovery:
            # 目录不可用且无具体字段名：转“相似特征发现”，去掉存在性结论。
            intent = self._as_discovery_intent(intent)

        await self._change_phase(state, sink, Phase.GATHER, "ROUTE_TO_GATHER")
        selected = request.feature_selection
        if (
            selected is not None
            and selected.resource_id
            and request.scope.resource_ids
            and selected.resource_id not in request.scope.resource_ids
        ):
            return await self._feature_clarify(
                state,
                sink,
                intent,
                candidates=[],
                reason="SELECTION_NOT_IN_SCOPE",
            )
        catalog_result = await self._gather_catalog(state, sink, intent, cancellation)
        if catalog_result is not None and catalog_result.status not in (
            ToolStatus.OK,
            ToolStatus.EMPTY,
        ):
            code = catalog_result.error_code or f"TOOL_{catalog_result.status.value}"
            return await self._finalize(
                state,
                sink,
                self._degraded_outcome(
                    state, intent=intent, code=code, retryable=catalog_result.retryable
                ),
            )
        if (
            catalog_result is not None
            and catalog_result.error_code == "INSUFFICIENT_COVERAGE"
        ):
            return await self._finalize(
                state,
                sink,
                self._degraded_outcome(
                    state,
                    intent=intent,
                    code="INSUFFICIENT_COVERAGE",
                    retryable=False,
                ),
            )
        if (
            catalog_result is not None
            and catalog_result.status is ToolStatus.EMPTY
            and catalog_result.error_code is None
            and catalog_result.diagnostics.get("not_found") is True
            and not self._is_existence_intent(intent)
        ):
            return await self._finalize(
                state,
                sink,
                self._catalog_not_found_outcome(intent, catalog_result),
            )

        if (
            not discovery
            and self._is_discovery_intent(intent)
            and catalog_result is not None
            and catalog_result.status is ToolStatus.EMPTY
            and catalog_result.error_code is None
            and catalog_result.diagnostics.get("not_found") is True
        ):
            # 中文泛称在目录完整覆盖下未命中：转相似特征发现，不判定不存在。
            discovery = True
            intent = self._as_discovery_intent(intent)

        if self._is_existence_intent(intent):
            return await self._resolve_existence(
                state, sink, intent, catalog_result
            )

        result = await self._gather_knowledge(
            state,
            sink,
            intent,
            cancellation,
            feature_key=selected.feature_key if selected is not None else None,
            resource_id=selected.resource_id if selected is not None else None,
        )
        if catalog_result is not None and catalog_result.evidence:
            # 目录证据只用于存在性/状态/存储/负责人等权威事实，不进入 RAG 候选聚合。
            result = result.model_copy(
                update={
                    "evidence": [*catalog_result.evidence, *result.evidence],
                    "diagnostics": {
                        **result.diagnostics,
                        "catalog": catalog_result.diagnostics,
                    },
                }
            )
        await self._change_phase(state, sink, Phase.DECIDE, "GATHER_DONE")

        if result.status not in (ToolStatus.OK, ToolStatus.EMPTY):
            code = result.error_code or f"TOOL_{result.status.value}"
            return await self._finalize(
                state,
                sink,
                self._degraded_outcome(
                    state, intent=intent, code=code, retryable=result.retryable
                ),
            )
        evidence = list(result.evidence)
        if request.feature_selection is not None and not evidence:
            return await self._feature_clarify(
                state,
                sink,
                intent,
                candidates=[],
                reason="SELECTION_NOT_IN_SCOPE",
            )
        if not evidence:
            coverage_code = self._empty_coverage_code(result)
            return await self._finalize(
                state,
                sink,
                self._degraded_outcome(
                    state, intent=intent, code=coverage_code, retryable=False
                ),
            )
        has_catalog_evidence = any(
            item.kind is EvidenceKind.CATALOG_RECORD for item in evidence
        )
        initial_resolution = self._feature_resolution(result, intent)
        if (
            request.feature_selection is None
            and intent.feature_ref
            and self._wants_historical_evidence(request.question)
            and len(
                {
                    (item["feature_key"], item.get("resource_id"))
                    for item in initial_resolution.get("candidates", [])
                }
            )
            == 1
        ):
            # 只有 key/resource 已唯一时才按历史意图收敛状态；多个身份仍须先
            # 展示跨域/跨资源候选，不能用“历史”自动选择其中一个域。
            historical = self._filter_result_by_status(result, "DEPRECATED")
            if not historical.evidence:
                return await self._finalize(
                    state,
                    sink,
                    self._degraded_outcome(
                        state,
                        intent=intent,
                        code="NO_HISTORICAL_EVIDENCE",
                        retryable=False,
                    ),
                )
            result = historical
            evidence = list(historical.evidence)

        status_required = False
        if request.feature_selection is not None:
            selected_key = request.feature_selection.feature_key
            selected_resource = request.feature_selection.resource_id
            selected_status = request.feature_selection.status
            if selected_status is None and self._wants_historical_evidence(
                request.question
            ):
                selected_status = "DEPRECATED"
            if selected_status is not None:
                result = self._filter_result_by_status(result, selected_status)
                if not result.evidence:
                    return await self._feature_clarify(
                        state,
                        sink,
                        intent,
                        candidates=[],
                        reason="SELECTION_NOT_IN_SCOPE",
                    )
                evidence = list(result.evidence)
            elif len(
                {
                    str(item.get("status") or "UNKNOWN").upper()
                    for item in result.citations
                    if item.get("feature_key") == selected_key
                    and item.get("resource_id") == selected_resource
                }
            ) > 1:
                # 旧选择没有 status；若同一身份仍有多个状态，不猜测或混合证据。
                status_required = True

        resolution = self._feature_resolution(
            result, intent, selected=request.feature_selection
        )
        logger.info(
            "feature_resolution run=%s state=%s candidates=%s evidence=%s "
            "selected_key=%s selected_resource=%s selected_status=%s",
            request.run_id,
            resolution.get("state"),
            [
                {
                    "key": item.get("feature_key"),
                    "resource": item.get("resource_id"),
                    "status": item.get("status"),
                }
                for item in resolution.get("candidates", [])[:5]
            ],
            len(evidence),
            request.feature_selection.feature_key if request.feature_selection else None,
            request.feature_selection.resource_id if request.feature_selection else None,
            request.feature_selection.status if request.feature_selection else None,
        )
        if status_required:
            unfiltered_resolution = self._feature_resolution(result, intent)
            alternatives = [
                item
                for item in unfiltered_resolution["candidates"]
                if item["feature_key"] == selected_key
                and item.get("resource_id") == selected_resource
            ]
            return await self._feature_clarify(
                state,
                sink,
                intent,
                candidates=alternatives,
                reason="SELECTION_STATUS_REQUIRED",
            )
        if request.feature_selection is not None and not status_required:
            selected_key = request.feature_selection.feature_key
            selected_resource = request.feature_selection.resource_id
            selected_status = request.feature_selection.status
            matches = [
                candidate
                for candidate in resolution["candidates"]
                if candidate["feature_key"] == selected_key
                and candidate.get("resource_id") == selected_resource
                and (
                    selected_status is None
                    or candidate.get("status") == selected_status
                )
            ]
            if not matches:
                return await self._feature_clarify(
                    state,
                    sink,
                    intent,
                    candidates=resolution["candidates"][:5],
                    reason="SELECTION_NOT_IN_SCOPE",
                )
            resolution = {
                "state": "UNIQUE",
                "candidates": matches[:1],
                "matched": True,
            }

        if (
            self._should_clarify_feature(resolution, intent, request)
            and not has_catalog_evidence
        ):
            return await self._feature_clarify(
                state,
                sink,
                intent,
                candidates=resolution["candidates"][:5],
                reason=(
                    "FEATURE_STATUS_CONFLICT"
                    if resolution["state"] == "CONFLICT"
                    else "SELECTION_NOT_IN_SCOPE"
                    if request.feature_selection is not None
                    else "FEATURE_AMBIGUOUS"
                ),
            )

        selected_candidate = self._unique_candidate(resolution)
        if selected_candidate is not None and not request.feature_selection:
            refined = await self._gather_knowledge(
                state,
                sink,
                intent,
                cancellation,
                feature_key=selected_candidate["feature_key"],
                resource_id=selected_candidate.get("resource_id"),
            )
            if selected_candidate.get("status") in {"ACTIVE", "DEPRECATED", "UNKNOWN"}:
                refined = self._filter_result_by_status(
                    refined, selected_candidate["status"]
                )
            if refined.status not in (ToolStatus.OK, ToolStatus.EMPTY):
                code = refined.error_code or f"TOOL_{refined.status.value}"
                return await self._finalize(
                    state,
                    sink,
                    self._degraded_outcome(
                        state,
                        intent=intent,
                        code=code,
                        retryable=refined.retryable,
                    ),
                )
            if refined.evidence:
                result = refined
                evidence = list(refined.evidence)
                resolution = self._feature_resolution(result, intent)
            elif not refined.evidence and refined.error_code == "INSUFFICIENT_COVERAGE":
                # 精确二次检索暴露部分失败/缺失分片时，不得继续用首轮证据强答。
                return await self._finalize(
                    state,
                    sink,
                    self._degraded_outcome(
                        state,
                        intent=intent,
                        code="INSUFFICIENT_COVERAGE",
                        retryable=False,
                    ),
                )

        try:
            draft = await self._build_draft(state, sink, intent, evidence)
        except DraftBuildError as exc:
            if exc.retryable or not state.budget.can_repair():
                await self._validation_event(
                    state,
                    sink,
                    check_name="model_output",
                    error_code=exc.code,
                    result="DEGRADED",
                    started=time.monotonic(),
                )
                return await self._finalize(
                    state,
                    sink,
                    self._degraded_outcome(
                        state, intent=intent, code=exc.code, retryable=exc.retryable
                    ),
                )
            await self._validation_event(
                state,
                sink,
                check_name="model_output",
                error_code=exc.code,
                result="FAIL",
                started=time.monotonic(),
            )
            # 非法 JSON/结构属于可修复的模型输出问题，复用唯一一次修复预算；
            # 当前仍处于 DECIDE，不能跳转到仅允许从 VERIFY 进入的 REPAIR Phase。
            state.budget.repairs += 1
            try:
                repaired = await self._build_draft(state, sink, intent, evidence)
            except DraftBuildError as repaired_exc:
                await self._validation_event(
                    state,
                    sink,
                    check_name="model_output",
                    error_code=repaired_exc.code,
                    result="DEGRADED",
                    started=time.monotonic(),
                )
                return await self._finalize(
                    state,
                    sink,
                    self._degraded_outcome(
                        state,
                        intent=intent,
                        code=repaired_exc.code,
                        retryable=repaired_exc.retryable,
                    ),
                )
            if repaired is None:
                await self._validation_event(
                    state,
                    sink,
                    check_name="model_output",
                    error_code="NO_STRUCTURED_DRAFT",
                    result="DEGRADED",
                    started=time.monotonic(),
                )
                return await self._finalize(
                    state,
                    sink,
                    self._degraded_outcome(
                        state,
                        intent=intent,
                        code="NO_STRUCTURED_DRAFT",
                        retryable=False,
                    ),
                )
            await self._validation_event(
                state,
                sink,
                check_name="model_output",
                error_code="NONE",
                result="REPAIRED",
                started=time.monotonic(),
            )
            draft = repaired
        if draft is None:
            return await self._finalize(
                state,
                sink,
                self._degraded_outcome(
                    state, intent=intent, code="NO_STRUCTURED_DRAFT", retryable=False
                ),
            )
        if discovery:
            # 服务端固定收尾：明确不是权威目录存在性结论。
            draft = draft.model_copy(update={"closing": DISCOVERY_CLOSING})
        outcome = AgentOutcome(
            outcome_type=ReplyType.ANSWER,
            intent=intent,
            draft=draft,
            evidence=evidence,
        )
        return await self._verify_and_finalize(state, sink, outcome, evidence, intent)

    async def _verify_and_finalize(
        self,
        state: _RunState,
        sink,
        outcome: AgentOutcome,
        evidence: list[Evidence],
        intent: IntentResult,
        *,
        allow_repair: bool = True,
    ) -> AgentOutcome:
        await self._change_phase(state, sink, Phase.VERIFY, "CANDIDATE_READY")
        validation_started = time.monotonic()
        try:
            verify_outcome(outcome)
            logger.info(
                "claim_validation run=%s attempt=%s check=claim_verifier "
                "result=PASS code=NONE repair=0 duration_ms=%s",
                state.request.run_id,
                state.request.attempt_no,
                int((time.monotonic() - validation_started) * 1000),
            )
        except ClaimVerificationError as exc:
            if (
                not allow_repair
                or not state.budget.can_repair()
                or state.budget.remaining_seconds() < 1.0
            ):
                await self._validation_event(
                    state,
                    sink,
                    check_name="claim_verifier",
                    error_code=exc.code,
                    result="DEGRADED",
                    started=validation_started,
                    error=exc,
                )
                return await self._finalize(
                    state,
                    sink,
                    self._degraded_outcome(
                        state, intent=intent, code=exc.code, retryable=False
                    ),
                )
            await self._validation_event(
                state,
                sink,
                check_name="claim_verifier",
                error_code=exc.code,
                result="FAIL",
                started=validation_started,
                error=exc,
            )
            state.budget.repairs += 1
            await self._change_phase(state, sink, Phase.REPAIR, exc.code)
            try:
                repaired = await self._build_draft(state, sink, intent, evidence)
            except DraftBuildError as model_exc:
                await self._validation_event(
                    state,
                    sink,
                    check_name="model_output",
                    error_code=model_exc.code,
                    result="DEGRADED",
                    started=time.monotonic(),
                )
                return await self._finalize(
                    state,
                    sink,
                    self._degraded_outcome(
                        state,
                        intent=intent,
                        code=model_exc.code,
                        retryable=model_exc.retryable,
                    ),
                )
            if repaired is None:
                await self._validation_event(
                    state,
                    sink,
                    check_name="claim_verifier",
                    error_code=exc.code,
                    result="DEGRADED",
                    started=time.monotonic(),
                    error=exc,
                )
                return await self._finalize(
                    state,
                    sink,
                    self._degraded_outcome(
                        state, intent=intent, code=exc.code, retryable=False
                    ),
                )
            repaired_outcome = AgentOutcome(
                outcome_type=ReplyType.ANSWER,
                intent=intent,
                draft=repaired,
                evidence=evidence,
            )
            await self._change_phase(state, sink, Phase.VERIFY, "REPAIR_DONE")
            repair_validation_started = time.monotonic()
            try:
                verify_outcome(repaired_outcome)
            except ClaimVerificationError as second:
                await self._validation_event(
                    state,
                    sink,
                    check_name="claim_verifier",
                    error_code=second.code,
                    result="DEGRADED",
                    started=repair_validation_started,
                    error=second,
                )
                return await self._finalize(
                    state,
                    sink,
                    self._degraded_outcome(
                        state, intent=intent, code=second.code, retryable=False
                    ),
                )
            await self._validation_event(
                state,
                sink,
                check_name="claim_verifier",
                error_code="NONE",
                result="REPAIRED",
                started=repair_validation_started,
            )
            outcome = repaired_outcome

        assert outcome.draft is not None
        for claim in outcome.draft.claims:
            await self._emit(
                state,
                sink,
                AgentEventType.CLAIM_VERIFIED,
                {
                    "claim_id": claim.claim_id,
                    "claim_kind": claim.kind.value,
                    "result": "PASS",
                    "evidence_ids": list(claim.evidence_ids),
                    "reason_code": "MATRIX_AND_LEDGER_OK",
                },
            )
        return await self._finalize(state, sink, outcome)

    async def _validation_event(
        self,
        state: _RunState,
        sink,
        *,
        check_name: str,
        error_code: str,
        result: str,
        started: float,
        error: ClaimVerificationError | None = None,
    ) -> None:
        """记录每次校验失败/修复结果；duration 只覆盖本地产物校验。"""
        payload = {
            "check_name": check_name,
            "error_code": error_code,
            "result": result,
            "attempt_no": state.request.attempt_no,
            "repair_index": state.budget.repairs,
            "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
            "side": "ai_service",
        }
        if error is not None:
            if error.claim_id:
                payload["claim_id"] = error.claim_id
            if error.evidence_ids:
                payload["evidence_ids"] = list(error.evidence_ids)
        logger.info(
            "claim_validation run=%s attempt=%s check=%s result=%s code=%s "
            "repair=%s duration_ms=%s claim_id=%s evidence_ids=%s",
            state.request.run_id,
            state.request.attempt_no,
            check_name,
            result,
            error_code,
            state.budget.repairs,
            payload["duration_ms"],
            payload.get("claim_id"),
            payload.get("evidence_ids"),
        )
        await self._emit(
            state, sink, AgentEventType.VALIDATION_FINISHED, payload
        )

    # ------------------------------------------------------------------ 外部能力

    async def _gather_catalog(
        self,
        state: _RunState,
        sink,
        intent: IntentResult,
        cancellation: CancellationChecker | None,
    ) -> ToolResult | None:
        """有明确特征名且目录工具启用时查询权威元数据；否则跳过。"""
        catalog_tool = self._tools.get("query_feature")
        if catalog_tool is None or not catalog_tool.spec.enabled:
            return None
        feature_ref = intent.normalized_feature_ref or intent.feature_ref
        if not feature_ref:
            return None
        request_scope = state.request.scope
        resource_id = intent.scope
        if request_scope.resource_ids:
            if len(request_scope.resource_ids) != 1 or request_scope.feature_domains:
                return ToolResult(
                    tool_call_id="",
                    tool_name="query_feature",
                    status=ToolStatus.DENIED,
                    error_code="CATALOG_SCOPE_UNSUPPORTED",
                    diagnostics={
                        "reason": (
                            "目录 resolve 仅支持单一 resource_id，"
                            "不能静默忽略多资源/业务域限制"
                        )
                    },
                )
            resource_id = request_scope.resource_ids[0]
        elif request_scope.feature_domains:
            return ToolResult(
                tool_call_id="",
                tool_name="query_feature",
                status=ToolStatus.DENIED,
                error_code="CATALOG_SCOPE_UNSUPPORTED",
                diagnostics={"reason": "目录 resolve 不支持 feature_domains 过滤"},
            )
        await self._check_cancelled(state, cancellation)
        if not state.budget.can_call_tool():
            return ToolResult(
                tool_call_id="",
                tool_name="query_feature",
                status=ToolStatus.FAILED,
                error_code="TOOL_BUDGET_EXHAUSTED",
            )
        tool_input = QueryFeatureInput(
            feature_ref=feature_ref,
            scope=resource_id,
            as_of=request_scope.as_of,
        )
        context = self._tool_context(state)
        tool_call_id = new_id("tc")
        state.budget.tool_calls += 1
        await self._emit(
            state,
            sink,
            AgentEventType.TOOL_STARTED,
            {
                "tool_call_id": tool_call_id,
                "tool_name": "query_feature",
                "tool_version": "1",
                "input_summary": {"feature_ref": feature_ref[:128]},
            },
        )
        result = await self._executor.execute(
            "query_feature",
            tool_input,
            context,
            cancellation=cancellation,
            tool_call_id=tool_call_id,
        )
        await self._emit(
            state,
            sink,
            AgentEventType.TOOL_FINISHED,
            {
                "tool_call_id": result.tool_call_id,
                "status": result.status.value,
                "error_code": result.error_code,
                "duration_ms": result.usage.duration_ms if result.usage else 0,
                "result_count": len(result.evidence),
            },
        )
        return result

    @staticmethod
    def _is_existence_intent(intent: IntentResult) -> bool:
        return Aspect.EXISTENCE in intent.aspects

    @staticmethod
    def _is_discovery_intent(intent: IntentResult) -> bool:
        """存在性问法但没有具体字段名：按相似特征发现回答，不下存在性结论。"""
        if Aspect.EXISTENCE not in intent.aspects:
            return False
        ref = (intent.normalized_feature_ref or intent.feature_ref or "").strip()
        return not bool(_CONCRETE_FEATURE_REF.fullmatch(ref))

    @staticmethod
    def _as_discovery_intent(intent: IntentResult) -> IntentResult:
        """相似特征发现：按定义类回答，去掉存在性与特征名过滤。"""
        return intent.model_copy(
            update={
                "aspects": [Aspect.DEFINITION],
                "feature_ref": None,
                "normalized_feature_ref": None,
            }
        )

    async def _resolve_existence(
        self,
        state: _RunState,
        sink,
        intent: IntentResult,
        result: ToolResult | None,
    ) -> AgentOutcome:
        """只根据完整权威目录结果生成固定存在性回答，禁止 RAG/模型补猜。"""
        if result is None:
            outcome = self._degraded_outcome(
                state,
                intent=intent,
                code="CATALOG_UNAVAILABLE",
                retryable=False,
                reason_code="CATALOG_UNAVAILABLE",
            )
            return await self._finalize(state, sink, outcome)

        snapshot_version = (
            (result.coverage.queried_scope.get("snapshot_version")
             if result.coverage is not None else None)
            or result.diagnostics.get("snapshot_version")
        )
        if not snapshot_version:
            outcome = self._degraded_outcome(
                state,
                intent=intent,
                code="CATALOG_SNAPSHOT_MISSING",
                retryable=False,
            )
            return await self._finalize(state, sink, outcome)

        resolved = list(result.diagnostics.get("resolved") or [])
        if len(resolved) > 1 or len(result.evidence) > 1:
            candidates = [
                {
                    "feature_id": str(item.get("feature_id") or "")[:255],
                    "feature_name": str(item.get("feature_name") or "")[:255],
                    "display_name": str(item.get("display_name") or "")[:255],
                    # 这些只是多匹配诊断，不签发选择 token，也不进入选择状态契约。
                }
                for item in resolved[:5]
            ]
            outcome = AgentOutcome(
                outcome_type=ReplyType.CLARIFY,
                intent=intent,
                diagnostics={
                    "clarification_question": (
                        "目录中匹配到多个特征，请补充完整特征名或所属业务域。"
                    ),
                    "reason_code": "CATALOG_MULTIPLE_MATCHES",
                    "candidates": candidates,
                    "selection_required": False,
                    "catalog": result.diagnostics,
                },
            )
            return await self._finalize(state, sink, outcome)

        query_name = (
            intent.normalized_feature_ref
            or intent.feature_ref
            or "该特征"
        )[:256]
        coverage_payload = result.coverage.model_dump(mode="json") if result.coverage else {}
        if result.evidence:
            evidence = result.evidence[0]
            negative = False
            status = str(
                (resolved[0].get("status") if resolved else None)
                or evidence.title
                or "UNKNOWN"
            )[:64]
            display_name = str(
                (resolved[0].get("display_name") if resolved else None) or ""
            )[:255]
        elif result.diagnostics.get("not_found") is True and not result.evidence:
            evidence_id = new_id("ev")
            evidence = Evidence(
                evidence_id=evidence_id,
                kind=EvidenceKind.CATALOG_COVERAGE,
                source_id=coverage_source_id(query_name)[:255],
                source_version=str(snapshot_version)[:64],
                title="权威特征目录完整覆盖结果",
                snippet=(
                    f"查询对象：{query_name}；覆盖完整；"
                    f"快照：{snapshot_version}；解析记录数：0。"
                )[:2000],
                source_type="PLATFORM_API",
                visibility="INTERNAL",
                observed_at=utcnow(),
                tool_call_id=result.tool_call_id or None,
                trust="authoritative",
            )
            negative = True
            status = "UNKNOWN"
            display_name = ""
        else:
            outcome = self._degraded_outcome(
                state,
                intent=intent,
                code="CATALOG_RESULT_INVALID",
                retryable=False,
            )
            return await self._finalize(state, sink, outcome)

        text, existence_template = build_existence_template(
            query_name=query_name,
            snapshot_version=str(snapshot_version),
            negative=negative,
            status=status,
            display_name=display_name,
        )
        claim = AnswerClaim(
            claim_id="existence-1",
            kind=ClaimKind.EXISTENCE,
            text=text,
            evidence_ids=[evidence.evidence_id],
        )
        outcome = AgentOutcome(
            outcome_type=ReplyType.ANSWER,
            intent=intent,
            draft=AnswerDraft(claims=[claim]),
            evidence=[evidence],
            diagnostics={
                "catalog": result.diagnostics,
                "coverage": coverage_payload,
                "catalog_query": {
                    "feature_ref": query_name,
                    "resource_id": (
                        state.request.scope.resource_ids[0]
                        if state.request.scope.resource_ids
                        else intent.scope
                    ),
                    "as_of": (
                        state.request.scope.as_of.isoformat()
                        if state.request.scope.as_of is not None
                        else None
                    ),
                },
                "existence_template": existence_template,
                "existence_source": "AUTHORITATIVE_CATALOG",
            },
        )
        await self._change_phase(state, sink, Phase.DECIDE, "EXISTENCE_DETERMINISTIC")
        return await self._verify_and_finalize(
            state, sink, outcome, [evidence], intent, allow_repair=False
        )

    @staticmethod
    def _catalog_not_found_outcome(
        intent: IntentResult, result: ToolResult
    ) -> AgentOutcome:
        """合法否定：固定提醒，不引导开发，不把相似候选当作命中。"""
        similar = result.diagnostics.get("similar") or []
        text = render_not_found_reminder(similar)
        return AgentOutcome(
            outcome_type=ReplyType.DEGRADED,
            intent=intent,
            diagnostics={
                "reason_code": "CATALOG_NOT_FOUND",
                "message": text,
                "similar": similar[:5],
                "coverage": result.coverage.model_dump(mode="json")
                if result.coverage
                else {},
            },
        )

    async def _gather_knowledge(
        self,
        state: _RunState,
        sink,
        intent: IntentResult,
        cancellation: CancellationChecker | None,
        feature_key: str | None = None,
        resource_id: str | None = None,
    ) -> ToolResult:
        await self._check_cancelled(state, cancellation)
        if not state.budget.can_call_tool():
            return ToolResult(
                tool_call_id="",
                tool_name="search_knowledge",
                status=ToolStatus.FAILED,
                error_code="TOOL_BUDGET_EXHAUSTED",
            )
        query = state.request.question
        if intent.feature_ref:
            query = f"{intent.feature_ref} {query}"
        # 候选聚合需要覆盖同一特征的多个 chunks；首轮也取上限 20，避免 top5
        # 被同 key 片段占满而漏掉其他域/资源。最终证据仍按状态/scope 裁剪。
        candidate_top_k = 20
        filters: dict[str, str | list[str]] = {}
        if intent.feature_ref:
            filters["feature_ref"] = intent.feature_ref
        scope = state.request.scope
        if scope.allowed_source_types:
            filters["source_types"] = list(scope.allowed_source_types)
        if scope.feature_domains:
            filters["feature_domains"] = list(scope.feature_domains)
        if scope.resource_ids:
            filters["resource_ids"] = list(scope.resource_ids)
        if scope.as_of is not None:
            filters["as_of"] = scope.as_of.isoformat()
        elif intent.as_of:
            filters["as_of"] = intent.as_of
        if feature_key:
            filters["feature_key"] = feature_key
        if resource_id:
            # 不覆盖 Session 下发的资源白名单；Adapter 会再次取交集式校验。
            scoped_resources = set(scope.resource_ids)
            if scoped_resources and resource_id not in scoped_resources:
                return ToolResult(
                    tool_call_id="",
                    tool_name="search_knowledge",
                    status=ToolStatus.DENIED,
                    error_code="RESOURCE_SCOPE_DENIED",
                )
            filters["resource_ids"] = (
                [resource_id] if resource_id else list(scoped_resources)
            )
        tool_input = SearchKnowledgeInput(
            query=query,
            top_k=candidate_top_k,
            filters=filters,
            feature_key=feature_key,
            resource_id=resource_id,
        )
        context = self._tool_context(state)
        tool_call_id = new_id("tc")
        await self._emit(
            state,
            sink,
            AgentEventType.TOOL_STARTED,
            {
                "tool_call_id": tool_call_id,
                "tool_name": "search_knowledge",
                "tool_version": "1",
                "input_summary": {
                    "query_chars": len(query),
                    "top_k": tool_input.top_k,
                },
            },
        )
        state.budget.tool_calls += 1
        result = await self._executor.execute(
            "search_knowledge",
            tool_input,
            context,
            cancellation=cancellation,
            tool_call_id=tool_call_id,
        )
        await self._emit(
            state,
            sink,
            AgentEventType.TOOL_FINISHED,
            {
                "tool_call_id": result.tool_call_id,
                "status": result.status.value,
                "error_code": result.error_code,
                "duration_ms": result.usage.duration_ms if result.usage else 0,
                "result_count": len(result.evidence),
            },
        )
        diagnostics = result.diagnostics
        duration_ms = int(
            diagnostics.get("duration_ms")
            or (result.usage.duration_ms if result.usage else 0)
        )
        await self._emit(
            state,
            sink,
            AgentEventType.RAG_RETRIEVAL_FINISHED,
            {
                "status": result.status.value,
                "error_code": result.error_code,
                "retryable": result.retryable,
                "duration_ms": duration_ms,
                "attempt_no": state.request.attempt_no,
                "upstream_count": (
                    int(diagnostics["upstream_count"])
                    if diagnostics.get("upstream_count") is not None
                    else None
                ),
                "returned_count": int(
                    diagnostics.get("returned_count", len(result.evidence))
                ),
                "filtered_count": int(diagnostics.get("filtered_count", 0)),
                "source_type_filtered": int(diagnostics.get("source_type_filtered", 0)),
                "domain_filtered": int(diagnostics.get("domain_filtered", 0)),
                "resource_filtered": int(diagnostics.get("resource_filtered", 0)),
                "visibility_filtered": int(diagnostics.get("visibility_filtered", 0)),
                "over_limit": int(diagnostics.get("over_limit", 0)),
                "rejected_count": int(diagnostics.get("rejected_count", 0)),
                "candidates": diagnostics.get("candidates", []),
                "coverage": diagnostics.get("coverage", {}),
                "coverage_state": diagnostics.get("coverage_state"),
                "top_scores": diagnostics.get("top_scores", []),
                "upstream_trace_id": diagnostics.get("upstream_trace_id"),
            },
        )
        logger.info(
            "trace_id=%s run_id=%s turn_id=%s attempt_no=%s "
            "rag_call status=%s code=%s upstream=%s returned=%s duration_ms=%s",
            state.request.trace_id,
            state.request.run_id,
            state.request.turn_id,
            state.request.attempt_no,
            result.status.value,
            result.error_code,
            diagnostics.get("upstream_count", 0),
            len(result.evidence),
            duration_ms,
        )
        return result

    async def _build_draft(
        self,
        state: _RunState,
        sink,
        intent: IntentResult,
        evidence: list[Evidence],
    ) -> AnswerDraft | None:
        await self._check_cancelled(state, state.cancellation)
        if state.budget.exhausted() or not state.budget.can_call_model():
            return None
        state.budget.model_calls += 1
        call_index = state.budget.model_calls
        repair_index = state.budget.repairs
        started = time.monotonic()
        effective_request = state.request.model_copy(
            update={"deadline_at": state.budget.deadline_at}
        )
        # 测试可能注入仅含 Agent 预算字段的 Session 配置；遥测标签不能因此中断生成。
        metadata = ModelCallMetadata(
            model=getattr(self._settings, "model_name", "unknown")
        )
        status = "OK"
        error_code: str | None = None
        try:
            build_with_metadata = getattr(self._draft_builder, "build_with_metadata", None)
            if callable(build_with_metadata):
                draft, call_metadata = await build_with_metadata(
                    request=effective_request, intent=intent, evidence=evidence
                )
                metadata = call_metadata
            else:
                draft = await self._draft_builder.build(
                    request=effective_request, intent=intent, evidence=evidence
                )
            return draft
        except DraftBuildError as exc:
            status = (
                "INVALID_OUTPUT"
                if exc.code in {"MODEL_INVALID_OUTPUT", "MODEL_INVALID_RESPONSE"}
                else "DEADLINE"
                if exc.code == "MODEL_DEADLINE_EXCEEDED"
                else "ERROR"
            )
            error_code = exc.code
            if exc.metadata is not None:
                metadata = exc.metadata
            raise
        except Exception:
            status = "ERROR"
            error_code = "MODEL_UNEXPECTED_ERROR"
            raise
        finally:
            duration_ms = max(0, int((time.monotonic() - started) * 1000))
            logger.info(
                "trace_id=%s run_id=%s turn_id=%s attempt_no=%s "
                "model_call status=%s code=%s call=%s repair=%s elapsed_ms=%s",
                state.request.trace_id,
                state.request.run_id,
                state.request.turn_id,
                state.request.attempt_no,
                status,
                error_code,
                call_index,
                repair_index,
                duration_ms,
            )
            await self._emit(
                state,
                sink,
                AgentEventType.MODEL_CALL_FINISHED,
                {
                    **metadata.as_payload(),
                    "status": status,
                    "error_code": error_code,
                    "duration_ms": duration_ms,
                    "call_index": call_index,
                    "repair_index": repair_index,
                    "attempt_no": state.request.attempt_no,
                },
            )

    def _tool_context(self, state: _RunState) -> ToolContext:
        request = state.request
        return ToolContext(
            request_id=request.request_id,
            trace_id=request.trace_id,
            turn_id=request.turn_id,
            run_id=request.run_id,
            attempt_no=request.attempt_no,
            principal=request.principal,
            cancellation_ref=request.cancellation_ref,
            deadline_at=state.budget.deadline_at,
        )

    # ------------------------------------------------------------------ 特征消歧

    @staticmethod
    def _feature_resolution(
        result: ToolResult,
        intent: IntentResult,
        *,
        selected: FeatureSelection | None = None,
    ) -> dict:
        """从已通过 scope/visibility 过滤的 citations 聚合真实候选。

        普通提问只保留与明确字段引用精确匹配的候选；用户已选择时不再用原始
        问题文本重新猜测，而是按 Session 传入的稳定 key/resource 匹配。
        """
        grouped: dict[tuple[str, str], list[dict]] = {}
        for item in result.citations:
            key = str(item.get("feature_key") or "")
            if not key:
                continue
            identity = (key, item.get("resource_id") or "")
            grouped.setdefault(identity, []).append(item)
        if not grouped:
            return {"state": "NONE", "candidates": [], "matched": False}

        prefixes = get_ai_settings().feature_qualifier_prefix_set
        ref = intent.normalized_feature_ref or normalize_feature_ref(
            intent.feature_ref or "", qualifier_prefixes=prefixes
        )
        filtered: list[dict] = []
        has_status_conflict = False
        for identity, items in grouped.items():
            representative = items[0]
            if selected is not None:
                if identity[0] != selected.feature_key or (
                    selected.resource_id is not None
                    and identity[1] != selected.resource_id
                ):
                    continue
            elif ref:
                names = {
                    normalize_feature_ref(name, qualifier_prefixes=prefixes)
                    for item in items
                    for name in (item.get("feature_names") or [])
                    + (item.get("aliases") or [])
                    if name
                }
                if ref not in names:
                    continue
            statuses = {
                str(item.get("status") or "UNKNOWN").upper() for item in items
            }
            # 固定展开顺序：禁止依赖集合迭代顺序，保证跨进程/重启结果一致。
            ordered_statuses = [
                status
                for status in ("ACTIVE", "DEPRECATED", "UNKNOWN")
                if status in statuses
            ]
            ordered_statuses.extend(
                sorted(statuses - {"ACTIVE", "DEPRECATED", "UNKNOWN"})
            )
            feature_names = representative.get("feature_names") or []
            base = {
                "feature_key": identity[0],
                "resource_id": identity[1] or None,
                "feature_id": representative.get("feature_id", ""),
                "display_name": representative.get("display_name", ""),
                "feature_name": (
                    feature_names[0]
                    if feature_names
                    else representative.get("title", "")
                ),
                "domain": representative.get("domain"),
                "owner": representative.get("owner"),
                "source_id": representative.get("source_id"),
                "doc_version": representative.get("doc_version"),
            }
            if len(ordered_statuses) > 1:
                has_status_conflict = True
                # 同一 key/resource 的状态不一致（含 UNKNOWN 与已知状态并存）
                # 无法合成一个可选身份；按固定顺序展开为真实状态选项，避免
                # 静默丢弃证据或依赖集合顺序给出不稳定答案。
                for status in ordered_statuses:
                    status_items = [
                        item
                        for item in items
                        if str(item.get("status") or "UNKNOWN").upper() == status
                    ]
                    if not status_items:
                        continue
                    status_rep = status_items[0]
                    filtered.append(
                        {
                            **base,
                            "status": status,
                            "source_id": status_rep.get("source_id"),
                            "doc_version": status_rep.get("doc_version"),
                        }
                    )
            else:
                filtered.append({**base, "status": ordered_statuses[0]})
        if not filtered:
            return {"state": "NONE", "candidates": [], "matched": False}
        if selected is not None:
            return {
                "state": "UNIQUE",
                "candidates": filtered[:1],
                "matched": True,
            }
        state = "AMBIGUOUS" if len(filtered) > 1 else "UNIQUE"
        if has_status_conflict:
            state = "CONFLICT"
        return {"state": state, "candidates": filtered[:5], "matched": True}

    @staticmethod
    def _filter_result_by_status(result: ToolResult, status: str) -> ToolResult:
        """同一 key/resource 新旧状态共存时，只保留用户选定状态的证据。"""
        kept_citations = [
            item
            for item in result.citations
            if str(item.get("status") or "UNKNOWN").upper() == status
        ]
        kept_evidence_ids = {
            item.get("evidence_id") for item in kept_citations if item.get("evidence_id")
        }
        kept_evidence = [
            item for item in result.evidence if item.evidence_id in kept_evidence_ids
        ]
        return result.model_copy(
            update={"citations": kept_citations, "evidence": kept_evidence}
        )

    @staticmethod
    def _unique_candidate(resolution: dict) -> dict | None:
        if resolution.get("state") != "UNIQUE":
            return None
        candidates = resolution.get("candidates") or []
        return candidates[0] if len(candidates) == 1 else None

    @staticmethod
    def _asks_history(question: str) -> bool:
        """是否允许唯一 DEPRECATED 候选绕过“非历史问题”澄清。"""
        return any(word in question for word in ("废弃", "历史", "旧版本", "下线", "停用"))

    @staticmethod
    def _wants_historical_evidence(question: str) -> bool:
        """是否明确要求旧资料；不能把“是否已下线”等状态询问一律过滤成旧证据。"""
        return any(
            phrase in question
            for phrase in (
                "历史口径",
                "历史版本",
                "旧版本",
                "废弃口径",
                "废弃版本",
                "停用前",
                "下线前",
                "原来的口径",
                "之前的口径",
            )
        )

    def _should_clarify_feature(
        self, resolution: dict, intent: IntentResult, request: AgentRequest
    ) -> bool:
        if request.feature_selection is not None:
            return False
        if self._wants_historical_evidence(request.question) and len(
            {
                (item["feature_key"], item.get("resource_id"))
                for item in resolution.get("candidates", [])
            }
        ) <= 1:
            return False
        if not intent.feature_ref or not resolution.get("matched"):
            return False
        state = resolution.get("state")
        if state in {"AMBIGUOUS", "CONFLICT"}:
            return True
        candidate = self._unique_candidate(resolution)
        return bool(
            candidate
            and candidate.get("status") == "DEPRECATED"
            and not self._asks_history(request.question)
        )

    async def _feature_clarify(
        self,
        state: _RunState,
        sink,
        intent: IntentResult,
        *,
        candidates: list[dict],
        reason: str,
    ) -> AgentOutcome:
        payload_candidates = []
        for index, item in enumerate(candidates[:5], start=1):
            payload_candidates.append(
                {
                    "candidate_id": f"f{index}",
                    "feature_key": item["feature_key"],
                    "resource_id": item.get("resource_id"),
                    "feature_id": item.get("feature_id", ""),
                    "display_name": item.get("display_name", ""),
                    "feature_name": item.get("feature_name", ""),
                    "domain": item.get("domain"),
                    "owner": item.get("owner"),
                    "status": item.get("status", "UNKNOWN"),
                }
            )
        outcome = AgentOutcome(
            outcome_type=ReplyType.CLARIFY,
            intent=intent,
            diagnostics={
                "clarification_question": "你指的是以下哪个特征？",
                "reason_code": reason,
                "feature_ref": intent.feature_ref,
                "candidates": payload_candidates,
                # Session 结算时替换为绑定会话/原 turn 的签名 token；AI-Service
                # 不持有密钥，也不把内部 source/version 暴露给用户卡片。
                "selection_required": True,
            },
        )
        await self._emit(
            state,
            sink,
            AgentEventType.VALIDATION_FINISHED,
            {
                "check_name": "feature_resolution",
                "error_code": reason,
                "result": "DEGRADED",
                "attempt_no": state.request.attempt_no,
                "repair_index": 0,
                "duration_ms": 0,
                "side": "ai_service",
                "candidate_count": len(payload_candidates),
            },
        )
        return await self._finalize(state, sink, outcome)

    # ------------------------------------------------------------------ 结果

    def _smalltalk_outcome(self, request: AgentRequest, intent: IntentResult) -> AgentOutcome:
        evidence_id = new_id("ev")
        evidence = Evidence(
            evidence_id=evidence_id,
            kind=EvidenceKind.USER_INPUT,
            source_id=request.turn_id,
            source_version=None,
            title="用户消息",
            snippet=request.question[:500],
            observed_at=utcnow(),
            trust="trusted",
        )
        draft = AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.USER_REQUIREMENT,
                    text="用户发送了问候。",
                    evidence_ids=[evidence_id],
                )
            ],
            closing="你好！我是特征平台助手，可以回答特征口径、接入用法与平台文档相关问题。",
        )
        return AgentOutcome(
            outcome_type=ReplyType.ANSWER,
            intent=intent,
            draft=draft,
            evidence=[evidence],
        )

    @staticmethod
    def _empty_coverage_code(result: ToolResult) -> str:
        """空结果按 coverage 三态归因；未知 coverage 不冒充“已确认无资料”。

        旧静态适配器不上报 coverage 时保留 ``NO_EVIDENCE``，避免一次性改变
        所有历史测试/导出分类；真实 HTTP RAG 必须显式返回 coverage。
        """
        if result.error_code == "INSUFFICIENT_COVERAGE":
            return "INSUFFICIENT_COVERAGE"
        scope = result.coverage.queried_scope if result.coverage else {}
        if isinstance(scope, dict) and scope.get("coverage_state") == "INCOMPLETE":
            return "INSUFFICIENT_COVERAGE"
        return "NO_EVIDENCE"

    def _degraded_outcome(
        self,
        state: _RunState,
        *,
        intent: IntentResult | None,
        code: str,
        retryable: bool,
        reason_code: str | None = None,
    ) -> AgentOutcome:
        intent = intent or IntentResult(
            task_intent="knowledge_qa",
            confidence=0.0,
            provenance="rule",
        )
        logger.warning(
            "degraded run=%s turn=%s attempt=%s code=%s retryable=%s "
            "model_calls=%s tool_calls=%s repairs=%s",
            state.request.run_id,
            state.request.turn_id,
            state.request.attempt_no,
            code,
            retryable,
            state.budget.model_calls,
            state.budget.tool_calls,
            state.budget.repairs,
        )
        diagnostics = {
            "message": (
                "当前资料未能核实这个问题，或部分能力暂时不可用。"
                "请补充特征名、所属业务域或相关文档链接；也可以转人工进一步确认。"
            ),
            "error_code": code,
            "retryable": retryable,
            "budget": self._budget_digest(state),
        }
        if reason_code is not None:
            diagnostics["reason_code"] = reason_code
        return AgentOutcome(
            outcome_type=ReplyType.DEGRADED,
            intent=intent,
            diagnostics=diagnostics,
        )

    async def _finalize(self, state: _RunState, sink, outcome: AgentOutcome) -> AgentOutcome:
        # 所有 outcome 都校验：CLARIFY/DEGRADED 不得携带隐藏 draft/evidence，
        # 存在性固定文案与排他规则在 AI-Service 出口同样生效。
        verify_outcome(outcome)
        rendered = render_outcome(outcome)
        if not rendered.text.strip():
            raise AgentExecutionError("EMPTY_RENDERED_ANSWER", "渲染结果为空")
        await self._change_phase(state, sink, Phase.FINALIZE, "OUTCOME_READY")
        digest = hashlib.sha256(rendered.text.encode("utf-8")).hexdigest()[:16]
        finished_payload = {
            "outcome_type": outcome.outcome_type.value,
            "outcome_digest": digest,
        }
        if getattr(self._settings, "agent_understand_routing_enabled", False):
            finished_payload["intent_provenance"] = state.intent_provenance
            finished_payload["understanding_fallback_reason"] = (
                state.understanding_fallback_reason
            )
        await self._emit(
            state,
            sink,
            AgentEventType.EXECUTION_FINISHED,
            finished_payload,
        )
        await self._change_phase(state, sink, Phase.DONE, "EXECUTION_FINISHED")
        return outcome

    # ------------------------------------------------------------------ Phase / 事件

    async def _change_phase(
        self, state: _RunState, sink, target: Phase, reason_code: str
    ) -> None:
        await self._check_cancelled(state, state.cancellation)
        assert_transition(state.phase, target)
        from_phase = state.phase
        state.phase = target
        await self._emit(
            state,
            sink,
            AgentEventType.PHASE_CHANGED,
            {
                "from_phase": from_phase.value,
                "to_phase": target.value,
                "reason_code": reason_code,
            },
        )

    async def _emit(
        self,
        state: _RunState,
        sink,
        event_type: AgentEventType,
        payload: dict,
    ) -> None:
        state.client_seq += 1
        event = AgentEvent(
            event_id=new_id("evt"),
            request_id=state.request.request_id,
            trace_id=state.request.trace_id,
            turn_id=state.request.turn_id,
            run_id=state.request.run_id,
            attempt_no=state.request.attempt_no,
            client_seq=state.client_seq,
            event_type=event_type,
            occurred_at=utcnow(),
            payload=bound_event_payload(payload),
        )
        state.events.append(event)
        try:
            await sink.emit(event)
        except Exception as exc:  # noqa: BLE001
            raise EventSinkFailure(f"事件持久化失败：{exc}") from exc

    async def _route_intent(
        self, request: AgentRequest, rule_intent: IntentResult
    ) -> _Routing:
        """规则快路径 → LLM 理解 → 规则 fallback；不改变 workflow 映射。"""
        if self._is_rule_fastpath(request, rule_intent):
            decision = self._policy.decide(
                intent=rule_intent,
                question=request.question,
                catalog_available=self._catalog_available(),
                clarification_failures=self._clarification_failures(request),
            )
            self._record_routing("rule_fastpath", None, None)
            return _Routing(rule_intent, decision, "rule_fastpath")

        result: ShadowResult | None = None
        try:
            result = await self._understanding_shadow.understand(
                request.question,
                [item.content for item in request.history],
            )
        except Exception:  # noqa: BLE001 - 理解失败必须回退规则，不得打断主链路
            logger.warning("understanding_routing_failed run=%s", request.run_id)

        if result is None or result.understanding is None:
            reason = (
                result.fallback_reason.value
                if result is not None and result.fallback_reason is not None
                else "EXCEPTION"
            )
            decision = self._policy.decide(
                intent=rule_intent,
                question=request.question,
                catalog_available=self._catalog_available(),
                clarification_failures=self._clarification_failures(request),
            )
            self._record_routing("rule_fallback", result, reason)
            logger.warning(
                "understanding_routing_fallback run=%s reason=%s",
                request.run_id,
                reason,
            )
            return _Routing(rule_intent, decision, "rule_fallback", reason)

        self._understanding_shadow.record(
            result, run_id=request.run_id, turn_id=request.turn_id
        )
        decision = self._policy.decide(
            understanding=result.understanding,
            question=request.question,
            catalog_available=self._catalog_available(),
            clarification_failures=self._clarification_failures(request),
        )
        intent = self._intent_from_understanding(result.understanding, decision)
        self._record_routing("llm", result, None)
        return _Routing(intent, decision, "llm")

    @staticmethod
    def _record_routing(
        provenance: str,
        result: ShadowResult | None,
        fallback_reason: str | None,
    ) -> None:
        # 指标维度只允许 model/prompt_version/result/direction；provenance 编码进指标名。
        name = f"understanding_routing_{provenance}"
        outcome = "error" if fallback_reason else "ok"
        metrics.incr(f"{name}_calls", result=outcome)
        if result is not None:
            metrics.observe(
                f"{name}_seconds", result.latency_ms / 1000, result=outcome
            )
            for direction, tokens in (
                ("input", result.prompt_tokens),
                ("output", result.completion_tokens),
            ):
                if tokens is not None:
                    metrics.incr(
                        f"{name}_tokens",
                        tokens,
                        direction=direction,
                    )
        if fallback_reason:
            metrics.incr(
                f"understanding_routing_fallback_{fallback_reason.lower()}_calls",
                result="error",
            )

    @staticmethod
    def _is_rule_fastpath(request: AgentRequest, intent: IntentResult) -> bool:
        if request.feature_selection is not None:
            return True
        if "greeting" in intent.signals:
            return True
        if Aspect.EXISTENCE in intent.aspects:
            return True
        if "requirement" in intent.signals:
            return True
        lowered = request.question.lower()
        return any(hint in lowered for hint in _EXPLICIT_ROUTING_COMMANDS)

    def _catalog_available(self) -> bool:
        """配置/装配级目录可用性，不做运行时硬失败探测。

        满足其一即可：开关开启且配置了目录地址；或已注册且启用的
        ``query_feature`` 工具（测试注入与显式装配场景）。
        """
        if getattr(self._settings, "agent_query_feature_enabled", False) and getattr(
            self._settings, "catalog_base_url", None
        ):
            return True
        tools = getattr(self, "_tools", None)
        tool = tools.get("query_feature") if tools is not None else None
        return bool(tool is not None and tool.spec.enabled)

    @staticmethod
    def _clarification_failures(request: AgentRequest) -> int:
        """历史中已发出的服务端固定澄清问题次数；用于 handoff ③。"""
        return sum(
            1
            for message in request.history
            if message.role == "assistant"
            and message.content.strip() in _CLARIFICATION_TEXTS
        )

    def _intent_from_understanding(
        self,
        understanding: ConversationUnderstanding,
        decision: PolicyDecision,
    ) -> IntentResult:
        feature_ref = None
        if understanding.feature_mentions:
            mention = understanding.feature_mentions[0]
            feature_ref = mention.resolved_name or mention.text
        normalized = (
            normalize_feature_ref(
                feature_ref,
                qualifier_prefixes=self._settings.feature_qualifier_prefix_set,
            )
            if feature_ref
            else ""
        )
        if understanding.task_intent is TaskIntent.FEATURE_CONSULTATION:
            feature_route = FeatureRoute.EXISTING
        elif understanding.task_intent is TaskIntent.FEATURE_REQUIREMENT:
            feature_route = FeatureRoute.POTENTIAL_GAP
        else:
            feature_route = None
        clarification = (
            self._server_clarification(
                decision.clarification_question,
                aspects=understanding.aspects,
            )
            if decision.needs_clarification
            else None
        )
        return IntentResult(
            task_intent=understanding.task_intent,
            feature_route=feature_route,
            aspects=list(understanding.aspects),
            feature_ref=feature_ref,
            normalized_feature_ref=normalized or None,
            confidence=understanding.confidence,
            provenance="llm",
            signals=["llm_understanding"],
            needs_clarification=clarification is not None,
            clarification_question=clarification,
        )

    @staticmethod
    def _server_clarification(
        question: str | None, *, aspects: list[Aspect]
    ) -> str:
        """把策略层固定问题收敛到 claims 允许的服务端固定集合。"""
        if question in (CLARIFY_MULTIPLE_NAMES, CLARIFY_MIXED_ASPECTS):
            return question
        if question == CLARIFY_MISSING_SUBJECT:
            if Aspect.EXISTENCE in aspects:
                return _CLARIFY_MISSING_SUBJECT_EXISTENCE
            return _CLARIFY_MISSING_SUBJECT_SERVICE
        return _CLARIFY_MISSING_SUBJECT_SERVICE

    async def _run_understanding_shadow(self, request) -> None:
        """旁路执行一次理解 shadow；失败只记录，不影响路由与预算。"""
        if self._understanding_shadow is None:
            return
        try:
            result = await self._understanding_shadow.understand(
                request.question, [item.content for item in request.history]
            )
            self._understanding_shadow.record(
                result, run_id=request.run_id, turn_id=request.turn_id
            )
        except Exception:  # noqa: BLE001 - shadow 永不打断主链路
            logger.warning("understanding_shadow_failed run=%s", request.run_id)

    async def _check_cancelled(
        self, state: _RunState, cancellation: CancellationChecker | None
    ) -> None:
        cancellation = cancellation or state.cancellation
        if cancellation is None:
            return
        if await cancellation.is_cancelled(state.request.cancellation_ref):
            raise AgentCancelledError("attempt 已取消或租约失效")

    @staticmethod
    def _budget_digest(state: _RunState) -> dict:
        return {
            "model_calls": state.budget.model_calls,
            "tool_calls": state.budget.tool_calls,
            "repairs": state.budget.repairs,
            "remaining_ms": max(0, int(state.budget.remaining_seconds() * 1000)),
        }
