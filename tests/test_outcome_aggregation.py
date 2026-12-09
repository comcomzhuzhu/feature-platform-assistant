"""A0a 总体结果聚合：不按结果过滤、计数与占比自洽。"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "datasets" / "scripts" / "aggregate_production_outcomes.py"


def _module():
    spec = importlib.util.spec_from_file_location("aggregate_production_outcomes", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SINCE = datetime(2026, 12, 1, 0, 0, 0)
UNTIL = datetime(2026, 12, 2, 0, 0, 0)


def _turn(turn_id: str, *, status: str = "COMPLETED", conversation: str = "c1", minute: int = 0):
    return {
        "id": turn_id,
        "conversation_id": conversation,
        "status": status,
        "created_at": SINCE + timedelta(minutes=minute),
    }


def _run(
    turn_id: str,
    *,
    status: str = "SUCCEEDED",
    outcome: str | None = "ANSWER",
    code: str | None = None,
):
    diagnostics = {"error_code": code} if code else None
    return {
        "turn_id": turn_id,
        "status": status,
        "outcome_type": outcome,
        "diagnostics": diagnostics,
        "created_at": SINCE,
    }


def test_aggregation_does_not_filter_by_outcome() -> None:
    module = _module()
    turns = [_turn(f"t{i}", minute=i) for i in range(6)]
    runs = [
        _run("t0", outcome="ANSWER"),
        _run("t1", outcome="DEGRADED", code="NO_EVIDENCE"),
        _run("t2", outcome="CLARIFY"),
        _run("t3", outcome="DECLINE"),
        _run("t4", outcome="HANDOFF"),
        _run("t5", outcome=None, code="MODEL_TIMEOUT"),
    ]
    report = module.aggregate_outcomes(
        turns=turns, runs=runs, messages=[], since=SINCE, until=UNTIL
    )

    assert report["totals"]["turns"] == 6
    assert report["totals"]["runs"] == 6
    assert set(report["runs"]["outcome_type"]) == {
        "ANSWER",
        "DEGRADED",
        "CLARIFY",
        "DECLINE",
        "HANDOFF",
        "NULL",
    }
    assert sum(item["count"] for item in report["runs"]["outcome_type"].values()) == 6


def test_counts_and_shares_are_consistent() -> None:
    module = _module()
    turns = [_turn(f"t{i}", minute=i) for i in range(4)]
    runs = [
        _run("t0", outcome="ANSWER"),
        _run("t1", outcome="DEGRADED", code="NO_EVIDENCE"),
        _run("t2", outcome="DEGRADED", code="NO_EVIDENCE"),
        _run("t3", outcome="DEGRADED", code="INSUFFICIENT_COVERAGE"),
    ]
    report = module.aggregate_outcomes(
        turns=turns, runs=runs, messages=[], since=SINCE, until=UNTIL
    )

    for dimension in (
        report["runs"]["outcome_type"],
        report["runs"]["error_code"],
        report["turns"]["status"],
    ):
        assert abs(sum(item["share"] for item in dimension.values()) - 1.0) <= 0.001
        assert sum(item["count"] for item in dimension.values()) > 0


def test_no_terminal_outcome_union_and_feedback_down() -> None:
    module = _module()
    turns = [
        _turn("t1", status="SUPERSEDED"),
        _turn("t2", status="CANCELLED"),
        _turn("t3", status="COMPLETED", minute=3),
        _turn("t4", status="COMPLETED", minute=4),
    ]
    runs = [
        _run("t1", status="CANCELLED", outcome=None),
        _run("t2", status="CANCELLED", outcome=None),
        _run("t3", status="FAILED", outcome=None, code="WORKER_LOST"),
        _run("t4", status="SUCCEEDED", outcome="ANSWER"),
    ]
    messages = [
        {"feedback": "DOWN", "created_at": SINCE},
        {"feedback": "UP", "created_at": SINCE},
        {"feedback": None, "created_at": SINCE},
    ]
    report = module.aggregate_outcomes(
        turns=turns, runs=runs, messages=messages, since=SINCE, until=UNTIL
    )

    assert report["turns"]["superseded_or_cancelled"]["count"] == 2
    assert report["turns"]["no_succeeded_run"]["count"] == 3
    assert report["turns"]["no_terminal_outcome_union"]["count"] == 3
    assert report["messages"]["feedback_down"]["count"] == 1
    assert report["messages"]["feedback_down"]["share"] == 0.3333


def test_follow_up_rate_uses_next_turn_within_window() -> None:
    module = _module()
    turns = [
        _turn("t1", minute=0),
        _turn("t2", minute=10),
        _turn("t3", minute=80),
        _turn("t4", minute=5, conversation="c2"),
    ]
    report = module.aggregate_outcomes(
        turns=turns,
        runs=[_run("t1"), _run("t2"), _run("t3"), _run("t4")],
        messages=[],
        since=SINCE,
        until=UNTIL,
        follow_up_minutes=30,
    )

    # t1 在 10 分钟内有后续；t2 下一次在 70 分钟后；t3 无后续；t4 无后续。
    assert report["follow_up"]["turns_with_next_within_minutes"] == 1
    assert report["follow_up"]["rate"] == 0.25


def test_invalid_window_raises() -> None:
    module = _module()
    with pytest.raises(ValueError, match="since"):
        module.aggregate_outcomes(
            turns=[], runs=[], messages=[], since=UNTIL, until=SINCE
        )


def test_missing_database_url_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _module()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    output = tmp_path / "distribution.json"
    code = module.main(["--database-url", "", "--output", str(output)])
    assert code == 2
    assert not output.exists()
