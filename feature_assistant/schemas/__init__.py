"""API 与领域结果的数据契约（全部使用 Pydantic 模型，不传裸 dict）。"""

import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from feature_assistant.common.utils import as_naive_utc
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    KnowledgeSourceType,
    MessageContentType,
    TicketCategory,
    TicketPriority,
    TicketStatus,
)


class CurrentUser(BaseModel):
    user_id: str


class AuthTokenRequest(BaseModel):
    """本地 JWT 联调：以 user_id 换取身份令牌。"""

    user_id: str = Field(min_length=1, max_length=128)


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class Citation(BaseModel):
    """回答引用：来源 + 文档版本。

    检索 provider 与模型都使用该结构；落库时拆为 citations 表并保留快照字段。
    """

    source_type: KnowledgeSourceType
    source_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    doc_version: str = Field(
        min_length=1, description="来源文档版本，例如 v3 / commit / 2026-06-01"
    )
    snippet: str | None = Field(default=None, description="命中片段，便于人工核对")
    url: str | None = None
    score: float | None = Field(default=None, description="检索相关度（可选）")


class AssistantReply(BaseModel):
    """模型/回答服务的返回结果，落库前必须通过此模型校验。"""

    answer: str = Field(min_length=1)
    citations: list[Citation] = Field(default_factory=list)
    generated_by: Literal["placeholder", "model"] = "placeholder"


class FeatureSelectionRequest(BaseModel):
    """用户从真实候选中选择的稳定身份；token 由服务端短时签发。"""

    feature_key: str = Field(min_length=1, max_length=512)
    resource_id: str | None = Field(default=None, max_length=255)
    status: Literal["ACTIVE", "DEPRECATED", "UNKNOWN"] | None = None
    selection_token: str = Field(min_length=1, max_length=2048)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(
        default=None, description="为空时复用该用户的活跃会话，没有则新建"
    )
    channel: ChannelType = Field(default=ChannelType.WEB, description="渠道类型")
    external_ref: str | None = Field(
        default=None, description="飞书 chat_id:thread_root_message_id；web 为空"
    )
    external_message_id: str | None = Field(
        default=None, description="飞书 message_id；用于入站幂等"
    )
    event_time: datetime | None = Field(
        default=None, description="飞书消息发生时间（UTC naive）；用于乱序合并"
    )
    client_request_id: str | None = Field(
        default=None, description="Web 提交幂等键；飞书可复用 message_id"
    )
    sender_ref: str | None = Field(
        default=None, max_length=64, description="飞书 open_id；web 为空"
    )
    sender_union_id: str | None = Field(
        default=None,
        max_length=64,
        description="飞书 union_id；跨应用识别同一用户",
    )
    sender_name: str | None = Field(default=None, description="发送者展示名")
    content_type: MessageContentType = MessageContentType.TEXT
    raw_payload: dict[str, Any] | None = Field(default=None, description="原始事件（审计）")
    feature_selection: FeatureSelectionRequest | None = Field(
        default=None, description="结构化特征候选选择；不能用展示名称替代"
    )

    @model_validator(mode="after")
    def _check_external_ref(self) -> "AskRequest":
        if self.channel in (ChannelType.FEISHU_GROUP, ChannelType.FEISHU_P2P):
            if not self.external_ref:
                raise ValueError("飞书渠道必须提供 external_ref")
        return self


class AskResponse(BaseModel):
    conversation_id: str
    turn_id: str
    message_id: str
    run_id: str | None = Field(default=None, description="COLLECTING 阶段为空")
    turn_status: str


class MessageDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    direction: str
    sender_type: str
    sender_ref: str | None
    sender_union_id: str | None = None
    sender_name: str | None
    content_type: str
    content: str
    status: str
    feedback: str | None = None
    created_at: datetime
    sent_at: datetime | None


class CitationDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    source_type: str
    source_id: str
    title: str
    doc_version: str
    snippet: str | None
    url: str | None
    rank: int
    score: float | None


class FeatureCandidateDetail(BaseModel):
    """Web 候选卡片数据；selection_token 只发给当前会话的已认证用户。"""

    candidate_id: str
    feature_key: str
    resource_id: str | None = None
    feature_id: str = ""
    display_name: str = ""
    feature_name: str = ""
    domain: str | None = None
    owner: str | None = None
    status: Literal["ACTIVE", "DEPRECATED", "UNKNOWN"] = "UNKNOWN"
    candidate_digest: str
    selection_token: str


_PUBLIC_ERROR_TEXT = frozenset({"lease expired"})
_PUBLIC_REASON_CODES = frozenset(
    {
        "INTENT_NEEDS_CLARIFICATION",
        "CATALOG_MULTIPLE_MATCHES",
        "FEATURE_AMBIGUOUS",
        "FEATURE_STATUS_CONFLICT",
        "SELECTION_NOT_IN_SCOPE",
        "SELECTION_STATUS_REQUIRED",
    }
)
_SAFE_PUBLIC_ERROR = re.compile(r"^[A-Z][A-Z0-9_]{1,80}$")
_PUBLIC_CLARIFICATION_QUESTIONS = frozenset(
    {
        "请提供具体特征名。",
        "请补充更具体的信息。",
        "你指的是以下哪个特征？",
        "请提供唯一、完整的字段名（如 user_click_cnt_1d）；"
        "代词、中文泛称或多个名称不能用于判定是否存在。",
        "一次请只查询一个特征；请提供单个完整字段名，例如 user_gender。",
        "目录中匹配到多个特征，请补充完整特征名或所属业务域。",
        "一次请只查询一个特征或一个方面；请拆分存在性与口径、来源等问题后分别提问。",
    }
)


def _public_error_text(run: "RunDetail") -> str | None:
    """公开 RunDetail 只返回结构化稳定错误码，不解析原始异常消息。"""
    if not run.last_error:
        return None
    diagnostics = run.diagnostics
    if not isinstance(diagnostics, dict):
        return None
    code = diagnostics.get("error_code")
    if isinstance(code, str) and _SAFE_PUBLIC_ERROR.fullmatch(code):
        return code
    if run.last_error in _PUBLIC_ERROR_TEXT:
        return run.last_error
    if run.last_error and _SAFE_PUBLIC_ERROR.fullmatch(run.last_error):
        return run.last_error
    return None


class RunDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    attempt_no: int
    status: str
    available_at: datetime
    locked_until: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    last_error: str | None
    answer_message_id: str | None
    provider: str | None
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    outcome_type: str | None = None
    # 历史 run 的 diagnostics 可能为 NULL；由下方 validator 统一成 dict。
    diagnostics: dict[str, Any] | None = None
    created_at: datetime
    citations: list[CitationDetail] = Field(default_factory=list)

    @field_validator("diagnostics", mode="before")
    @classmethod
    def _normalize_non_mapping_diagnostics(cls, value: Any) -> dict[str, Any]:
        """历史/损坏数据可能是 list、标量或非法 JSON；公开层统一为空对象。"""
        return value if isinstance(value, dict) else {}

    @model_validator(mode="after")
    def _expose_only_feature_candidates(self) -> "RunDetail":
        """不向 Web 暴露其他 diagnostics 中的内部事件/检索细节。"""
        self.last_error = _public_error_text(self)
        if self.outcome_type != "CLARIFY":
            self.diagnostics = {}
            return self
        diagnostics = self.diagnostics or {}
        if not isinstance(diagnostics, dict):
            diagnostics = {}
        candidates = diagnostics.get("candidates") or []
        if not isinstance(candidates, list):
            candidates = []
        safe_candidates = []
        for item in candidates[:5]:
            if not isinstance(item, dict) or not item.get("selection_token"):
                continue
            try:
                safe_candidates.append(
                    FeatureCandidateDetail.model_validate(item).model_dump(mode="json")
                )
            except Exception:
                continue
        reason_code = diagnostics.get("reason_code")
        if not isinstance(reason_code, str):
            reason_code = None
        question = diagnostics.get("clarification_question")
        if not isinstance(question, str) or question not in _PUBLIC_CLARIFICATION_QUESTIONS:
            question = "请补充更具体的信息。"
        self.diagnostics = {
            "clarification_question": question,
            "reason_code": (
                reason_code if reason_code in _PUBLIC_REASON_CODES else None
            ),
            "selection_required": bool(diagnostics.get("selection_required")),
            "candidates": safe_candidates,
        }
        return self


class TurnInputMessage(BaseModel):
    """Turn 封口时的输入消息快照，用于展示“这次回答针对哪几条消息”。"""

    model_config = ConfigDict(from_attributes=True)

    message_id: str
    position: int
    sender_ref: str | None
    sender_union_id: str | None = None
    sender_name: str | None
    excerpt: str | None


class TurnDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: str
    merged_question: str
    message_count: int
    collect_until: datetime | None
    superseded_by_turn_id: str | None
    created_at: datetime
    updated_at: datetime
    messages: list[MessageDetail] = Field(default_factory=list)
    input_messages: list[TurnInputMessage] = Field(default_factory=list)
    runs: list[RunDetail] = Field(default_factory=list)


class TraceDetail(BaseModel):
    """按消息追溯：message_id → turn_id → run_id。"""

    message_id: str
    external_message_id: str | None
    conversation_id: str
    turn_id: str | None
    turn_status: str | None
    run_ids: list[str] = Field(default_factory=list)
    answer_message_id: str | None = None
    input_message_ids: list[str] = Field(default_factory=list)


class ConversationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    channel: str
    owner_user_id: str
    owner_union_id: str | None = None
    status: str
    title: str | None
    created_at: datetime
    last_active_at: datetime
    resolution: str | None = None
    resolved_at: datetime | None = None
    handoff_at: datetime | None = None
    reminder_count: int = 0
    next_reminder_at: datetime | None = None
    csat_requested_at: datetime | None = None
    csat_score: int | None = None
    csat_comment: str | None = None
    csat_submitted_at: datetime | None = None


class ConversationDetail(ConversationSummary):
    messages: list[MessageDetail] = Field(default_factory=list)
    turns: list[TurnDetail] = Field(default_factory=list)


class ConversationStatusUpdateRequest(BaseModel):
    status: ConversationStatus


class HandoffRequest(BaseModel):
    """网页转人工：创建工单并通知飞书工单群。"""

    reason: str | None = Field(default=None, max_length=2000)
    category: TicketCategory = TicketCategory.OTHER
    priority: TicketPriority = TicketPriority.NORMAL


class HandoffResponse(BaseModel):
    conversation_id: str
    ticket_id: str
    handoff_at: datetime
    status: str = "WAITING_AGENT"


class ConversationResolveRequest(BaseModel):
    """发起人确认已解决；可一并提交满意度。"""

    csat_score: int | None = Field(default=None, ge=1, le=5)
    csat_comment: str | None = Field(default=None, max_length=2000)
    close_ticket: bool = Field(default=True, description="是否同时解决该会话的未关闭工单")


class CsatSubmitRequest(BaseModel):
    score: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)


class BridgeMessageRequest(BaseModel):
    """转人工期间网页用户发送的消息，由桥接投递到飞书线程。"""

    content: str = Field(min_length=1, max_length=4000)


class TicketGroupBindRequest(BaseModel):
    """特征平台机器人建群后的回调：只传定位与人员信息，不传问题内容。"""

    chat_id: str = Field(min_length=1, max_length=128)
    # union_id 是跨应用匹配发起人的权威标识；open_id 仅保留审计/兼容用途。
    initiator_union_id: str = Field(min_length=1, max_length=64)
    initiator_open_id: str = Field(min_length=1, max_length=64)
    requester_name: str | None = Field(default=None, max_length=128)
    oncall_union_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        default_factory=list, max_length=100
    )
    group_name: str | None = Field(default=None, max_length=200)
    group_created_at: datetime
    create_uuid: str | None = Field(default=None, max_length=128)
    event_id: str | None = Field(default=None, max_length=128)

    @field_validator("group_created_at")
    @classmethod
    def _normalize_group_created_at(cls, value: datetime) -> datetime:
        return as_naive_utc(value)

    @field_validator("oncall_union_ids")
    @classmethod
    def _normalize_oncall_union_ids(cls, value: list[str]) -> list[str]:
        """去除空白与重复项；值班名单只存储，不产生免 @ 权限。"""
        return list(dict.fromkeys(item.strip() for item in value if item.strip()))


class TicketGroupBindResponse(BaseModel):
    ticket_id: str
    conversation_id: str
    bind_status: str
    owner_user_id: str
    requester_union_id: str


class TicketDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    owner_user_id: str | None
    requester_union_id: str | None = None
    requester_name: str | None = None
    oncall_union_ids: list[str] | None = None
    conversation_id: str | None
    turn_id: str | None
    message_id: str | None
    chat_id: str | None = None
    group_name: str | None = None
    group_created_at: datetime | None = None
    bind_status: str = "PENDING"
    bind_source: str | None = None
    bound_at: datetime | None = None
    category: TicketCategory
    priority: TicketPriority
    status: TicketStatus
    summary: str
    detail: str | None
    resolution: str | None
    assignee_ref: str | None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
