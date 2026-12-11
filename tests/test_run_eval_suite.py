"""run_eval_suite 新链路取数：引用证据反推 Recall@5 的单元测试。"""

from __future__ import annotations

from datasets.scripts.run_eval_suite import (
    _has_gold,
    _recall_hit,
    _retrieved_evidence,
    _summarize,
)

GOLD = {
    "feature_ids": ["F_USER_CLICK"],
    "feature_names": ["user_click_cnt_1d"],
    "source_ids": ["TABLE:05_click_cnt_resource_summary.csv:user_click_cnt_1d"],
}


def test_recall_hit_matches_source_id_and_title() -> None:
    candidates = [
        {
            "source_id": "TABLE:05_click_cnt_resource_summary.csv:user_click_cnt_1d",
            "title": "用户近1天点击次数",
        }
    ]
    assert _recall_hit(candidates, GOLD) is True


def test_recall_hit_respects_top_five_and_returns_none_without_gold() -> None:
    filler = [{"source_id": f"doc:{index}", "title": "无关"} for index in range(5)]
    hit = [{"source_id": "TABLE:05:user_click_cnt_1d", "title": "命中"}]
    assert _recall_hit(filler + hit, GOLD) is False
    assert _recall_hit(hit, {}) is None
    assert _recall_hit([], GOLD) is None


def test_placeholder_gold_is_not_a_real_target() -> None:
    assert _has_gold({"feature_names": ["-"], "feature_ids": [], "source_ids": []}) is False
    assert _has_gold(GOLD) is True
    assert _recall_hit([{"source_id": "doc:1", "title": "x"}], {"feature_names": ["-"]}) is None


def test_retrieved_evidence_dedupes_and_ignores_missing_claims() -> None:
    diagnostics = {
        "runs": [
            {
                "claims": [
                    {
                        "evidence": [
                            {"source_id": "doc_1", "doc_version": "v1"},
                            {"source_id": "doc_1", "doc_version": "v1"},
                            {"source_id": "doc_2", "doc_version": "v2"},
                        ]
                    }
                ]
            }
        ]
    }
    evidence = _retrieved_evidence(diagnostics["runs"][0])

    assert [item["source_id"] for item in evidence] == ["doc_1", "doc_2"]


def test_summary_answered_counts_answer_only_and_splits_latency() -> None:
    records = [
        {
            "status": "SUCCEEDED",
            "outcome_type": "CLARIFY",
            "recall_at_5": None,
            "citation_legal": None,
            "citation_correct": None,
            "unsupported_structural": None,
            "latency_seconds": 31.0,
            "agent_latency_seconds": 1.0,
        },
        {
            "status": "SUCCEEDED",
            "outcome_type": "ANSWER",
            "recall_at_5": True,
            "citation_legal": True,
            "citation_correct": 1.0,
            "unsupported_structural": 0.0,
            "latency_seconds": 33.0,
            "agent_latency_seconds": 3.0,
        },
    ]
    summary = _summarize(records)

    assert summary["answered"] == 1
    assert summary["outcome_counts"] == {"CLARIFY": 1, "ANSWER": 1}
    assert summary["latency_samples"] == 2
    assert summary["agent_latency_samples"] == 2
    assert summary["agent_latency_p95"] == 3.0
