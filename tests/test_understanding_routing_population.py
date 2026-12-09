"""70 条普查样本：规则快路径 + LLM 理解混合路由不劣于规则基线（任务卡 E T2）。

LLM 理解来自已提交 shadow 报告：分歧行取 ``llm`` 快照，未分歧行与规则相同。
口径：该窗口 70 条普查 + LLM 预标注经甲方复核，不是线上误判率或长期趋势。
"""

from __future__ import annotations

import json
from pathlib import Path

from ai_service.contracts.agent import Aspect, TaskIntent
from ai_service.runtime.intent import RuleBasedIntentClassifier
from ai_service.runtime.policy import DenyReason, PolicyEngine
from ai_service.runtime.understanding import ConversationUnderstanding, FeatureMention

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "datasets" / "intent" / "intent_cases_population.jsonl"
REPORT = ROOT / "datasets" / "expected" / "last_understanding_shadow.json"

_DENIED_TASKS = {
    DenyReason.OUT_OF_SCOPE,
    DenyReason.WORKFLOW_DISABLED,
    DenyReason.BUSINESS_QUERY_DISABLED,
}


def _fastpath(intent) -> bool:
    # 与 driver._is_rule_fastpath 的非交互分支一致；population 无 feature_selection。
    return (
        "greeting" in intent.signals
        or Aspect.EXISTENCE in intent.aspects
        or "requirement" in intent.signals
    )


def test_hybrid_routing_is_not_worse_than_rule_baseline() -> None:
    cases = [
        json.loads(line)
        for line in CASES.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    divergences = {item["id"]: item["llm"] for item in report["divergences"]}
    all_equal = round(report["consistency"]["all_fields"] * report["compared"])
    assert len(divergences) == len(cases) - all_equal

    classifier = RuleBasedIntentClassifier()
    engine = PolicyEngine()

    rule_task_ok = hybrid_task_ok = 0
    rule_gold = rule_kept = hybrid_gold = hybrid_kept = 0
    rule_clarify_ok = hybrid_clarify_ok = clarify_total = 0
    rule_scope_tp = hybrid_scope_tp = 0
    rule_scope_fp = hybrid_scope_fp = 0
    scope_total = scope_negatives = 0
    existence_mismatch = 0
    fastpath_count = llm_count = 0

    for case in cases:
        expected = case["expected"]
        gold = {Aspect(item) for item in expected.get("aspects") or []}
        rule = classifier.classify(case["question"])

        if expected.get("task_intent") and rule.task_intent.value == expected["task_intent"]:
            rule_task_ok += 1
        rule_gold += len(gold)
        rule_kept += len(gold & set(rule.aspects))
        if "needs_clarification" in expected:
            clarify_total += 1
            if rule.needs_clarification == bool(expected["needs_clarification"]):
                rule_clarify_ok += 1
        rule_scope = (
            rule.feature_route is not None
            and rule.feature_route.value == "out_of_scope"
        )
        if expected.get("out_of_scope") is not None:
            if expected["out_of_scope"]:
                scope_total += 1
                if rule_scope:
                    rule_scope_tp += 1
            else:
                scope_negatives += 1
                if rule_scope:
                    rule_scope_fp += 1

        if _fastpath(rule):
            fastpath_count += 1
            task = rule.task_intent
            aspect_values = {item.value for item in rule.aspects}
            needs_clarification = rule.needs_clarification
            denied = None
            existence = Aspect.EXISTENCE in rule.aspects
        else:
            llm_count += 1
            if case["id"] in divergences:
                llm = divergences[case["id"]]
                task = TaskIntent(llm["task_intent"])
                aspects = [Aspect(item) for item in llm["aspects"]]
                out_of_scope = bool(llm["out_of_scope"])
                needs = bool(llm["needs_clarification"])
                feature_ref = llm["feature_ref"]
            else:
                task = rule.task_intent
                aspects = list(rule.aspects)
                out_of_scope = False
                needs = rule.needs_clarification
                feature_ref = rule.feature_ref
            mentions = (
                [FeatureMention(text=feature_ref, resolved_name=feature_ref)]
                if feature_ref
                else []
            )
            decision = engine.decide(
                understanding=ConversationUnderstanding(
                    task_intent=task,
                    aspects=aspects,
                    feature_mentions=mentions,
                    out_of_scope=out_of_scope,
                    needs_clarification=needs,
                    confidence=0.9,
                ),
                question=case["question"],
            )
            aspect_values = {item.value for item in aspects}
            needs_clarification = decision.needs_clarification
            denied = decision.deny_reason
            existence = Aspect.EXISTENCE in aspects

        if expected.get("task_intent"):
            effective_task = (
                "unsupported" if denied in _DENIED_TASKS else task.value
            )
            if effective_task == expected["task_intent"]:
                hybrid_task_ok += 1
        hybrid_gold += len(gold)
        hybrid_kept += len(gold & aspect_values)
        if "needs_clarification" in expected:
            if needs_clarification == bool(expected["needs_clarification"]):
                hybrid_clarify_ok += 1
        hybrid_scope = denied is DenyReason.OUT_OF_SCOPE
        if expected.get("out_of_scope") is not None:
            if expected["out_of_scope"] and hybrid_scope:
                hybrid_scope_tp += 1
            if not expected["out_of_scope"] and hybrid_scope:
                hybrid_scope_fp += 1
        if (Aspect.EXISTENCE in rule.aspects) != existence:
            existence_mismatch += 1

    total = len(cases)
    assert total == 70
    assert fastpath_count > 0 and llm_count > 0
    assert hybrid_task_ok / total > rule_task_ok / total
    assert hybrid_kept / hybrid_gold > rule_kept / rule_gold
    assert hybrid_clarify_ok / clarify_total >= rule_clarify_ok / clarify_total
    assert hybrid_scope_tp / scope_total >= rule_scope_tp / scope_total
    assert hybrid_scope_fp <= rule_scope_fp
    assert existence_mismatch == 0
    assert scope_negatives > 0
