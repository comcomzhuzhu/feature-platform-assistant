"""run_eval_suite 新链路取数：引用证据反推 Recall@5 的单元测试。"""

from __future__ import annotations

from datasets.scripts.run_eval_suite import _recall_hit, _retrieved_evidence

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
