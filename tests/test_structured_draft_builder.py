"""结构化模型客户端：请求约束、严格解析、错误码与密钥不泄露。"""

import json
import logging
from datetime import timedelta

import httpx
import pytest

from ai_service.contracts.agent import (
    AgentRequest,
    Evidence,
    EvidenceKind,
    HistoryMessage,
    PrincipalContext,
)
from ai_service.runtime.intent import RuleBasedIntentClassifier
from ai_service.runtime.model_builder import (
    DraftBuildError,
    OpenAICompatibleStructuredDraftBuilder,
)
from ai_service.settings import AIServiceSettings
from ai_service.telemetry import TraceContext, set_trace_context, reset_trace_context
from feature_assistant.common.utils import utcnow

NOW = utcnow()
SECRET = "test-model-secret"


def _request() -> AgentRequest:
    return AgentRequest(
        request_id="run_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        conversation_id="conv_1",
        question="user_gender 的定义？",
        history=[HistoryMessage(role="user", content="上一轮问题")],
        inputs=["合并消息一", "合并消息二"],
        principal=PrincipalContext(principal_id="u1", principal_type="user"),
        # 必须按调用时刻取时间：模块级 NOW 在全量回归里会早于执行时刻，
        # 30 秒后 deadline 过期，模型调用直接降级为 MODEL_DEADLINE_EXCEEDED。
        deadline_at=utcnow() + timedelta(seconds=30),
        cancellation_ref="run:run_1",
    )


def _evidence(evidence_id: str = "ev1") -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=EvidenceKind.RAG_CHUNK,
        source_id="doc_1",
        source_version="v1",
        title="口径文档",
        snippet="user_gender 表示用户性别。",
        observed_at=NOW,
        trust="trusted",
    )


def _completion(content: str | dict, **extra) -> dict:
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    return {
        "model": "test-model-from-response",
        "choices": [{"message": {"role": "assistant", "content": content}}],
        **extra,
    }


def _builder(handler, **kwargs) -> OpenAICompatibleStructuredDraftBuilder:
    return OpenAICompatibleStructuredDraftBuilder(
        base_url="http://model.test/v1/",
        api_key=SECRET,
        model_name="test-model",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


async def test_valid_fenced_json_and_request_contract() -> None:
    seen: list[httpx.Request] = []
    draft = {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "DEFINITION",
                "text": "user_gender 表示用户性别。",
                "evidence_ids": ["ev1"],
            }
        ],
        "closing": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_completion(f"```json\n{json.dumps(draft)}\n```"))

    result = await _builder(handler, json_mode_enabled=True).build(
        request=_request(),
        intent=RuleBasedIntentClassifier().classify(_request().question),
        evidence=[_evidence()],
    )
    assert result is not None
    assert result.claims[0].claim_id == "c1"
    assert result.claims[0].evidence_ids == ["ev1"]

    assert len(seen) == 1
    request = seen[0]
    assert request.url == "http://model.test/v1/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {SECRET}"
    body = json.loads(request.content)
    assert body["model"] == "test-model"
    assert body["temperature"] == 0
    assert body["response_format"] == {"type": "json_object"}
    prompt = json.loads(body["messages"][1]["content"])
    assert prompt["request"]["question"] == "user_gender 的定义？"
    assert prompt["request"]["history"][0]["content"] == "上一轮问题"
    assert prompt["request"]["inputs"] == ["合并消息一", "合并消息二"]
    assert prompt["intent"]["task_intent"] == "feature_consultation"
    assert prompt["evidence"][0]["evidence_id"] == "ev1"
    assert "不得" in body["messages"][0]["content"]
    assert "EXISTENCE" not in body["messages"][0]["content"]
    assert "不要判断特征是否存在" in body["messages"][0]["content"]


@pytest.mark.parametrize(
    "content",
    [
        "not-json",
        "{}",
        '{"claims":[],"closing":null}',
        '{"claims":[{"claim_id":"c1","kind":"DEFINITION","text":"x","evidence_ids":["ev1"]},'
        '{"claim_id":"c1","kind":"UNIT","text":"y","evidence_ids":["ev1"]}],"closing":null}',
        '{"claims":[{"claim_id":"c1","kind":"NOT_A_KIND","text":"x","evidence_ids":["ev1"]}],'
        '"closing":null}',
        '{"claims":[{"claim_id":"c1","kind":"EXISTENCE","text":"x","evidence_ids":["ev1"]}],'
        '"closing":null}',
        '{"claims":[{"claim_id":"c1","kind":"DEFINITION","text":"x","evidence_ids":[]}],'
        '"closing":null}',
        '{"claims":[{"claim_id":"c1","kind":"DEFINITION","text":"x","evidence_ids":[""]}],'
        '"closing":null}',
        '{"claims":[{"claim_id":"c1","kind":"DEFINITION","text":"x","evidence_ids":[1]}],'
        '"closing":null}',
        '{"claims":[{"claim_id":"c1","kind":"DEFINITION","text":"x","evidence_ids":["ev1"]}],'
        '"closing":"free text"}',
        '{"claims":[{"claim_id":"c1","kind":"DEFINITION","text":"x","evidence_ids":["ev1"]}],'
        '"closing":null,"url":"https://evil.test"}',
    ],
)
async def test_invalid_output_raises_stable_error(content: str) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion(content))

    with pytest.raises(DraftBuildError) as caught:
        await _builder(handler).build(
            request=_request(),
            intent=RuleBasedIntentClassifier().classify("定义"),
            evidence=[_evidence()],
        )
    assert caught.value.code == "MODEL_INVALID_OUTPUT"
    assert caught.value.retryable is False


async def test_invalid_output_logs_safe_reason(caplog) -> None:
    """解析失败只记录异常类型，不记录模型正文或校验输入值。"""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("not-json"))

    with caplog.at_level(logging.WARNING, logger="ai_service.runtime.model_builder"):
        with pytest.raises(DraftBuildError):
            await _builder(handler).build(
                request=_request(),
                intent=RuleBasedIntentClassifier().classify("定义"),
                evidence=[_evidence()],
            )
    reasons = [
        record.getMessage()
        for record in caplog.records
        if "draft_parse_failed" in record.getMessage()
    ]
    assert reasons and "JSONDecodeError" in reasons[0]
    assert "not-json" not in reasons[0]


@pytest.mark.parametrize(
    "content",
    [
        # 重复对象（生产 G009 的 Extra data 形态）
        '{"claims":[{"claim_id":"c1","kind":"DEFINITION","text":"x","evidence_ids":["ev1"]}],'
        '"closing":null}{"claims":[]}',
        # 完整对象后追加自然语言说明
        '{"claims":[{"claim_id":"c1","kind":"DEFINITION","text":"x","evidence_ids":["ev1"]}],'
        '"closing":null}\n以上是结构化结果。',
    ],
)
async def test_trailing_data_after_json_object_is_ignored(content: str) -> None:
    """只保留首个完整对象；尾部多余内容不得导致整轮降级。"""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion(content))

    result = await _builder(handler, routing_fixes_enabled=True).build(
        request=_request(),
        intent=RuleBasedIntentClassifier().classify("定义"),
        evidence=[_evidence()],
    )
    assert result is not None
    assert result.claims[0].claim_id == "c1"


async def test_trailing_data_rejected_when_routing_fixes_disabled() -> None:
    """OFF 路径保持改动前的严格 json.loads：Extra data 仍按无效输出拒绝。"""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_completion(
                '{"claims":[{"claim_id":"c1","kind":"DEFINITION","text":"x",'
                '"evidence_ids":["ev1"]}],"closing":null}{"claims":[]}'
            ),
        )

    with pytest.raises(DraftBuildError) as caught:
        await _builder(handler).build(
            request=_request(),
            intent=RuleBasedIntentClassifier().classify("定义"),
            evidence=[_evidence()],
        )
    assert caught.value.code == "MODEL_INVALID_OUTPUT"


async def test_version_claim_not_normalized_when_routing_fixes_disabled() -> None:
    """OFF 路径不得改写 VERSION claim 文本。"""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_completion(
                {
                    "claims": [
                        {
                            "claim_id": "c1",
                            "kind": "VERSION",
                            "text": "资料版本为 v1，当前有效",
                            "evidence_ids": ["ev1"],
                        }
                    ],
                    "closing": None,
                }
            ),
        )

    draft = await _builder(handler).build(
        request=_request(),
        intent=RuleBasedIntentClassifier().classify("定义"),
        evidence=[_evidence()],
    )
    assert draft is not None
    assert draft.claims[0].text == "资料版本为 v1，当前有效"


async def test_prompt_rules_follow_routing_switch() -> None:
    """OFF 用改动前 prompt；ON 才追加数据类型与版本收紧规则。"""

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=_completion(
                {
                    "claims": [
                        {
                            "claim_id": "c1",
                            "kind": "DEFINITION",
                            "text": "x",
                            "evidence_ids": ["ev1"],
                        }
                    ],
                    "closing": None,
                }
            ),
        )

    async def prompt_for(enabled: bool) -> str:
        seen.clear()
        await _builder(handler, routing_fixes_enabled=enabled).build(
            request=_request(),
            intent=RuleBasedIntentClassifier().classify("定义"),
            evidence=[_evidence()],
        )
        return json.loads(seen[0].content)["messages"][0]["content"]

    off_prompt = await prompt_for(False)
    assert "数据类型为 X" not in off_prompt
    assert "不得添加当前/最新/有效/更新等词" not in off_prompt
    assert "不得推断当前线上版本" in off_prompt

    on_prompt = await prompt_for(True)
    assert "数据类型为 X" in on_prompt
    assert "不得添加当前/最新/有效/更新等词" in on_prompt


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        (
            {"prompt_tokens": 11, "completion_tokens": 7},
            (11, 7),
        ),
        (
            {"input_tokens": 13, "output_tokens": 5},
            (13, 5),
        ),
        (
            {"prompt_tokens": "bad", "completion_tokens": True},
            (None, None),
        ),
        ({}, (None, None)),
    ],
)
async def test_model_usage_is_optional_and_not_fabricated(usage, expected) -> None:
    draft = {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "DEFINITION",
                "text": "user_gender 表示用户性别。",
                "evidence_ids": ["ev1"],
            }
        ],
        "closing": None,
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion(draft, usage=usage))

    _, metadata = await _builder(handler).build_with_metadata(
        request=_request(),
        intent=RuleBasedIntentClassifier().classify("定义"),
        evidence=[_evidence()],
    )
    assert (metadata.input_tokens, metadata.output_tokens) == expected
    assert metadata.model == "test-model-from-response"
    assert metadata.prompt_version == "structured-claims-v1"


async def test_model_request_propagates_trace_headers_without_secret_in_events() -> None:
    seen: list[httpx.Request] = []
    draft = {
        "claims": [
            {
                "claim_id": "c1",
                "kind": "DEFINITION",
                "text": "user_gender 表示用户性别。",
                "evidence_ids": ["ev1"],
            }
        ],
        "closing": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_completion(draft))

    token = set_trace_context(
        TraceContext(trace_id="trace_t", run_id="run_r", turn_id="turn_t", attempt_no=2)
    )
    try:
        await _builder(handler).build(
            request=_request(),
            intent=RuleBasedIntentClassifier().classify("定义"),
            evidence=[_evidence()],
        )
    finally:
        reset_trace_context(token)

    assert seen[0].headers["X-Trace-ID"] == "trace_t"
    assert seen[0].headers["X-Run-ID"] == "run_r"
    assert seen[0].headers["X-Turn-ID"] == "turn_t"
    assert seen[0].headers["X-Attempt-No"] == "2"
    assert seen[0].headers["Authorization"] == f"Bearer {SECRET}"


async def test_unknown_evidence_id_is_left_for_verifier_repair() -> None:
    content = json.dumps(
        {
            "claims": [
                {
                    "claim_id": "c1",
                    "kind": "DEFINITION",
                    "text": "伪造引用",
                    "evidence_ids": ["not-in-input"],
                }
            ],
            "closing": None,
        }
    )

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion(content))

    draft = await _builder(handler).build(
        request=_request(),
        intent=RuleBasedIntentClassifier().classify("定义"),
        evidence=[_evidence()],
    )
    assert draft is not None
    assert draft.claims[0].evidence_ids == ["not-in-input"]


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "MODEL_DENIED", False),
        (403, "MODEL_DENIED", False),
        (400, "MODEL_INVALID_REQUEST", False),
        (429, "MODEL_UPSTREAM_UNAVAILABLE", True),
        (500, "MODEL_UPSTREAM_UNAVAILABLE", True),
        (503, "MODEL_UPSTREAM_UNAVAILABLE", True),
    ],
)
async def test_model_http_errors(status: int, code: str, retryable: bool) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="sensitive upstream body")

    with pytest.raises(DraftBuildError) as caught:
        await _builder(handler).build(
            request=_request(),
            intent=RuleBasedIntentClassifier().classify("定义"),
            evidence=[_evidence()],
        )
    assert caught.value.code == code
    assert caught.value.retryable is retryable
    assert "sensitive upstream body" not in str(caught.value)


async def test_timeout_and_response_too_large() -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(DraftBuildError) as caught:
        await _builder(timeout_handler).build(
            request=_request(),
            intent=RuleBasedIntentClassifier().classify("定义"),
            evidence=[_evidence()],
        )
    assert caught.value.code == "MODEL_TIMEOUT"
    assert caught.value.retryable is True

    def large_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("x" * 1000))

    with pytest.raises(DraftBuildError) as caught:
        await _builder(large_handler, max_response_bytes=128).build(
            request=_request(),
            intent=RuleBasedIntentClassifier().classify("定义"),
            evidence=[_evidence()],
        )
    assert caught.value.code == "MODEL_RESPONSE_TOO_LARGE"
    assert caught.value.retryable is False


async def test_model_timeout_is_clamped_to_request_deadline() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        draft = {
            "claims": [
                {"claim_id": "c1", "kind": "DEFINITION", "text": "x", "evidence_ids": ["ev1"]}
            ],
            "closing": None,
        }
        return httpx.Response(200, json=_completion(draft))

    request = _request()
    request = request.model_copy(update={"deadline_at": utcnow() + timedelta(seconds=3)})
    await _builder(handler, timeout_seconds=15).build(
        request=request,
        intent=RuleBasedIntentClassifier().classify("定义"),
        evidence=[_evidence()],
    )
    assert seen[0].extensions["timeout"]["read"] < 3

    expired = request.model_copy(update={"deadline_at": utcnow() - timedelta(seconds=1)})
    with pytest.raises(DraftBuildError, match="MODEL_DEADLINE_EXCEEDED"):
        await _builder(handler).build(
            request=expired,
            intent=RuleBasedIntentClassifier().classify("定义"),
            evidence=[_evidence()],
        )


async def test_api_key_not_in_exception_or_logs(caplog) -> None:
    caplog.set_level(logging.DEBUG)

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text=f"upstream rejects {SECRET}")

    with pytest.raises(DraftBuildError) as caught:
        await _builder(handler).build(
            request=_request(),
            intent=RuleBasedIntentClassifier().classify("定义"),
            evidence=[_evidence()],
        )
    assert SECRET not in str(caught.value)
    assert SECRET not in caplog.text


def test_openai_provider_requires_api_key_and_accepts_real_configuration() -> None:
    with pytest.raises(ValueError, match="MODEL_API_KEY"):
        OpenAICompatibleStructuredDraftBuilder.from_settings(
            AIServiceSettings(model_api_key="")
        )
    builder = OpenAICompatibleStructuredDraftBuilder.from_settings(
        AIServiceSettings(model_api_key=SECRET)
    )
    assert builder is not None
    assert builder._routing_fixes_enabled is False
    enabled = OpenAICompatibleStructuredDraftBuilder.from_settings(
        AIServiceSettings(
            model_api_key=SECRET, agent_understand_routing_enabled=True
        )
    )
    assert enabled._routing_fixes_enabled is True
