"""R2 理解层：成功 / 超时 / 非法 JSON / 禁止项四类路径与降级语义。"""

from __future__ import annotations

import json

import httpx
import pytest

from ai_service.contracts.request import HistoryMessage
from ai_service.contracts.understanding import Aspect, MentionSource, TaskIntent
from ai_service.settings import AIServiceSettings
from ai_service.understanding import (
    MAX_HISTORY_MESSAGES,
    PROMPT_VERSION,
    UNDERSTANDING_UNAVAILABLE,
    UnderstandingFailure,
    UnderstandingService,
    build_messages,
)


def _content(**overrides) -> str:
    payload = {
        "task_intent": "feature_consultation",
        "aspects": ["definition"],
        "feature_mentions": [
            {"text": "user_gender", "resolved_name": "user_gender", "source": "current"}
        ],
        "resolved_query": "user_gender 的口径是什么？",
        "sop_scenario": None,
        "multi_intent": False,
        "out_of_scope": False,
        "needs_clarification": False,
        "clarification_reason": None,
        "confidence": 0.9,
        "provenance": "llm",
    }
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False)


def _success_response(**overrides) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": _content(**overrides)}}],
            "usage": {"prompt_tokens": 21, "completion_tokens": 8},
        },
    )


def _service(
    handler,
    *,
    max_attempts: int = 2,
) -> tuple[UnderstandingService, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = UnderstandingService(
        base_url="http://model.invalid/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=1.0,
        max_tokens=128,
        client=client,
        max_attempts=max_attempts,
    )
    return service, client


async def test_success_returns_full_understanding_and_usage() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _success_response()

    service, client = _service(handler)
    try:
        result = await service.understand(
            "user_gender 的口径是什么？",
            run_id="run_1",
            turn_id="turn_1",
        )
    finally:
        await client.aclose()

    assert result.ok
    assert result.error_code is None
    assert result.attempts == 1
    assert result.prompt_tokens == 21
    assert result.completion_tokens == 8
    assert result.prompt_version == PROMPT_VERSION
    understanding = result.understanding
    assert understanding is not None
    assert understanding.task_intent is TaskIntent.FEATURE_CONSULTATION
    assert understanding.aspects == [Aspect.DEFINITION]
    assert understanding.feature_mentions[0].source is MentionSource.CURRENT
    assert understanding.resolved_query == "user_gender 的口径是什么？"
    assert understanding.provenance == "llm"

    payload = json.loads(requests[0].content)
    assert payload["model"] == "test-model"
    assert payload["temperature"] == 0
    assert payload["max_tokens"] == 128
    assert "response_format" not in payload
    assert len(payload["messages"]) == 2
    assert requests[0].headers["Authorization"] == "Bearer test-key"


async def test_timeout_retries_once_then_degrades() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.TimeoutException("timeout")

    service, client = _service(handler)
    try:
        result = await service.understand("user_gender 是什么？")
    finally:
        await client.aclose()

    assert calls == 2
    assert not result.ok
    assert result.understanding is None
    assert result.attempts == 2
    assert result.failure is UnderstandingFailure.TIMEOUT
    assert result.error_code == UNDERSTANDING_UNAVAILABLE


async def test_http_500_retries_once_then_succeeds() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(500, json={})
        return _success_response()

    service, client = _service(handler)
    try:
        result = await service.understand("user_gender 是什么？")
    finally:
        await client.aclose()

    assert calls == 2
    assert result.ok
    assert result.attempts == 2
    assert result.failure is None


async def test_http_4xx_does_not_retry() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"error": "unauthorized"})

    service, client = _service(handler)
    try:
        result = await service.understand("user_gender 是什么？")
    finally:
        await client.aclose()

    assert calls == 1
    assert not result.ok
    assert result.attempts == 1
    assert result.failure is UnderstandingFailure.HTTP_ERROR
    assert result.error_code == UNDERSTANDING_UNAVAILABLE


async def test_invalid_json_does_not_retry_and_degrades() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "not json"}}]}
        )

    service, client = _service(handler)
    try:
        result = await service.understand("user_gender 是什么？")
    finally:
        await client.aclose()

    assert calls == 1
    assert not result.ok
    assert result.attempts == 1
    assert result.failure is UnderstandingFailure.INVALID_JSON
    assert result.error_code == UNDERSTANDING_UNAVAILABLE


async def test_json_mode_sends_response_format_when_enabled() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _success_response()

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = UnderstandingService(
        base_url="http://model.invalid/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=1.0,
        max_tokens=128,
        json_mode=True,
        client=client,
    )
    try:
        result = await service.understand("user_gender 的口径是什么？")
    finally:
        await client.aclose()

    assert result.ok
    assert json.loads(captured[0].content)["response_format"] == {
        "type": "json_object"
    }


async def test_fenced_json_with_prose_still_parses() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "```json\n" + _content() + "\n```\n以上。"}}
                ]
            },
        )

    service, client = _service(handler)
    try:
        result = await service.understand("user_gender 的口径是什么？")
    finally:
        await client.aclose()

    assert result.ok
    assert result.attempts == 1
    assert result.understanding is not None


async def test_malformed_envelope_degrades_without_retry() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": []})

    service, client = _service(handler)
    try:
        result = await service.understand("user_gender 是什么？")
    finally:
        await client.aclose()

    assert calls == 1
    assert result.failure is UnderstandingFailure.INVALID_JSON


async def test_schema_invalid_does_not_retry() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _success_response(aspects=["unknown_aspect"])

    service, client = _service(handler)
    try:
        result = await service.understand("user_gender 是什么？")
    finally:
        await client.aclose()

    assert calls == 1
    assert not result.ok
    assert result.attempts == 1
    assert result.failure is UnderstandingFailure.SCHEMA_INVALID


@pytest.mark.parametrize(
    "forbidden",
    [
        "https://example.com/feature",
        "select * from feature_table",
        "query_feature 可以查",
        "knowledge_answer 流程",
        "permission:feature.read",
        "该特征不存在",
    ],
)
async def test_forbidden_content_does_not_retry(forbidden: str) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _success_response(resolved_query=forbidden)

    service, client = _service(handler)
    try:
        result = await service.understand("user_gender 是什么？")
    finally:
        await client.aclose()

    assert calls == 1
    assert not result.ok
    assert result.attempts == 1
    assert result.failure is UnderstandingFailure.FORBIDDEN_CONTENT


async def test_empty_resolved_query_is_allowed() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return _success_response(resolved_query="")

    service, client = _service(handler)
    try:
        result = await service.understand("这个特征怎么接入？")
    finally:
        await client.aclose()

    assert result.ok
    assert result.understanding is not None
    assert result.understanding.resolved_query == ""


async def test_unexpected_error_degrades_without_raising() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise RuntimeError("boom")

    service, client = _service(handler)
    try:
        result = await service.understand("user_gender 是什么？")
    finally:
        await client.aclose()

    assert not result.ok
    assert result.failure is UnderstandingFailure.HTTP_ERROR
    assert result.error_code == UNDERSTANDING_UNAVAILABLE


def test_build_messages_limits_history_and_marks_coreference_only() -> None:
    contents = [f"历史消息{index}号" for index in range(10)]
    history = [
        HistoryMessage(role="user" if index % 2 == 0 else "assistant", content=content)
        for index, content in enumerate(contents)
    ]
    messages = build_messages("它是什么？", history)
    user = messages[1]["content"]

    assert "历史（仅用于指代消解，不要作为检索词）" in user
    assert "当前问题：它是什么？" in user
    for content in contents[-MAX_HISTORY_MESSAGES:]:
        assert content in user
    for content in contents[: -MAX_HISTORY_MESSAGES]:
        assert content not in user


def test_build_messages_truncates_long_history_content() -> None:
    history = [HistoryMessage(role="user", content="x" * 1200)]
    user = build_messages("问题", history)[1]["content"]
    assert "x" * 1000 + "…" in user
    assert "x" * 1001 not in user


async def test_from_settings_uses_independent_timeout_and_token_budget() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _success_response()

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = AIServiceSettings(
        model_base_url="http://model.invalid/v1",
        model_api_key="test-key",
        model_name="test-model",
        agent_understand_timeout_seconds=1.5,
        agent_understand_max_tokens=256,
    )
    service = UnderstandingService.from_settings(settings, client=client)
    try:
        result = await service.understand("user_gender 是什么？")
    finally:
        await client.aclose()

    assert result.ok
    assert service.timeout_seconds == 1.5
    assert service.max_tokens == 256
    assert json.loads(requests[0].content)["max_tokens"] == 256


def test_constructor_validates_bounds() -> None:
    with pytest.raises(ValueError):
        UnderstandingService(
            base_url="file:///tmp/model",
            api_key="k",
            model="m",
            timeout_seconds=1.0,
            max_tokens=128,
        )
    with pytest.raises(ValueError):
        UnderstandingService(
            base_url="http://model.invalid/v1",
            api_key="",
            model="m",
            timeout_seconds=1.0,
            max_tokens=128,
        )
    with pytest.raises(ValueError):
        UnderstandingService(
            base_url="http://model.invalid/v1",
            api_key="k",
            model="m",
            timeout_seconds=0,
            max_tokens=128,
        )
    with pytest.raises(ValueError):
        UnderstandingService(
            base_url="http://model.invalid/v1",
            api_key="k",
            model="m",
            timeout_seconds=1.0,
            max_tokens=0,
        )
    with pytest.raises(ValueError):
        UnderstandingService(
            base_url="http://model.invalid/v1",
            api_key="k",
            model="m",
            timeout_seconds=1.0,
            max_tokens=128,
            max_attempts=0,
        )
