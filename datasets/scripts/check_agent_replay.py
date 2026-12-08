"""L3 Agent 回放评测：意图 → 工具 → claims → 最终文案。

模型输出与外部服务（RAG / 权威目录）全部来自录制夹具，因此判定是确定性的，
不访问网络、不连接数据库。口径见 docs/DESIGN.md §14.1、§14.3、§14.4。
"""

# ruff: noqa: E402 - 先补仓库根到 sys.path，才能以脚本方式直接运行

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_service import CONTRACT_VERSION
from ai_service.catalog import CatalogCoverage, CatalogRecord, CatalogResult
from ai_service.contracts.claims import render_outcome
from ai_service.runtime.driver import AgentDriver
from ai_service.runtime.intent import RuleBasedIntentClassifier
from ai_service.runtime.tools import (
    QueryFeatureAdapter,
    StaticSearchKnowledgeAdapter,
    ToolRegistry,
)
from ai_service.runtime.workflows import build_default_registry
from ai_service.telemetry import PROMPT_VERSION
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas.agent_runtime import (
    AgentRequest,
    AnswerClaim,
    AnswerDraft,
    ClaimKind,
    EventAck,
    Evidence,
    EvidenceKind,
    PrincipalContext,
    RequestScope,
)

DEFAULT_CASES = REPO_ROOT / "datasets" / "l3" / "agent_replay_cases.jsonl"
DEFAULT_REPORT = REPO_ROOT / "datasets" / "expected" / "last_l3_report.json"


class ConfigError(RuntimeError):
    """用例文件缺失或格式非法：退出码 2。"""


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def emit(self, event) -> EventAck:
        self.events.append(event)
        return EventAck(
            event_id=event.event_id,
            accepted=True,
            turn_id=event.turn_id,
            run_id=event.run_id,
            client_seq=event.client_seq,
            seq=len(self.events),
            persisted_at=event.occurred_at,
        )


class CountingSearchAdapter(StaticSearchKnowledgeAdapter):
    """静态 RAG 夹具，额外记录调用次数用于断言工具选择。"""

    def __init__(self, items: list[Evidence]) -> None:
        super().__init__(items)
        self.calls = 0

    async def execute(self, tool_input, context):
        self.calls += 1
        return await super().execute(tool_input, context)


class ReplayCatalog:
    """权威目录录制夹具：按用例给定 resolved / coverage 返回。"""

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self.calls = 0

    async def resolve(self, **kwargs) -> CatalogResult:
        self.calls += 1
        return CatalogResult(
            resolved=[
                CatalogRecord.model_validate(item)
                for item in self._payload.get("resolved") or []
            ],
            coverage=CatalogCoverage.model_validate(self._payload.get("coverage") or {}),
        )


class ReplayDraftBuilder:
    """回放录制好的模型草稿；用例未给草稿时返回 None（模拟空输出）。"""

    def __init__(self, payload: dict[str, Any] | None) -> None:
        self._payload = payload

    async def build(self, *, request, intent, evidence) -> AnswerDraft | None:
        if not self._payload:
            return None
        return AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id=str(item["claim_id"]),
                    kind=ClaimKind(str(item["kind"])),
                    text=str(item["text"]),
                    evidence_ids=[str(value) for value in item.get("evidence_ids") or []],
                )
                for item in self._payload.get("claims") or []
            ]
        )


def _settings():
    return get_settings().model_copy(
        update={
            "agent_search_knowledge_enabled": True,
            "agent_query_feature_enabled": True,
            "agent_run_budget_seconds": 30,
            "agent_max_model_calls": 2,
            "agent_max_tool_calls": 3,
            "agent_max_repairs": 1,
        }
    )


def _request(case: dict[str, Any]) -> AgentRequest:
    case_id = str(case["id"])
    return AgentRequest(
        request_id=f"run_{case_id}",
        trace_id=f"turn_{case_id}",
        turn_id=f"turn_{case_id}",
        run_id=f"run_{case_id}",
        attempt_no=1,
        conversation_id=f"conv_{case_id}",
        question=str(case["question"]),
        principal=PrincipalContext(principal_id="replay_user", principal_type="user"),
        scope=RequestScope(),
        deadline_at=utcnow() + timedelta(seconds=60),
        cancellation_ref=f"run:{case_id}",
    )


def _evidence_items(case: dict[str, Any]) -> list[Evidence]:
    observed_at = utcnow()
    return [
        Evidence(
            evidence_id=str(item["evidence_id"]),
            kind=EvidenceKind.RAG_CHUNK,
            source_id=str(item["source_id"]),
            source_version=str(item["source_version"]),
            title=str(item["title"]),
            snippet=str(item.get("snippet") or ""),
            observed_at=observed_at,
            trust="trusted",
        )
        for item in case.get("rag") or []
    ]


def _load_cases(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise ConfigError(f"用例文件不存在：{path}")
    cases: list[dict[str, Any]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{path}:{lineno} JSON 解析失败：{exc}") from exc
        if not isinstance(case, dict) or not case.get("id") or not case.get("question"):
            raise ConfigError(f"{path}:{lineno} 缺少 id 或 question")
        if not isinstance(case.get("expect"), dict):
            raise ConfigError(f"{path}:{lineno} 缺少 expect")
        cases.append(case)
    if not cases:
        raise ConfigError(f"{path} 没有任何用例")
    return cases


async def _run_case(case: dict[str, Any], settings) -> tuple[Any, int, int]:
    rag = CountingSearchAdapter(_evidence_items(case))
    catalog: ReplayCatalog | None = None

    registry = ToolRegistry()
    registry.register(rag)
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    registry.register_policy("NONE", lambda _ctx: True)
    if case.get("catalog") is not None:
        catalog = ReplayCatalog(case["catalog"])
        registry.register(QueryFeatureAdapter(catalog, enabled=True))

    driver = AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=ReplayDraftBuilder(case.get("draft")),
        classifier=RuleBasedIntentClassifier(),
    )
    outcome = await driver.run(_request(case), RecordingSink())
    return outcome, rag.calls, (catalog.calls if catalog else 0)


def _claim_kinds(outcome) -> list[str]:
    if outcome.draft is None:
        return []
    return [claim.kind.value for claim in outcome.draft.claims]


def _evidence_kinds(outcome) -> list[str]:
    return [item.kind.value for item in outcome.evidence]


def _check(case: dict[str, Any], outcome, rag_calls: int, catalog_calls: int) -> list[str]:
    expect = case["expect"]
    failures: list[str] = []

    actual_outcome = outcome.outcome_type.value
    if expect.get("outcome") != actual_outcome:
        failures.append(f"outcome 期望 {expect.get('outcome')}，实际 {actual_outcome}")

    if "claim_kinds" in expect and sorted(expect["claim_kinds"]) != sorted(
        _claim_kinds(outcome)
    ):
        actual = sorted(_claim_kinds(outcome))
        failures.append(
            f"claim_kinds 期望 {sorted(expect['claim_kinds'])}，实际 {actual}"
        )

    if "evidence_kinds" in expect and sorted(expect["evidence_kinds"]) != sorted(
        _evidence_kinds(outcome)
    ):
        failures.append(
            "evidence_kinds 期望 "
            f"{sorted(expect['evidence_kinds'])}，实际 {sorted(_evidence_kinds(outcome))}"
        )

    if "rag_calls" in expect and expect["rag_calls"] != rag_calls:
        failures.append(f"RAG 调用期望 {expect['rag_calls']}，实际 {rag_calls}")
    if "catalog_calls" in expect and expect["catalog_calls"] != catalog_calls:
        failures.append(f"目录调用期望 {expect['catalog_calls']}，实际 {catalog_calls}")

    text = render_outcome(outcome).text
    for keyword in expect.get("answer_contains") or []:
        if keyword not in text:
            failures.append(f"回答缺少必需内容：{keyword}")
    for keyword in expect.get("answer_excludes") or []:
        if keyword in text:
            failures.append(f"回答出现禁止内容：{keyword}")
    return failures


async def _run_all(cases: list[dict[str, Any]]) -> dict[str, Any]:
    settings = _settings()
    results: list[dict[str, Any]] = []
    for case in cases:
        entry: dict[str, Any] = {"id": case["id"], "question": case["question"]}
        try:
            outcome, rag_calls, catalog_calls = await _run_case(case, settings)
        except Exception as exc:  # noqa: BLE001 - 单条异常折算为 ERROR，不中断整轮
            entry.update(
                status="ERROR",
                error=f"{type(exc).__name__}: {exc}",
                failures=[f"执行异常：{type(exc).__name__}"],
            )
            results.append(entry)
            continue

        failures = _check(case, outcome, rag_calls, catalog_calls)
        entry.update(
            status="PASS" if not failures else "FAIL",
            outcome=outcome.outcome_type.value,
            claim_kinds=_claim_kinds(outcome),
            evidence_kinds=_evidence_kinds(outcome),
            rag_calls=rag_calls,
            catalog_calls=catalog_calls,
            answer=render_outcome(outcome).text,
            failures=failures,
        )
        results.append(entry)

    summary = {
        "total": len(results),
        "passed": sum(item["status"] == "PASS" for item in results),
        "failed": sum(item["status"] == "FAIL" for item in results),
        "errored": sum(item["status"] == "ERROR" for item in results),
    }
    return {
        "layer": "L3",
        "version_lock": {
            "collection": "not_applicable",
            "source_version": "not_applicable",
            "model": "replay",
            "prompt_version": PROMPT_VERSION,
            "contract_version": CONTRACT_VERSION,
            "reproducible": True,
        },
        "cases": results,
        "summary": summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="L3 Agent 回放评测")
    parser.add_argument("--cases", default=str(DEFAULT_CASES), help="用例 JSONL 路径")
    parser.add_argument("--report", default=str(DEFAULT_REPORT), help="报告输出路径")
    args = parser.parse_args(argv)

    try:
        cases = _load_cases(Path(args.cases))
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2

    report = asyncio.run(_run_all(cases))
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    for item in report["cases"]:
        print(f"{item['status']:<5} {item['id']} {item['question']}")
        for failure in item.get("failures") or []:
            print(f"      - {failure}")
    print(json.dumps(report["summary"], ensure_ascii=False))
    print(f"报告：{report_path}")

    summary = report["summary"]
    return 1 if summary["failed"] or summary["errored"] else 0


if __name__ == "__main__":
    sys.exit(main())
