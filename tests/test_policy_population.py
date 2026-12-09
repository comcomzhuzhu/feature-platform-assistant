"""70 条普查样本上的策略层 aspects 过滤验收（任务卡 D T2）。

LLM aspects 来自已提交的 shadow 报告：分歧行取报告里的 ``llm`` 快照，
未分歧行按定义与规则 aspects 相同。口径：该窗口 70 条普查 + LLM 预标注
经甲方复核，不是线上误判率或长期趋势。
"""

from __future__ import annotations

import json
from pathlib import Path

from ai_service.contracts.agent import Aspect, TaskIntent
from ai_service.runtime.intent import RuleBasedIntentClassifier
from ai_service.runtime.policy import FilterReason, PolicyEngine
from ai_service.runtime.understanding import ConversationUnderstanding, FeatureMention

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "datasets" / "intent" / "intent_cases_population.jsonl"
REPORT = ROOT / "datasets" / "expected" / "last_understanding_shadow.json"


def _load_cases() -> list[dict]:
    return [
        json.loads(line)
        for line in CASES.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_filtered_llm_aspects_overlabel_at_most_20_percent_without_recall_loss() -> None:
    cases = _load_cases()
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    divergences = {item["id"]: item["llm"] for item in report["divergences"]}
    classifier = RuleBasedIntentClassifier()
    engine = PolicyEngine()

    # 报告最多保留 50 条分歧；用 all_fields 一致率校验没有截断。
    all_equal = round(report["consistency"]["all_fields"] * report["compared"])
    assert len(divergences) == len(cases) - all_equal

    before_overlabel = 0
    after_overlabel = 0
    existence_mismatch = 0
    usage_filtered = 0
    for case in cases:
        gold = {Aspect(item) for item in case["expected"].get("aspects") or []}
        if case["id"] in divergences:
            llm = divergences[case["id"]]
            task = TaskIntent(llm["task_intent"])
            aspects = [Aspect(item) for item in llm["aspects"]]
            out_of_scope = bool(llm["out_of_scope"])
            needs_clarification = bool(llm["needs_clarification"])
            feature_ref = llm["feature_ref"]
        else:
            rule = classifier.classify(case["question"])
            task = rule.task_intent
            aspects = list(rule.aspects)
            out_of_scope = False
            needs_clarification = bool(rule.needs_clarification)
            feature_ref = rule.feature_ref

        if set(aspects) - gold:
            before_overlabel += 1

        # 报告只保留首个 feature_ref；据此重建单条 mention，避免把已识别
        # 主体的行误算成“缺主体”澄清。
        mentions = (
            [FeatureMention(text=feature_ref, resolved_name=feature_ref)]
            if feature_ref
            else []
        )
        understanding = ConversationUnderstanding(
            task_intent=task,
            aspects=aspects,
            feature_mentions=mentions,
            out_of_scope=out_of_scope,
            needs_clarification=needs_clarification,
            confidence=0.9,
        )
        decision = engine.decide(
            understanding=understanding, question=case["question"]
        )
        filtered = set(decision.aspects)
        if filtered - gold:
            after_overlabel += 1
        if decision.deny_reason is None:
            assert gold <= filtered, (case["id"], gold, filtered)

        original = set(aspects)
        assert len(decision.aspects) + len(decision.filtered_aspects) == len(original)
        usage_filtered += sum(
            1
            for item in decision.filtered_aspects
            if item.reason is FilterReason.USAGE_WITHOUT_INTEGRATION_CONTEXT
        )

        rule = classifier.classify(case["question"])
        rule_existence = Aspect.EXISTENCE in rule.aspects
        policy_existence = Aspect.EXISTENCE in filtered
        if rule_existence != policy_existence:
            existence_mismatch += 1

    total = len(cases)
    assert total == 70
    assert before_overlabel / total > 0.2  # 卡 C 实测 28/70 = 40%
    assert after_overlabel / total <= 0.2  # 卡 D 验收阈值
    assert usage_filtered >= 1
    assert existence_mismatch == 0
