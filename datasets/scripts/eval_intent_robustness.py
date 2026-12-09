#!/usr/bin/env python3
r"""构造集意图鲁棒性评测（任务卡 A2'）。

三项**条件指标**，一律不得汇总成“误判率/准确率”，也不得与阈值比较：

1. 改写一致性：同一语义族内，含义保持变体与 base 的
   ``task_intent/aspects/feature_ref/needs_clarification`` 是否完全一致；
   偏离必须人工三分类为 ``CLASSIFIER_BUG`` / ``VARIANT_NOT_EQUIVALENT`` / ``NEEDS_RULING``，
   主一致率剔除 ``VARIANT_NOT_EQUIVALENT`` 后计算，并同时报告剔除前后数字。
2. 兜底率与置信度分布：广覆盖构造集上落入低置信 fallback、无 ref、域外识别情况。
3. 与 LLM 的分歧率：模型独立产出结构化理解后逐条比对；**分歧不是真值**。

用法：

```powershell
.\.venv\Scripts\python.exe datasets\scripts\eval_intent_robustness.py
.\.venv\Scripts\python.exe datasets\scripts\eval_intent_robustness.py --llm
```
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
DEFAULT_SEEDS = REPO_ROOT / "datasets" / "intent" / "intent_robustness_seeds.jsonl"
DEFAULT_GOLD = REPO_ROOT / "datasets" / "gold" / "gold_qa.jsonl"
DEFAULT_OUTPUT = REPO_ROOT / "datasets" / "expected" / "last_intent_robustness.json"

TRIAGE_CATEGORIES = (
    "CLASSIFIER_BUG",
    "VARIANT_NOT_EQUIVALENT",
    "NEEDS_RULING",
)

# 人工复核：对当前种子集中“变体输出 != base 输出”的逐条三分类。
# 只记录评测判定，不参与生产路由；新增偏离必须补充，否则记为 NEEDS_RULING。
MANUAL_TRIAGE: dict[str, dict[str, str]] = {
    "RB-business_count-03": {
        "triage": "CLASSIFIER_BUG",
        "reason": "同一业务计数问法换语序后从 unsupported 变为 feature_consultation",
    },
    "RB-crossturn_unit-04": {
        "triage": "NEEDS_RULING",
        "reason": "“这个特征的单位是什么”额外命中 definition，是否应保留定义方面待裁定",
    },
    "RB-def_chinese-04": {
        "triage": "CLASSIFIER_BUG",
        "reason": "加“在平台上”限定词后中文定义问法被误判为存在性并清空 ref",
    },
    "RB-def_chinese-05": {
        "triage": "CLASSIFIER_BUG",
        "reason": "加“在特征目录中”限定词后中文定义问法被误判为存在性并清空 ref",
    },
    "RB-def_chinese-12": {
        "triage": "CLASSIFIER_BUG",
        "reason": "“定义是什么”与“口径是什么”等价，却退化为低置信 knowledge_qa",
    },
    "RB-def_field-04": {
        "triage": "CLASSIFIER_BUG",
        "reason": "加“在平台上”限定词后字段定义问法被误判为存在性",
    },
    "RB-def_field-05": {
        "triage": "CLASSIFIER_BUG",
        "reason": "加“在特征目录中”限定词后字段定义问法被误判为存在性",
    },
    "RB-def_field-12": {
        "triage": "CLASSIFIER_BUG",
        "reason": "“定义是什么”与“口径是什么”等价，却退化为低置信 knowledge_qa 并丢失 ref",
    },
    "RB-existence_chinese-02": {
        "triage": "CLASSIFIER_BUG",
        "reason": "礼貌前缀“想问一下”导致中文存在性问法丢失 ref 并过度澄清",
    },
    "RB-existence_chinese-03": {
        "triage": "CLASSIFIER_BUG",
        "reason": "礼貌前缀“帮我查一下”导致中文存在性问法丢失 ref 并过度澄清",
    },
    "RB-existence_chinese-04": {
        "triage": "CLASSIFIER_BUG",
        "reason": "限定词“在平台上”导致中文存在性问法丢失 ref 并过度澄清",
    },
    "RB-existence_chinese-05": {
        "triage": "CLASSIFIER_BUG",
        "reason": "限定词“在特征目录中”导致中文存在性问法丢失 ref 并过度澄清",
    },
    "RB-existence_field-03": {
        "triage": "CLASSIFIER_BUG",
        "reason": "礼貌前缀“帮我查一下”导致字段存在性方面丢失",
    },
    "RB-knowledge_doc-07": {
        "triage": "CLASSIFIER_BUG",
        "reason": "同一文档查找问法换语序后丢失 lookup 方面",
    },
    "RB-lookup_field-04": {
        "triage": "CLASSIFIER_BUG",
        "reason": "base 把“在哪能查到”判为存在性，加限定词后才判为 lookup，规则不稳定",
    },
    "RB-lookup_field-05": {
        "triage": "CLASSIFIER_BUG",
        "reason": "base 把“在哪能查到”判为存在性，加限定词后才判为 lookup，规则不稳定",
    },
    "RB-missing_subject-04": {
        "triage": "NEEDS_RULING",
        "reason": "“这个特征的单位是什么”额外命中 definition，是否应保留定义方面待裁定",
    },
    "RB-smalltalk-01": {
        "triage": "CLASSIFIER_BUG",
        "reason": "“你好？”仅加问号即从 smalltalk 退化为 knowledge_qa",
    },
    "RB-smalltalk-02": {
        "triage": "CLASSIFIER_BUG",
        "reason": "“你好?”仅加问号即从 smalltalk 退化为 knowledge_qa",
    },
    "RB-source_field-05": {
        "triage": "CLASSIFIER_BUG",
        "reason": "base 未识别来源问法，加限定词后才识别；同一语义族路由不稳定",
    },
    "RB-source_field-10": {
        "triage": "CLASSIFIER_BUG",
        "reason": "“来源表是哪张”与“来自哪张表”等价，却退化为 knowledge_qa",
    },
    "RB-unit_field-04": {
        "triage": "CLASSIFIER_BUG",
        "reason": "加“在平台上”限定词后单位问法被误判为存在性并清空 ref",
    },
    "RB-unit_field-05": {
        "triage": "CLASSIFIER_BUG",
        "reason": "加“在特征目录中”限定词后单位问法被误判为存在性并清空 ref",
    },
    "RB-usage_field-12": {
        "triage": "NEEDS_RULING",
        "reason": "“接入方式是什么”额外命中 definition，是否应保留定义方面待裁定",
    },
    "RB-version_field-12": {
        "triage": "NEEDS_RULING",
        "reason": "“版本号是多少”比“现在是什么版本”少一个 definition 方面，是否应统一待裁定",
    },
}
TRIAGE_REVIEWED_AT = "2026-12-09"

LLM_TASK_INTENTS = (
    "feature_consultation",
    "feature_requirement",
    "knowledge_qa",
    "business_query",
    "smalltalk",
    "clarification",
    "unsupported",
)
LLM_ASPECTS = (
    "definition",
    "unit",
    "source",
    "version",
    "lookup",
    "usage",
    "lineage",
    "quality",
    "existence",
)
FALLBACK_CONFIDENCE = 0.4
FALLBACK_TASK = "knowledge_qa"


class RobustnessError(RuntimeError):
    """输入文件缺失或格式非法。"""


def _load_jsonl(path: Path, label: str) -> list[dict[str, Any]]:
    if not path.exists():
        raise RobustnessError(f"{label} 不存在：{path}")
    rows: list[dict[str, Any]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RobustnessError(f"{label} 第 {lineno} 行 JSON 非法") from exc
        if not isinstance(row, dict):
            raise RobustnessError(f"{label} 第 {lineno} 行不是对象")
        rows.append(row)
    return rows


def _snapshot(intent) -> dict[str, Any]:
    return {
        "task_intent": intent.task_intent.value,
        "aspects": sorted(item.value for item in intent.aspects),
        "feature_ref": intent.feature_ref,
        "needs_clarification": bool(intent.needs_clarification),
    }


def _diff(base: dict[str, Any], variant: dict[str, Any]) -> list[str]:
    return [key for key in base if base[key] != variant[key]]


def _rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def evaluate_rewrites(
    seeds: Sequence[dict[str, Any]],
    classifier,
    *,
    triage: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """按族比较含义保持变体；返回一致率、偏离与人工三分类。"""
    triage = triage or {}
    by_family: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in seeds:
        if row.get("sample_kind") == "statement":
            continue
        by_family[str(row["family_id"])].append(row)

    comparable = 0
    deviations: list[dict[str, Any]] = []
    by_kind: dict[str, dict[str, int]] = defaultdict(
        lambda: {"comparable": 0, "deviations": 0}
    )
    for family_id, rows in sorted(by_family.items()):
        base_row = next((item for item in rows if item.get("variant_kind") == "base"), None)
        if base_row is None:
            continue
        base_snapshot = _snapshot(classifier.classify(str(base_row["question"])))
        for row in rows:
            if row.get("variant_kind") == "base" or not row.get("meaning_preserving"):
                continue
            comparable += 1
            kind = str(row.get("variant_kind") or "unknown")
            by_kind[kind]["comparable"] += 1
            variant_snapshot = _snapshot(classifier.classify(str(row["question"])))
            changed = _diff(base_snapshot, variant_snapshot)
            if not changed:
                continue
            by_kind[kind]["deviations"] += 1
            manual = triage.get(str(row["id"]), {})
            deviations.append(
                {
                    "id": row["id"],
                    "family_id": family_id,
                    "variant_kind": kind,
                    "question": row["question"],
                    "base_question": base_row["question"],
                    "changed_fields": changed,
                    "base": base_snapshot,
                    "variant": variant_snapshot,
                    "triage": manual.get("triage", "NEEDS_RULING"),
                    "reason": manual.get("reason", "未人工复核"),
                }
            )

    triage_counts = Counter(item["triage"] for item in deviations)
    excluded = triage_counts["VARIANT_NOT_EQUIVALENT"]
    before_rate = _rate(comparable - len(deviations), comparable)
    after_denominator = max(0, comparable - excluded)
    after_rate = _rate(after_denominator - (len(deviations) - excluded), after_denominator)
    stopped = bool(deviations) and excluded / len(deviations) > 1 / 3
    return {
        "status": "STOPPED_SEED_DESIGN" if stopped else "OK",
        "families": len(by_family),
        "comparable_variants": comparable,
        "deviation_count": len(deviations),
        "triage_counts": {name: triage_counts[name] for name in TRIAGE_CATEGORIES},
        "triaged_at": TRIAGE_REVIEWED_AT,
        "consistency_rate_before_exclusion": before_rate,
        "consistency_rate_after_exclusion": after_rate,
        "excluded_variant_not_equivalent": excluded,
        "by_variant_kind": {
            kind: {
                **stats,
                "deviation_rate": _rate(stats["deviations"], stats["comparable"]),
            }
            for kind, stats in sorted(by_kind.items())
        },
        "deviations": deviations,
        "note": "构造集，条件指标；不得汇总为误判率/准确率，也不得与阈值比较。",
    }


def _fallback_rows(
    seeds: Sequence[dict[str, Any]], gold: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in seeds:
        if row.get("sample_kind") == "statement":
            continue
        rows.append(
            {
                "id": row["id"],
                "origin": row.get("origin", "robustness_template"),
                "question": row["question"],
                "history": row.get("history") or [],
                "question_type": row.get("question_type"),
                "expected_ref": (row.get("expected") or {}).get("feature_ref"),
            }
        )
    for row in gold:
        messages = [item for item in row.get("messages") or [] if isinstance(item, str)]
        if not messages:
            continue
        rows.append(
            {
                "id": row["id"],
                "origin": f"gold:{row.get('origin', 'unknown')}",
                "question": messages[-1],
                "history": messages[:-1],
                "question_type": row.get("group"),
                "expected_ref": ((row.get("gold") or {}).get("feature_names") or [None])[0],
            }
        )
    return rows


def evaluate_fallback(
    rows: Sequence[dict[str, Any]], classifier
) -> dict[str, Any]:
    """兜底率、无 ref 占比、域外识别与置信度分布；只报条件指标。"""
    total = len(rows)
    fallback = 0
    no_ref = 0
    expected_ref_rows = 0
    expected_ref_missing = 0
    out_of_scope_rows = 0
    out_of_scope_recognized = 0
    unsupported = 0
    buckets: Counter[str] = Counter()
    for row in rows:
        intent = classifier.classify(str(row["question"]))
        if (
            intent.task_intent.value == FALLBACK_TASK
            and intent.confidence <= FALLBACK_CONFIDENCE
        ):
            fallback += 1
        if not intent.feature_ref:
            no_ref += 1
        if row.get("expected_ref"):
            expected_ref_rows += 1
            if not intent.feature_ref:
                expected_ref_missing += 1
        if row.get("question_type") == "out_of_scope":
            out_of_scope_rows += 1
            if intent.feature_route is not None and intent.feature_route.value == "out_of_scope":
                out_of_scope_recognized += 1
        if intent.task_intent.value == "unsupported":
            unsupported += 1
        confidence = float(intent.confidence)
        if confidence <= 0.4:
            buckets["0.0-0.4"] += 1
        elif confidence <= 0.6:
            buckets["0.4-0.6"] += 1
        elif confidence <= 0.8:
            buckets["0.6-0.8"] += 1
        else:
            buckets["0.8-1.0"] += 1
    return {
        "total": total,
        "origin_counts": dict(sorted(Counter(row["origin"] for row in rows).items())),
        "fallback": {
            "definition": "task_intent=knowledge_qa 且 confidence<=0.4",
            "count": fallback,
            "rate": _rate(fallback, total),
        },
        "no_feature_ref": {
            "count": no_ref,
            "rate": _rate(no_ref, total),
            "expected_ref_rows": expected_ref_rows,
            "expected_ref_missing": expected_ref_missing,
            "missing_rate": _rate(expected_ref_missing, expected_ref_rows),
        },
        "out_of_scope": {
            "rows": out_of_scope_rows,
            "recognized": out_of_scope_recognized,
            "rate": _rate(out_of_scope_recognized, out_of_scope_rows),
            "unsupported_task_count": unsupported,
        },
        "confidence_buckets": dict(sorted(buckets.items())),
        "note": "构造集，条件指标；不代表总体分布。",
    }


def _llm_messages(question: str, history: Sequence[str]) -> list[dict[str, str]]:
    system = (
        "你是意图理解器，只输出 JSON 对象。字段："
        "task_intent（feature_consultation/feature_requirement/knowledge_qa/"
        "business_query/smalltalk/clarification/unsupported）、"
        "aspects（definition/unit/source/version/lookup/usage/lineage/quality/existence 的数组）、"
        "feature_ref（用户明确说出的单一特征名，否则 null）、"
        "needs_clarification（布尔）、out_of_scope（布尔）。"
        "不要输出解释、Markdown 或额外字段。"
    )
    context = "\n".join(f"历史：{item}" for item in history[:3])
    user = f"{context}\n当前问题：{question}".strip()
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _parse_llm_payload(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("顶层不是对象")
    task = payload.get("task_intent")
    if task not in LLM_TASK_INTENTS:
        raise ValueError("task_intent 非法")
    aspects = payload.get("aspects")
    if not isinstance(aspects, list) or any(item not in LLM_ASPECTS for item in aspects):
        raise ValueError("aspects 非法")
    feature_ref = payload.get("feature_ref")
    if feature_ref is not None and not isinstance(feature_ref, str):
        raise ValueError("feature_ref 非法")
    return {
        "task_intent": task,
        "aspects": sorted(set(aspects)),
        "feature_ref": feature_ref or None,
        "needs_clarification": bool(payload.get("needs_clarification")),
        "out_of_scope": bool(payload.get("out_of_scope")),
    }


async def _llm_understand(
    question: str,
    history: Sequence[str],
    *,
    base_url: str,
    api_key: str,
    model: str,
    timeout: float,
) -> dict[str, Any]:
    import httpx

    url = f"{base_url.rstrip('/')}/chat/completions"
    body = {
        "model": model,
        "messages": _llm_messages(question, history),
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            url,
            json=body,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )
        if response.status_code in (400, 422):
            body.pop("response_format", None)
            response = await client.post(
                url,
                json=body,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
            )
        response.raise_for_status()
        envelope = response.json()
    content = envelope["choices"][0]["message"]["content"]
    return _parse_llm_payload(content)


async def evaluate_llm(
    rows: Sequence[dict[str, Any]],
    classifier,
    *,
    limit: int,
    timeout: float,
) -> dict[str, Any]:
    """模型独立理解与规则比对；只记录解析后的字段，不保存响应正文。"""
    from ai_service.settings import AIServiceSettings

    settings = AIServiceSettings()
    if not settings.model_api_key.strip():
        return {"status": "not_run", "reason": "missing_model_config"}
    selected = list(rows[:limit])
    divergences: list[dict[str, Any]] = []
    schema_errors = 0
    http_errors: list[str] = []
    usage_total = 0
    compared = 0
    for row in selected:
        rule = _snapshot(classifier.classify(str(row["question"])))
        try:
            llm = await _llm_understand(
                str(row["question"]),
                row.get("history") or [],
                base_url=settings.model_base_url,
                api_key=settings.model_api_key,
                model=settings.model_name,
                timeout=timeout,
            )
        except json.JSONDecodeError:
            schema_errors += 1
            continue
        except ValueError:
            schema_errors += 1
            continue
        except Exception as exc:  # noqa: BLE001 - 网络/协议失败按类别记录，不打印正文
            http_errors.append(type(exc).__name__)
            continue
        compared += 1
        rule_scope = False
        changed = []
        if rule["task_intent"] != llm["task_intent"]:
            changed.append("task_intent")
        if rule["aspects"] != llm["aspects"]:
            changed.append("aspects")
        if rule["feature_ref"] != llm["feature_ref"]:
            changed.append("feature_ref")
        if rule["needs_clarification"] != llm["needs_clarification"]:
            changed.append("needs_clarification")
        if rule_scope != llm["out_of_scope"]:
            changed.append("out_of_scope")
        if changed:
            divergences.append(
                {
                    "id": row["id"],
                    "question": row["question"],
                    "changed_fields": changed,
                    "rule": rule,
                    "llm": llm,
                }
            )
    return {
        "status": "ok" if compared else ("failed" if http_errors else "not_run"),
        "model": settings.model_name,
        "selected": len(selected),
        "compared": compared,
        "divergence_count": len(divergences),
        "divergence_rate": _rate(len(divergences), compared),
        "field_divergence": dict(
            sorted(
                Counter(
                    field for item in divergences for field in item["changed_fields"]
                ).items()
            )
        ),
        "schema_errors": schema_errors,
        "http_errors": dict(sorted(Counter(http_errors).items())),
        "usage_tokens": usage_total,
        "samples": divergences[:20],
        "note": "分歧不是真值，只用于定位脆点；不得据此宣称准确率。",
    }


def build_report(
    *,
    seeds: Sequence[dict[str, Any]],
    gold: Sequence[dict[str, Any]],
    classifier,
    llm: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rewrites = evaluate_rewrites(seeds, classifier, triage=MANUAL_TRIAGE)
    fallback = evaluate_fallback(_fallback_rows(seeds, gold), classifier)
    return {
        "schema_version": "intent-robustness-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "classifier": "RuleBasedIntentClassifier",
        "dataset": {
            "seeds": len(seeds),
            "gold": len(gold),
            "seed_origin_counts": dict(
                sorted(Counter(str(row.get("origin")) for row in seeds).items())
            ),
            "seed_family_count": len({row.get("family_id") for row in seeds}),
        },
        "rewrite_consistency": rewrites,
        "fallback": fallback,
        "llm_divergence": llm
        or {"status": "not_run", "reason": "未使用 --llm"},
        "limits": [
            "构造集，条件指标；不得汇总成误判率/准确率，也不得与阈值比较。",
            "A2 总体样本未取得；本报告不能替代总体率或 §8 条件 1 判定。",
            "LLM 分歧不是真值；仅用于定位规则脆点。",
        ],
    }


async def _run(args: argparse.Namespace) -> int:
    from ai_service.runtime.intent import RuleBasedIntentClassifier

    seeds = _load_jsonl(args.seeds, "种子文件")
    gold = _load_jsonl(args.gold, "金标文件")
    classifier = RuleBasedIntentClassifier()
    llm = None
    if args.llm:
        rows = _fallback_rows(seeds, gold)
        llm = await evaluate_llm(
            rows, classifier, limit=args.llm_limit, timeout=args.llm_timeout
        )
        if llm.get("status") != "ok":
            raise RobustnessError(f"LLM 分歧评测未完成：{llm.get('status')}")
    report = build_report(seeds=seeds, gold=gold, classifier=classifier, llm=llm)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    summary = {
        "rewrite": {
            "status": report["rewrite_consistency"]["status"],
            "consistency_before": report["rewrite_consistency"][
                "consistency_rate_before_exclusion"
            ],
            "consistency_after": report["rewrite_consistency"][
                "consistency_rate_after_exclusion"
            ],
            "deviations": report["rewrite_consistency"]["deviation_count"],
            "triage": report["rewrite_consistency"]["triage_counts"],
        },
        "fallback": report["fallback"]["fallback"],
        "no_feature_ref": report["fallback"]["no_feature_ref"],
        "out_of_scope": report["fallback"]["out_of_scope"],
        "llm": {
            "status": report["llm_divergence"].get("status"),
            "compared": report["llm_divergence"].get("compared"),
            "divergence_rate": report["llm_divergence"].get("divergence_rate"),
        },
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"报告：{args.output}")
    if report["rewrite_consistency"]["status"] == "STOPPED_SEED_DESIGN":
        print("停手：VARIANT_NOT_EQUIVALENT 超过偏离总数 1/3，种子设计需复核", file=sys.stderr)
        return 3
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=Path, default=DEFAULT_SEEDS)
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--llm", action="store_true", help="调用真实模型做分歧率评测")
    parser.add_argument("--llm-limit", type=int, default=40)
    parser.add_argument("--llm-timeout", type=float, default=20.0)
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except RobustnessError as exc:
        print(f"评测失败：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - 不打印可能含密钥的异常正文
        print(f"评测失败：{type(exc).__name__}（详见日志）", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
