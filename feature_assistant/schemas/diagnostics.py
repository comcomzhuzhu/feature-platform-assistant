"""内部 Run 诊断 API 的响应契约。

面向受信运维/研发调用，不复用普通用户 TraceDetail，也不向用户端暴露
内部工具参数、完整证据正文或 principal 信息。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class DiagnosticEvent(BaseModel):
    event_id: str
    client_seq: int
    seq: int
    event_type: str
    payload: dict[str, Any]
    created_at: datetime


class DiagnosticCitation(BaseModel):
    citation_id: str
    rank: int
    source_type: str
    source_id: str
    title: str
    doc_version: str
    snippet_chars: int = 0
    snippet_sha256_16: str | None = None
    url: str | None = None
    evidence_kind: str
    visibility: str
    trust: str
    observed_at: datetime
    tool_call_id: str | None = None


class DiagnosticClaim(BaseModel):
    claim_id: str
    kind: str
    text: str
    position: int
    citation_ids: list[str] = Field(default_factory=list)
    evidence: list[DiagnosticCitation] = Field(default_factory=list)


class DiagnosticAnswer(BaseModel):
    message_id: str
    text: str
    created_at: datetime


class DiagnosticValidation(BaseModel):
    event_id: str
    seq: int
    check_name: str
    error_code: str
    result: str
    attempt_no: int
    repair_index: int
    duration_ms: int
    side: str | None = None
    claim_id: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class RunDiagnosticItem(BaseModel):
    run_id: str
    turn_id: str
    attempt_no: int
    status: str
    trace_id: str
    outcome_type: str | None = None
    last_error: str | None = None
    diagnostics: dict[str, Any] = Field(default_factory=dict)
    provider: str | None = None
    model: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    outcome_digest: str | None = None
    events_truncated: bool = False
    claims_truncated: bool = False
    repair_count: int = 0
    validations: list[DiagnosticValidation] = Field(default_factory=list)
    events: list[DiagnosticEvent] = Field(default_factory=list)
    claims: list[DiagnosticClaim] = Field(default_factory=list)
    answer: DiagnosticAnswer | None = None


class TurnDiagnostic(BaseModel):
    turn_id: str
    conversation_id: str
    status: str
    merged_question: str
    created_at: datetime


class RunDiagnosticsResponse(BaseModel):
    trace_id: str
    query: dict[str, str | None]
    truncated: bool = False
    turns: list[TurnDiagnostic] = Field(default_factory=list)
    runs: list[RunDiagnosticItem] = Field(default_factory=list)
