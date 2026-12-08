"""失败归因脚本：类别封闭、计数守恒、缺输入明确失败。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "datasets" / "scripts" / "eval_failure_attribution.py"


def _module():
    spec = importlib.util.spec_from_file_location("eval_failure_attribution", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _intent_report(rows):
    return {"schema_version": "intent-confusion-v1", "rows": rows}


def _case(case_id: str, **updates):
    payload = {
        "id": case_id,
        "status": "SUCCEEDED",
        "outcome_type": "DEGRADED",
        "error_code": "NO_EVIDENCE",
    }
    payload.update(updates)
    return payload


def test_categories_are_closed_and_counts_sum_to_total() -> None:
    module = _module()
    l3 = {
        "summary": {"total": 4},
        "cases": [
            _case("L3-A"),
            _case("L3-B", error_code="INSUFFICIENT_COVERAGE"),
            _case("L3-C", error_code="CATALOG_TIMEOUT"),
            _case("L3-D", error_code="MODEL_TIMEOUT"),
        ],
    }
    report = module.build_attribution(
        intent_report=_intent_report([]), e2e_report=None, l3_report=l3
    )

    assert report["total_unresolved"] == 4
    assert sum(report["counts"].values()) == report["total_unresolved"]
    assert set(report["counts"]) == set(module.CATEGORIES)
    assert report["counts"]["NO_EVIDENCE"] == 1
    assert report["counts"]["INSUFFICIENT_COVERAGE"] == 1
    assert report["counts"]["CATALOG_UNAVAILABLE"] == 1
    assert report["counts"]["MODEL_ERROR"] == 1
    assert report["examples"]["NO_EVIDENCE"] == "L3-A"


def test_intent_error_takes_precedence_and_success_not_counted() -> None:
    module = _module()
    intents = _intent_report(
        [{"id": "G1", "mismatches": ["task_intent"]}, {"id": "G2", "mismatches": []}]
    )
    e2e = {
        "cases": [
            _case("G1", error_code="NO_EVIDENCE"),
            _case("G2", error_code="CLAIM_VALIDATION"),
            _case("G3", outcome_type="ANSWER", claims=2, error_code=None),
            _case("G4", outcome_type="CLARIFY", status="PASS", error_code=None),
        ]
    }
    report = module.build_attribution(
        intent_report=intents, e2e_report=e2e, l3_report={"cases": []}
    )

    by_id = {item["id"]: item for item in report["records"]}
    assert by_id["G1"]["category"] == "INTENT_ERROR"
    assert by_id["G2"]["category"] == "CLAIM_VALIDATION"
    assert "G3" in report["succeeded_ids"]
    assert "G4" in report["resolved_clarification_ids"]
    assert report["intent_split"]["intent_error"] == 1
    assert report["intent_split"]["intent_correct_but_failed"] == 1


def test_unknown_historical_degrade_is_other_not_guessed() -> None:
    module = _module()
    report = module.build_attribution(
        intent_report=_intent_report([]),
        e2e_report={"cases": [_case("G-OLD", error_code=None)]},
        l3_report={"cases": []},
    )
    assert report["counts"]["OTHER"] == 1
    assert report["records"][0]["intent_correct"] == "unknown"


def test_missing_input_returns_exit_code_2(tmp_path: Path) -> None:
    module = _module()
    missing = tmp_path / "missing.json"
    with pytest.raises(module.AttributionInputError, match="不存在"):
        module._load_json(missing, "L3 报告")
    exit_code = module.main(
        ["--intent", str(missing), "--l3", str(missing), "--output", str(tmp_path / "out.json")]
    )
    assert exit_code == 2


def test_real_repository_report_has_consistent_counts() -> None:
    module = _module()
    intent = module._load_json(
        module.DEFAULT_INTENT, "意图报告", list_key="rows"
    )
    e2e = module._load_json(module.DEFAULT_E2E, "E2E 报告")
    l3 = module._load_json(module.DEFAULT_L3, "L3 报告")
    report = module.build_attribution(
        intent_report=intent,
        e2e_report=e2e,
        l3_report=l3,
        replay_fixtures=module._load_replay_fixtures(module.DEFAULT_L3_CASES),
    )
    assert sum(report["counts"].values()) == report["total_unresolved"]
    assert report["total_unresolved"] > 0
