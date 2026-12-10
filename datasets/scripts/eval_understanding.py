"""A2 / A2' 金标评测 LLM 结构化理解。

评测对象是主链路 ``UnderstandingService``（不是规则分类器）。指标按
task_intent / aspects / feature_ref / 澄清 / 域外 / 存在性高危分别统计，
不合并成单一准确率。

口径：金标为「该窗口普查 + 人工复核」，不得表述为线上误判率。

用法（需要真实模型网关）::

    .\\.venv\\Scripts\\python.exe -m datasets.scripts.eval_understanding --live
    .\\.venv\\Scripts\\python.exe -m datasets.scripts.eval_understanding --live \\
        --output qoder/understanding.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
INTENT_DIR = REPO_ROOT / "datasets" / "intent"
DEFAULT_CASE_FILES = (
    INTENT_DIR / "intent_cases.jsonl",
    INTENT_DIR / "intent_cases_population.jsonl",
    INTENT_DIR / "intent_robustness_seeds.jsonl",
)
DEFAULT_REPORT = REPO_ROOT / "datasets" / "expected" / "last_understanding_report.json"

SOURCE_NOTE = "该窗口 70 条普查 + 216 条构造集 + 人工复核；不代表线上误判率"
EXISTENCE_ASPECT = "existence"

UnderstandFn = Callable[
    [str, Sequence[Any]], Awaitable[Any]
]


class UnderstandingEvalError(RuntimeError):
    """输入缺失或脚本配置错误。"""


def load_cases(paths: Sequence[Path]) -> list[dict[str, Any]]:
    """读取并标注数据集来源；文件缺失直接报错，避免静默空跑。"""

    cases: list[dict[str, Any]] = []
    for path in paths:
        if not path.exists():
            raise UnderstandingEvalError(f"金标文件不存在：{path}")
        dataset = "A2" if path.name == "intent_cases.jsonl" else "A2_CONSTRUCTED"
        for line_no, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if not line.strip():
                continue
            row = json.loads(line)
            expected = row.get("expected") or {}
            cases.append(
                {
                    "id": str(row.get("id") or f"{path.name}:{line_no}"),
                    "dataset": dataset,
                    "question": str(row.get("question") or ""),
                    "history": list(row.get("history") or []),
                    "expected": expected,
                    "exclude_from_rate": bool(row.get("exclude_from_rate")),
                }
            )
    return cases


def _normalize(value: str | None) -> str:
    return (value or "").strip().lower()


def _values(items: Sequence[Any]) -> set[str]:
    return {str(getattr(item, "value", item)) for item in items}


def _understanding_of(result: Any) -> Any | None:
    if result is None:
        return None
    if hasattr(result, "understanding"):
        return result.understanding
    return result


def _mentions_text(understanding: Any) -> str:
    """feature_ref 只认结构化提及，不把 resolved_query 当作已解析特征名。"""

    parts: list[str] = []
    for mention in understanding.feature_mentions:
        parts.append(_normalize(mention.text))
        parts.append(_normalize(mention.resolved_name))
    return " | ".join(part for part in parts if part)


async def evaluate(
    cases: Sequence[dict[str, Any]],
    understand: UnderstandFn,
) -> dict[str, Any]:
    """逐条调用理解函数并输出分维度指标。"""

    metrics: dict[str, Any] = {
        "total": 0,
        "succeeded": 0,
        "failed": 0,
        "failure_rate": 0.0,
        "task_intent": {"correct": 0, "total": 0, "accuracy": None},
        "aspects": {
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "precision": None,
            "recall": None,
            "f1": None,
            "per_aspect": {},
        },
        "feature_ref": {"matched": 0, "total": 0, "rate": None, "missed_ids": []},
        "clarification": {"correct": 0, "total": 0, "accuracy": None},
        "out_of_scope": {"correct": 0, "total": 0, "accuracy": None},
        "existence_high_risk": {
            "total": 0,
            "recalled": 0,
            "recall": None,
            "missed_ids": [],
            "forbidden_violations": 0,
            "forbidden_violation_ids": [],
        },
        "per_dataset": {},
        "source_note": SOURCE_NOTE,
    }
    per_aspect: dict[str, dict[str, int]] = {}
    dataset_counts: dict[str, dict[str, int]] = {}

    for case in cases:
        expected = case["expected"]
        counts = dataset_counts.setdefault(
            case["dataset"], {"total": 0, "succeeded": 0, "failed": 0}
        )
        counts["total"] += 1
        metrics["total"] += 1

        try:
            result = await understand(case["question"], case["history"])
        except Exception:  # noqa: BLE001 - 单条失败计入失败率，不中断评测
            result = None
        understanding = _understanding_of(result)
        if understanding is None:
            metrics["failed"] += 1
            counts["failed"] += 1
            continue
        metrics["succeeded"] += 1
        counts["succeeded"] += 1

        expected_intent = expected.get("task_intent")
        if expected_intent:
            metrics["task_intent"]["total"] += 1
            if str(understanding.task_intent.value) == str(expected_intent):
                metrics["task_intent"]["correct"] += 1

        expected_aspects = set(expected.get("aspects") or [])
        predicted_aspects = _values(understanding.aspects)
        if expected_aspects:
            for aspect in expected_aspects & predicted_aspects:
                per_aspect.setdefault(aspect, {"tp": 0, "fp": 0, "fn": 0})["tp"] += 1
            for aspect in predicted_aspects - expected_aspects:
                per_aspect.setdefault(aspect, {"tp": 0, "fp": 0, "fn": 0})["fp"] += 1
            for aspect in expected_aspects - predicted_aspects:
                per_aspect.setdefault(aspect, {"tp": 0, "fp": 0, "fn": 0})["fn"] += 1

        expected_ref = _normalize(expected.get("feature_ref"))
        if expected_ref:
            metrics["feature_ref"]["total"] += 1
            if expected_ref in _mentions_text(understanding):
                metrics["feature_ref"]["matched"] += 1
            else:
                metrics["feature_ref"]["missed_ids"].append(case["id"])

        if "needs_clarification" in expected:
            metrics["clarification"]["total"] += 1
            if bool(understanding.needs_clarification) == bool(
                expected["needs_clarification"]
            ):
                metrics["clarification"]["correct"] += 1

        if "out_of_scope" in expected:
            metrics["out_of_scope"]["total"] += 1
            if bool(understanding.out_of_scope) == bool(expected["out_of_scope"]):
                metrics["out_of_scope"]["correct"] += 1

        if EXISTENCE_ASPECT in expected_aspects:
            metrics["existence_high_risk"]["total"] += 1
            if EXISTENCE_ASPECT in predicted_aspects:
                metrics["existence_high_risk"]["recalled"] += 1
            else:
                metrics["existence_high_risk"]["missed_ids"].append(case["id"])

        forbidden = set(expected.get("forbidden_aspects") or [])
        if EXISTENCE_ASPECT in forbidden and EXISTENCE_ASPECT in predicted_aspects:
            metrics["existence_high_risk"]["forbidden_violations"] += 1
            metrics["existence_high_risk"]["forbidden_violation_ids"].append(
                case["id"]
            )

    tp = sum(item["tp"] for item in per_aspect.values())
    fp = sum(item["fp"] for item in per_aspect.values())
    fn = sum(item["fn"] for item in per_aspect.values())
    metrics["aspects"].update({"tp": tp, "fp": fp, "fn": fn, "per_aspect": per_aspect})
    if tp + fp:
        metrics["aspects"]["precision"] = round(tp / (tp + fp), 4)
    if tp + fn:
        metrics["aspects"]["recall"] = round(tp / (tp + fn), 4)
    if metrics["aspects"]["precision"] is not None and metrics["aspects"]["recall"]:
        precision = metrics["aspects"]["precision"]
        recall = metrics["aspects"]["recall"]
        if precision + recall:
            metrics["aspects"]["f1"] = round(
                2 * precision * recall / (precision + recall), 4
            )

    _rate(metrics["task_intent"], "accuracy")
    _rate(metrics["feature_ref"], "rate", numerator="matched")
    _rate(metrics["clarification"], "accuracy")
    _rate(metrics["out_of_scope"], "accuracy")
    _rate(metrics["existence_high_risk"], "recall", numerator="recalled")
    if metrics["total"]:
        metrics["failure_rate"] = round(metrics["failed"] / metrics["total"], 4)

    metrics["per_dataset"] = dataset_counts
    return metrics


def _rate(section: dict[str, Any], key: str, *, numerator: str = "correct") -> None:
    total = section.get("total") or 0
    if total:
        section[key] = round(section.get(numerator, 0) / total, 4)


async def _run_live(cases: Sequence[dict[str, Any]]) -> dict[str, Any]:
    from ai_service.contracts.request import HistoryMessage
    from ai_service.settings import get_ai_settings
    from ai_service.understanding import UnderstandingService

    service = UnderstandingService.from_settings(get_ai_settings())

    async def understand(question: str, history: Sequence[Any]):
        messages = [
            HistoryMessage(role="user", content=str(item)[:8000])
            for item in history
            if str(item).strip()
        ]
        return await service.understand(question, messages)

    return await evaluate(cases, understand)


def main() -> int:
    parser = argparse.ArgumentParser(description="LLM 理解金标评测")
    parser.add_argument(
        "--cases",
        action="append",
        type=Path,
        default=None,
        help="金标 jsonl；可重复。默认 A2 + A2' 三份",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--live", action="store_true", help="调用真实模型网关")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    if not args.live:
        print("缺少 --live：本脚本只评测真实 LLM 理解，不提供规则分类器兜底。")
        return 2

    paths = args.cases or list(DEFAULT_CASE_FILES)
    cases = load_cases(paths)
    if args.limit > 0:
        cases = cases[: args.limit]
    report = asyncio.run(_run_live(cases))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
