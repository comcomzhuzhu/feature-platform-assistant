"""意图混淆矩阵数据集与评测器自检。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from ai_service.runtime.intent import RuleBasedIntentClassifier

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "datasets" / "scripts" / "eval_intent_confusion.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("eval_intent_confusion", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_dataset_ids_unique_and_expected_schema_valid() -> None:
    module = _load_module()
    cases = module.load_cases(ROOT / "datasets" / "intent" / "intent_cases.jsonl")
    assert len(cases) >= 60
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))
    for case in cases:
        expected = case["expected"]
        if "aspects" in expected:
            assert isinstance(expected["aspects"], list)
        if "feature_ref" in expected:
            assert expected["feature_ref"] is None or isinstance(
                expected["feature_ref"], str
            )


def test_evaluation_reports_separate_metrics_and_preserves_failures() -> None:
    module = _load_module()
    cases = module.load_cases(ROOT / "datasets" / "intent" / "intent_cases.jsonl")
    report = module.evaluate(cases)

    summary = report["summary"]
    assert summary["existence"]["expected_existence_cases"] >= 20
    assert "high_risk_miss_rate" in summary["existence"]
    assert "task_macro_f1" in summary
    assert "clarification" in summary
    assert "out_of_scope" in summary
    assert report["failures"], "当前基线应保留已知误判，禁止为变绿删除失败样本"
    assert all(row["mismatches"] for row in report["failures"])
    assert len(report["rows"]) + len(report["statement_observations"]) == len(cases)


def test_evaluator_does_not_modify_classifier_or_answer_expectations() -> None:
    """同一输入连续评测必须一致，且脚本不提供语义改写入口。"""
    module = _load_module()
    question = "user_gender 是否存在？"
    first = RuleBasedIntentClassifier().classify(question)
    report = module.evaluate(
        [
            {
                "id": "T1",
                "question": question,
                "expected": {"aspects": ["existence"], "feature_ref": "user_gender"},
            }
        ]
    )
    row = report["rows"][0]
    assert row["mismatches"] == []
    assert row["actual"]["feature_ref"] == first.feature_ref
    assert "resolved_query" not in row["actual"]


def test_invalid_dataset_duplicate_id_is_rejected(tmp_path: Path) -> None:
    module = _load_module()
    row = {"id": "X", "question": "q", "expected": {}}
    path = tmp_path / "cases.jsonl"
    path.write_text(
        "\n".join(json.dumps(row) for _ in range(2)) + "\n", encoding="utf-8"
    )
    with pytest.raises(module.DatasetError, match="重复"):
        module.load_cases(path)
