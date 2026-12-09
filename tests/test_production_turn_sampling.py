"""A0b 总体 turn 抽样：不按结果过滤、seed 可复现、输出脱敏。"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "datasets" / "scripts" / "sample_production_turns.py"


def _module():
    spec = importlib.util.spec_from_file_location("sample_production_turns", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SINCE = datetime(2026, 12, 1, 0, 0, 0)
UNTIL = datetime(2026, 12, 2, 0, 0, 0)
KEY = b"test-hmac-key"


def _turn(
    turn_id: str,
    *,
    question: str = "user_gender 的口径是什么？",
    minute: int = 0,
    conversation: str = "c1",
):
    return {
        "id": turn_id,
        "conversation_id": conversation,
        "status": "COMPLETED",
        "merged_question": question,
        "created_at": SINCE + timedelta(minutes=minute),
    }


def _run(
    turn_id: str,
    *,
    outcome: str | None = "ANSWER",
    code: str | None = None,
    attempt: int = 1,
):
    return {
        "turn_id": turn_id,
        "attempt_no": attempt,
        "status": "SUCCEEDED",
        "outcome_type": outcome,
        "diagnostics": {"error_code": code} if code else None,
        "created_at": SINCE,
    }


def _build(module, turns, runs, inputs=None):
    return module.build_population(
        turns=turns,
        runs=runs,
        inputs=inputs or {},
        followed=module.compute_follow_up(
            turns, since=SINCE, until=UNTIL, minutes=30
        ),
        key=KEY,
        since=SINCE,
        until=UNTIL,
    )


def test_population_includes_all_outcomes_and_no_run_turns() -> None:
    module = _module()
    turns = [
        _turn("t1", minute=1),
        _turn("t2", minute=2),
        _turn("t3", minute=3),
        _turn("t4", minute=4),
        _turn("t5", minute=5),
        _turn("t6", minute=6),
    ]
    runs = [
        _run("t1", outcome="ANSWER"),
        _run("t2", outcome="DEGRADED", code="NO_EVIDENCE"),
        _run("t3", outcome="CLARIFY"),
        _run("t4", outcome="DECLINE"),
        _run("t5", outcome="HANDOFF"),
        # t6 没有 run：必须保留，不能被失败导出器式过滤掉
    ]
    records = _build(module, turns, runs)

    assert {item["outcome_type"] for item in records} == {
        "ANSWER",
        "DEGRADED",
        "CLARIFY",
        "DECLINE",
        "HANDOFF",
        None,
    }
    no_run = [item for item in records if item["outcome_type"] is None]
    assert len(no_run) == 1 and no_run[0]["has_run"] is False


def test_same_seed_is_reproducible_and_stratum_marks_oversampled() -> None:
    module = _module()
    turns = [
        _turn(f"t{i}", question=f"user_gender 是否存在？第{i}条", minute=i)
        for i in range(1, 21)
    ]
    runs = [_run(f"t{i}") for i in range(1, 21)]
    records = _build(module, turns, runs)

    first = module.sample_records(records, n=5, seed=7)
    second = module.sample_records(records, n=5, seed=7)
    assert [item["turn_id"] for item in first] == [item["turn_id"] for item in second]

    stratum = module.sample_records(records, n=3, seed=7, stratum="existence")
    assert stratum and all(item["oversampled"] for item in stratum)
    assert all(item["stratum"] == "existence" for item in stratum)


def test_redaction_removes_ids_tokens_and_email() -> None:
    module = _module()
    question = (
        "请查 order_pay_amount_1d 的口径，联系 ou_abc123 / chat_xyz789 / "
        "sk-secret123456，邮箱 someone@example.com"
    )
    records = _build(module, [_turn("t1", question=question)], [])
    row = records[0]

    text = row["merged_question"] or ""
    for forbidden in ("ou_abc123", "chat_xyz789", "sk-secret123456", "someone@example.com"):
        assert forbidden not in text
    assert "[REDACTED" in text
    assert set(row) >= {
        "turn_id",
        "merged_question",
        "inputs",
        "outcome_type",
        "error_code",
        "has_next_turn_within_minutes",
        "oversampled",
    }
    assert "open_id" not in row and "union_id" not in row and "chat_id" not in row


def test_follow_up_and_population_summary() -> None:
    module = _module()
    turns = [
        _turn("t1", minute=0),
        _turn("t2", minute=10),
        _turn("t3", minute=90),
        _turn("t4", minute=5, conversation="c2"),
    ]
    followed = module.compute_follow_up(
        turns, since=SINCE, until=UNTIL, minutes=30
    )
    assert followed == {"t1"}

    records = _build(module, turns, [_run("t1"), _run("t2"), _run("t3"), _run("t4")])
    summary = module.population_summary(records, stratum=None)
    assert summary["population_total"] == 4
    assert summary["outcome_type"] == {"ANSWER": 4}
    assert summary["has_run"] == {"RUN": 4}


def test_missing_database_url_exits_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _module()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    output = tmp_path / "sample.jsonl"
    code = module.main(["--database-url", "", "--output", str(output)])
    assert code == 2
    assert not output.exists()
