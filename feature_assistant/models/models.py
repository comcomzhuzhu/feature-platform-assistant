"""数据模型 v2（精简版 6 张表）：会话 / 消息 / 轮次 / 执行 / 工单 / 引用。

设计要点（详见 DESIGN.md 第 6 节）：
- 消息是最小留痕单位；轮次把同一会话的一批入站消息聚合成一次问答；
- 执行（run）按 attempt 追加，失败/租约过期不覆盖历史；
- 同一会话最多一个 COLLECTING、一个 RUNNING 轮次，保证会话内串行；
- 回答也是一条 outbound message，引用拆独立表并保留文档版本快照。
参与者从 messages 派生；步骤轨迹与知识源登记在对应功能落地时再迁移新增。
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.base import Base
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    MessageDirection,
    MessageStatus,
    RunStatus,
    SenderType,
    TicketBindStatus,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    TurnStatus,
)


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        Index(
            "uq_conversations_channel_external_ref",
            "channel",
            "external_ref",
            unique=True,
            sqlite_where=text("external_ref IS NOT NULL"),
            postgresql_where=text("external_ref IS NOT NULL"),
        ),
        Index(
            "uq_conversations_web_active_owner",
            "owner_user_id",
            unique=True,
            sqlite_where=text("channel = 'web' AND status = 'ACTIVE'"),
            postgresql_where=text("channel = 'web' AND status = 'ACTIVE'"),
        ),
        Index("ix_conversations_status_last_active", "status", "last_active_at"),
        Index("ix_conversations_status_next_reminder", "status", "next_reminder_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("conv"))
    channel: Mapped[str] = mapped_column(
        String(20), default=ChannelType.WEB.value, index=True
    )
    external_ref: Mapped[str | None] = mapped_column(String(128), index=True)
    owner_user_id: Mapped[str] = mapped_column(String(64), index=True)
    # 飞书群聊优先用 union_id 识别发起人；web / 历史数据为空时回退 owner_user_id。
    owner_union_id: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(
        String(20), default=ConversationStatus.ACTIVE.value, index=True
    )
    title: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_active_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)
    # 解决归属与时点：RESOLVED 时写入，重新打开时清空。
    resolution: Mapped[str | None] = mapped_column(String(20))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    # 网页转人工：handoff_at 非空表示 AI 暂停；handoff_ref 为桥接的飞书线程。
    handoff_at: Mapped[datetime | None] = mapped_column(DateTime)
    handoff_ref: Mapped[str | None] = mapped_column(String(160))
    # 两段式超时：T1 提醒、T2 关闭确认、T3 假定解决。
    reminder_count: Mapped[int] = mapped_column(Integer, default=0)
    last_reminded_at: Mapped[datetime | None] = mapped_column(DateTime)
    next_reminder_at: Mapped[datetime | None] = mapped_column(DateTime)
    # 满意度：每会话保留最新一次，重新打开后可再次评价。
    csat_requested_at: Mapped[datetime | None] = mapped_column(DateTime)
    csat_score: Mapped[int | None] = mapped_column(Integer)
    csat_comment: Mapped[str | None] = mapped_column(Text)
    csat_submitted_at: Mapped[datetime | None] = mapped_column(DateTime)

    messages: Mapped[list["Message"]] = relationship(
        order_by="Message.created_at",
        lazy="selectin",
    )
    turns: Mapped[list["Turn"]] = relationship(
        order_by="Turn.created_at",
        lazy="selectin",
    )


class Turn(Base):
    __tablename__ = "turns"
    __table_args__ = (
        Index(
            "uq_turns_collecting_per_conversation",
            "conversation_id",
            unique=True,
            sqlite_where=text("status = 'COLLECTING'"),
            postgresql_where=text("status = 'COLLECTING'"),
        ),
        Index(
            "uq_turns_running_per_conversation",
            "conversation_id",
            unique=True,
            sqlite_where=text("status = 'RUNNING'"),
            postgresql_where=text("status = 'RUNNING'"),
        ),
        Index(
            "uq_turns_conversation_client_request",
            "conversation_id",
            "client_request_id",
            unique=True,
            sqlite_where=text("client_request_id IS NOT NULL"),
            postgresql_where=text("client_request_id IS NOT NULL"),
        ),
        Index("ix_turns_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("turn"))
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(
        String(20), default=TurnStatus.COLLECTING.value, index=True
    )
    merged_question: Mapped[str] = mapped_column(Text, default="")
    message_count: Mapped[int] = mapped_column(Integer, default=0)
    first_message_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime)
    collect_until: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    client_request_id: Mapped[str | None] = mapped_column(String(128))
    # 自引用外键会引入插入顺序问题，这里只存 id 不加约束。
    superseded_by_turn_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    messages: Mapped[list["Message"]] = relationship(
        order_by="Message.created_at",
        lazy="selectin",
    )
    input_messages: Mapped[list["TurnMessage"]] = relationship(
        order_by="TurnMessage.position",
        lazy="selectin",
    )
    runs: Mapped[list["Run"]] = relationship(
        order_by="Run.attempt_no",
        lazy="selectin",
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        Index(
            "uq_messages_conversation_external",
            "conversation_id",
            "external_message_id",
            unique=True,
            sqlite_where=text("external_message_id IS NOT NULL"),
            postgresql_where=text("external_message_id IS NOT NULL"),
        ),
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
        Index("ix_messages_turn_created", "turn_id", "created_at"),
        Index("ix_messages_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("msg"))
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    turn_id: Mapped[str | None] = mapped_column(
        ForeignKey("turns.id", ondelete="SET NULL"), index=True
    )
    direction: Mapped[str] = mapped_column(
        String(20), default=MessageDirection.INBOUND.value, index=True
    )
    sender_type: Mapped[str] = mapped_column(String(20), default=SenderType.USER.value)
    # sender_ref 为应用内 open_id；sender_union_id 用于跨应用发起人识别与审计。
    sender_ref: Mapped[str | None] = mapped_column(String(64), index=True)
    sender_union_id: Mapped[str | None] = mapped_column(String(64), index=True)
    sender_name: Mapped[str | None] = mapped_column(String(128))
    external_message_id: Mapped[str | None] = mapped_column(String(128))
    # 飞书事件自带的消息时间；用于乱序到达时按真实发生顺序合并。
    event_time: Mapped[datetime | None] = mapped_column(DateTime)
    content_type: Mapped[str] = mapped_column(String(20), default="TEXT")
    content: Mapped[str] = mapped_column(Text)
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(
        String(20), default=MessageStatus.RECEIVED.value
    )
    error: Mapped[str | None] = mapped_column(Text)
    delivery_attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_delivery_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    # 出站投递目标：回复某条飞书消息，或主动发送到某个群。
    reply_external_message_id: Mapped[str | None] = mapped_column(String(128))
    delivery_chat_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    # 用户对回答的反馈：UP / DOWN（仅回答消息使用）。
    feedback: Mapped[str | None] = mapped_column(String(20))


class TurnMessage(Base):
    """Turn 的输入消息快照：记录本轮实际纳入了哪几条消息及其顺序。

    ``messages.turn_id`` 是反向索引；本表是封口时的不可变快照，
    即使消息后续变化或 Turn 被删除，也能还原“这次回答针对哪几条”。
    """

    __tablename__ = "turn_messages"
    __table_args__ = (
        Index(
            "uq_turn_messages_turn_message",
            "turn_id",
            "message_id",
            unique=True,
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("tm"))
    turn_id: Mapped[str] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=1)
    sender_ref: Mapped[str | None] = mapped_column(String(64))
    sender_union_id: Mapped[str | None] = mapped_column(String(64))
    sender_name: Mapped[str | None] = mapped_column(String(128))
    excerpt: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        Index("uq_runs_turn_attempt", "turn_id", "attempt_no", unique=True),
        Index(
            "uq_runs_active_per_turn",
            "turn_id",
            unique=True,
            sqlite_where=text("status IN ('QUEUED', 'RUNNING')"),
            postgresql_where=text("status IN ('QUEUED', 'RUNNING')"),
        ),
        Index("ix_runs_status_available", "status", "available_at"),
        Index("ix_runs_locked_until", "locked_until"),
        Index(
            "uq_runs_execution_request",
            "execution_request_id",
            unique=True,
            sqlite_where=text("execution_request_id IS NOT NULL"),
            postgresql_where=text("execution_request_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("run"))
    turn_id: Mapped[str] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), index=True
    )
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default=RunStatus.QUEUED.value, index=True)
    available_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    answer_message_id: Mapped[str | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), index=True
    )
    provider: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(80))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    # Agent Runtime 扩展：trace 跨 attempt 稳定；execution marker 保证同 attempt 只投递一次。
    trace_id: Mapped[str | None] = mapped_column(String(64), index=True)
    execution_dispatched_at: Mapped[datetime | None] = mapped_column(DateTime)
    execution_request_id: Mapped[str | None] = mapped_column(String(64))
    lease_token: Mapped[str | None] = mapped_column(String(64))
    outcome_type: Mapped[str | None] = mapped_column(String(24))
    handoff_reason: Mapped[str | None] = mapped_column(Text)
    diagnostics: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    citations: Mapped[list["Citation"]] = relationship(
        order_by="Citation.rank",
        lazy="selectin",
    )


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        Index(
            "uq_tickets_active_per_conversation",
            "conversation_id",
            unique=True,
            sqlite_where=text(
                "conversation_id IS NOT NULL AND status IN ('OPEN', 'IN_PROGRESS', 'WAITING_USER')"
            ),
            postgresql_where=text(
                "conversation_id IS NOT NULL AND status IN ('OPEN', 'IN_PROGRESS', 'WAITING_USER')"
            ),
        ),
        # 一个工单群只对应一张工单；PENDING 也占用 chat_id，三路信号收敛到同一行。
        Index(
            "uq_tickets_chat_id",
            "chat_id",
            unique=True,
            sqlite_where=text("chat_id IS NOT NULL"),
            postgresql_where=text("chat_id IS NOT NULL"),
        ),
        Index("ix_tickets_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("ticket")
    )
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    turn_id: Mapped[str | None] = mapped_column(
        ForeignKey("turns.id", ondelete="SET NULL"), index=True
    )
    message_id: Mapped[str | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), index=True
    )
    # PENDING 工单尚未确定 owner；BOUND 后绑定且不再变更。
    # owner_user_id 保留回调中的 open_id，用于内部兼容与审计；
    # 飞书跨应用身份判定以 requester_union_id 为准。
    owner_user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    requester_union_id: Mapped[str | None] = mapped_column(String(64), index=True)
    requester_name: Mapped[str | None] = mapped_column(String(128))
    # 值班同学名单只用于审计/展示；值班同学非 @ 机器人时不免 @。
    oncall_union_ids: Mapped[list[str] | None] = mapped_column(JSON)
    # 工单群绑定：一个 chat_id 一张工单，绑定后才有 Conversation。
    chat_id: Mapped[str | None] = mapped_column(String(128))
    group_name: Mapped[str | None] = mapped_column(String(200))
    group_created_at: Mapped[datetime | None] = mapped_column(DateTime)
    bind_status: Mapped[str] = mapped_column(
        String(20), default=TicketBindStatus.PENDING.value, index=True
    )
    bind_source: Mapped[str | None] = mapped_column(String(20))
    bound_at: Mapped[datetime | None] = mapped_column(DateTime)
    category: Mapped[str] = mapped_column(
        String(30), default=TicketCategory.OTHER.value, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default=TicketStatus.OPEN.value, index=True)
    priority: Mapped[str] = mapped_column(
        String(20), default=TicketPriority.NORMAL.value
    )
    summary: Mapped[str] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    resolution: Mapped[str | None] = mapped_column(Text)
    assignee_ref: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)


class Citation(Base):
    __tablename__ = "citations"
    __table_args__ = (Index("uq_citations_run_rank", "run_id", "rank", unique=True),)

    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("cite")
    )
    run_id: Mapped[str] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    # 以下为快照字段：文档后续变更不影响历史引用。
    source_type: Mapped[str] = mapped_column(String(20))
    source_id: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(255))
    doc_version: Mapped[str] = mapped_column(String(64))
    snippet: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(1024))
    rank: Mapped[int] = mapped_column(Integer, default=1)
    score: Mapped[float | None] = mapped_column(Float)
    # Agent Runtime 证据快照扩展；旧数据在迁移中回填 LEGACY_* 值，不推定公开。
    evidence_kind: Mapped[str] = mapped_column(String(30), default="LEGACY")
    visibility: Mapped[str] = mapped_column(String(30), default="LEGACY_UNKNOWN")
    trust: Mapped[str] = mapped_column(String(20), default="UNVERIFIED")
    observed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    tool_call_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RunEvent(Base):
    """Run 事件追加表：Session Service 是唯一持久化所有者。

    ``seq`` 在 turn 范围内单调递增（跨 attempt），是用户可见投影的唯一顺序；
    ``(run_id, client_seq)`` 用于诊断 attempt 内缺口。本表不是第二套状态机，
    Run / Attempt 的权威状态仍由 ``runs`` 维护。
    """

    __tablename__ = "run_events"
    __table_args__ = (
        Index("uq_run_events_run_client_seq", "run_id", "client_seq", unique=True),
        Index("uq_run_events_turn_seq", "turn_id", "seq", unique=True),
        Index("ix_run_events_turn_seq", "turn_id", "seq"),
        Index("ix_run_events_run_client_seq", "run_id", "client_seq"),
        Index("ix_run_events_type_created", "event_type", "created_at"),
    )

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    turn_id: Mapped[str] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[str] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    attempt_no: Mapped[int] = mapped_column(Integer)
    client_seq: Mapped[int] = mapped_column(Integer)
    seq: Mapped[int] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AnswerClaim(Base):
    """最终回答的结构化 claim；与 run 的最终 assistant message 同属 finish 事务。"""

    __tablename__ = "answer_claims"
    __table_args__ = (
        Index("uq_answer_claims_run_claim", "run_id", "claim_id", unique=True),
        Index("uq_answer_claims_run_position", "run_id", "position", unique=True),
        Index("ix_answer_claims_run_position", "run_id", "position"),
        Index("ix_answer_claims_kind", "kind"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("claim"))
    run_id: Mapped[str] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    claim_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ClaimCitation(Base):
    """Claim 与 citation（证据快照）的多对多关系。"""

    __tablename__ = "claim_citations"
    __table_args__ = (
        Index(
            "uq_claim_citations_claim_citation",
            "answer_claim_id",
            "citation_id",
            unique=True,
        ),
        Index("ix_claim_citations_citation", "citation_id"),
    )

    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("cc")
    )
    answer_claim_id: Mapped[str] = mapped_column(
        ForeignKey("answer_claims.id", ondelete="CASCADE"), index=True
    )
    citation_id: Mapped[str] = mapped_column(
        ForeignKey("citations.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class HandoffOutbox(Base):
    """HANDOFF 副作用的可靠 outbox；finish 事务只写意图，事务外执行转人工。

    MVP ``agent_handoff_enabled=false`` 时不插入任何记录。
    """

    __tablename__ = "handoff_outbox"
    __table_args__ = (
        Index("ix_handoff_outbox_status_available", "status", "available_at"),
        Index("ix_handoff_outbox_status_locked", "status", "locked_until"),
        Index("ix_handoff_outbox_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("houtbox")
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), unique=True
    )
    turn_id: Mapped[str] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime)
    ticket_id: Mapped[str | None] = mapped_column(String(64))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
