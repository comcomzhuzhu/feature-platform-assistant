"""R5a 生成层：成功 / 非法 JSON / schema 失败 / repair 后失败。"""

import json
from datetime import datetime

import httpx
import pytest

from ai_service.contracts.evidence import (
    Evidence,
    EvidenceKind,
    SourceType,
    Trust,
    Visibility,
)
from ai_service.contracts.plan import (
    CatalogStep,
    CatalogStepInput,
    ClarificationQuestion,
    ExecutionPlan,
    PlanTemplate,
    RagStep,
    RagStepInput,
    RiskTier,
)
from ai_service.contracts.request import PrincipalContext, Request
from ai_service.contracts.understanding import Aspect
from ai_service.execution import (
    ClaimGenerator,
    ExecutionResult,
    GenerationFailure,
    SkipReason,
)
from ai_service.tools import ToolStatus
from ai_service.tools.base import CoverageState
from ai_service.settings import AIServiceSettings


def _claim(
    *,
    claim_id: str = "c1",
    kind: str = "definition",
    text: str = "user_gender 表示用户性别。",
    evidence_ids: list[str] | None = None,
) -> dict:
    return {
        "claim_id": claim_id,
        "kind": kind,
        "text": text,
        "evidence_ids": ["ev_rag_1"] if evidence_ids is None else evidence_ids,
    }


def _draft_content(claims: list[dict] | None = None) -> str:
    return json.dumps(
        {"claims": claims if claims is not None else [_claim()]},
        ensure_ascii=False,
    )


def _evidence(
    evidence_id: str = "ev_rag_1",
    *,
    trust: Trust = Trust.TRUSTED,
    visibility: Visibility = Visibility.INTERNAL,
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=EvidenceKind.RAG_CHUNK,
        source_type=SourceType.FEISHU_DOC,
        source_id="doc_1",
        source_version="v1",
        visibility=visibility,
        trust=trust,
        observed_at=datetime(2026, 12, 10, 8, 0),
        snippet="用户性别的口径：user_gender 表示用户性别。",
    )


def _catalog_evidence() -> Evidence:
    return Evidence(
        evidence_id="ev_catalog_1",
        kind=EvidenceKind.CATALOG_RECORD,
        source_type=SourceType.PLATFORM_API,
        source_id="f_user_gender",
        source_version="snap_1",
        visibility=Visibility.INTERNAL,
        trust=Trust.AUTHORITATIVE,
        observed_at=datetime(2026, 12, 10, 8, 0),
        snippet="特征名：user_gender\n状态：ACTIVE",
    )


def _consultation_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.CONSULTATION,
        steps=[
            RagStep(
                inputs=RagStepInput(
                    query="user_gender 的定义",
                    source_types=[SourceType.FEISHU_DOC],
                )
            )
        ],
        risk_tier=RiskTier.MEDIUM,
        aspects=[Aspect.DEFINITION],
    )


def _existence_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.EXISTENCE,
        steps=[CatalogStep(inputs=CatalogStepInput(feature_ref="user_gender"))],
        risk_tier=RiskTier.HIGH,
        aspects=[Aspect.EXISTENCE],
    )


def _sop_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.SOP,
        steps=[
            RagStep(
                inputs=RagStepInput(
                    query="注册特征SOP",
                    source_types=[SourceType.SOP],
                )
            )
        ],
        risk_tier=RiskTier.MEDIUM,
    )


def _clarify_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.CLARIFY,
        risk_tier=RiskTier.LOW,
        clarification_question=ClarificationQuestion.MISSING_SUBJECT,
    )


def _execution(**overrides) -> ExecutionResult:
    payload = {
        "plan": _consultation_plan(),
        "status": ToolStatus.OK,
        "evidence": (_evidence(),),
        "coverage": CoverageState.COMPLETE,
    }
    payload.update(overrides)
    return ExecutionResult(**payload)


def _request() -> Request:
    return Request(
        request_id="req_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        conversation_id="conv_1",
        question="user_gender 的定义是什么？",
        principal=PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        deadline_at=datetime(2099, 1, 1, 0, 0),
        cancellation_ref="run:run_1",
    )


def _response(
    content: str,
    *,
    prompt_tokens: int = 11,
    completion_tokens: int = 7,
    finish_reason: str | None = None,
):
    choice: dict = {"message": {"content": content}}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return httpx.Response(
        200,
        json={
            "choices": [choice],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
        },
    )


def _generator(handler) -> tuple[ClaimGenerator, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    generator = ClaimGenerator(
        base_url="http://model.invalid/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=1.0,
        max_tokens=128,
        client=client,
    )
    return generator, client


async def test_success_returns_structured_draft_only() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(_draft_content())

    generator, client = _generator(handler)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok
    assert result.skipped is False
    assert result.draft is not None
    assert len(result.draft.claims) == 1
    assert result.draft.claims[0].evidence_ids == ["ev_rag_1"]
    assert result.attempts == 1
    assert result.repairs == 0
    assert result.prompt_tokens == 11
    assert result.completion_tokens == 7
    assert result.error_code is None
    assert result.prompt_version == "generation-claims-v1"

    payload = json.loads(captured[0].content)
    assert payload["max_tokens"] == 128
    assert payload["temperature"] == 0
    assert "response_format" not in payload
    assert captured[0].headers["Authorization"] == "Bearer test-key"
    user = payload["messages"][1]["content"]
    assert "user_gender 的定义是什么？" in user
    assert "[ev_rag_1]" in user


async def test_existence_short_circuit_skips_model_call() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise AssertionError("EXISTENCE 短路不应调用模型")

    generator, client = _generator(handler)
    execution = _execution(
        plan=_existence_plan(),
        evidence=(_catalog_evidence(),),
        short_circuit=True,
    )
    try:
        result = await generator.generate(execution, _request())
    finally:
        await client.aclose()

    assert result.skipped is True
    assert result.skip_reason is SkipReason.EXISTENCE_SHORT_CIRCUIT
    assert result.draft is None
    assert result.attempts == 0
    assert calls == 0


@pytest.mark.parametrize(
    ("execution", "reason"),
    [
        (
            _execution(plan=_sop_plan(), evidence=()),
            SkipReason.SOP_TEMPLATE,
        ),
        (
            _execution(plan=_clarify_plan(), evidence=()),
            SkipReason.NON_GENERATIVE_TEMPLATE,
        ),
        (
            _execution(status=ToolStatus.FAILED),
            SkipReason.EXECUTION_NOT_READY,
        ),
        (
            _execution(evidence=()),
            SkipReason.NO_EVIDENCE,
        ),
    ],
)
async def test_non_generative_cases_skip_without_model(
    execution: ExecutionResult, reason: SkipReason
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("跳过场景不应调用模型")

    generator, client = _generator(handler)
    try:
        result = await generator.generate(execution, _request())
    finally:
        await client.aclose()

    assert result.skipped is True
    assert result.skip_reason is reason
    assert result.attempts == 0


async def test_json_with_fence_or_prose_still_parses() -> None:
    contents = [
        "好的，结果如下：\n```json\n" + _draft_content() + "\n```\n以上。",
        "以下是结构化结果：\n" + _draft_content() + "\n如需调整请告知。",
    ]

    for content in contents:
        def handler(_: httpx.Request, content: str = content) -> httpx.Response:
            return _response(content)

        generator, client = _generator(handler)
        try:
            result = await generator.generate(_execution(), _request())
        finally:
            await client.aclose()

        assert result.ok, content
        assert result.attempts == 1
        assert result.repairs == 0
        assert result.draft is not None
        assert len(result.draft.claims) == 1


async def test_unusable_evidence_is_not_passed_to_generation() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(_draft_content())

    generator, client = _generator(handler)
    execution = _execution(
        evidence=(
            _evidence(),
            _evidence("ev_rag_2", trust=Trust.UNVERIFIED),
            _evidence("ev_rag_3", visibility=Visibility.RESTRICTED),
        )
    )
    try:
        result = await generator.generate(execution, _request())
    finally:
        await client.aclose()

    assert result.ok
    prompt = json.loads(captured[0].content)["messages"][1]["content"]
    assert "[ev_rag_1]" in prompt
    assert "ev_rag_2" not in prompt
    assert "ev_rag_3" not in prompt


async def test_all_unusable_evidence_skips_without_model() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("全部证据都会被校验层拒绝时不应调用模型")

    generator, client = _generator(handler)
    execution = _execution(
        evidence=(
            _evidence("ev_rag_2", trust=Trust.UNVERIFIED),
            _evidence("ev_rag_3", visibility=Visibility.RESTRICTED),
        )
    )
    try:
        result = await generator.generate(execution, _request())
    finally:
        await client.aclose()

    assert result.skipped is True
    assert result.skip_reason is SkipReason.NO_EVIDENCE
    assert result.attempts == 0


async def test_truncated_json_repairs_then_degrades_with_usage() -> None:
    truncated = _draft_content()[:-25]

    def handler(_: httpx.Request) -> httpx.Response:
        return _response(truncated, finish_reason="length")

    generator, client = _generator(handler)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok is False
    assert result.failure is GenerationFailure.INVALID_JSON
    assert result.attempts == 2
    assert result.repairs == 1
    # 失败也要保留用量与细节，便于判断是否被 max_tokens 截断。
    assert result.prompt_tokens == 11
    assert result.completion_tokens == 7
    assert result.failure_detail == "json_object_not_found"
    assert result.failure_preview is not None
    assert result.failure_preview.startswith('{"claims"')
    assert result.failure_finish_reason == "length"


async def test_invalid_json_repairs_once_then_succeeds() -> None:
    calls = 0
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        captured.append(request)
        if calls == 1:
            return _response("not json")
        return _response(_draft_content())

    generator, client = _generator(handler)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok
    assert result.draft is not None
    assert result.attempts == 2
    assert result.repairs == 1
    repair_messages = json.loads(captured[1].content)["messages"]
    assert len(repair_messages) == 4
    assert repair_messages[2]["role"] == "assistant"
    assert "上一次输出不合法" in repair_messages[3]["content"]


async def test_schema_invalid_repairs_once_then_succeeds() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _response(_draft_content([_claim(kind="unknown_kind")]))
        return _response(_draft_content())

    generator, client = _generator(handler)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok
    assert result.attempts == 2
    assert result.repairs == 1


async def test_repair_still_invalid_degrades() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return _response("not json")

    generator, client = _generator(handler)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok is False
    assert result.draft is None
    assert result.failure is GenerationFailure.INVALID_JSON
    assert result.error_code == "MODEL_INVALID_OUTPUT"
    assert result.attempts == 2
    assert result.repairs == 1


async def test_unknown_evidence_id_is_repaired_then_succeeds() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _response(_draft_content([_claim(evidence_ids=["ev_missing"])]))
        return _response(_draft_content())

    generator, client = _generator(handler)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok
    assert result.repairs == 1
    assert result.draft is not None
    assert result.draft.claims[0].evidence_ids == ["ev_rag_1"]


async def test_unknown_evidence_after_repair_fails_without_draft() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return _response(_draft_content([_claim(evidence_ids=["ev_missing"])]))

    generator, client = _generator(handler)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok is False
    assert result.draft is None
    assert result.failure is GenerationFailure.UNKNOWN_EVIDENCE
    assert result.repairs == 1


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("definition", "数据来自 https://example.com"),
        ("definition", "select * from feature_table"),
        ("definition", "catalog 可以查"),
        ("definition", "该特征不存在"),
        ("existence", "user_gender 存在。"),
    ],
)
async def test_forbidden_claim_content_is_repaired(kind: str, text: str) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _response(_draft_content([_claim(kind=kind, text=text)]))
        return _response(_draft_content())

    generator, client = _generator(handler)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok
    assert result.repairs == 1


async def test_timeout_and_http_error_degrade_without_repair() -> None:
    def timeout_handler(_: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timeout")

    generator, client = _generator(timeout_handler)
    try:
        timeout = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert timeout.failure is GenerationFailure.TIMEOUT
    assert timeout.error_code == "MODEL_UNAVAILABLE"
    assert timeout.attempts == 1
    assert timeout.repairs == 0

    def error_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={})

    generator, client = _generator(error_handler)
    try:
        error = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert error.failure is GenerationFailure.HTTP_ERROR
    assert error.error_code == "MODEL_UNAVAILABLE"


async def test_from_settings_uses_generation_budget() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(_draft_content())

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = AIServiceSettings(
        model_base_url="http://model.invalid/v1",
        model_api_key="test-key",
        model_name="test-model",
        agent_generation_timeout_seconds=2.5,
        agent_generation_max_tokens=256,
    )
    generator = ClaimGenerator.from_settings(settings, client=client)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok
    assert generator.timeout_seconds == 2.5
    assert generator.max_tokens == 256
    assert json.loads(captured[0].content)["max_tokens"] == 256


async def test_json_mode_sends_response_format_when_enabled() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(_draft_content())

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    generator = ClaimGenerator(
        base_url="http://model.invalid/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=1.0,
        max_tokens=128,
        json_mode=True,
        client=client,
    )
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok
    assert json.loads(captured[0].content)["response_format"] == {
        "type": "json_object"
    }


def test_constructor_validates_bounds() -> None:
    with pytest.raises(ValueError):
        ClaimGenerator(
            base_url="file:///tmp/model",
            api_key="k",
            model="m",
            timeout_seconds=1.0,
            max_tokens=128,
        )
    with pytest.raises(ValueError):
        ClaimGenerator(
            base_url="http://model.invalid/v1",
            api_key="",
            model="m",
            timeout_seconds=1.0,
            max_tokens=128,
        )
    with pytest.raises(ValueError):
        ClaimGenerator(
            base_url="http://model.invalid/v1",
            api_key="k",
            model="m",
            timeout_seconds=0,
            max_tokens=128,
        )
    with pytest.raises(ValueError):
        ClaimGenerator(
            base_url="http://model.invalid/v1",
            api_key="k",
            model="m",
            timeout_seconds=1.0,
            max_tokens=0,
        )
