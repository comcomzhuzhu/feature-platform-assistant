"""L3 新链路回放：理解夹具 → 策略 → 执行 → 生成 → 校验 → 渲染。

模型输出与外部服务（RAG / 权威目录）全部来自录制夹具，判定确定性、
不访问网络、不连接数据库。用例见 ``datasets/l3/agent_replay_cases.jsonl``。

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

from ai_service.contracts.claim import AnswerDraft, Claim, ClaimKind
from ai_service.contracts.evidence import (
    Evidence,
    EvidenceKind,
    SourceType,
    Trust,
    Visibility,
)
from ai_service.contracts.plan import PlanTemplate
from ai_service.contracts.request import PrincipalContext, Request
from ai_service.contracts.understanding import Aspect, FeatureMention, Understanding
from ai_service.execution import ClaimGenerator, ExecutionEngine
from ai_service.execution.generation import GenerationResult, SkipReason
from ai_service.policy import PolicyEngine, PolicySignals
from ai_service.render import AnswerRenderer
from ai_service.tools.base import CatalogCoverage, CoverageState, ToolResult, ToolStatus
from ai_service.utils import utcnow
from ai_service.verification import ClaimVerifier

DEFAULT_CASES = REPO_ROOT / "datasets" / "l3" / "agent_replay_cases.jsonl"
DEFAULT_REPORT = REPO_ROOT / "datasets" / "expected" / "last_l3_report.json"

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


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
        self.calls = 0

    async def resolve(self, feature_ref, scope, *, deadline_at=None) -> ToolResult:
        self.calls += 1
        coverage_raw = self._fixture.get("coverage") or {}
        coverage = CatalogCoverage(
            complete=bool(coverage_raw.get("complete", True)),
            missing_partitions=tuple(coverage_raw.get("missing_partitions") or ()),
            queried_scopes=tuple(coverage_raw.get("queried_scopes") or ("feature_catalog",)),
            snapshot_version=coverage_raw.get("snapshot_version") or "catalog-snapshot-1",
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
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self._items = items
        self.calls = 0

    async def retrieve(self, query, source_types, scope, *, top_k=5, deadline_at=None):
        self.calls += 1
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
        return ToolResult(
            tool="rag",
            status=ToolStatus.OK if evidence else ToolStatus.EMPTY,
            evidence=evidence,
            coverage=CoverageState.COMPLETE,
        )


class _Generator(ClaimGenerator):
    """跳过模型调用，直接返回录制 draft；非咨询模板按真实语义 skipped。"""

    def __init__(self, draft: dict[str, Any] | None) -> None:
        self._draft = draft

    async def generate(self, execution, request, *, run_id="", turn_id=""):
        if execution.plan.template is not PlanTemplate.CONSULTATION:
            reason = (
                SkipReason.EXISTENCE_SHORT_CIRCUIT
                if execution.plan.template is PlanTemplate.EXISTENCE
                else SkipReason.NON_GENERATIVE_TEMPLATE
            )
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
        if self._draft is None:
            return GenerationResult(
                draft=None,
                skipped=True,
                skip_reason=SkipReason.NO_EVIDENCE,
                failure=None,
                attempts=0,
                repairs=0,
                latency_ms=0,
                prompt_tokens=None,
                completion_tokens=None,
                model="replay",
            )
        draft = AnswerDraft(
            claims=[
                Claim(
                    claim_id=str(item["claim_id"]),
                    kind=ClaimKind(str(item["kind"])),
                    text=str(item["text"]),
                    evidence_ids=[str(value) for value in item["evidence_ids"]],
                )
                for item in self._draft.get("claims") or []
            ]
        )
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
    return Request(
        request_id="replay",
        trace_id="replay",
        turn_id="replay",
        run_id="replay",
        attempt_no=1,
        conversation_id="replay",
        question=case["question"],
        principal=PrincipalContext(
            principal_id="replay",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        deadline_at=utcnow() + timedelta(seconds=30),
        cancellation_ref="replay",
    )


async def replay_case(case: dict[str, Any]) -> dict[str, Any]:
    request = _request(case)
    understanding = _understanding(case)
    catalog = _Catalog(case.get("catalog"))
    rag = _Rag(case.get("rag") or [])
    signals = PolicySignals(
        catalog_available=case.get("catalog") is not None,
        retrieval_available=bool(case.get("rag")),
    )
    plan = PolicyEngine().decide(understanding, request, signals=signals)
    execution = await ExecutionEngine(catalog=catalog, rag=rag).execute(plan, request)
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
    checks = {
        "outcome": outcome.outcome_type.value == str(expect.get("outcome")),
        "claim_kinds": actual_claims == set(expect.get("claim_kinds") or []),
        "evidence_kinds": actual_evidence == set(expect.get("evidence_kinds") or []),
        "rag_calls": rag.calls == int(expect.get("rag_calls", rag.calls)),
        "catalog_calls": catalog.calls == int(
            expect.get("catalog_calls", catalog.calls)
        ),
        "rendered": bool(rendered.text.strip()),
    }
    return {
        "id": case.get("id"),
        "passed": all(checks.values()),
        "checks": checks,
        "outcome_type": outcome.outcome_type.value,
        "claims": sorted(actual_claims),
        "evidence": sorted(actual_evidence),
        "rag_calls": rag.calls,
        "catalog_calls": catalog.calls,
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
