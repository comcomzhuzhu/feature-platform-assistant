"""B1 ConversationUnderstanding 契约：枚举、边界、禁止内容与请求不可变。"""

from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

from ai_service.runtime.understanding import ConversationUnderstanding
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas.agent_runtime import (
    AgentRequest,
    PrincipalContext,
    RequestScope,
)


def _payload(**updates):
    base = {
        "task_intent": "feature_consultation",
        "aspects": ["definition"],
        "feature_mentions": [
            {
                "text": "user_gender",
                "resolved_name": "user_gender",
                "source": "current",
            }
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
    base.update(updates)
    return base


def test_valid_understanding_parses() -> None:
    parsed = ConversationUnderstanding.model_validate(_payload())
    assert parsed.task_intent.value == "feature_consultation"
    assert parsed.aspects[0].value == "definition"
    assert parsed.feature_mentions[0].resolved_name == "user_gender"
    assert parsed.provenance == "llm"


@pytest.mark.parametrize(
    "updates",
    [
        {"task_intent": "not_a_task"},
        {"aspects": ["not_an_aspect"]},
        {"confidence": 1.1},
        {"confidence": -0.1},
        {"feature_mentions": [{"text": "x", "source": "unknown"}]},
        {"resolved_query": "x" * 501},
        {"aspects": "definition"},
        {"unknown_field": 1},
    ],
)
def test_schema_rejects_invalid_values(updates) -> None:
    with pytest.raises(ValidationError):
        ConversationUnderstanding.model_validate(_payload(**updates))


@pytest.mark.parametrize(
    ("field", "value", "marker"),
    [
        ("resolved_query", "请调用 search_knowledge 查询", "TOOL"),
        ("resolved_query", "见 https://example.com/doc", "URL"),
        ("resolved_query", "SELECT * FROM features", "SQL"),
        ("resolved_query", "user_gender 不存在", "EXISTENCE"),
        ("resolved_query", "permission: knowledge:read", "PERMISSION"),
    ],
)
def test_forbidden_content_is_rejected(field: str, value: str, marker: str) -> None:
    with pytest.raises(ValidationError) as exc:
        ConversationUnderstanding.model_validate(_payload(**{field: value}))
    assert "FORBIDDEN_CONTENT" in str(exc.value)
    assert marker in str(exc.value)


def test_forbidden_content_in_mention_is_rejected() -> None:
    with pytest.raises(ValidationError) as exc:
        ConversationUnderstanding.model_validate(
            _payload(
                feature_mentions=[
                    {"text": "user_gender 已收录", "source": "current"}
                ]
            )
        )
    assert "FORBIDDEN_CONTENT" in str(exc.value)


def test_resolved_query_does_not_mutate_request_question() -> None:
    request = AgentRequest(
        request_id="run_shadow",
        trace_id="trace_shadow",
        turn_id="turn_shadow",
        run_id="run_shadow",
        attempt_no=1,
        conversation_id="conv_shadow",
        question="user_gender 的口径是什么？",
        principal=PrincipalContext(principal_id="u1", principal_type="user"),
        scope=RequestScope(),
        deadline_at=utcnow() + timedelta(seconds=30),
        cancellation_ref="run:shadow",
    )
    original = request.question
    ConversationUnderstanding.model_validate(
        _payload(resolved_query="user_gender 的定义是什么？")
    )
    assert request.question == original
    assert request.model_dump()["question"] == original
