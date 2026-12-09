"""A2' 构造集鲁棒性：一致率计算、人工三分类与空间隔离。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "datasets" / "scripts" / "eval_intent_robustness.py"


def _module():
    spec = importlib.util.spec_from_file_location("eval_intent_robustness", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Value:
    def __init__(self, value: str) -> None:
        self.value = value


def _intent(
    *,
    task: str = "feature_consultation",
    aspects=("definition",),
    ref="user_gender",
    clarify: bool = False,
    route: str | None = None,
    confidence: float = 0.9,
):
    return SimpleNamespace(
        task_intent=_Value(task),
        aspects=[_Value(item) for item in aspects],
        feature_ref=ref,
        needs_clarification=clarify,
        feature_route=_Value(route) if route else None,
        confidence=confidence,
    )


class _Classifier:
    def __init__(self, mapping):
        self.mapping = mapping

    def classify(self, question: str):
        return self.mapping[question]


def _seed(seed_id: str, family: str, kind: str, question: str, *, preserving: bool = True):
    return {
        "id": seed_id,
        "family_id": family,
        "variant_kind": kind,
        "variant_index": 0 if kind == "base" else 1,
        "meaning_preserving": preserving,
        "origin": "robustness_template",
        "question": question,
        "expected": {},
    }


def test_consistency_rate_reports_before_and_after_exclusion() -> None:
    module = _module()
    seeds = [
        _seed("b", "F1", "base", "base"),
        _seed("v1", "F1", "punctuation", "same"),
        _seed("v2", "F1", "alternate", "different"),
    ]
    classifier = _Classifier(
        {
            "base": _intent(),
            "same": _intent(),
            "different": _intent(aspects=("unit",)),
        }
    )
    triage = {"v2": {"triage": "CLASSIFIER_BUG", "reason": "规则不稳定"}}
    report = module.evaluate_rewrites(seeds, classifier, triage=triage)

    assert report["comparable_variants"] == 2
    assert report["deviation_count"] == 1
    assert report["consistency_rate_before_exclusion"] == 0.5
    assert report["consistency_rate_after_exclusion"] == 0.5
    assert report["excluded_variant_not_equivalent"] == 0
    assert report["status"] == "OK"


def test_exclusion_improves_consistency_without_stopping() -> None:
    module = _module()
    seeds = [_seed("b", "F1", "base", "base")]
    for index, kind in enumerate(("punctuation", "scope", "alternate", "whitespace"), 1):
        seeds.append(_seed(f"v{index}", "F1", kind, f"v{index}"))
    seeds.append(_seed("v5", "F1", "typo", "v5", preserving=False))
    classifier = _Classifier(
        {
            "base": _intent(),
            "v1": _intent(),
            "v2": _intent(aspects=("unit",)),
            "v3": _intent(aspects=("unit",)),
            "v4": _intent(aspects=("unit",)),
            "v5": _intent(aspects=("unit",)),
        }
    )
    triage = {
        "v2": {"triage": "VARIANT_NOT_EQUIVALENT", "reason": "语义不等价"},
        "v3": {"triage": "CLASSIFIER_BUG", "reason": "规则不稳定"},
        "v4": {"triage": "CLASSIFIER_BUG", "reason": "规则不稳定"},
    }
    report = module.evaluate_rewrites(seeds, classifier, triage=triage)

    assert report["comparable_variants"] == 4
    assert report["deviation_count"] == 3
    assert report["consistency_rate_before_exclusion"] == 0.25
    assert report["consistency_rate_after_exclusion"] == 0.3333
    assert report["status"] == "OK"


def test_seed_design_stops_when_variant_not_equivalent_exceeds_one_third() -> None:
    module = _module()
    seeds = [
        _seed("b", "F1", "base", "base"),
        _seed("v1", "F1", "typo", "v1", preserving=False),
        _seed("v2", "F1", "alternate", "v2"),
        _seed("v3", "F1", "scope", "v3"),
    ]
    classifier = _Classifier(
        {
            "base": _intent(),
            "v1": _intent(aspects=("unit",)),
            "v2": _intent(aspects=("unit",)),
            "v3": _intent(aspects=("unit",)),
        }
    )
    triage = {
        "v2": {"triage": "VARIANT_NOT_EQUIVALENT", "reason": "语义不等价"},
        "v3": {"triage": "VARIANT_NOT_EQUIVALENT", "reason": "语义不等价"},
    }
    report = module.evaluate_rewrites(seeds, classifier, triage=triage)
    assert report["status"] == "STOPPED_SEED_DESIGN"


def test_fallback_metrics_are_conditional_and_separate() -> None:
    module = _module()
    rows = [
        {
            "id": "a",
            "origin": "robustness_template",
            "question": "q1",
            "history": [],
            "question_type": "definition",
            "expected_ref": "x",
        },
        {
            "id": "b",
            "origin": "robustness_template",
            "question": "q2",
            "history": [],
            "question_type": "existence",
            "expected_ref": None,
        },
        {
            "id": "c",
            "origin": "gold:synthetic",
            "question": "q3",
            "history": [],
            "question_type": "out_of_scope",
            "expected_ref": None,
        },
    ]
    classifier = _Classifier(
        {
            "q1": _intent(task="knowledge_qa", aspects=(), ref=None, confidence=0.4),
            "q2": _intent(task="knowledge_qa", aspects=(), ref="x", confidence=0.9),
            "q3": _intent(task="unsupported", aspects=(), ref=None, confidence=0.9),
        }
    )
    report = module.evaluate_fallback(rows, classifier)

    assert report["total"] == 3
    assert report["fallback"]["count"] == 1
    assert report["fallback"]["rate"] == 0.3333
    assert report["no_feature_ref"]["count"] == 2
    assert report["out_of_scope"]["rows"] == 1
    assert report["out_of_scope"]["recognized"] == 0
    assert report["out_of_scope"]["unsupported_task_count"] == 1
    assert "构造集，条件指标" in report["note"]


def test_report_has_three_sections_and_conditional_note() -> None:
    module = _module()
    seeds = [
        _seed("b", "F1", "base", "base"),
        _seed("v1", "F1", "punctuation", "same"),
    ]
    gold = []
    classifier = _Classifier({"base": _intent(), "same": _intent()})
    report = module.build_report(seeds=seeds, gold=gold, classifier=classifier)

    assert set(report) >= {
        "rewrite_consistency",
        "fallback",
        "llm_divergence",
        "limits",
        "dataset",
    }
    assert report["llm_divergence"]["status"] == "not_run"
    assert any("构造集，条件指标" in item for item in report["limits"])
    assert report["dataset"]["seed_origin_counts"] == {"robustness_template": 2}


def test_llm_payload_rejects_illegal_enum() -> None:
    module = _module()
    good = json.dumps(
        {
            "task_intent": "feature_consultation",
            "aspects": ["definition"],
            "feature_ref": "user_gender",
            "needs_clarification": False,
            "out_of_scope": False,
        }
    )
    parsed = module._parse_llm_payload(good)
    assert parsed["aspects"] == ["definition"]

    bad = json.dumps(
        {
            "task_intent": "not_a_task",
            "aspects": [],
            "feature_ref": None,
            "needs_clarification": False,
            "out_of_scope": False,
        }
    )
    try:
        module._parse_llm_payload(bad)
    except ValueError:
        pass
    else:  # pragma: no cover - 必须拒绝非法枚举
        raise AssertionError("非法 task_intent 必须被拒绝")
