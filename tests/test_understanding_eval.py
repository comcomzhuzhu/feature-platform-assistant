"""评测资产：LLM 理解分维度统计、存在断言门禁误杀率与新链路回放。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from datasets.scripts import check_agent_replay, eval_existence_gate, eval_understanding


def _value(value: str) -> SimpleNamespace:
    return SimpleNamespace(value=value)


def _understanding(
    task_intent: str = "feature_consultation",
    aspects: list[str] | None = None,
    *,
    feature_ref: str | None = "user_gender",
    resolved_query: str = "user_gender 的口径",
    needs_clarification: bool = False,
    out_of_scope: bool = False,
) -> SimpleNamespace:
    mentions = (
        [
            SimpleNamespace(
                text=feature_ref,
                resolved_name=feature_ref,
            )
        ]
        if feature_ref
        else []
    )
    return SimpleNamespace(
        task_intent=_value(task_intent),
        aspects=[_value(item) for item in (aspects or [])],
        feature_mentions=mentions,
        resolved_query=resolved_query,
        needs_clarification=needs_clarification,
        out_of_scope=out_of_scope,
    )


def test_a2_and_constructed_case_counts() -> None:
    cases = eval_understanding.load_cases(eval_understanding.DEFAULT_CASE_FILES)
    # A2 实际为 33 条总体金标 + 31 条回归 + 7 条负例 = 71；任务卡写作 70 为约数。
    assert sum(1 for case in cases if case["dataset"] == "A2") == 71
    assert sum(1 for case in cases if case["dataset"] == "A2_CONSTRUCTED") == 286


async def test_evaluate_reports_each_dimension_separately() -> None:
    cases = [
        {
            "id": "1",
            "dataset": "A2",
            "question": "q1",
            "history": [],
            "expected": {
                "task_intent": "feature_consultation",
                "aspects": ["definition"],
                "feature_ref": "user_gender",
                "needs_clarification": False,
                "out_of_scope": False,
            },
        },
        {
            "id": "2",
            "dataset": "A2_CONSTRUCTED",
            "question": "q2",
            "history": [],
            "expected": {
                "task_intent": "feature_consultation",
                "aspects": ["existence"],
                "feature_ref": "user_gender",
            },
        },
        {
            "id": "3",
            "dataset": "A2",
            "question": "q3",
            "history": [],
            "expected": {"task_intent": "smalltalk"},
        },
    ]
    outputs = {
        "q1": _understanding(aspects=["definition"]),
        "q2": _understanding(aspects=["lookup"], feature_ref=None),
        "q3": _understanding(task_intent="smalltalk", feature_ref=None),
    }

    async def understand(question: str, history):
        return outputs[question]

    report = await eval_understanding.evaluate(cases, understand)

    assert report["total"] == 3
    assert report["failed"] == 0
    assert report["task_intent"] == {"correct": 3, "total": 3, "accuracy": 1.0}
    assert report["aspects"]["tp"] == 1
    assert report["aspects"]["fn"] == 1
    assert report["aspects"]["fp"] == 1
    assert report["aspects"]["precision"] == 0.5
    assert report["aspects"]["recall"] == 0.5
    assert report["existence_high_risk"]["total"] == 1
    assert report["existence_high_risk"]["recalled"] == 0
    assert report["existence_high_risk"]["missed_ids"] == ["2"]
    assert report["feature_ref"]["total"] == 2
    assert report["feature_ref"]["matched"] == 1
    assert report["per_dataset"]["A2"]["total"] == 2
    assert report["per_dataset"]["A2_CONSTRUCTED"]["total"] == 1


async def test_failure_counts_in_rate_without_raising() -> None:
    cases = [
        {
            "id": "1",
            "dataset": "A2",
            "question": "q1",
            "history": [],
            "expected": {"task_intent": "smalltalk"},
        }
    ]

    async def broken(question: str, history):
        raise RuntimeError("gateway down")

    report = await eval_understanding.evaluate(cases, broken)
    assert report["failed"] == 1
    assert report["failure_rate"] == 1.0
    assert report["task_intent"]["accuracy"] is None


def test_existence_gate_has_zero_false_positives_on_gold() -> None:
    report = eval_existence_gate.evaluate(eval_existence_gate.load_key_points())
    assert report["total"] == 70
    assert report["flagged"] == 0
    assert report["false_positive_rate"] == 0.0


def test_existence_gate_flags_real_existence_assertion() -> None:
    report = eval_existence_gate.evaluate(
        [
            {
                "id": "x#0",
                "question_id": "x",
                "text": "user_gender 在权威特征目录中不存在。",
            }
        ]
    )
    assert report["flagged"] == 1
    assert report["false_positive_rate"] == 1.0


@pytest.mark.asyncio
async def test_new_chain_replay_passes_all_recorded_cases() -> None:
    cases = check_agent_replay.load_cases()
    report = await check_agent_replay.evaluate(cases)
    assert report["total"] == len(cases)
    # P2 批量回放基线：6 条手写 L3-* + 规格矩阵用例。
    assert report["total"] >= 60
    assert report["failed"] == 0, report
