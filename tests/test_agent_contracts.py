"""Agent Runtime 契约：Pydantic 正反向校验、兼容矩阵与 Phase 图。"""

import json
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from ai_service.contracts import agent as canonical
from feature_assistant.schemas import agent_runtime as session_contracts
from feature_assistant.schemas.agent_runtime import (
    AgentOutcome,
    AgentRequest,
    AnswerClaim,
    AnswerDraft,
    ClaimKind,
    Evidence,
    EvidenceKind,
    FeatureRoute,
    IntentResult,
    PrincipalContext,
    ReplyType,
    TaskIntent,
    ToolRiskLevel,
    ToolSpec,
)
from ai_service.runtime.intent import validate_compatibility
from ai_service.runtime.phases import Phase, assert_transition, validate_phase_graph
from feature_assistant.services.run_event_service import validate_event_payload

GOLDEN = Path(__file__).parent / "fixtures" / "agent_contract_golden.json"


def _intent(**overrides) -> IntentResult:
    payload = {
        "task_intent": TaskIntent.FEATURE_CONSULTATION,
        "feature_route": FeatureRoute.EXISTING,
        "confidence": 0.7,
        "provenance": "rule",
    }
    payload.update(overrides)
    return IntentResult(**payload)


def _request(**overrides) -> AgentRequest:
    payload = {
        "request_id": "run_1",
        "trace_id": "turn_1",
        "turn_id": "turn_1",
        "run_id": "run_1",
        "attempt_no": 1,
        "conversation_id": "conv_1",
        "question": "user_gender 的单位？",
        "principal": PrincipalContext(principal_id="u1", principal_type="user"),
        "deadline_at": "2026-12-03T10:00:00",
        "cancellation_ref": "run:run_1",
    }
    payload.update(overrides)
    return AgentRequest(**payload)


def test_request_id_must_equal_run_id() -> None:
    with pytest.raises(ValidationError):
        _request(request_id="other")


def test_request_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        _request(unexpected="x")


def test_intent_clarification_requires_question() -> None:
    with pytest.raises(ValidationError):
        _intent(needs_clarification=True)


def test_intent_compatibility_matrix() -> None:
    assert validate_compatibility(_intent()) is None
    assert (
        validate_compatibility(
            _intent(task_intent=TaskIntent.KNOWLEDGE_QA, feature_route=None)
        )
        is None
    )
    invalid = _intent(task_intent=TaskIntent.KNOWLEDGE_QA, feature_route=FeatureRoute.EXISTING)
    assert validate_compatibility(invalid) == "INTENT_ROUTE_INCOMPATIBLE"


def test_business_query_is_disabled() -> None:
    intent = _intent(task_intent=TaskIntent.BUSINESS_QUERY, feature_route=None)
    assert validate_compatibility(intent) == "BUSINESS_QUERY_DISABLED"


def test_factual_outcome_requires_draft() -> None:
    with pytest.raises(ValidationError):
        AgentOutcome(outcome_type=ReplyType.ANSWER, intent=_intent())


def test_handoff_requires_reason() -> None:
    with pytest.raises(ValidationError):
        AgentOutcome(outcome_type=ReplyType.HANDOFF, intent=_intent())
    outcome = AgentOutcome(
        outcome_type=ReplyType.HANDOFF,
        intent=_intent(),
        handoff_reason="需要人工确认口径",
    )
    assert outcome.handoff_reason


def test_claim_requires_evidence() -> None:
    with pytest.raises(ValidationError):
        AnswerClaim(claim_id="c1", kind=ClaimKind.DEFINITION, text="x", evidence_ids=[])
    draft = AnswerDraft(
        claims=[
            AnswerClaim(
                claim_id="c1",
                kind=ClaimKind.DEFINITION,
                text="x",
                evidence_ids=["ev1"],
            )
        ]
    )
    assert draft.claims[0].evidence_ids == ["ev1"]


def test_tool_spec_rejects_bad_name_and_non_low_risk() -> None:
    with pytest.raises(ValidationError):
        ToolSpec(
            name="BadName",
            version="1",
            input_schema_ref="In",
            output_schema_ref="Out",
            resource_policy_id="NONE",
            risk_level=ToolRiskLevel.LOW,
            principal_mode="service",
        )
    spec = ToolSpec(
        name="search_knowledge",
        version="1",
        input_schema_ref="In",
        output_schema_ref="Out",
        resource_policy_id="NONE",
        risk_level=ToolRiskLevel.MEDIUM,
        principal_mode="service",
    )
    assert spec.risk_level is ToolRiskLevel.MEDIUM


def test_phase_graph_is_valid_and_unknown_edges_rejected() -> None:
    validate_phase_graph()
    assert_transition(Phase.RECEIVED, Phase.UNDERSTAND)
    assert_transition(Phase.GATHER, Phase.GATHER)
    assert_transition(Phase.VERIFY, Phase.FINALIZE)
    with pytest.raises(Exception):
        assert_transition(Phase.DONE, Phase.FINALIZE)


def test_evidence_kind_values_are_frozen() -> None:
    assert {item.value for item in EvidenceKind} == {
        "RAG_CHUNK",
        "CATALOG_RECORD",
        "CATALOG_COVERAGE",
        "HTTP_RECORD",
        "USER_INPUT",
    }


def test_evidence_observed_at_normalizes_aware_datetime_to_naive_utc() -> None:
    """外部 RAG 时间可能带时区；写 Postgres timestamp 列前必须归一为 naive UTC。"""
    payload = {
        "evidence_id": "ev_1",
        "kind": "RAG_CHUNK",
        "source_id": "doc_1",
        "source_version": "v1",
        "title": "特征口径",
        "snippet": "内容",
        "visibility": "INTERNAL",
        "observed_at": "2026-12-05T09:14:26+08:00",
        "trust": "trusted",
    }
    evidence = Evidence.model_validate(payload)
    assert evidence.observed_at == datetime(2026, 12, 5, 1, 14, 26)
    assert evidence.observed_at.tzinfo is None

    # AI-Service → Session 走 JSON 序列化，解析后仍必须是 naive UTC。
    roundtrip = Evidence.model_validate_json(evidence.model_dump_json())
    assert roundtrip.observed_at == datetime(2026, 12, 5, 1, 14, 26)
    assert roundtrip.observed_at.tzinfo is None

    naive = Evidence.model_validate(
        {**payload, "observed_at": "2026-12-05T09:14:26"}
    )
    assert naive.observed_at == datetime(2026, 12, 5, 9, 14, 26)


def test_golden_fixture_roundtrips_on_both_sides() -> None:
    payload = json.loads(GOLDEN.read_text(encoding="utf-8"))

    request = canonical.AgentRequest.model_validate(payload["request"])
    assert session_contracts.AgentRequest.model_validate(payload["request"]) == request
    assert request.model_dump(mode="json") == payload["request"]

    outcome = canonical.AgentOutcome.model_validate(payload["outcome"])
    assert session_contracts.AgentOutcome.model_validate(payload["outcome"]) == outcome
    assert canonical.AgentExecutionResult(outcome=outcome).outcome == outcome

    failure = canonical.ExecutionFailure.model_validate(payload["failure"])
    assert session_contracts.ExecutionFailure.model_validate(payload["failure"]) == failure

    event = canonical.AgentEvent.model_validate(payload["event"])
    assert session_contracts.AgentEvent.model_validate(payload["event"]) == event

    ack = canonical.EventAck.model_validate(payload["ack"])
    assert session_contracts.EventAck.model_validate(payload["ack"]) == ack


def test_both_sides_share_identical_json_schema() -> None:
    for name in (
        "AgentRequest",
        "AgentOutcome",
        "Evidence",
        "AgentEvent",
        "EventAck",
        "ExecutionFailure",
    ):
        assert (
            getattr(canonical, name).model_json_schema()
            == getattr(session_contracts, name).model_json_schema()
        ), name


def test_new_telemetry_payloads_require_stable_fields() -> None:
    validation = {
        "check_name": "claim_verifier",
        "error_code": "EVIDENCE_NOT_FOUND",
        "result": "FAIL",
        "attempt_no": 1,
        "repair_index": 0,
        "duration_ms": 2,
    }
    assert validate_event_payload("VALIDATION_FINISHED", validation) is None
    assert "check_name" in (
        validate_event_payload("VALIDATION_FINISHED", {**validation, "check_name": ""}) or ""
    )
    assert "error_code" in (
        validate_event_payload(
            "VALIDATION_FINISHED",
            {
                key: value
                for key, value in validation.items()
                if key != "error_code"
            },
        ) or ""
    )
    assert "result" in (
        validate_event_payload("VALIDATION_FINISHED", {**validation, "result": "MAYBE"}) or ""
    )

    model = {
        "status": "OK",
        "duration_ms": 10,
        "call_index": 1,
        "repair_index": 0,
        "attempt_no": 1,
        "model": "test-model",
        "prompt_version": "structured-claims-v1",
        "contract_version": canonical.CONTRACT_VERSION,
    }
    assert validate_event_payload("MODEL_CALL_FINISHED", model) is None
    assert "duration_ms" in (
        validate_event_payload("MODEL_CALL_FINISHED", {**model, "duration_ms": -1}) or ""
    )

    rag = {
        "status": "OK",
        "duration_ms": 12,
        "attempt_no": 1,
        "upstream_count": 1,
        "returned_count": 1,
        "candidates": [],
    }
    assert validate_event_payload("RAG_RETRIEVAL_FINISHED", rag) is None
    assert "candidates" in (
        validate_event_payload("RAG_RETRIEVAL_FINISHED", {**rag, "candidates": [{}] * 11}) or ""
    )


def test_event_payload_budget_handles_deep_or_cyclic_values() -> None:
    from ai_service.telemetry import bound_event_payload

    cyclic: dict = {}
    cyclic["self"] = cyclic
    bounded = bound_event_payload(
        {
            "check_name": "claim_verifier",
            "error_code": "EVIDENCE_NOT_FOUND",
            "result": "DEGRADED",
            "attempt_no": 1,
            "repair_index": 0,
            "duration_ms": 1,
            "diagnostics": cyclic,
        }
    )
    assert bounded["payload_truncated"] is True
    assert bounded["error_code"] == "EVIDENCE_NOT_FOUND"
    assert bounded["result"] == "DEGRADED"
    assert "diagnostics" not in bounded


def test_legacy_event_payload_rules_remain_compatible() -> None:
    assert validate_event_payload("PHASE_CHANGED", {"to_phase": "GATHER"}) is None
    assert validate_event_payload("TOOL_FINISHED", {"tool_call_id": "tc1", "status": "OK"}) is None
    assert validate_event_payload("EXECUTION_FINISHED", {"outcome_type": "ANSWER"}) is None


def test_execution_result_requires_exactly_one_payload() -> None:
    with pytest.raises(ValidationError):
        canonical.AgentExecutionResult()

    outcome = AgentOutcome(outcome_type=ReplyType.DEGRADED, intent=_intent())
    failure = canonical.ExecutionFailure(
        code="MODEL_TIMEOUT", message="model unavailable", retryable=True
    )
    with pytest.raises(ValidationError):
        canonical.AgentExecutionResult(outcome=outcome, failure=failure)
    assert canonical.AgentExecutionResult(outcome=outcome).failure is None
    assert canonical.AgentExecutionResult(failure=failure).outcome is None
