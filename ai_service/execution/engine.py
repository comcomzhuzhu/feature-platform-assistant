"""执行层（R4）：按 ExecutionPlan 顺序调用只读工具并聚合证据。

设计依据：``docs/agent-runtime-selection.md`` §7 / §9。

- 只执行计划，不重新决策、不注入 PolicySignals；
- EXISTENCE 模板只跑 catalog，返回后立即短路，不过 RAG、不过模型；
- CLARIFY / DECLINE / HANDOFF / SMALLTALK 无步骤，不调工具；
- 范围为空 fail-closed；工具缺失、超时、上游失败与空结果分别保留可区分状态。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ai_service.contracts.evidence import Evidence, SourceType
from ai_service.contracts.plan import ExecutionPlan, PlanTemplate
from ai_service.contracts.request import Request
from ai_service.execution.sop_source import LocalSopSource
from ai_service.policy.scope import resolve_knowledge_scope
from ai_service.tools.base import CatalogCoverage, CoverageState, ToolResult, ToolStatus
from ai_service.tools.catalog import CatalogTool
from ai_service.tools.rag import RagTool
from ai_service.utils import utcnow


@dataclass(frozen=True)
class ExecutionResult:
    """一次计划执行的聚合结果；R5 校验与 R6 结算的输入。"""

    plan: ExecutionPlan
    status: ToolStatus
    evidence: tuple[Evidence, ...] = ()
    coverage: CoverageState = CoverageState.NOT_REPORTED
    error_code: str | None = None
    catalog_coverage: CatalogCoverage | None = None
    not_found: bool = False
    short_circuit: bool = False
    tool_results: tuple[ToolResult, ...] = ()
    catalog_result: ToolResult | None = None
    diagnostics: dict[str, Any] = field(default_factory=dict)


_CANDIDATE_SOURCE_TYPES: tuple[SourceType, ...] = (
    SourceType.FEISHU_DOC,
    SourceType.TICKET,
    SourceType.CODE,
    SourceType.SQL,
    SourceType.MANUAL,
)


class ExecutionEngine:
    """按计划执行工具；不改变计划、不做业务判断。"""

    def __init__(
        self,
        *,
        catalog: CatalogTool | None = None,
        rag: RagTool | None = None,
        sop_source: LocalSopSource | None = None,
    ) -> None:
        self._catalog = catalog
        self._rag = rag
        # SOP 在真实 KB 接入前由本地手册供给，不发起外部 RAG。
        self._sop_source = sop_source or LocalSopSource()

    def candidate_sources(self, request: Request) -> tuple[SourceType, ...] | None:
        """澄清候选召回的可用来源；None 表示不具备发起条件。

        纯判定、不发起调用：调用方据此决定是否上报 TOOL_STARTED，
        避免「实际发起了一次外部检索但事件与指标里看不到」。
        """

        if self._rag is None:
            return None
        scope = resolve_knowledge_scope(request.principal)
        if scope.is_empty:
            return None
        if scope.source_types:
            sources = tuple(
                item for item in scope.source_types if item in _CANDIDATE_SOURCE_TYPES
            )
        else:
            sources = _CANDIDATE_SOURCE_TYPES
        return sources or None

    async def lookup_candidates(
        self,
        query: str,
        request: Request,
        *,
        sources: tuple[SourceType, ...],
        top_k: int = 5,
    ) -> ToolResult:
        """按已判定可用的来源召回澄清候选；上游失败由 ToolResult 表达，不抛异常。"""

        return await self._rag.retrieve(
            query,
            sources,
            resolve_knowledge_scope(request.principal),
            top_k=min(top_k, 5),
            deadline_at=request.deadline_at,
        )

    async def execute(
        self,
        plan: ExecutionPlan,
        request: Request,
    ) -> ExecutionResult:
        if not plan.steps:
            return ExecutionResult(
                plan=plan,
                status=ToolStatus.OK,
                diagnostics={"tool_calls": 0, "template": plan.template.value},
            )

        scope = resolve_knowledge_scope(request.principal)
        if scope.is_empty:
            return ExecutionResult(
                plan=plan,
                status=ToolStatus.DENIED,
                error_code="SCOPE_EMPTY",
                diagnostics={"reason": "SCOPE_EMPTY"},
            )

        results: list[ToolResult] = []
        evidence: list[Evidence] = []
        step_diagnostics: list[dict[str, Any]] = []
        final: ToolResult | None = None
        catalog_result: ToolResult | None = None

        for step in plan.steps:
            if utcnow() >= request.deadline_at:
                final = ToolResult(
                    tool=step.tool,
                    status=ToolStatus.TIMEOUT,
                    error_code="DEADLINE_EXCEEDED",
                )
                step_diagnostics.append(
                    {
                        "tool": step.tool,
                        "status": final.status.value,
                        "error_code": final.error_code,
                    }
                )
                results.append(final)
                break

            if plan.template is PlanTemplate.SOP and step.tool == "rag":
                # SOP 只读本地手册；不调用 RagTool，避免占位集合必然空召回。
                result = self._sop_source.resolve(step.inputs.query)
            elif step.tool == "catalog":
                if self._catalog is None:
                    result = ToolResult(
                        tool="catalog",
                        status=ToolStatus.NOT_CONFIGURED,
                        error_code="TOOL_NOT_CONFIGURED",
                    )
                    results.append(result)
                    catalog_result = result
                    if plan.template is PlanTemplate.EXISTENCE:
                        final = result
                        break
                    step_diagnostics.append(
                        {
                            "tool": "catalog",
                            "status": result.status.value,
                            "error_code": result.error_code,
                        }
                    )
                    continue
                result = await self._catalog.resolve(
                    step.inputs.feature_ref,
                    scope,
                    deadline_at=request.deadline_at,
                )
                catalog_result = result
            else:
                if self._rag is None:
                    final = ToolResult(
                        tool="rag",
                        status=ToolStatus.NOT_CONFIGURED,
                        error_code="TOOL_NOT_CONFIGURED",
                    )
                    results.append(final)
                    step_diagnostics.append(
                        {
                            "tool": "rag",
                            "status": final.status.value,
                            "error_code": final.error_code,
                        }
                    )
                    break
                result = await self._rag.retrieve(
                    step.inputs.query,
                    step.inputs.source_types,
                    scope,
                    top_k=step.inputs.top_k,
                    deadline_at=request.deadline_at,
                )

            results.append(result)
            evidence.extend(result.evidence)
            step_diagnostics.append(
                {
                    "tool": result.tool,
                    "status": result.status.value,
                    "error_code": result.error_code,
                    "evidence": len(result.evidence),
                    "coverage": result.coverage.value,
                }
            )

            if plan.template is PlanTemplate.EXISTENCE:
                final = result
                break
            if step.tool == "catalog":
                # 咨询模板中的 catalog 是可选前缀；失败不阻断 RAG。
                continue
            final = result
            if result.status is not ToolStatus.OK:
                break

        if final is None:
            final = results[-1] if results else None
        if final is None:
            return ExecutionResult(
                plan=plan,
                status=ToolStatus.EMPTY,
                evidence=tuple(_dedupe(evidence)),
                diagnostics={"steps": step_diagnostics},
            )

        return ExecutionResult(
            plan=plan,
            status=final.status,
            evidence=tuple(_dedupe(evidence)),
            coverage=final.coverage,
            error_code=final.error_code,
            catalog_coverage=final.catalog_coverage,
            not_found=final.not_found,
            short_circuit=plan.template is PlanTemplate.EXISTENCE,
            tool_results=tuple(results),
            catalog_result=catalog_result,
            diagnostics={
                "template": plan.template.value,
                "steps": step_diagnostics,
                "tool_calls": len(results),
            },
        )


def _dedupe(evidence: list[Evidence]) -> list[Evidence]:
    seen: set[str] = set()
    ordered: list[Evidence] = []
    for item in evidence:
        if item.evidence_id in seen:
            continue
        seen.add(item.evidence_id)
        ordered.append(item)
    return ordered
