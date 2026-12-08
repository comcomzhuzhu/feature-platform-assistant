#!/usr/bin/env python3
r"""意图分类基线评测：只读真实分类器，不包含任何业务纠错规则。

输入 ``datasets/intent/intent_cases.jsonl``，输出逐样本明细和汇总 JSON。
评测口径见 ``discuss/20261208-intent-routing-review.md`` §8：task、aspect、
feature_ref、clarification、out-of-scope 分开统计，不合成单一“准确率”。

用法：

```powershell
.\.venv\Scripts\python.exe datasets\scripts\eval_intent_confusion.py
.\.venv\Scripts\python.exe datasets\scripts\eval_intent_confusion.py --stdout
```

退出码：0=评测完成（即使发现误判）；2=输入/标注格式错误。
"""

# ruff: noqa: E402 - 脚本直接运行时需要先补仓库根到 sys.path
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_service.runtime.intent import RuleBasedIntentClassifier

DEFAULT_CASES = REPO_ROOT / "datasets" / "intent" / "intent_cases.jsonl"
DEFAULT_REPORT = REPO_ROOT / "datasets" / "expected" / "last_intent_report.json"


class DatasetError(RuntimeError):
    """用例缺失或标注非法。"""


def _prf(tp: int, fp: int, fn: int) -> dict[str, float | int]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def macro_f1(confusion: dict[str, dict[str, int]]) -> float:
    """对出现过的期望标签计算 macro-F1；零分母类别 F1 记 0。"""
    labels = sorted(confusion)
    scores = []
    for label in labels:
        tp = confusion[label].get(label, 0)
        fn = sum(count for actual, count in confusion[label].items() if actual != label)
        fp = sum(
            row.get(label, 0)
            for expected, row in confusion.items()
            if expected != label
        )
        scores.append(_prf(tp, fp, fn)["f1"])
    return round(sum(scores) / len(scores), 4) if scores else 0.0


def load_cases(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise DatasetError(f"用例文件不存在：{path}")
    cases = []
    seen: set[str] = set()
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{path}:{lineno} JSON 非法：{exc}") from exc
        if not isinstance(case, dict) or not case.get("id") or not case.get("question"):
            raise DatasetError(f"{path}:{lineno} 缺少 id/question")
        if case["id"] in seen:
            raise DatasetError(f"重复用例 id：{case['id']}")
        seen.add(case["id"])
        if not isinstance(case.get("expected"), dict):
            raise DatasetError(f"{case['id']} 缺少 expected 对象")
        cases.append(case)
    return cases


def evaluate(cases: list[dict[str, Any]]) -> dict[str, Any]:
    classifier = RuleBasedIntentClassifier()
    question_cases = [c for c in cases if c.get("sample_kind") != "statement"]
    statement_cases = [c for c in cases if c.get("sample_kind") == "statement"]
    rows: list[dict[str, Any]] = []
    task_confusion: dict[str, dict[str, int]] = collections.defaultdict(
        lambda: collections.defaultdict(int)
    )
    aspect_stats: dict[str, dict[str, int]] = collections.defaultdict(
        lambda: {"tp": 0, "fn": 0, "forbidden_fp": 0, "forbidden_checked": 0}
    )
    ref_tp = ref_fp = ref_fn = ref_evaluable = 0
    ref_null_expected = ref_unexpected_on_null = 0
    clarify_tp = clarify_fp = clarify_fn = clarify_tn = 0
    scope_tp = scope_fp = scope_fn = scope_tn = 0
    existence_high_risk = 0
    existence_missed = 0

    for case in question_cases:
        expected = case["expected"]
        intent = classifier.classify(case["question"])
        actual_aspects = {item.value for item in intent.aspects}
        actual_task = intent.task_intent.value
        actual_clarify = intent.needs_clarification
        actual_out_of_scope = intent.feature_route is not None and (
            intent.feature_route.value == "out_of_scope"
        )
        mismatches: list[str] = []

        if "task_intent" in expected:
            expected_task = expected["task_intent"]
            task_confusion[expected_task][actual_task] += 1
            if actual_task != expected_task:
                mismatches.append("task_intent")

        expected_aspects = set(expected.get("aspects") or [])
        forbidden_aspects = set(expected.get("forbidden_aspects") or [])
        for aspect in sorted(expected_aspects):
            if aspect in actual_aspects:
                aspect_stats[aspect]["tp"] += 1
            else:
                aspect_stats[aspect]["fn"] += 1
                mismatches.append(f"aspect_missing:{aspect}")
        for aspect in sorted(forbidden_aspects):
            aspect_stats[aspect]["forbidden_checked"] += 1
            if aspect in actual_aspects:
                aspect_stats[aspect]["forbidden_fp"] += 1
                mismatches.append(f"aspect_forbidden:{aspect}")

        if "feature_ref" in expected:
            ref_evaluable += 1
            expected_ref = expected["feature_ref"]
            actual_ref = intent.feature_ref
            if expected_ref is None:
                ref_null_expected += 1
                if actual_ref is not None:
                    ref_unexpected_on_null += 1
                    mismatches.append("feature_ref_unexpected")
            elif actual_ref == expected_ref:
                ref_tp += 1
            elif actual_ref is None:
                ref_fn += 1
                mismatches.append("feature_ref_missing")
            else:
                ref_fp += 1
                ref_fn += 1
                mismatches.append("feature_ref_wrong")

        if "needs_clarification" in expected:
            expected_clarify = bool(expected["needs_clarification"])
            if expected_clarify and actual_clarify:
                clarify_tp += 1
            elif not expected_clarify and actual_clarify:
                clarify_fp += 1
                mismatches.append("clarify_unexpected")
            elif expected_clarify and not actual_clarify:
                clarify_fn += 1
                mismatches.append("clarify_missing")
            else:
                clarify_tn += 1

        if "out_of_scope" in expected:
            expected_scope = bool(expected["out_of_scope"])
            if expected_scope and actual_out_of_scope:
                scope_tp += 1
            elif not expected_scope and actual_out_of_scope:
                scope_fp += 1
            elif expected_scope and not actual_out_of_scope:
                scope_fn += 1
                mismatches.append("out_of_scope_missed")
            else:
                scope_tn += 1

        if "existence" in expected_aspects:
            existence_high_risk += 1
            if "existence" not in actual_aspects:
                existence_missed += 1

        rows.append(
            {
                "id": case["id"],
                "source": case.get("source"),
                "origin": case.get("origin"),
                "history_required": bool(expected.get("history_required")),
                "question": case["question"],
                "expected": expected,
                "actual": {
                    "task_intent": actual_task,
                    "feature_route": intent.feature_route.value
                    if intent.feature_route
                    else None,
                    "aspects": sorted(actual_aspects),
                    "feature_ref": intent.feature_ref,
                    "needs_clarification": actual_clarify,
                    "confidence": intent.confidence,
                    "provenance": intent.provenance,
                },
                "mismatches": sorted(set(mismatches)),
            }
        )

    statement_rows = []
    statement_false_existence = 0
    for case in statement_cases:
        intent = classifier.classify(case["question"])
        flagged = "existence" in {item.value for item in intent.aspects}
        # 陈述句即使被标 existence 也不等于 claims 绕过；这里只观察路由误报。
        if flagged:
            statement_false_existence += 1
        statement_rows.append(
            {
                "id": case["id"],
                "question": case["question"],
                "existence_aspect": flagged,
                "task_intent": intent.task_intent.value,
                "note": "claim 安全样本，只统计意图误报，不计入问法准确率或绕过率",
            }
        )

    task_summary = {
        expected: dict(sorted(actuals.items()))
        for expected, actuals in sorted(task_confusion.items())
    }
    aspect_summary = {}
    for aspect, stats in sorted(aspect_stats.items()):
        recall = stats["tp"] / (stats["tp"] + stats["fn"]) if stats["tp"] + stats["fn"] else 0.0
        aspect_summary[aspect] = {
            "tp": stats["tp"],
            "fn": stats["fn"],
            "recall": round(recall, 4),
            "forbidden_checked": stats["forbidden_checked"],
            "forbidden_fp": stats["forbidden_fp"],
            "forbidden_false_positive_rate": round(
                stats["forbidden_fp"] / stats["forbidden_checked"], 4
            )
            if stats["forbidden_checked"]
            else None,
        }
    mismatch_count = sum(1 for row in rows if row["mismatches"])
    return {
        "schema_version": "intent-confusion-v1",
        "classifier": "RuleBasedIntentClassifier",
        "scope_note": (
            "纯规则当前实现；history 不参与 classify，"
            "out_of_scope 以 feature_route=out_of_scope 计"
        ),
        "dataset": {
            "questions": len(question_cases),
            "statements_excluded_from_accuracy": len(statement_cases),
            "origins": dict(collections.Counter(str(c.get("origin")) for c in question_cases)),
            "gold_cases": sum(1 for c in question_cases if c["id"].startswith("G")),
            "regression_cases": sum(
                1 for c in question_cases if c["id"].startswith("R")
            ),
            "history_required": sum(
                1 for c in question_cases if c["expected"].get("history_required")
            ),
        },
        "summary": {
            "cases_with_any_mismatch": mismatch_count,
            "any_mismatch_rate": round(mismatch_count / len(rows), 4) if rows else 0.0,
            "task_macro_f1": macro_f1(task_summary),
            "task_confusion": task_summary,
            "aspects": aspect_summary,
            "feature_ref": {
                **_prf(ref_tp, ref_fp, ref_fn),
                "evaluable_cases": ref_evaluable,
                "null_expected_cases": ref_null_expected,
                "unexpected_ref_on_null_expected": ref_unexpected_on_null,
            },
            "clarification": {
                **_prf(clarify_tp, clarify_fp, clarify_fn),
                "true_negative": clarify_tn,
                "should_clarify_miss_rate": round(
                    clarify_fn / (clarify_tp + clarify_fn), 4
                )
                if clarify_tp + clarify_fn
                else 0.0,
                "unnecessary_clarify_rate": round(
                    clarify_fp / (clarify_fp + clarify_tn), 4
                )
                if clarify_fp + clarify_tn
                else 0.0,
            },
            "out_of_scope": {
                **_prf(scope_tp, scope_fp, scope_fn),
                "true_negative": scope_tn,
            },
            "existence": {
                "expected_existence_cases": existence_high_risk,
                "missing_existence_aspect": existence_missed,
                "high_risk_miss_rate": round(
                    existence_missed / existence_high_risk, 4
                )
                if existence_high_risk
                else 0.0,
                "statement_existence_aspect_observations": statement_false_existence,
                "statement_sample_count": len(statement_cases),
                "statement_note": (
                    "陈述句命中 EXISTENCE 方面只用于路由观察，"
                    "不等于 claims 绕过或公开/落库成功"
                ),
            },
        },
        "failures": [row for row in rows if row["mismatches"]],
        "rows": rows,
        "statement_observations": statement_rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    parser.add_argument(
        "--stdout", action="store_true", help="打印完整报告而不是只写输出文件"
    )
    args = parser.parse_args()
    try:
        report = evaluate(load_cases(args.cases))
    except DatasetError as exc:
        print(f"数据集错误：{exc}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if args.stdout:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        print(f"报告已写入：{args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
