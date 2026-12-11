"""校验层（R5）：只判定 claims × evidence，不生成文案、不触发第二次生成。

设计依据：``docs/agent-runtime-selection.md`` §8。

- EXISTENCE claim 只能绑定目录证据；
- 非 EXISTENCE claim 执行存在断言文本门禁；
- 证据子集、版本、可见性、trust、approved sources 全部校验；
- R4 状态语义严格保留：FAILED / COVERAGE_NOT_REPORTED / DENIED 不等同空结果；
- 生成层 ``skipped`` 不是失败，按计划模板构造确定性 Outcome；
- 校验失败直接 DEGRADED，不保存半可信答案。
"""

from __future__ import annotations

from enum import StrEnum

from ai_service.contracts.claim import AnswerDraft, Claim, ClaimKind
from ai_service.contracts.evidence import Evidence, EvidenceKind, SourceType, Trust, Visibility
from ai_service.contracts.outcome import Outcome, OutcomeType
from ai_service.contracts.plan import PlanTemplate
from ai_service.contracts.request import Request
from ai_service.execution.engine import ExecutionResult
from ai_service.execution.generation import GenerationResult
from ai_service.policy.scope import resolve_knowledge_scope
from ai_service.tools.base import CoverageState, ToolStatus
from ai_service.utils import utcnow
from ai_service.verification.existence_gate import has_unverified_existence_assertion


class VerificationCode(StrEnum):
    EVIDENCE_SUBSET = "EVIDENCE_SUBSET"
    RESTRICTED_EVIDENCE = "RESTRICTED_EVIDENCE"
    UNTRUSTED_EVIDENCE = "UNTRUSTED_EVIDENCE"
    MISSING_SOURCE_VERSION = "MISSING_SOURCE_VERSION"
    SOURCE_NOT_APPROVED = "SOURCE_NOT_APPROVED"
    SCOPE_EMPTY = "SCOPE_EMPTY"
    EXISTENCE_BINDING = "EXISTENCE_BINDING"
    EXISTENCE_TEXT_ASSERTION = "EXISTENCE_TEXT_ASSERTION"


class _VerificationFailure(Exception):
    def __init__(self, code: VerificationCode) -> None:
        super().__init__(code.value)
        self.code = code


class ClaimVerifier:
    """确定性校验器；同一输入永远得到同一 Outcome。

    ``existence_text_gate`` 控制非 EXISTENCE claim 的存在断言文本门禁：
    默认开启；按用户 2026-12-11 裁定，生产装配默认关闭（见 ``AIServiceSettings``）。
    关闭后仍保留证据子集/版本/可见性/trust/来源与 EXISTENCE claim 的目录绑定校验。
    """

    def __init__(self, *, existence_text_gate: bool = True) -> None:
        self._existence_text_gate = existence_text_gate

    def verify(
        self,
        execution: ExecutionResult,
        generation: GenerationResult,
        request: Request,
    ) -> Outcome:
        template = execution.plan.template
        if template is PlanTemplate.CLARIFY:
            return self._clarify(execution)
        if template is PlanTemplate.DECLINE:
            return self._decline(execution)
        if template is PlanTemplate.HANDOFF:
            return self._handoff(execution)
        if template is PlanTemplate.SMALLTALK:
            return self._smalltalk(request)
        if template is PlanTemplate.EXISTENCE:
            return self._existence(execution, request)
        if template is PlanTemplate.SOP:
            return self._sop(execution, request)
        return self._consultation(execution, generation, request)

    # ---------------------------------------------------------------- templates

    @staticmethod
    def _clarify(execution: ExecutionResult) -> Outcome:
        question = execution.plan.clarification_question
        diagnostics = {
            "template": PlanTemplate.CLARIFY.value,
            "verified": True,
            "clarification_question": question.value if question else None,
        }
        candidates = _candidate_features(execution)
        if candidates:
            diagnostics["candidate_features"] = candidates
        return Outcome(
            outcome_type=OutcomeType.CLARIFY,
            diagnostics=diagnostics,
        )

    @staticmethod
    def _decline(execution: ExecutionResult) -> Outcome:
        reason = execution.plan.deny_reason
        return Outcome(
            outcome_type=OutcomeType.DECLINE,
            diagnostics={
                "template": PlanTemplate.DECLINE.value,
                "verified": True,
                "deny_reason": reason.value if reason else None,
            },
        )

    @staticmethod
    def _handoff(execution: ExecutionResult) -> Outcome:
        return Outcome(
            outcome_type=OutcomeType.HANDOFF,
            handoff_reason=execution.plan.handoff_reason,
            diagnostics={
                "template": PlanTemplate.HANDOFF.value,
                "verified": True,
            },
        )

    @staticmethod
    def _smalltalk(request: Request) -> Outcome:
        evidence = Evidence(
            evidence_id="ev_user_input",
            kind=EvidenceKind.USER_INPUT,
            source_type=SourceType.MANUAL,
            source_id=f"user_input:{request.turn_id}"[:255],
            source_version="turn",
            visibility=Visibility.INTERNAL,
            trust=Trust.TRUSTED,
            observed_at=utcnow(),
            snippet=request.question[:12000],
        )
        draft = AnswerDraft(
            claims=[
                Claim(
                    claim_id="c_smalltalk",
                    kind=ClaimKind.USER_REQUIREMENT,
                    text="用户发来问候或寒暄。",
                    evidence_ids=[evidence.evidence_id],
                )
            ]
        )
        return Outcome(
            outcome_type=OutcomeType.ANSWER,
            draft=draft,
            evidence=[evidence],
            diagnostics={
                "template": PlanTemplate.SMALLTALK.value,
                "verified": True,
            },
        )

    # ---------------------------------------------------------------- existence

    def _existence(self, execution: ExecutionResult, request: Request) -> Outcome:
        feature_ref = _feature_ref(execution)
        coverage = [
            item for item in execution.evidence if item.kind is EvidenceKind.CATALOG_COVERAGE
        ]
        if execution.status is ToolStatus.OK:
            records = [
                item
                for item in execution.evidence
                if item.kind is EvidenceKind.CATALOG_RECORD
            ]
            if not records or not coverage:
                return self._degraded(
                    PlanTemplate.EXISTENCE,
                    VerificationCode.EXISTENCE_BINDING.value,
                )
            draft = AnswerDraft(
                claims=[
                    Claim(
                        claim_id="c_existence",
                        kind=ClaimKind.EXISTENCE,
                        text=f"特征 {feature_ref} 在权威特征目录中存在。",
                        evidence_ids=[item.evidence_id for item in records][:20],
                    )
                ]
            )
            try:
                cited = self._validate(
                    execution,
                    draft,
                    request,
                    text_gate=False,
                )
            except _VerificationFailure as exc:
                return self._degraded(
                    PlanTemplate.EXISTENCE,
                    VerificationCode.EXISTENCE_BINDING.value,
                    detail=exc.code.value,
                )
            return Outcome(
                outcome_type=OutcomeType.ANSWER,
                draft=draft,
                evidence=_dedupe(cited + coverage),
                diagnostics={
                    "template": PlanTemplate.EXISTENCE.value,
                    "verified": True,
                    "feature_ref": feature_ref,
                    "not_found": False,
                    "snapshot_version": execution.catalog_coverage.snapshot_version
                    if execution.catalog_coverage
                    else None,
                },
            )

        if execution.status is ToolStatus.EMPTY and execution.not_found:
            if not coverage:
                return self._degraded(
                    PlanTemplate.EXISTENCE,
                    VerificationCode.EXISTENCE_BINDING.value,
                )
            draft = AnswerDraft(
                claims=[
                    Claim(
                        claim_id="c_existence",
                        kind=ClaimKind.EXISTENCE,
                        text=(
                            f"特征 {feature_ref} 不在权威特征目录的本次完整查询范围内。"
                        ),
                        evidence_ids=[coverage[0].evidence_id],
                    )
                ]
            )
            try:
                cited = self._validate(
                    execution,
                    draft,
                    request,
                    text_gate=False,
                )
            except _VerificationFailure as exc:
                return self._degraded(
                    PlanTemplate.EXISTENCE,
                    VerificationCode.EXISTENCE_BINDING.value,
                    detail=exc.code.value,
                )
            return Outcome(
                outcome_type=OutcomeType.ANSWER,
                draft=draft,
                evidence=_dedupe(cited),
                diagnostics={
                    "template": PlanTemplate.EXISTENCE.value,
                    "verified": True,
                    "feature_ref": feature_ref,
                    "not_found": True,
                    "snapshot_version": execution.catalog_coverage.snapshot_version
                    if execution.catalog_coverage
                    else None,
                },
            )

        return self._degraded(
            PlanTemplate.EXISTENCE,
            _execution_error_code(execution),
        )

    # ---------------------------------------------------------------- SOP

    def _sop(self, execution: ExecutionResult, request: Request) -> Outcome:
        sop = [
            item for item in execution.evidence if item.kind is EvidenceKind.SOP_RECORD
        ]
        if execution.status is ToolStatus.OK and sop:
            draft = AnswerDraft(
                claims=[
                    Claim(
                        claim_id="c_sop",
                        kind=ClaimKind.USAGE,
                        text=(sop[0].snippet or "已检索到 SOP 记录。")[:4000],
                        evidence_ids=[sop[0].evidence_id],
                    )
                ]
            )
            try:
                cited = self._validate(
                    execution,
                    draft,
                    request,
                    text_gate=False,
                )
            except _VerificationFailure as exc:
                return self._degraded(
                    PlanTemplate.SOP,
                    "CLAIM_VERIFICATION_FAILED",
                    detail=exc.code.value,
                )
            return Outcome(
                outcome_type=OutcomeType.ANSWER,
                draft=draft,
                evidence=_dedupe(cited),
                diagnostics={
                    "template": PlanTemplate.SOP.value,
                    "verified": True,
                },
            )

        if execution.status is ToolStatus.EMPTY:
            if execution.coverage is CoverageState.COMPLETE:
                return self._degraded(PlanTemplate.SOP, "SOP_NOT_FOUND")
            return self._degraded(PlanTemplate.SOP, _execution_error_code(execution))
        return self._degraded(PlanTemplate.SOP, _execution_error_code(execution))

    # ---------------------------------------------------------------- consultation

    def _consultation(
        self,
        execution: ExecutionResult,
        generation: GenerationResult,
        request: Request,
    ) -> Outcome:
        if generation.skipped:
            return self._degraded(
                PlanTemplate.CONSULTATION,
                _execution_error_code(execution),
            )
        if generation.draft is None:
            return self._degraded(
                PlanTemplate.CONSULTATION,
                generation.error_code or "MODEL_INVALID_OUTPUT",
            )
        try:
            cited = self._validate(
                execution,
                generation.draft,
                request,
                text_gate=self._existence_text_gate,
            )
        except _VerificationFailure as exc:
            return self._degraded(
                PlanTemplate.CONSULTATION,
                "CLAIM_VERIFICATION_FAILED",
                detail=exc.code.value,
            )
        return Outcome(
            outcome_type=OutcomeType.ANSWER,
            draft=generation.draft,
            evidence=cited,
            diagnostics={
                "template": PlanTemplate.CONSULTATION.value,
                "verified": True,
                "source_count": len(cited),
            },
        )

    # ---------------------------------------------------------------- shared

    def _validate(
        self,
        execution: ExecutionResult,
        draft: AnswerDraft,
        request: Request,
        *,
        text_gate: bool,
    ) -> list[Evidence]:
        scope = resolve_knowledge_scope(request.principal)
        evidence_map = {item.evidence_id: item for item in execution.evidence}
        ordered: list[Evidence] = []
        seen: set[str] = set()
        for claim in draft.claims:
            if claim.kind is not ClaimKind.EXISTENCE and text_gate:
                if has_unverified_existence_assertion(claim.text):
                    raise _VerificationFailure(
                        VerificationCode.EXISTENCE_TEXT_ASSERTION
                    )
            for evidence_id in claim.evidence_ids:
                evidence = evidence_map.get(evidence_id)
                if evidence is None:
                    raise _VerificationFailure(VerificationCode.EVIDENCE_SUBSET)
                self._check_evidence(evidence, scope)
                if claim.kind is ClaimKind.EXISTENCE and evidence.kind not in (
                    EvidenceKind.CATALOG_RECORD,
                    EvidenceKind.CATALOG_COVERAGE,
                ):
                    raise _VerificationFailure(VerificationCode.EXISTENCE_BINDING)
                if evidence_id not in seen:
                    seen.add(evidence_id)
                    ordered.append(evidence)
        if not ordered:
            raise _VerificationFailure(VerificationCode.EVIDENCE_SUBSET)
        return ordered

    @staticmethod
    def _check_evidence(evidence: Evidence, scope) -> None:
        if scope.is_empty:
            raise _VerificationFailure(VerificationCode.SCOPE_EMPTY)
        if evidence.visibility is Visibility.RESTRICTED:
            raise _VerificationFailure(VerificationCode.RESTRICTED_EVIDENCE)
        if evidence.trust is Trust.UNVERIFIED:
            raise _VerificationFailure(VerificationCode.UNTRUSTED_EVIDENCE)
        if not evidence.source_version.strip():
            raise _VerificationFailure(VerificationCode.MISSING_SOURCE_VERSION)
        if scope.source_types and evidence.source_type not in scope.source_types:
            raise _VerificationFailure(VerificationCode.SOURCE_NOT_APPROVED)

    def _degraded(
        self,
        template: PlanTemplate,
        error_code: str,
        *,
        detail: str | None = None,
    ) -> Outcome:
        diagnostics = {
            "template": template.value,
            "verified": False,
            "error_code": error_code,
        }
        if detail:
            diagnostics["detail"] = detail
        return Outcome(outcome_type=OutcomeType.DEGRADED, diagnostics=diagnostics)


def _candidate_features(execution: ExecutionResult) -> list[str]:
    """从澄清前的 RAG 证据中提取候选特征名；去重、最多 5 条。"""

    labels: list[str] = []
    for item in execution.evidence:
        if item.kind is not EvidenceKind.RAG_CHUNK:
            continue
        name = _labeled_value(item.snippet, "特征名")
        display = _labeled_value(item.snippet, "中文名")
        if not name:
            name = item.source_id.rsplit(":", 1)[-1]
        if not name:
            continue
        label = f"{name}（{display}）" if display and display != name else name
        if label not in labels:
            labels.append(label)
        if len(labels) >= 5:
            break
    return labels


def _labeled_value(snippet: str, label: str) -> str:
    for line in snippet.splitlines():
        text = line.strip()
        for separator in ("：", ":"):
            prefix = f"{label}{separator}"
            if text.startswith(prefix):
                value = text[len(prefix) :].strip()
                if value:
                    return value
    return ""


def _feature_ref(execution: ExecutionResult) -> str:
    for step in execution.plan.steps:
        if step.tool == "catalog":
            return step.inputs.feature_ref
    return "该特征"


def _execution_error_code(execution: ExecutionResult) -> str:
    if execution.error_code:
        return execution.error_code
    if execution.status is ToolStatus.TIMEOUT:
        return "UPSTREAM_TIMEOUT"
    if execution.status is ToolStatus.DENIED:
        return "UPSTREAM_DENIED"
    if execution.status is ToolStatus.FAILED:
        return "UPSTREAM_UNAVAILABLE"
    if execution.coverage is CoverageState.INCOMPLETE:
        return "INSUFFICIENT_COVERAGE"
    if execution.coverage is CoverageState.NOT_REPORTED:
        return "COVERAGE_NOT_REPORTED"
    return "NO_EVIDENCE"


def _dedupe(evidence: list[Evidence]) -> list[Evidence]:
    seen: set[str] = set()
    ordered: list[Evidence] = []
    for item in evidence:
        if item.evidence_id in seen:
            continue
        seen.add(item.evidence_id)
        ordered.append(item)
    return ordered
