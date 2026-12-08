"""Session 侧指标导出：Prometheus text exposition 渲染与 ``/metrics`` 鉴权。"""

import pytest
from httpx import AsyncClient

from feature_assistant.common import metrics

_AUTH = {"Authorization": "Bearer test-internal-token"}


def test_render_prometheus_counter_and_summary() -> None:
    metrics.reset()
    metrics.incr("runs_succeeded", channel="web", outcome_type="ANSWER")
    metrics.incr("runs_succeeded", channel="web", outcome_type="ANSWER")
    metrics.observe("generate_seconds", 1.5, channel="web")
    metrics.observe("generate_seconds", 0.5, channel="web")

    text = metrics.render_prometheus()

    assert "# TYPE runs_succeeded_total counter" in text
    assert 'runs_succeeded_total{channel="web",outcome_type="ANSWER"} 2' in text
    assert "# TYPE generate_seconds summary" in text
    assert 'generate_seconds_count{channel="web"} 2' in text
    assert 'generate_seconds_sum{channel="web"} 2.000000' in text
    assert text.endswith("\n")


def test_run_failure_and_retry_have_only_bounded_channel_label() -> None:
    metrics.reset()
    metrics.incr("runs_failed", channel="feishu_group")
    metrics.incr("runs_retried", channel="feishu_p2p")
    metrics.observe("queue_seconds", 0.25, channel="web")

    text = metrics.render_prometheus()

    assert 'runs_failed_total{channel="feishu"} 1' in text
    assert 'runs_retried_total{channel="feishu"} 1' in text
    assert 'queue_seconds_count{channel="web"} 1' in text
    assert "outcome_type=" not in text
    assert "run_id=" not in text
    assert "chat_id=" not in text


def test_render_prometheus_escapes_label_values() -> None:
    metrics.reset()
    metrics.incr("model_calls", model='a"b\\c')

    text = metrics.render_prometheus()

    assert 'model_calls_total{model="a\\"b\\\\c"} 1' in text


def test_render_prometheus_empty_without_samples() -> None:
    metrics.reset()

    assert metrics.render_prometheus() == ""


def test_invalid_metric_name_is_rejected() -> None:
    metrics.reset()

    with pytest.raises(ValueError):
        metrics.incr("runs-succeeded", channel="web")


async def test_prometheus_endpoint_requires_internal_token(client: AsyncClient) -> None:
    metrics.reset()

    assert (await client.get("/metrics")).status_code == 401

    response = await client.get("/metrics", headers=_AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")

    metrics.incr("events_received", channel="feishu")
    body = (await client.get("/metrics", headers=_AUTH)).text
    assert 'events_received_total{channel="feishu"} 1' in body
