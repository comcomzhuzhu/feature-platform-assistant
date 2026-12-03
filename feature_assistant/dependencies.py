"""FastAPI 依赖装配。"""

from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from feature_assistant.common.settings import get_settings
from feature_assistant.infrastructure.db import get_session
from feature_assistant.schemas import CurrentUser
from feature_assistant.services.auth import resolve_current_user
from feature_assistant.services.conversation_service import ConversationService
from feature_assistant.services.handoff_service import HandoffService
from feature_assistant.services.ticket_service import TicketService

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_current_user(
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
) -> CurrentUser:
    settings = get_settings()
    if settings.auth_mode == "disabled":
        return CurrentUser(user_id=settings.dev_user_id)
    return resolve_current_user(
        x_user_id=x_user_id,
        default_user_id=settings.dev_user_id,
    )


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
