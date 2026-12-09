#!/usr/bin/env python3
r"""失败用例归因：意图错误 vs 意图正确但证据/覆盖/目录/模型失败。

只读既有意图报告、E2E 金标报告和 L3 录制报告，不访问服务、不修改用例。
每个“未给出事实答案”的用例恰好归入一个主类别；ANSWER 不计为失败，
CLARIFY 单独计入 ``resolved_clarification``，不强行塞进失败分布。

用法：

```powershell
.\.venv\Scripts\python.exe datasets\scripts\eval_failure_attribution.py
```

缺输入文件或报告结构非法时退出码 2；评测完成（即使存在失败）退出码 0。
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INTENT = REPO_ROOT / "datasets" / "expected" / "last_intent_report.json"
DEFAULT_E2E = REPO_ROOT / "datasets" / "expected" / "last_eval_suite.json"
DEFAULT_L3 = REPO_ROOT / "datasets" / "expected" / "last_l3_report.json"
DEFAULT_L3_CASES = REPO_ROOT / "datasets" / "l3" / "agent_replay_cases.jsonl"
DEFAULT_OUTPUT = REPO_ROOT / "datasets" / "expected" / "last_failure_attribution.json"

CATEGORIES = (
    "INTENT_ERROR",
    "NO_EVIDENCE",
    "INSUFFICIENT_COVERAGE",
    "CATALOG_UNAVAILABLE",
    "CLAIM_VALIDATION",
    "MODEL_ERROR",
    "NO_OUTCOME",
    "OTHER",
)
ERROR_TO_CATEGORY = {
    "NO_EVIDENCE": "NO_EVIDENCE",
    "INSUFFICIENT_COVERAGE": "INSUFFICIENT_COVERAGE",
    "CATALOG_NOT_AVAILABLE": "CATALOG_UNAVAILABLE",
    "FEATURE_CATALOG_NOT_AVAILABLE": "CATALOG_UNAVAILABLE",
    "CATALOG_TIMEOUT": "CATALOG_UNAVAILABLE",
    "CATALOG_CONNECTION_ERROR": "CATALOG_UNAVAILABLE",
    "CATALOG_UPSTREAM_UNAVAILABLE": "CATALOG_UNAVAILABLE",
    "CATALOG_DENIED": "CATALOG_UNAVAILABLE",
    "CATALOG_HTTP_ERROR": "CATALOG_UNAVAILABLE",
    "CATALOG_INVALID_RESPONSE": "CATALOG_UNAVAILABLE",
    "CLAIM_VALIDATION": "CLAIM_VALIDATION",
    "VALIDATION_FINISHED": "CLAIM_VALIDATION",
    "EVIDENCE_NOT_FOUND": "CLAIM_VALIDATION",
    "MODEL_TIMEOUT": "MODEL_ERROR",
    "MODEL_CONNECTION_ERROR": "MODEL_ERROR",
    "MODEL_UPSTREAM_UNAVAILABLE": "MODEL_ERROR",
    "MODEL_INVALID_OUTPUT": "MODEL_ERROR",
    "MODEL_DENIED": "MODEL_ERROR",
    "MODEL_INVALID_REQUEST": "MODEL_ERROR",
    "MODEL_HTTP_ERROR": "MODEL_ERROR",
}


class AttributionInputError(RuntimeError):
    """输入缺失或结构不满足归因要求。"""


def _load_json(path: Path, label: str, *, list_key: str = "cases") -> dict[str, Any]:
    if not path.exists():
        raise AttributionInputError(f"{label} 不存在：{path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AttributionInputError(f"{label} JSON 非法：{path}: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get(list_key), list):
        raise AttributionInputError(f"{label} 必须包含 {list_key} 数组：{path}")
    return payload


def _intent_index(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = report.get("rows")
    if not isinstance(rows, list):
        raise AttributionInputError("意图报告缺少 rows 数组")
    return {str(row.get("id")): row for row in rows if isinstance(row, dict)}


def _has_intent_error(row: dict[str, Any] | None) -> bool:
    if row is None:
        return False
    return bool(row.get("mismatches"))


def _error_code(case: dict[str, Any]) -> str | None:
    direct = case.get("error_code") or case.get("reason_code")
    if isinstance(direct, str) and direct:
        return direct
    error = case.get("error")
    if isinstance(error, dict):
        for key in ("error_code", "code", "reason_code"):
            value = error.get(key)
            if isinstance(value, str) and value:
                return value
        codes = error.get("codes")
        if isinstance(codes, list):
            for value in codes:
                if isinstance(value, str) and value:
                    return value
    elif isinstance(error, str):
        for code in sorted(ERROR_TO_CATEGORY, key=len, reverse=True):
            if code in error:
                return code
    rag = case.get("rag")
    if isinstance(rag, dict):
        value = rag.get("error_code")
        if isinstance(value, str) and value:
            return value
    return None


def _load_candidates(path: Path) -> list[dict[str, Any]]:
    """读取失败导出器 JSONL；只保留归因需要的字段。"""
    if not path.exists():
        raise AttributionInputError(f"失败候选文件不存在：{path}")
    cases: list[dict[str, Any]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AttributionInputError(f"失败候选第 {lineno} 行 JSON 非法") from exc
        if not isinstance(row, dict) or not (row.get("sample_id") or row.get("id")):
            raise AttributionInputError(f"失败候选第 {lineno} 行缺少 sample_id/id")
        cases.append(
            {
                "id": row.get("sample_id") or row.get("id"),
                "outcome": row.get("outcome") or row.get("outcome_type"),
                "outcome_type": row.get("outcome_type"),
                "status": row.get("run_status"),
                "error": row.get("error"),
                "rag": row.get("rag"),
            }
        )
    return cases


def _load_replay_fixtures(path: Path) -> dict[str, dict[str, Any]]:
    """读取 L3 输入夹具，仅用于给录制降级结果补充确定性原因。"""
    if not path.exists():
        raise AttributionInputError(f"L3 用例文件不存在：{path}")
    fixtures: dict[str, dict[str, Any]] = {}
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AttributionInputError(f"L3 用例第 {lineno} 行 JSON 非法") from exc
        if not isinstance(item, dict) or not item.get("id"):
            raise AttributionInputError(f"L3 用例第 {lineno} 行缺少 id")
        fixtures[str(item["id"])] = item
    return fixtures


def _fixture_error_code(fixture: dict[str, Any] | None) -> str | None:
    if not fixture:
        return None
    catalog = fixture.get("catalog")
    if isinstance(catalog, dict):
        coverage = catalog.get("coverage")
        if isinstance(coverage, dict) and (
            coverage.get("complete") is False
            or coverage.get("missing_partitions")
            or coverage.get("partial_failure")
        ):
            return "INSUFFICIENT_COVERAGE"
    if fixture.get("rag") == [] and fixture.get("draft") is None:
        return "NO_EVIDENCE"
    return None


def classify_case(
    case: dict[str, Any],
    *,
    layer: str,
    intent_row: dict[str, Any] | None = None,
    fixture: dict[str, Any] | None = None,
) -> tuple[str, str, str | None]:
    """返回 ``(类别, 是否意图正确, 证据)``；调用方先排除成功/澄清。"""
    outcome = str(case.get("outcome_type") or case.get("outcome") or "").upper()
    status = str(case.get("status") or case.get("run_status") or "").upper()
    if outcome in {"SUPERSEDED", "CANCELLED", "NO_OUTCOME"} or status in {
        "SUPERSEDED",
        "CANCELLED",
    }:
        return "NO_OUTCOME", "unknown", f"outcome/status={outcome or status}"
    code = _error_code(case) or (
        _fixture_error_code(fixture) if layer == "L3" else None
    )
    if _has_intent_error(intent_row):
        return "INTENT_ERROR", "false", "intent mismatches=" + ",".join(
            intent_row.get("mismatches") or []
        )
    if code in ERROR_TO_CATEGORY:
        category = ERROR_TO_CATEGORY[code]
        return category, "true", f"error_code={code}"
    if status in {"ERROR", "FAILED"}:
        return "OTHER", "unknown", f"status={status}; error_code_missing"
    if layer == "L3" and case.get("failures"):
        return "CLAIM_VALIDATION", "true", "L3 断言失败但无更细错误码"
    return "OTHER", "unknown", "历史报告缺少 error_code/诊断，不能推测具体失败层"


def build_attribution(
    *,
    intent_report: dict[str, Any],
    e2e_report: dict[str, Any] | None,
    l3_report: dict[str, Any],
    replay_fixtures: dict[str, dict[str, Any]] | None = None,
    candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    intents = _intent_index(intent_report)
    fixtures = replay_fixtures or {}
    records: list[dict[str, Any]] = []
    resolved_clarifications: list[str] = []
    succeeded: list[str] = []

    sources: list[tuple[str, dict[str, Any]]] = [("L3", l3_report)]
    if candidates is not None:
        # 失败导出器是结果条件化的：只能报构成比，不能报层失败率。
        sources = [("FAILURE_EXPORT", {"cases": candidates})]
    elif e2e_report is not None:
        sources.insert(0, ("E2E_GOLD", e2e_report))

    for layer, report in sources:
        for case in report["cases"]:
            if not isinstance(case, dict) or not case.get("id"):
                raise AttributionInputError(f"{layer} 存在缺少 id 的用例")
            case_id = str(case["id"])
            outcome = str(case.get("outcome_type") or case.get("outcome") or "").upper()
            status = str(case.get("status") or "").upper()
            if outcome == "ANSWER":
                succeeded.append(case_id)
                continue
            if outcome == "CLARIFY" and status == "PASS":
                resolved_clarifications.append(case_id)
                continue
            if outcome == "DEGRADED" and status == "PASS":
                category, intent_correct, evidence = classify_case(
                    case,
                    layer=layer,
                    intent_row=intents.get(case_id),
                    fixture=fixtures.get(case_id),
                )
                records.append(
                    {
                        "id": case_id,
                        "layer": layer,
                        "category": category,
                        "intent_correct": intent_correct,
                        "outcome": outcome,
                        "status": status,
                        "evidence": evidence,
                    }
                )
                continue
            if status == "PASS":
                succeeded.append(case_id)
                continue
            category, intent_correct, evidence = classify_case(
                case,
                layer=layer,
                intent_row=intents.get(case_id),
                fixture=fixtures.get(case_id),
            )
            records.append(
                {
                    "id": case_id,
                    "layer": layer,
                    "category": category,
                    "intent_correct": intent_correct,
                    "outcome": outcome or None,
                    "status": status or None,
                    "evidence": evidence,
                }
            )

    counts = collections.Counter(item["category"] for item in records)
    total = len(records)
    if sum(counts.values()) != total:
        raise AssertionError("归因类别计数之和必须等于失败用例数")
    by_layer = collections.Counter(item["layer"] for item in records)
    intent_wrong = counts["INTENT_ERROR"]
    intent_right = sum(1 for item in records if item["intent_correct"] == "true")
    unknown_intent = sum(1 for item in records if item["intent_correct"] == "unknown")

    return {
        "schema_version": "failure-attribution-v1",
        "conditioned_on": "failure",
        "condition_note": (
            "失败条件构成比：分母是未解决/失败候选，不是全部轮次；"
            "不得据此计算或表述任何“层失败率”。"
        ),
        "scope": (
            "失败富集/未解决样本内的构成比。E2E 报告无 error_code 时只能归 OTHER；"
            "NO_OUTCOME 用于无 run 终态的沉默失败。未覆盖真实总体分布。"
        ),
        "inputs": {
            "intent_schema": intent_report.get("schema_version"),
            "e2e_included": e2e_report is not None,
            "failure_export_included": candidates is not None,
            "l3_summary": l3_report.get("summary") if candidates is None else None,
        },
        "categories": list(CATEGORIES),
        "total_unresolved": total,
        "counts": {name: counts[name] for name in CATEGORIES},
        "shares": {
            name: round(counts[name] / total, 4) if total else 0.0
            for name in CATEGORIES
        },
        "examples": {
            name: next((item["id"] for item in records if item["category"] == name), None)
            for name in CATEGORIES
        },
        "by_layer": dict(sorted(by_layer.items())),
        "intent_split": {
            "intent_error": intent_wrong,
            "intent_error_share": round(intent_wrong / total, 4) if total else 0.0,
            "intent_correct_but_failed": intent_right,
            "intent_correct_share": round(intent_right / total, 4) if total else 0.0,
            "unknown_intent": unknown_intent,
            "unknown_intent_share": round(unknown_intent / total, 4) if total else 0.0,
            "denominator": total,
        },
        "resolved_clarification_ids": resolved_clarifications,
        "succeeded_ids": succeeded,
        "records": records,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--intent", type=Path, default=DEFAULT_INTENT)
    parser.add_argument("--e2e", type=Path, default=DEFAULT_E2E)
    parser.add_argument("--l3", type=Path, default=DEFAULT_L3)
    parser.add_argument("--l3-cases", type=Path, default=DEFAULT_L3_CASES)
    parser.add_argument(
        "--candidates",
        type=Path,
        help="失败导出器 JSONL；提供时只做失败条件构成比，conditioned_on=failure",
    )
    parser.add_argument(
        "--require-e2e",
        action="store_true",
        help="E2E 报告缺失时视为输入错误；默认缺失则仅做 L3 归因",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    try:
        intent = _load_json(args.intent, "意图报告", list_key="rows")
        l3 = _load_json(args.l3, "L3 报告")
        candidates = _load_candidates(args.candidates) if args.candidates else None
        e2e = None
        if candidates is None and args.e2e.exists():
            e2e = _load_json(args.e2e, "E2E 报告")
        elif candidates is None and args.require_e2e:
            raise AttributionInputError(f"E2E 报告不存在：{args.e2e}")
        report = build_attribution(
            intent_report=intent,
            e2e_report=e2e,
            l3_report=l3,
            replay_fixtures=_load_replay_fixtures(args.l3_cases),
            candidates=candidates,
        )
    except AttributionInputError as exc:
        print(f"[输入错误] {exc}", file=sys.stderr)
        return 2

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    summary = {"counts": report["counts"], "intent_split": report["intent_split"]}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"报告：{args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
