"""A3 失败条件归因：NO_OUTCOME、conditioned_on=failure、候选导出映射。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "datasets" / "scripts" / "eval_failure_attribution.py"


def _module():
    spec = importlib.util.spec_from_file_location("eval_failure_attribution_a3", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _intent_report(rows=None):
    return {"schema_version": "intent-confusion-v1", "rows": rows or []}


def _candidate(sample_id: str, outcome: str, *, code=None, codes=None, run_status="SUCCEEDED"):
    error = {"code": code, "codes": codes or ([code] if code else [])}
    return {
        "id": sample_id,
        "outcome": outcome,
        "outcome_type": outcome if outcome != "SUPERSEDED" else None,
        "status": run_status,
        "error": error,
        "rag": None,
    }


def test_failure_export_is_conditioned_on_failure() -> None:
    module = _module()
    candidates = [
        _candidate("c1", "DEGRADED", code="NO_EVIDENCE"),
        _candidate("c2", "DEGRADED", code="INSUFFICIENT_COVERAGE"),
    ]
    report = module.build_attribution(
        intent_report=_intent_report(),
        e2e_report=None,
        l3_report={"cases": []},
        candidates=candidates,
    )

    assert report["conditioned_on"] == "failure"
    assert report["inputs"]["failure_export_included"] is True
    assert sum(report["counts"].values()) == report["total_unresolved"] == 2
    assert set(report["counts"]) == set(module.CATEGORIES)
    assert report["counts"]["NO_EVIDENCE"] == 1
    assert report["counts"]["INSUFFICIENT_COVERAGE"] == 1
    assert "层失败率" not in report["scope"]


def test_no_outcome_is_single_category_and_counts_sum() -> None:
    module = _module()
    candidates = [
        _candidate("c1", "SUPERSEDED", run_status="CANCELLED"),
        _candidate("c2", "DEGRADED", code="CATALOG_TIMEOUT"),
        _candidate("c3", "DEGRADED", code=None, codes=["NO_EVIDENCE"]),
    ]
    report = module.build_attribution(
        intent_report=_intent_report(),
        e2e_report=None,
        l3_report={"cases": []},
        candidates=candidates,
    )

    assert report["counts"]["NO_OUTCOME"] == 1
    assert report["counts"]["CATALOG_UNAVAILABLE"] == 1
    assert report["counts"]["NO_EVIDENCE"] == 1
    assert sum(report["counts"].values()) == 3
    assert report["examples"]["NO_OUTCOME"] == "c1"


def test_missing_candidates_file_exits_2(tmp_path: Path) -> None:
    module = _module()
    output = tmp_path / "attribution.json"
    code = module.main(
        [
            "--candidates",
            str(tmp_path / "missing.jsonl"),
            "--output",
            str(output),
        ]
    )
    assert code == 2
    assert not output.exists()


def test_candidate_jsonl_loading_requires_sample_id(tmp_path: Path) -> None:
    module = _module()
    path = tmp_path / "candidates.jsonl"
    path.write_text('{"outcome": "DEGRADED"}\n', encoding="utf-8")
    with pytest.raises(module.AttributionInputError, match="sample_id"):
        module._load_candidates(path)
