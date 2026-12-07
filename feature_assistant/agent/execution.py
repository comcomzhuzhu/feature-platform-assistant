"""Session Service 侧构造 AgentRequest；执行由独立 AI-Service 完成。"""

from __future__ import annotations

from datetime import timedelta

from feature_assistant.common.settings import Settings
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas.agent_runtime import (
    AgentRequest,
    HistoryMessage,
    PrincipalContext,
    RequestScope,
)
from feature_assistant.services.run_service import ClaimedRun


def _history_messages(history: list[str]) -> list[HistoryMessage]:
    messages: list[HistoryMessage] = []
    for item in history[-20:]:
        if not item.strip():
            continue
        question, _, answer = item.partition("\nA: ")
        messages.append(
            HistoryMessage(
                role="user",
                content=question.removeprefix("Q: ")[:8000],
            )
        )
        if answer.strip():
            messages.append(HistoryMessage(role="assistant", content=answer[:8000]))
    return messages


def build_agent_request(
    claimed: ClaimedRun,
    *,
    history: list[str],
    inputs: list[str] | None = None,
    settings: Settings,
) -> AgentRequest:
    """由 ClaimedRun 构造不可由模型伪造的 AgentRequest。"""
    deadline = utcnow() + timedelta(
        seconds=max(5, settings.effective_run_lease_seconds - 10)
    )
    return AgentRequest(
        request_id=claimed.run_id,
        trace_id=claimed.trace_id or claimed.turn_id,
        turn_id=claimed.turn_id,
        run_id=claimed.run_id,
        attempt_no=claimed.attempt_no,
        conversation_id=claimed.conversation_id,
        question=claimed.question or "（空问题）",
        history=_history_messages(history),
        inputs=(inputs or [])[:100],
        feature_selection=claimed.feature_selection,
        principal=PrincipalContext(
            principal_id=claimed.owner_user_id or "unknown",
            principal_type="user",
            permission_codes=list(settings.agent_default_permission_codes),
        ),
        scope=RequestScope(
            feature_domains=list(settings.agent_feature_domains),
            resource_ids=list(settings.agent_resource_ids),
            allowed_source_types=list(settings.agent_allowed_source_types),
        ),
        locale="zh-CN",
        deadline_at=deadline,
        cancellation_ref=f"run:{claimed.run_id}",
    )
