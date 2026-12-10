"""AI-Service 指标：histogram bucket 导出、summary 区分与有界维度回归。"""

import pytest

from ai_service.observability import metrics


def test_histogram_export_includes_buckets_count_and_sum() -> None:
    metrics.reset()
    for value in (0.01, 0.2, 0.6, 1.2, 2.5, 40.0):
        metrics.observe("agent_stage_seconds", value, stage="understanding", result="ok")

    text = metrics.render_prometheus()
    labels = 'result="ok",stage="understanding"'
    assert "# TYPE agent_stage_seconds histogram" in text
    assert (
        'agent_stage_seconds_bucket{le="1",result="ok",stage="understanding"} 3'
        in text
    )
    assert (
        'agent_stage_seconds_bucket{le="+Inf",result="ok",stage="understanding"} 6'
        in text
    )
    assert f"agent_stage_seconds_count{{{labels}}} 6" in text
    assert f"agent_stage_seconds_sum{{{labels}}} 44.510000" in text


def test_non_histogram_metric_stays_summary() -> None:
    metrics.reset()
    metrics.observe("agent_render_citations", 2, result="ok")

    text = metrics.render_prometheus()
    assert "# TYPE agent_render_citations summary" in text
    assert "agent_render_citations_count" in text
    assert "agent_render_citations_bucket" not in text


def test_unknown_dimension_is_rejected() -> None:
    metrics.reset()
    with pytest.raises(ValueError):
        metrics.observe("agent_stage_seconds", 0.4, run_id="run_1")
