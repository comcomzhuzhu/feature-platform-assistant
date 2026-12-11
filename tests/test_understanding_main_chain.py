"""主链路 LLM 理解：成功解析、重试规则与五类失败降级。"""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from ai_service.contracts.understanding import TaskIntent
from ai_service.understanding.service import (
    UNDERSTANDING_UNAVAILABLE,
    UnderstandingFailure,
    UnderstandingService,
)


def _success_content(**updates) -> str:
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
    payload.update(updates)
    return json.dumps(payload, ensure_ascii=False)


def _service(handler) -> tuple[UnderstandingService, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = UnderstandingService(
        base_url="http://model.invalid/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=1.0,
        max_tokens=128,
        client=client,
    )
    return service, client


def _ok(content: str) -> httpx.Response:
    return httpx.Response(
        200, json={"choices": [{"message": {"content": content}}]}
    )


async def test_success_parses_structured_understanding() -> None:
    service, client = _service(lambda _: _ok(_success_content()))
    try:
        result = await service.understand("user_gender 的口径是什么？")
    finally:
        await client.aclose()
    assert result.ok
    assert result.attempts == 1
    assert result.understanding is not None
    assert result.understanding.task_intent is TaskIntent.FEATURE_CONSULTATION
    assert result.understanding.provenance == "llm"


async def test_fenced_json_is_accepted() -> None:
    fenced = "```json\n" + _success_content() + "\n```"
    service, client = _service(lambda _: _ok(fenced))
    try:
        result = await service.understand("user_gender 的口径是什么？")
    finally:
        await client.aclose()
    assert result.ok


@pytest.mark.parametrize(
    ("handler", "failure", "attempts"),
    [
        (
            lambda _: (_ for _ in ()).throw(httpx.TimeoutException("timeout")),
            UnderstandingFailure.TIMEOUT,
            2,
        ),
        (lambda _: httpx.Response(500, json={}), UnderstandingFailure.HTTP_ERROR, 2),
        (
            lambda _: httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]}),
            UnderstandingFailure.INVALID_JSON,
            1,
        ),
        (
            lambda _: _ok(_success_content(task_intent="bad")),
            UnderstandingFailure.SCHEMA_INVALID,
            1,
        ),
        (
            lambda _: _ok(_success_content(resolved_query="user_gender 不存在")),
            UnderstandingFailure.FORBIDDEN_CONTENT,
            1,
        ),
        (lambda _: httpx.Response(429, json={}), UnderstandingFailure.HTTP_ERROR, 1),
    ],
)
async def test_failures_degrade_without_retry_or_raising(handler, failure, attempts) -> None:
    service, client = _service(handler)
    try:
        result = await service.understand("user_gender 的口径是什么？")
    finally:
        await client.aclose()
    assert not result.ok
    assert result.understanding is None
    assert result.failure is failure
    assert result.attempts == attempts
    assert result.error_code == UNDERSTANDING_UNAVAILABLE


@pytest.mark.parametrize("status_code", [400, 401, 402, 429])
async def test_http_error_log_includes_http_status(status_code, caplog) -> None:
    service, client = _service(lambda _: httpx.Response(status_code, json={}))
    with caplog.at_level(logging.WARNING, logger="ai_service.understanding.service"):
        try:
            result = await service.understand("user_gender 的口径是什么？")
        finally:
            await client.aclose()

    assert result.failure is UnderstandingFailure.HTTP_ERROR
    assert result.attempts == 1
    assert f"http_status={status_code}" in caplog.text


async def test_server_error_log_includes_http_status(caplog) -> None:
    service, client = _service(lambda _: httpx.Response(503, json={}))
    with caplog.at_level(logging.WARNING, logger="ai_service.understanding.service"):
        try:
            result = await service.understand("user_gender 的口径是什么？")
        finally:
            await client.aclose()

    assert result.failure is UnderstandingFailure.HTTP_ERROR
    assert result.attempts == 2
    assert "http_status=503" in caplog.text
