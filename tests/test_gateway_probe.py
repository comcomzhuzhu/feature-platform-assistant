"""模型网关 tool calling 探针的离线协议与脱敏测试。"""

from __future__ import annotations

import json

import httpx

from ai_service.gateway_probe import GatewayProbe, offline_report


def _probe(handler) -> GatewayProbe:
    return GatewayProbe(
        base_url="http://gateway.invalid/v1",
        api_key="probe-secret-that-must-not-leak",
        model="probe-model",
        transport=httpx.MockTransport(handler),
    )


async def test_probe_passes_two_round_tool_call_and_redacts_request_data() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer probe-secret-that-must-not-leak"
        payload = json.loads(request.content)
        seen.append(payload)
        if any(item.get("role") == "tool" for item in payload["messages"]):
            message = {"role": "assistant", "content": "查询完成。"}
        else:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "lookup_feature",
                            "arguments": '{"feature_ref":"user_gender"}',
                        },
                    }
                ],
            }
        return httpx.Response(200, json={"choices": [{"message": message}]})

    report = await _probe(handler).run()

    assert report["overall"] == "passed"
    assert [item["status"] for item in report["checks"]] == ["passed", "passed"]
    assert len(seen) == 2
    assert seen[1]["messages"][-1]["role"] == "tool"
    serialized = json.dumps(report, ensure_ascii=False)
    assert "probe-secret" not in serialized
    assert "user_gender" not in serialized
    assert "查询完成" not in serialized


async def test_probe_marks_http_success_without_tool_calls_unsupported() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "不支持"}}]},
        )

    report = await _probe(handler).run()

    assert report["overall"] == "unsupported"
    assert report["checks"][-1]["detail"] == "HTTP 成功但未返回 tool_calls"


async def test_probe_marks_http_error_failed_without_response_body() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "secret upstream detail"}})

    report = await _probe(handler).run()

    assert report["overall"] == "failed"
    assert report["checks"][0]["http_status"] == 429
    assert report["checks"][0]["detail"] == "rate_limited"
    assert "secret upstream" not in json.dumps(report)


def test_offline_self_check_is_deterministic_pass() -> None:
    report = offline_report()
    assert report["mode"] == "offline_self_check"
    assert report["overall"] == "passed"
    assert report["model"] == "offline-mock"
