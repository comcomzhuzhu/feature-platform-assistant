"""Agent Runtime 的类型化契约（P0 冻结）。

对应实施契约第 15.2 节。Session Service 与 AI-Service 共用同一组模型，
所有模型 ``extra="forbid"``，禁止模型输出未声明的字段。

约定：
- 时间统一 naive UTC；
- 枚举以字符串存储；
- ``AgentRequest.request_id`` 必须等于 ``run_id``（同一 attempt 的稳定标识）；
- 模型只输出结构化 claims 和 evidence id，最终用户可见文案由服务端渲染。
"""

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CONTRACT_VERSION = "2026-12-08"


class ContractModel(BaseModel):
    """所有 Agent 契约的基类：禁止额外字段，字符串自动去首尾空白。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------- 意图


class TaskIntent(StrEnum):
    FEATURE_CONSULTATION = "feature_consultation"
    FEATURE_REQUIREMENT = "feature_requirement"
    KNOWLEDGE_QA = "knowledge_qa"
    BUSINESS_QUERY = "business_query"
    SMALLTALK = "smalltalk"
    CLARIFICATION = "clarification"
    UNSUPPORTED = "unsupported"


class FeatureRoute(StrEnum):
    EXISTING = "existing"
    POTENTIAL_GAP = "potential_gap"
    UNSURE = "unsure"
    OUT_OF_SCOPE = "out_of_scope"


class Aspect(StrEnum):
    DEFINITION = "definition"
    UNIT = "unit"
    SOURCE = "source"
    VERSION = "version"
    LOOKUP = "lookup"
    USAGE = "usage"
    LINEAGE = "lineage"
    QUALITY = "quality"
    EXISTENCE = "existence"


class IntentResult(ContractModel):
    task_intent: TaskIntent
    feature_route: FeatureRoute | None = None
    aspects: list[Aspect] = Field(default_factory=list, max_length=16)
    feature_ref: str | None = Field(default=None, max_length=256)
    normalized_feature_ref: str | None = Field(default=None, max_length=256)
    scope: str | None = Field(default=None, max_length=256)
    as_of: str | None = Field(default=None, max_length=64)
    confidence: float = Field(ge=0, le=1)
    provenance: Literal["rule", "dictionary", "embedding", "llm"]
    signals: list[str] = Field(default_factory=list, max_length=20)
    needs_clarification: bool = False
    clarification_question: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def check_clarification(self) -> "IntentResult":
        if self.needs_clarification and not self.clarification_question:
            raise ValueError("需要澄清时必须提供 clarification_question")
        return self


# ---------------------------------------------------------------- 请求


class HistoryMessage(ContractModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)
    turn_id: str | None = Field(default=None, max_length=64)


class PrincipalContext(ContractModel):
    principal_id: str = Field(min_length=1, max_length=128)
    principal_type: Literal["user", "service"]
    tenant_id: str | None = Field(default=None, max_length=128)
    permission_codes: list[str] = Field(default_factory=list, max_length=100)
    delegation_ref: str | None = Field(default=None, max_length=512)
    credential_ref: str | None = Field(default=None, max_length=512)


class FeatureSelection(ContractModel):
    """Session 已验证的用户候选选择；AI-Service 不自行验证用户 token。"""

    feature_key: str = Field(min_length=1, max_length=512)
    resource_id: str | None = Field(default=None, max_length=255)
    status: Literal["ACTIVE", "DEPRECATED", "UNKNOWN"] | None = None
    source_turn_id: str = Field(min_length=1, max_length=64)
    selection_ref: str = Field(min_length=1, max_length=1024)


class RequestScope(ContractModel):
    feature_domains: list[str] = Field(default_factory=list, max_length=50)
    resource_ids: list[str] = Field(default_factory=list, max_length=100)
    allowed_source_types: list[str] = Field(default_factory=list, max_length=20)
    as_of: datetime | None = None


class AgentRequest(ContractModel):
    request_id: str = Field(min_length=1, max_length=64)
    trace_id: str = Field(min_length=1, max_length=64)
    turn_id: str = Field(min_length=1, max_length=64)
    run_id: str = Field(min_length=1, max_length=64)
    attempt_no: int = Field(ge=1)
    conversation_id: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=1, max_length=4000)
    history: list[HistoryMessage] = Field(default_factory=list, max_length=20)
    inputs: list[str] = Field(default_factory=list, max_length=100)
    principal: PrincipalContext
    feature_selection: FeatureSelection | None = None
    scope: RequestScope = Field(default_factory=RequestScope)
    locale: str = Field(default="zh-CN", min_length=2, max_length=20)
    deadline_at: datetime
    cancellation_ref: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def check_identity(self) -> "AgentRequest":
        if self.request_id != self.run_id:
            raise ValueError("request_id 必须等于 run_id")
        return self


# ---------------------------------------------------------------- 工具


class ToolStatus(StrEnum):
    OK = "OK"
    EMPTY = "EMPTY"
    FAILED = "FAILED"
    DENIED = "DENIED"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
    INVALID_INPUT = "INVALID_INPUT"
    TIMEOUT = "TIMEOUT"
    RESPONSE_TOO_LARGE = "RESPONSE_TOO_LARGE"


class Coverage(ContractModel):
    complete: bool
    queried_scope: dict[str, Any] = Field(default_factory=dict)
    missing_partitions: list[str] = Field(default_factory=list, max_length=100)
    next_cursor: str | None = Field(default=None, max_length=1024)


class EvidenceKind(StrEnum):
    RAG_CHUNK = "RAG_CHUNK"
    CATALOG_RECORD = "CATALOG_RECORD"
    # 目录完整覆盖快照：只支撑确定性的否定存在性结论，不代表一条特征记录。
    CATALOG_COVERAGE = "CATALOG_COVERAGE"
    HTTP_RECORD = "HTTP_RECORD"
    USER_INPUT = "USER_INPUT"


class Evidence(ContractModel):
    evidence_id: str = Field(min_length=1, max_length=64)
    kind: EvidenceKind
    source_id: str = Field(min_length=1, max_length=255)
    source_version: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    snippet: str | None = Field(default=None, max_length=12000)
    url: str | None = Field(default=None, max_length=1024)
    source_type: str | None = Field(default=None, max_length=30)
    visibility: Literal["PUBLIC", "INTERNAL", "RESTRICTED"] = "INTERNAL"
    observed_at: datetime
    tool_call_id: str | None = Field(default=None, max_length=64)
    trust: Literal["authoritative", "trusted", "unverified"]

    @field_validator("observed_at", mode="after")
    @classmethod
    def _normalize_observed_at(cls, value: datetime) -> datetime:
        """外部检索时间可能带时区；契约统一为 naive UTC，避免写库时被 asyncpg 拒绝。"""
        if value.tzinfo is None:
            return value
        return value.astimezone(timezone.utc).replace(tzinfo=None)


class SearchKnowledgeInput(ContractModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    filters: dict[str, str | list[str]] = Field(default_factory=dict)
    feature_key: str | None = Field(default=None, max_length=512)
    resource_id: str | None = Field(default=None, max_length=255)


class SearchKnowledgeOutput(ContractModel):
    status: ToolStatus
    items: list[Evidence] = Field(default_factory=list, max_length=20)
    coverage: Coverage
    error_code: str | None = Field(default=None, max_length=80)


class QueryFeatureInput(ContractModel):
    feature_ref: str = Field(min_length=1, max_length=256)
    scope: str | None = Field(default=None, max_length=256)
    as_of: datetime | None = None


class QueryFeatureOutput(ContractModel):
    status: ToolStatus
    items: list[Evidence] = Field(default_factory=list, max_length=20)
    coverage: Coverage
    error_code: str | None = Field(default=None, max_length=80)


class ToolRiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ToolSpec(ContractModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    version: str = Field(min_length=1, max_length=32)
    input_schema_ref: str = Field(min_length=1, max_length=128)
    output_schema_ref: str = Field(min_length=1, max_length=128)
    required_permissions: list[str] = Field(default_factory=list, max_length=50)
    resource_policy_id: str = Field(min_length=1, max_length=128)
    risk_level: ToolRiskLevel
    authority_scope: list[str] = Field(default_factory=list, max_length=20)
    principal_mode: Literal["delegated_user", "service"]
    allowed_hosts: list[str] = Field(default_factory=list, max_length=20)
    enabled: bool = False


class ToolContext(ContractModel):
    request_id: str
    trace_id: str
    turn_id: str
    run_id: str
    attempt_no: int = Field(ge=1)
    principal: PrincipalContext
    cancellation_ref: str
    deadline_at: datetime


class ToolUsage(ContractModel):
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost_microusd: int | None = Field(default=None, ge=0)
    duration_ms: int = Field(ge=0)


class ToolResult(ContractModel):
    tool_call_id: str
    tool_name: str
    status: ToolStatus
    output: dict[str, Any] = Field(default_factory=dict)
    evidence: list[Evidence] = Field(default_factory=list, max_length=100)
    citations: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    coverage: Coverage | None = None
    usage: ToolUsage | None = None
    error_code: str | None = Field(default=None, max_length=80)
    retryable: bool = False
    # 仅供运行遥测/诊断事件使用，不直接作为模型或最终回答正文。
    diagnostics: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------- 判定


class ClaimKind(StrEnum):
    DEFINITION = "definition"
    UNIT = "unit"
    SOURCE = "source"
    VERSION = "version"
    USAGE = "usage"
    LINEAGE = "lineage"
    QUALITY = "quality"
    LOOKUP = "lookup"
    EXISTENCE = "existence"
    USER_REQUIREMENT = "user_requirement"


class AnswerClaim(ContractModel):
    claim_id: str = Field(min_length=1, max_length=64)
    kind: ClaimKind
    text: str = Field(min_length=1, max_length=4000)
    evidence_ids: list[str] = Field(min_length=1, max_length=20)


class AnswerDraft(ContractModel):
    claims: list[AnswerClaim] = Field(min_length=1, max_length=50)
    closing: str | None = Field(default=None, max_length=1000)


class ReplyType(StrEnum):
    ANSWER = "ANSWER"
    CLARIFY = "CLARIFY"
    FEATURE_GAP = "FEATURE_GAP"
    FEATURE_CHANGE = "FEATURE_CHANGE"
    HANDOFF = "HANDOFF"
    DEGRADED = "DEGRADED"
    DECLINE = "DECLINE"


FACTUAL_REPLY_TYPES = (
    ReplyType.ANSWER,
    ReplyType.FEATURE_GAP,
    ReplyType.FEATURE_CHANGE,
)


class AgentOutcome(ContractModel):
    outcome_type: ReplyType
    intent: IntentResult
    draft: AnswerDraft | None = None
    evidence: list[Evidence] = Field(default_factory=list, max_length=100)
    handoff_reason: str | None = Field(default=None, max_length=1000)
    diagnostics: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_shape(self) -> "AgentOutcome":
        if self.outcome_type in FACTUAL_REPLY_TYPES and self.draft is None:
            raise ValueError("事实型结果必须提供 AnswerDraft")
        if self.outcome_type == ReplyType.HANDOFF and not self.handoff_reason:
            raise ValueError("HANDOFF 必须说明原因")
        return self


class ExecutionFailure(ContractModel):
    code: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1, max_length=2000)
    retryable: bool
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class AgentExecutionResult(ContractModel):
    """AI-Service execute 端点的最终响应：outcome/failure 恰好一个非空。"""

    outcome: AgentOutcome | None = None
    failure: ExecutionFailure | None = None

    @model_validator(mode="after")
    def check_exactly_one(self) -> "AgentExecutionResult":
        if (self.outcome is None) == (self.failure is None):
            raise ValueError("outcome 与 failure 必须恰好一个非空")
        return self


# ---------------------------------------------------------------- 事件


class AgentEventType(StrEnum):
    PHASE_CHANGED = "PHASE_CHANGED"
    TOOL_STARTED = "TOOL_STARTED"
    TOOL_FINISHED = "TOOL_FINISHED"
    CLAIM_VERIFIED = "CLAIM_VERIFIED"
    VALIDATION_FINISHED = "VALIDATION_FINISHED"
    MODEL_CALL_FINISHED = "MODEL_CALL_FINISHED"
    RAG_RETRIEVAL_FINISHED = "RAG_RETRIEVAL_FINISHED"
    EXECUTION_FINISHED = "EXECUTION_FINISHED"
    EXECUTION_FAILED = "EXECUTION_FAILED"


# 遥测事件 payload 的稳定取值；只是约定，不强制模型生成。
VALIDATION_RESULTS = frozenset({"FAIL", "REPAIRED", "DEGRADED"})
MODEL_CALL_STATUSES = frozenset({"OK", "INVALID_OUTPUT", "ERROR", "DEADLINE"})
RAG_DISPOSITIONS = (
    "RETURNED",
    "SOURCE_TYPE_FILTERED",
    "DOMAIN_FILTERED",
    "RESOURCE_FILTERED",
    "VISIBILITY_FILTERED",
)


class AgentEvent(ContractModel):
    event_id: str = Field(min_length=1, max_length=64)
    request_id: str
    trace_id: str
    turn_id: str
    run_id: str
    attempt_no: int = Field(ge=1)
    client_seq: int = Field(ge=1)
    event_type: AgentEventType
    occurred_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class RunEvent(ContractModel):
    event_id: str
    turn_id: str
    run_id: str
    attempt_no: int = Field(ge=1)
    client_seq: int = Field(ge=1)
    seq: int = Field(ge=1)
    event_type: str = Field(min_length=1, max_length=40)
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class EventAck(ContractModel):
    event_id: str
    accepted: bool
    duplicate: bool = False
    turn_id: str
    run_id: str
    client_seq: int
    seq: int
    persisted_at: datetime


# Session Service 在 finish / 取消事务中写入的权威终态事件。
SESSION_TERMINAL_EVENTS = ("RUN_COMPLETED", "RUN_FAILED", "RUN_CANCELLED")
