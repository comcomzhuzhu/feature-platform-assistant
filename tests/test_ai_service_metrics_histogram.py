"""AI-Service histogram：bucket 导出、P95 上界与有界维度回归。"""

import pytest

from ai_service import metrics


def test_histogram_export_includes_buckets_count_and_sum() -> None:
    metrics.reset()
    for value in (0.1, 0.2, 0.6, 1.2, 2.5):
        metrics.observe("model_call_seconds", value, model="m", result="ok")

    text = metrics.render_prometheus()
    labels = 'model="m",result="ok"'
    assert "# TYPE model_call_seconds histogram" in text
    assert f'model_call_seconds_bucket{{le="1",{labels}}} 3' in text
    assert f'model_call_seconds_bucket{{le="2",{labels}}} 4' in text
    assert f'model_call_seconds_bucket{{le="3",{labels}}} 5' in text
    assert f'model_call_seconds_bucket{{le="+Inf",{labels}}} 5' in text
    assert f"model_call_seconds_count{{{labels}}} 5" in text
    assert f"model_call_seconds_sum{{{labels}}} 4.600000" in text


def test_histogram_p95_returns_bucket_upper_bound() -> None:
    metrics.reset()
    for value in (0.1, 0.2, 0.6, 1.2, 2.5):
        metrics.observe("model_call_seconds", value, model="m", result="ok")

    assert metrics.histogram_p95("model_call_seconds", model="m", result="ok") == 3.0
    assert metrics.histogram_p95("model_call_seconds", model="missing") is None
    assert metrics.histogram_p95("unknown_metric") is None


def test_non_histogram_metric_stays_summary() -> None:
    metrics.reset()
    metrics.observe("generate_seconds", 0.5, model="m", result="ok")

    text = metrics.render_prometheus()
    assert "# TYPE generate_seconds summary" in text
    assert "generate_seconds_count" in text
    assert "generate_seconds_bucket" not in text


def test_understanding_histogram_and_unknown_dimension_guard() -> None:
    metrics.reset()
    metrics.observe("understanding_routing_llm_seconds", 0.4, result="ok")

    text = metrics.render_prometheus()
    assert "# TYPE understanding_routing_llm_seconds histogram" in text
    assert 'le="0.5"' in text
    assert (
        metrics.histogram_p95("understanding_routing_llm_seconds", result="ok") == 0.5
    )

    with pytest.raises(ValueError):
        metrics.observe("understanding_routing_llm_seconds", 0.4, run_id="run_1")
