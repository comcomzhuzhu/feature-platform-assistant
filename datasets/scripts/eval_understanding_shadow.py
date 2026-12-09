#!/usr/bin/env python3
r"""规则 vs LLM 理解 shadow 对照（任务卡 B4）。

输入是卡 A 的真实总体样本（``datasets/intent/intent_cases_population.jsonl``），
逐条比较 ``RuleBasedIntentClassifier`` 与 ``UnderstandingShadow`` 的结构化理解。
本脚本只做对照，不参与路由、不改变任何线上答案。

用法：

```powershell
.\.venv\Scripts\python.exe datasets\scripts\eval_understanding_shadow.py
```

报告默认写入 ``datasets/expected/last_understanding_shadow.json``。
引用结论时必须带口径：「该窗口 70 条普查 + LLM 预标注经甲方复核」，
不得写成线上误判率或长期趋势。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_CASES = REPO_ROOT / "datasets" / "intent" / "intent_cases_population.jsonl"
DEFAULT_OUTPUT = REPO_ROOT / "datasets" / "expected" / "last_understanding_shadow.json"
SOURCE_NOTE = "该窗口 70 条普查 + LLM 预标注经甲方复核；不是线上误判率或长期趋势"


class ShadowEvalError(RuntimeError):
    """输入缺失或模型配置不可用。"""


def _load_cases(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise ShadowEvalError(f"总体样本不存在：{path}")
    rows: list[dict[str, Any]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ShadowEvalError(f"第 {lineno} 行 JSON 非法") from exc
        if not isinstance(row, dict) or not row.get("id") or not row.get("question"):
            raise ShadowEvalError(f"第 {lineno} 行缺少 id/question")
        rows.append(row)
    return rows


def _rule_snapshot(intent) -> dict[str, Any]:
    return {
        "task_intent": intent.task_intent.value,
        "aspects": sorted(item.value for item in intent.aspects),
        "feature_ref": intent.feature_ref,
        "needs_clarification": bool(intent.needs_clarification),
        "out_of_scope": bool(
            intent.feature_route is not None
            and intent.feature_route.value == "out_of_scope"
        ),
    }


def _llm_snapshot(understanding) -> dict[str, Any]:
    mentions = understanding.feature_mentions
    feature_ref = None
    if mentions:
        feature_ref = mentions[0].resolved_name or mentions[0].text
    return {
        "task_intent": understanding.task_intent.value,
        "aspects": sorted(item.value for item in understanding.aspects),
        "feature_ref": feature_ref,
        "needs_clarification": bool(understanding.needs_clarification),
        "out_of_scope": bool(understanding.out_of_scope),
    }


def _compare(rule: dict[str, Any], llm: dict[str, Any]) -> dict[str, bool]:
    return {
        "task_intent": rule["task_intent"] == llm["task_intent"],
        "aspects": rule["aspects"] == llm["aspects"],
        "feature_ref": rule["feature_ref"] == llm["feature_ref"],
        "needs_clarification": rule["needs_clarification"] == llm["needs_clarification"],
        "out_of_scope": rule["out_of_scope"] == llm["out_of_scope"],
    }


def _percentile(values: Sequence[int], percentile: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(percentile * len(ordered)) - 1))
    return ordered[index]


async def evaluate(
    rows: Sequence[dict[str, Any]],
    classifier,
    shadow,
    *,
    limit: int = 0,
) -> dict[str, Any]:
    """逐条对照；shadow 失败只计入 fallback，不中断。"""
    selected = list(rows[:limit] if limit > 0 else rows)
    compared = 0
    fallback_reasons: Counter[str] = Counter()
    field_equal: Counter[str] = Counter()
    all_equal = 0
    existence_high_risk: list[str] = []
    latencies: list[int] = []
    prompt_tokens = 0
    completion_tokens = 0
    divergences: list[dict[str, Any]] = []
    aspect_llm_instances = 0
    aspect_matched_instances = 0
    overlabel: Counter[str] = Counter()
    overlabel_rows = 0
    for row in selected:
        rule = _rule_snapshot(classifier.classify(str(row["question"])))
        result = await shadow.understand(
            str(row["question"]), [str(item) for item in row.get("history") or []]
        )
        latencies.append(result.latency_ms)
        if result.prompt_tokens is not None:
            prompt_tokens += result.prompt_tokens
        if result.completion_tokens is not None:
            completion_tokens += result.completion_tokens
        if result.understanding is None:
            reason = (
                result.fallback_reason.value if result.fallback_reason else "UNKNOWN"
            )
            fallback_reasons[reason] += 1
            continue
        llm = _llm_snapshot(result.understanding)
        compared += 1
        gold_aspects = {
            str(item) for item in (row.get("expected") or {}).get("aspects") or []
        }
        llm_aspects = set(llm["aspects"])
        extra_aspects = llm_aspects - gold_aspects
        aspect_llm_instances += len(llm_aspects)
        aspect_matched_instances += len(llm_aspects & gold_aspects)
        if extra_aspects:
            overlabel_rows += 1
            overlabel.update(extra_aspects)
        equality = _compare(rule, llm)
        for field, equal in equality.items():
            if equal:
                field_equal[field] += 1
        if all(equality.values()):
            all_equal += 1
        else:
            divergences.append(
                {
                    "id": row["id"],
                    "question": row["question"],
                    "changed_fields": [key for key, equal in equality.items() if not equal],
                    "rule": rule,
                    "llm": llm,
                }
            )
        rule_existence = "existence" in rule["aspects"]
        llm_existence = "existence" in llm["aspects"]
        if rule_existence != llm_existence:
            existence_high_risk.append(str(row["id"]))

    total = len(selected)
    fallback_count = sum(fallback_reasons.values())
    schema_failures = fallback_reasons["SCHEMA_INVALID"] + fallback_reasons["FORBIDDEN_CONTENT"]
    fields = ("task_intent", "aspects", "feature_ref", "needs_clarification", "out_of_scope")
    overlabel_instance_count = aspect_llm_instances - aspect_matched_instances
    overlabel_row_rate = overlabel_rows / compared if compared else 0.0
    overlabel_instance_rate = (
        overlabel_instance_count / aspect_llm_instances
        if aspect_llm_instances
        else 0.0
    )
    threshold_exceeded = max(overlabel_row_rate, overlabel_instance_rate) > 0.2
    return {
        "schema_version": "understanding-shadow-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": str(DEFAULT_CASES.relative_to(REPO_ROOT)),
        "source_note": SOURCE_NOTE,
        "total": total,
        "compared": compared,
        "shadow": {
            "ok": compared,
            "fallback": fallback_count,
            "fallback_rate": round(fallback_count / total, 4) if total else 0.0,
            "fallback_reasons": dict(sorted(fallback_reasons.items())),
            "schema_failure_rate": round(schema_failures / total, 4) if total else 0.0,
        },
        "consistency": {
            **{
                field: round(field_equal[field] / compared, 4) if compared else 0.0
                for field in fields
            },
            "all_fields": round(all_equal / compared, 4) if compared else 0.0,
        },
        "aspects_precision": round(
            aspect_matched_instances / aspect_llm_instances, 4
        )
        if aspect_llm_instances
        else None,
        "aspects_overlabel": {
            aspect: count
            for aspect, count in sorted(
                overlabel.items(), key=lambda item: (-item[1], item[0])
            )
        },
        "aspects_evaluation": {
            "compared_rows": compared,
            "llm_instances": aspect_llm_instances,
            "matched_instances": aspect_matched_instances,
            "overlabel_instances": overlabel_instance_count,
            "overlabel_rows": overlabel_rows,
            "overlabel_row_rate": round(overlabel_row_rate, 4),
            "overlabel_instance_rate": round(overlabel_instance_rate, 4),
            "threshold": 0.2,
            "threshold_basis": "任务卡 C §6 裁定项 2：多标率 >20% 视为不可接受",
            "threshold_status": (
                "EXCEEDS_THRESHOLD" if threshold_exceeded else "ACCEPTABLE"
            ),
        },
        "existence_high_risk": {
            "count": len(existence_high_risk),
            "ids": existence_high_risk[:50],
            "note": "必须为 0 才允许进入下一卡；LLM 与规则在存在性方面不一致会在此列出",
        },
        "latency_ms": {
            "p50": _percentile(latencies, 0.50),
            "p95": _percentile(latencies, 0.95),
        },
        "tokens": {"prompt": prompt_tokens, "completion": completion_tokens},
        "divergences": divergences[:50],
        "limits": [
            "只做 shadow 对照，不参与路由、不改变线上答案。",
            SOURCE_NOTE,
            "分歧不是真值；不得据此宣称准确率或线上效果。",
        ],
    }


async def _run(args: argparse.Namespace) -> int:
    from ai_service.runtime.intent import RuleBasedIntentClassifier
    from ai_service.runtime.understanding import UnderstandingShadow
    from ai_service.settings import AIServiceSettings

    settings = AIServiceSettings()
    if not settings.model_api_key.strip():
        raise ShadowEvalError("未配置 MODEL_API_KEY，无法运行真实 LLM 对照")
    rows = _load_cases(args.cases)
    shadow = UnderstandingShadow.from_settings(settings)
    report = await evaluate(
        rows, RuleBasedIntentClassifier(), shadow, limit=args.limit
    )
    report["model"] = settings.model_name
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "total": report["total"],
                "compared": report["compared"],
                "fallback_rate": report["shadow"]["fallback_rate"],
                "schema_failure_rate": report["shadow"]["schema_failure_rate"],
                "consistency": report["consistency"],
                "existence_high_risk": report["existence_high_risk"]["count"],
                "latency_ms": report["latency_ms"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    print(f"报告：{args.output}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--limit", type=int, default=0, help="0 表示全部")
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except ShadowEvalError as exc:
        print(f"对照失败：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - 不打印可能含密钥的异常正文
        print(f"对照失败：{type(exc).__name__}（详见日志）", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
