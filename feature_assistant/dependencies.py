"""FastAPI 依赖装配。"""

from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from feature_assistant.common.settings import get_settings
from feature_assistant.infrastructure.db import get_session
from feature_assistant.schemas import CurrentUser
from feature_assistant.services.auth import decode_user_token, resolve_bearer_token
from feature_assistant.services.conversation_service import ConversationService
from feature_assistant.services.eval_session_service import EvalSessionService
from feature_assistant.services.handoff_service import HandoffService
from feature_assistant.services.ticket_service import TicketService

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_current_user(
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> CurrentUser:
    """校验 Web 请求的 Bearer JWT；不再接受可伪造的用户 ID 请求头。"""
    settings = get_settings()
    return decode_user_token(resolve_bearer_token(authorization), settings)


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def get_conversation_service(session: SessionDep) -> ConversationService:
    return ConversationService(session)


ConversationServiceDep = Annotated[ConversationService, Depends(get_conversation_service)]


def get_handoff_service(session: SessionDep) -> HandoffService:
    return HandoffService(session)


HandoffServiceDep = Annotated[HandoffService, Depends(get_handoff_service)]


def get_ticket_service(session: SessionDep) -> TicketService:
    return TicketService(session)


TicketServiceDep = Annotated[TicketService, Depends(get_ticket_service)]


def get_eval_session_service(session: SessionDep) -> EvalSessionService:
    return EvalSessionService(session)


EvalSessionServiceDep = Annotated[
    EvalSessionService, Depends(get_eval_session_service)
]
