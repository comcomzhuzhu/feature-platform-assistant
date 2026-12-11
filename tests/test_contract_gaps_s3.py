"""S3：渠道门控、结构化 SOP 证据与 JSON mode 裁定。"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from ai_service.contracts.evidence import (
    Evidence,
    EvidenceKind,
    SourceType,
    Trust,
    Visibility,
)
from ai_service.contracts.outcome import OutcomeType
from ai_service.contracts.plan import (
    ExecutionPlan,
    HandoffReason,
    PlanTemplate,
    RagStep,
    RagStepInput,
    RiskTier,
)
from ai_service.contracts.request import (
    ChannelType,
    PrincipalContext,
    Request,
)
from ai_service.contracts.understanding import (
    Aspect,
    SopScenario,
    TaskIntent,
    Understanding,
)
from ai_service.execution import ClaimGenerator
from ai_service.execution.engine import ExecutionResult
from ai_service.execution.generation import GenerationFailure, GenerationResult
from ai_service.observability import metrics
from ai_service.policy import (
    PolicyEngine,
    PolicySignals,
    PreconditionReason,
    PreconditionRules,
    build_precondition_gate,
    evaluate_precondition,
)
from ai_service.runtime.agent_runtime import StaticSignalProvider
from ai_service.settings import AIServiceSettings
from ai_service.tools.base import CoverageState, ToolStatus
from ai_service.understanding import UnderstandingService
from ai_service.understanding.service import UnderstandingFailure
from ai_service.utils import utcnow
from ai_service.verification import ClaimVerifier


def _request(**overrides) -> Request:
    payload = {
        "request_id": "req_s3",
        "trace_id": "trace_s3",
        "turn_id": "turn_s3",
        "run_id": "run_s3",
        "attempt_no": 1,
        "conversation_id": "conv_s3",
        "question": "怎么注册特征？",
        "principal": PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
            allowed_source_types=[
                SourceType.FEISHU_DOC,
                SourceType.TICKET,
                SourceType.CODE,
                SourceType.SQL,
                SourceType.MANUAL,
                SourceType.SOP,
            ],
        ),
        "deadline_at": utcnow() + timedelta(seconds=30),
        "cancellation_ref": "run:run_s3",
    }
    payload.update(overrides)
    return Request(**payload)


def _understanding(**overrides) -> Understanding:
    payload = {
        "task_intent": TaskIntent.FEATURE_CONSULTATION,
        "confidence": 0.9,
    }
    payload.update(overrides)
    return Understanding(**payload)


def _evidence(**overrides) -> Evidence:
    payload = {
        "evidence_id": "ev_1",
        "kind": EvidenceKind.RAG_CHUNK,
        "source_type": SourceType.FEISHU_DOC,
        "source_id": "doc_1",
        "source_version": "v1",
        "visibility": Visibility.INTERNAL,
        "trust": Trust.TRUSTED,
        "observed_at": datetime(2026, 12, 10, 8, 0),
        "snippet": "用户性别的口径说明。",
    }
    payload.update(overrides)
    return Evidence(**payload)


# ---------------------------------------------------------------- T1 Request


def test_request_new_fields_are_optional_and_bounded() -> None:
    old = _request()
    assert old.channel is None and old.audience is None and old.channel_context is None

    request = _request(
        channel=ChannelType.WEB,
        audience="algo",
        channel_context="ticket_group=t1",
    )
    assert request.channel is ChannelType.WEB
    assert request.audience == "algo"

    with pytest.raises(ValidationError):
        _request(channel="unknown")
    with pytest.raises(ValidationError):
        _request(audience="x" * 129)
    with pytest.raises(ValidationError):
        _request(channel_context="x" * 513)
    with pytest.raises(ValidationError):
        _request(channel_context="Authorization: Bearer abc")
    with pytest.raises(ValidationError):
        _request(channel_context="api_key=secret")


def test_channel_type_enum_is_closed() -> None:
    assert {item.value for item in ChannelType} == {
        "feishu_group",
        "feishu_p2p",
        "web",
        "internal_eval",
    }


def test_channel_context_cannot_enter_metrics_labels() -> None:
    metrics.reset()
    with pytest.raises(ValueError):
        metrics.incr("s3_metric", channel_context="ticket_group=t1")


# ---------------------------------------------------------------- T1 gate


def test_default_gate_allows_old_and_new_requests() -> None:
    assert evaluate_precondition(_request()).blocked is False
    assert evaluate_precondition(_request(channel=ChannelType.WEB)).blocked is False


def test_channel_rule_blocks_missing_or_unlisted_channel() -> None:
    rules = PreconditionRules(
        allowed_channels=frozenset({ChannelType.FEISHU_GROUP})
    )
    missing = evaluate_precondition(_request(), rules=rules)
    assert missing.blocked is True
    assert missing.reason is PreconditionReason.CHANNEL_NOT_ALLOWED

    web = evaluate_precondition(
        _request(channel=ChannelType.WEB), rules=rules
    )
    assert web.reason is PreconditionReason.CHANNEL_NOT_ALLOWED

    allowed = evaluate_precondition(
        _request(channel=ChannelType.FEISHU_GROUP), rules=rules
    )
    assert allowed.blocked is False


def test_audience_rule_blocks_configured_audience() -> None:
    rules = PreconditionRules(blocked_audiences=frozenset({"readonly_audit"}))
    blocked = evaluate_precondition(
        _request(audience="readonly_audit"), rules=rules
    )
    assert blocked.reason is PreconditionReason.AUDIENCE_BLOCKED
    assert (
        evaluate_precondition(_request(audience="algo"), rules=rules).blocked
        is False
    )


def test_service_hours_use_injected_clock_and_fixed_offset() -> None:
    rules = PreconditionRules(
        service_hours=(time(9), time(21)),
        timezone_offset_minutes=480,
    )
    inside = datetime(2026, 12, 11, 2, 0, tzinfo=timezone.utc)  # 10:00 +08
    outside = datetime(2026, 12, 11, 18, 0, tzinfo=timezone.utc)  # 02:00 +08
    assert evaluate_precondition(_request(), rules=rules, now=inside).blocked is False
    blocked = evaluate_precondition(_request(), rules=rules, now=outside)
    assert blocked.reason is PreconditionReason.OUTSIDE_SERVICE_HOURS


def test_gate_builder_feeds_static_signal_provider() -> None:
    rules = PreconditionRules(
        allowed_channels=frozenset({ChannelType.WEB})
    )
    provider = StaticSignalProvider(
        catalog_available=True,
        retrieval_available=True,
        precondition_gate=build_precondition_gate(rules),
    )
    assert provider.for_request(_request()).precondition_blocked is True
    assert (
        provider.for_request(_request(channel=ChannelType.WEB)).precondition_blocked
        is False
    )


def test_precondition_blocked_precedes_out_of_scope_and_sop() -> None:
    engine = PolicyEngine()
    blocked = PolicySignals(precondition_blocked=True)

    out_of_scope = engine.decide(
        _understanding(out_of_scope=True),
        _request(),
        signals=blocked,
    )
    assert out_of_scope.template is PlanTemplate.HANDOFF
    assert out_of_scope.handoff_reason is HandoffReason.PRECONDITION_BLOCKED

    sop = engine.decide(
        _understanding(sop_scenario=SopScenario.REGISTER_FEATURE),
        _request(),
        signals=blocked,
    )
    assert sop.template is PlanTemplate.HANDOFF
    assert sop.handoff_reason is HandoffReason.PRECONDITION_BLOCKED
    assert all(step.tool != "rag" for step in sop.steps)


def test_default_signals_keep_out_of_scope_decline() -> None:
    plan = PolicyEngine().decide(
        _understanding(out_of_scope=True),
        _request(),
    )
    assert plan.template is PlanTemplate.DECLINE


# ---------------------------------------------------------------- T2 Evidence


def test_structured_sop_fields_are_valid_on_sop_record() -> None:
    evidence = _evidence(
        kind=EvidenceKind.SOP_RECORD,
        source_type=SourceType.SOP,
        sop_scenario="REGISTER_EXISTING",
        owner_role="待确认",
        entry_url="https://my.feishu.cn/wiki/Xdl1wcIeQiPXYnksUI1c8BKZnzd",
        required_fields=["特征名", "负责人"],
        steps=["创建注册单", "校验口径"],
        prerequisites=["已确认特征存在"],
        sop_status="ACTIVE",
        sop_trust="trusted",
    )
    assert evidence.kind is EvidenceKind.SOP_RECORD
    assert evidence.entry_url.startswith("https://")
    assert evidence.steps == ["创建注册单", "校验口径"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("sop_scenario", "REGISTER_EXISTING"),
        ("owner_role", "owner"),
        ("entry_url", "https://example.com/sop"),
        ("required_fields", ["特征名"]),
        ("steps", ["步骤"]),
        ("prerequisites", ["前置"]),
        ("sop_status", "ACTIVE"),
        ("sop_trust", "trusted"),
    ],
)
def test_non_sop_evidence_rejects_structured_sop_fields(field: str, value) -> None:
    with pytest.raises(ValidationError):
        _evidence(**{field: value})


def test_sop_entry_url_must_be_http_and_bounded() -> None:
    with pytest.raises(ValidationError):
        _evidence(
            kind=EvidenceKind.SOP_RECORD,
            source_type=SourceType.SOP,
            entry_url="ftp://example.com/sop",
        )
    with pytest.raises(ValidationError):
        _evidence(
            kind=EvidenceKind.SOP_RECORD,
            source_type=SourceType.SOP,
            entry_url="https://example.com/" + "x" * 500,
        )


def test_sop_lists_have_count_and_item_bounds() -> None:
    with pytest.raises(ValidationError):
        _evidence(
            kind=EvidenceKind.SOP_RECORD,
            source_type=SourceType.SOP,
            steps=[f"步骤{index}" for index in range(51)],
        )
    with pytest.raises(ValidationError):
        _evidence(
            kind=EvidenceKind.SOP_RECORD,
            source_type=SourceType.SOP,
            required_fields=["x" * 501],
        )
    with pytest.raises(ValidationError):
        _evidence(
            kind=EvidenceKind.SOP_RECORD,
            source_type=SourceType.SOP,
            prerequisites=["  "],
        )


def test_minimal_evidence_without_sop_fields_still_validates() -> None:
    evidence = _evidence()
    assert evidence.sop_scenario is None
    assert evidence.steps == []


# ---------------------------------------------------------------- T3 JSON mode


def _understanding_service(handler) -> tuple[UnderstandingService, httpx.AsyncClient]:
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


async def test_understanding_schema_failure_metric() -> None:
    service, client = _understanding_service(
        lambda _: httpx.Response(
            200,
            json={"choices": [{"message": {"content": "not json"}}]},
        )
    )
    metrics.reset()
    try:
        result = await service.understand("user_gender 的口径？")
    finally:
        await client.aclose()

    assert result.failure is UnderstandingFailure.INVALID_JSON
    text = metrics.render_prometheus()
    assert (
        'agent_schema_failures_total{error_code="INVALID_JSON",stage="understanding"} 1'
        in text
    )
    assert (
        'agent_understanding_total{error_code="INVALID_JSON",result="error"} 1'
        in text
    )


def _consultation_execution() -> ExecutionResult:
    plan = ExecutionPlan(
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
    return ExecutionResult(
        plan=plan,
        status=ToolStatus.OK,
        evidence=(_evidence(),),
        coverage=CoverageState.COMPLETE,
    )


async def test_generation_schema_failure_metric_and_no_json_mode() -> None:
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "not json"}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    generator = ClaimGenerator(
        base_url="http://model.invalid/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=1.0,
        max_tokens=128,
        client=client,
    )
    metrics.reset()
    try:
        result = await generator.generate(_consultation_execution(), _request())
    finally:
        await client.aclose()

    assert result.failure is GenerationFailure.INVALID_JSON
    assert all("response_format" not in payload for payload in captured)
    text = metrics.render_prometheus()
    assert (
        'agent_schema_failures_total{error_code="INVALID_JSON",stage="generation"} 1'
        in text
    )
    assert AIServiceSettings().ai_model_json_mode_enabled is False


async def test_refusal_and_degraded_paths_are_reachable() -> None:
    content = json.dumps(
        {
            "task_intent": "unsupported",
            "aspects": [],
            "feature_mentions": [],
            "resolved_query": "",
            "confidence": 0.9,
            "provenance": "llm",
        },
        ensure_ascii=False,
    )
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(
            200, json={"choices": [{"message": {"content": content}}]}
        )

    service, client = _understanding_service(handler)
    try:
        result = await service.understand("今天天气怎么样？")
    finally:
        await client.aclose()

    assert result.ok
    assert all("response_format" not in payload for payload in captured)
    plan = PolicyEngine().decide(result.understanding, _request())
    assert plan.template is PlanTemplate.DECLINE

    degraded = ClaimVerifier().verify(
        _consultation_execution(),
        GenerationResult(
            draft=None,
            skipped=False,
            skip_reason=None,
            failure=GenerationFailure.SCHEMA_INVALID,
            attempts=2,
            repairs=1,
            latency_ms=1,
            prompt_tokens=None,
            completion_tokens=None,
            model="test",
        ),
        _request(),
    )
    assert degraded.outcome_type is OutcomeType.DEGRADED
    assert degraded.diagnostics["error_code"] == "MODEL_INVALID_OUTPUT"


# ---------------------------------------------------------------- T4 env


def test_env_templates_allow_sop_source() -> None:
    root = Path(__file__).resolve().parents[1]
    for name in (".env.example", ".env.production.example"):
        lines = (root / name).read_text(encoding="utf-8").splitlines()
        line = next(
            item
            for item in lines
            if item.startswith("AGENT_ALLOWED_SOURCE_TYPES=")
        )
        assert '"SOP"' in line
    from feature_assistant.common.settings import Settings

    assert "SOP" in Settings().agent_allowed_source_types
