"""L3 新链路回放：理解夹具 → 策略 → 执行 → 生成 → 校验 → 渲染。

模型输出与外部服务（RAG / 权威目录）全部来自录制夹具，判定确定性、
不访问网络、不连接数据库。用例见 ``datasets/l3/agent_replay_cases.jsonl``。

用例可显式给出 ``understanding`` / ``principal`` / ``signals`` / ``history``，
以及 ``catalog.mode`` / ``rag.mode``，用于覆盖 7 个计划模板与工具异常态；
缺省时沿用「按 expect 推导理解结果」的旧行为。

用法::

    .\\.venv\\Scripts\\python.exe -m datasets.scripts.check_agent_replay
"""

# ruff: noqa: E402 - 先补仓库根到 sys.path，才能以脚本方式直接运行

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_service.contracts.evidence import (
    Evidence,
    EvidenceKind,
    SourceType,
    Trust,
    Visibility,
)
from ai_service.contracts.request import (
    HistoryMessage,
    PrincipalContext,
    Request,
)
from ai_service.contracts.understanding import (
    Aspect,
    ClarificationReason,
    FeatureMention,
    SopScenario,
    TaskIntent,
    Understanding,
)
from ai_service.execution import ClaimGenerator, ExecutionEngine
from ai_service.execution.generation import (
    MAX_EVIDENCE_ITEMS,
    GenerationFailure,
    GenerationResult,
    SkipReason,
    _InvalidOutput,
    _parse_draft,
    _skip_reason,
)
from ai_service.policy import PolicyEngine, PolicySignals
from ai_service.render import AnswerRenderer
from ai_service.tools.base import CatalogCoverage, CoverageState, ToolResult, ToolStatus
from ai_service.utils import utcnow
from ai_service.verification import ClaimVerifier

DEFAULT_CASES = REPO_ROOT / "datasets" / "l3" / "agent_replay_cases.jsonl"
DEFAULT_REPORT = REPO_ROOT / "datasets" / "expected" / "last_l3_report.json"

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")

# 工具异常态：与 ai_service/tools 的状态语义一一对应，不新增错误码。
_CATALOG_FAILURE_MODES: dict[str, tuple[ToolStatus, str]] = {
    "timeout": (ToolStatus.TIMEOUT, "CATALOG_TIMEOUT"),
    "denied": (ToolStatus.DENIED, "CATALOG_DENIED"),
    "failed": (ToolStatus.FAILED, "CATALOG_UPSTREAM_UNAVAILABLE"),
    "invalid_input": (ToolStatus.INVALID_INPUT, "CATALOG_INVALID_INPUT"),
    "response_too_large": (
        ToolStatus.RESPONSE_TOO_LARGE,
        "CATALOG_RESPONSE_TOO_LARGE",
    ),
}

_RAG_FAILURE_MODES: dict[str, tuple[ToolStatus, str]] = {
    "timeout": (ToolStatus.TIMEOUT, "RAG_TIMEOUT"),
    "denied": (ToolStatus.DENIED, "RAG_DENIED"),
    "failed": (ToolStatus.FAILED, "RAG_UPSTREAM_UNAVAILABLE"),
}


class ReplayError(RuntimeError):
    """用例文件缺失或格式非法：退出码 2。"""


def _evidence(
    raw: dict[str, Any],
    *,
    kind: EvidenceKind,
    source_type: SourceType,
    trust: Trust,
    version: str,
) -> Evidence:
    return Evidence(
        evidence_id=str(raw["evidence_id"]),
        kind=kind,
        source_type=source_type,
        source_id=str(raw.get("source_id") or "doc_1"),
        source_version=str(raw.get("source_version") or version),
        visibility=Visibility.INTERNAL,
        trust=trust,
        snippet=str(raw.get("snippet") or raw.get("title") or "特征文档"),
        observed_at=utcnow(),
    )


class _Catalog:
    def __init__(self, fixture: dict[str, Any] | None) -> None:
        self._fixture = fixture or {}
        self._mode = str(self._fixture.get("mode") or "")
        self.calls = 0

    async def resolve(self, feature_ref, scope, *, deadline_at=None) -> ToolResult:
        self.calls += 1
        # 与真实 CatalogTool 一致：范围不满足时不发起上游请求，直接拒绝。
        if scope.is_empty:
            return ToolResult(
                tool="catalog", status=ToolStatus.DENIED, error_code="SCOPE_EMPTY"
            )
        if scope.source_types and SourceType.PLATFORM_API not in scope.source_types:
            return ToolResult(
                tool="catalog",
                status=ToolStatus.DENIED,
                error_code="CATALOG_SCOPE_DENIED",
            )
        failure = _CATALOG_FAILURE_MODES.get(self._mode)
        if failure is not None:
            status, error_code = failure
            return ToolResult(tool="catalog", status=status, error_code=error_code)

        coverage_raw = self._fixture.get("coverage") or {}
        coverage = CatalogCoverage(
            complete=bool(coverage_raw.get("complete", True)),
            missing_partitions=tuple(coverage_raw.get("missing_partitions") or ()),
            queried_scopes=tuple(coverage_raw.get("queried_scopes") or ("feature_catalog",)),
            snapshot_version=coverage_raw.get("snapshot_version") or "catalog-snapshot-1",
        )
        if self._mode == "missing_snapshot":
            return ToolResult(
                tool="catalog",
                status=ToolStatus.FAILED,
                error_code="CATALOG_MISSING_SNAPSHOT",
                catalog_coverage=CatalogCoverage(complete=coverage.complete),
            )
        resolved = self._fixture.get("resolved") or []
        coverage_evidence = Evidence(
            evidence_id="catalog-coverage",
            kind=EvidenceKind.CATALOG_COVERAGE,
            source_type=SourceType.PLATFORM_API,
            source_id="feature_catalog",
            source_version=coverage.snapshot_version or "catalog-snapshot-1",
            visibility=Visibility.INTERNAL,
            trust=Trust.AUTHORITATIVE,
            snippet=f"覆盖状态 {coverage.state.value}；快照 {coverage.snapshot_version}",
            observed_at=utcnow(),
        )
        if not resolved:
            if coverage.state is not CoverageState.COMPLETE:
                return ToolResult(
                    tool="catalog",
                    status=ToolStatus.FAILED,
                    error_code="INSUFFICIENT_COVERAGE",
                    coverage=CoverageState.INCOMPLETE,
                    catalog_coverage=coverage,
                    evidence=(coverage_evidence,),
                )
            return ToolResult(
                tool="catalog",
                status=ToolStatus.EMPTY,
                coverage=CoverageState.COMPLETE,
                catalog_coverage=coverage,
                not_found=True,
                evidence=(coverage_evidence,),
            )
        records = tuple(
            Evidence(
                evidence_id=f"catalog-record-{index}",
                kind=EvidenceKind.CATALOG_RECORD,
                source_type=SourceType.PLATFORM_API,
                source_id=str(record.get("feature_id") or "feature"),
                source_version=str(
                    record.get("version") or coverage.snapshot_version
                ),
                visibility=Visibility.INTERNAL,
                trust=Trust.AUTHORITATIVE,
                snippet=f"{record.get('feature_name')} 状态 {record.get('status')}",
                observed_at=utcnow(),
            )
            for index, record in enumerate(resolved, start=1)
        )
        return ToolResult(
            tool="catalog",
            status=ToolStatus.OK,
            evidence=(*records, coverage_evidence),
            coverage=coverage.state,
            catalog_coverage=coverage,
        )


class _Rag:
    def __init__(self, items: list[dict[str, Any]], *, mode: str = "") -> None:
        self._items = items
        self._mode = mode
        self.calls = 0

    async def retrieve(self, query, source_types, scope, *, top_k=5, deadline_at=None):
        self.calls += 1
        # 与真实 RagTool 一致：范围不满足时不发起上游请求，直接拒绝。
        if scope.is_empty:
            return ToolResult(
                tool="rag", status=ToolStatus.DENIED, error_code="SCOPE_EMPTY"
            )
        if scope.source_types and any(
            item not in scope.source_types for item in source_types
        ):
            return ToolResult(
                tool="rag", status=ToolStatus.DENIED, error_code="RAG_SCOPE_DENIED"
            )
        failure = _RAG_FAILURE_MODES.get(self._mode)
        if failure is not None:
            status, error_code = failure
            return ToolResult(tool="rag", status=status, error_code=error_code)

        evidence = tuple(
            _evidence(
                item,
                kind=EvidenceKind.RAG_CHUNK,
                source_type=SourceType.FEISHU_DOC,
                trust=Trust.TRUSTED,
                version="v1",
            )
            for item in self._items
        )
        if self._mode == "coverage_not_reported":
            return ToolResult(
                tool="rag",
                status=ToolStatus.EMPTY,
                evidence=evidence,
                coverage=CoverageState.NOT_REPORTED,
                error_code="COVERAGE_NOT_REPORTED" if not evidence else None,
            )
        if self._mode == "incomplete":
            return ToolResult(
                tool="rag",
                status=ToolStatus.FAILED if not evidence else ToolStatus.OK,
                evidence=evidence,
                coverage=CoverageState.INCOMPLETE,
                error_code="INSUFFICIENT_COVERAGE" if not evidence else None,
            )
        return ToolResult(
            tool="rag",
            status=ToolStatus.OK if evidence else ToolStatus.EMPTY,
            evidence=evidence,
            coverage=CoverageState.COMPLETE,
        )


class _Generator(ClaimGenerator):
    """跳过模型调用，直接返回录制 draft；跳过判定与输出校验复用真实实现。"""

    def __init__(self, draft: dict[str, Any] | None) -> None:
        self._draft = draft

    @staticmethod
    def _skipped(reason: SkipReason) -> GenerationResult:
        return GenerationResult(
            draft=None,
            skipped=True,
            skip_reason=reason,
            failure=None,
            attempts=0,
            repairs=0,
            latency_ms=0,
            prompt_tokens=None,
            completion_tokens=None,
            model="replay",
        )

    @staticmethod
    def _failed(failure: GenerationFailure) -> GenerationResult:
        return GenerationResult(
            draft=None,
            skipped=False,
            skip_reason=None,
            failure=failure,
            attempts=1,
            repairs=1,
            latency_ms=0,
            prompt_tokens=None,
            completion_tokens=None,
            model="replay",
        )

    async def generate(self, execution, request, *, run_id="", turn_id=""):
        skip = _skip_reason(execution)
        if skip is not None:
            return self._skipped(skip)
        if self._draft is None:
            return self._skipped(SkipReason.NO_EVIDENCE)
        available = {
            item.evidence_id for item in execution.evidence[:MAX_EVIDENCE_ITEMS]
        }
        try:
            draft = _parse_draft(json.dumps(self._draft, ensure_ascii=False), available)
        except _InvalidOutput as exc:
            return self._failed(exc.failure)
        return GenerationResult(
            draft=draft,
            skipped=False,
            skip_reason=None,
            failure=None,
            attempts=1,
            repairs=0,
            latency_ms=0,
            prompt_tokens=None,
            completion_tokens=None,
            model="replay",
        )


def _feature_ref(question: str) -> str:
    for token in _IDENTIFIER.findall(question):
        if token.lower() not in {"what", "the", "how"}:
            return token
    return "unknown_feature"


def _understanding(case: dict[str, Any]) -> Understanding:
    raw = case.get("understanding")
    if isinstance(raw, dict):
        mentions = [
            FeatureMention(
                text=str(item["text"]),
                resolved_name=item.get("resolved_name"),
                source=item.get("source") or "current",
            )
            for item in raw.get("feature_mentions") or []
        ]
        reason = raw.get("clarification_reason")
        return Understanding(
            task_intent=TaskIntent(raw.get("task_intent") or "feature_consultation"),
            aspects=[Aspect(item) for item in raw.get("aspects") or []],
            feature_mentions=mentions,
            resolved_query=str(raw.get("resolved_query") or ""),
            sop_scenario=(
                SopScenario(raw["sop_scenario"]) if raw.get("sop_scenario") else None
            ),
            multi_intent=bool(raw.get("multi_intent", False)),
            out_of_scope=bool(raw.get("out_of_scope", False)),
            needs_clarification=bool(raw.get("needs_clarification", False)),
            clarification_reason=(
                ClarificationReason(reason) if reason else None
            ),
            confidence=float(raw.get("confidence", 0.9)),
        )

    expect = case.get("expect") or {}
    kinds = {str(item) for item in expect.get("claim_kinds") or []}
    is_existence = case.get("catalog") is not None or "existence" in kinds
    aspects = [Aspect.EXISTENCE] if is_existence else [Aspect.DEFINITION]
    ref = _feature_ref(case["question"])
    return Understanding(
        task_intent="feature_consultation",
        aspects=aspects,
        feature_mentions=[FeatureMention(text=ref, resolved_name=ref)],
        resolved_query=case["question"],
        confidence=0.9,
    )


def _request(case: dict[str, Any]) -> Request:
    principal_raw = case.get("principal") or {}
    history = [
        HistoryMessage(
            role=str(item["role"]),
            content=str(item["content"]),
        )
        for item in case.get("history") or []
    ]
    return Request(
        request_id="replay",
        trace_id="replay",
        turn_id="replay",
        run_id="replay",
        attempt_no=1,
        conversation_id="replay",
        question=case["question"],
        history=history,
        principal=PrincipalContext(
            principal_id="replay",
            principal_type="user",
            permission_codes=list(
                principal_raw.get("permission_codes", ["knowledge:read"])
            ),
            allowed_source_types=[
                SourceType(item)
                for item in principal_raw.get("allowed_source_types", [])
            ],
        ),
        deadline_at=utcnow() + timedelta(seconds=30),
        cancellation_ref="replay",
    )


def _signals(case: dict[str, Any]) -> PolicySignals:
    raw = case.get("signals") or {}
    return PolicySignals(
        catalog_available=bool(
            raw.get("catalog_available", case.get("catalog") is not None)
        ),
        retrieval_available=bool(
            raw.get("retrieval_available", bool(case.get("rag")))
        ),
        clarification_failures=int(raw.get("clarification_failures", 0)),
        precondition_blocked=bool(raw.get("precondition_blocked", False)),
    )


def _rag_fixture(case: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    raw = case.get("rag")
    if isinstance(raw, dict):
        return list(raw.get("hits") or []), str(raw.get("mode") or "")
    return list(raw or []), ""


async def replay_case(case: dict[str, Any]) -> dict[str, Any]:
    request = _request(case)
    understanding = _understanding(case)
    catalog_fixture = case.get("catalog")
    catalog_mode = (
        str(catalog_fixture.get("mode") or "")
        if isinstance(catalog_fixture, dict)
        else ""
    )
    catalog = _Catalog(catalog_fixture)
    hits, rag_mode = _rag_fixture(case)
    rag = _Rag(hits, mode=rag_mode)
    catalog_tool = None if catalog_mode == "not_configured" else catalog
    rag_tool = None if rag_mode == "not_configured" else rag
    plan = PolicyEngine().decide(understanding, request, signals=_signals(case))
    execution = await ExecutionEngine(catalog=catalog_tool, rag=rag_tool).execute(
        plan, request
    )
    generation = await _Generator(case.get("draft")).generate(execution, request)
    # 与生产装配保持一致：存在断言文本门禁默认关闭（2026-12-11 用户裁定）。
    outcome = ClaimVerifier(existence_text_gate=False).verify(
        execution, generation, request
    )
    rendered = AnswerRenderer().render(outcome, execution)

    expect = case.get("expect") or {}
    actual_claims = (
        {claim.kind.value for claim in outcome.draft.claims}
        if outcome.draft is not None
        else set()
    )
    actual_evidence = {item.kind.value for item in outcome.evidence}
    catalog_check = rendered.diagnostics.get("catalog_check")
    checks: dict[str, bool] = {
        "outcome": outcome.outcome_type.value == str(expect.get("outcome")),
        "rag_calls": rag.calls == int(expect.get("rag_calls", rag.calls)),
        "catalog_calls": catalog.calls == int(
            expect.get("catalog_calls", catalog.calls)
        ),
        "rendered": bool(rendered.text.strip()),
    }
    if "claim_kinds" in expect:
        checks["claim_kinds"] = actual_claims == set(expect["claim_kinds"])
    if "evidence_kinds" in expect:
        checks["evidence_kinds"] = actual_evidence == set(expect["evidence_kinds"])
    if "template" in expect:
        checks["template"] = plan.template.value == str(expect["template"])
    if "catalog_check" in expect:
        checks["catalog_check"] = catalog_check == str(expect["catalog_check"])
    if "answer_contains" in expect:
        checks["answer_contains"] = all(
            str(item) in rendered.text for item in expect["answer_contains"]
        )
    if "answer_excludes" in expect:
        checks["answer_excludes"] = all(
            str(item) not in rendered.text for item in expect["answer_excludes"]
        )
    if "citations_max" in expect:
        checks["citations_max"] = len(rendered.citations) <= int(
            expect["citations_max"]
        )
    return {
        "id": case.get("id"),
        "passed": all(checks.values()),
        "checks": checks,
        "outcome_type": outcome.outcome_type.value,
        "template": plan.template.value,
        "claims": sorted(actual_claims),
        "evidence": sorted(actual_evidence),
        "rag_calls": rag.calls,
        "catalog_calls": catalog.calls,
        "catalog_check": catalog_check,
    }


def load_cases(path: Path = DEFAULT_CASES) -> list[dict[str, Any]]:
    if not path.exists():
        raise ReplayError(f"回放用例不存在：{path}")
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


async def evaluate(cases: list[dict[str, Any]]) -> dict[str, Any]:
    results = [await replay_case(case) for case in cases]
    passed = sum(1 for item in results if item["passed"])
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "cases": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="新链路 L3 回放")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()

    report = asyncio.run(evaluate(load_cases(args.cases)))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
