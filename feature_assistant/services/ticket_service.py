"""工单只读查询。

工单不再由对外接口手工创建：飞书路径由工单群绑定链路写入
（``TicketGroupService.ensure_pending_ticket`` / ``bind_ticket_group``）。
``PENDING`` 工单默认不对外展示，绑定后才可见。
"""

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from feature_assistant.common.errors import AppError
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.models.enums import TicketBindStatus
from feature_assistant.models.models import Ticket
from feature_assistant.schemas import TicketDetail


class TicketService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self._session = session
        self._settings = settings or get_settings()

    async def list_for_user(self, *, user_id: str) -> list[TicketDetail]:
        tickets = (
            await self._session.scalars(
                select(Ticket)
                .where(
                    or_(
                        Ticket.owner_user_id == user_id,
                        Ticket.requester_union_id == user_id,
                    ),
                    Ticket.bind_status == TicketBindStatus.BOUND.value,
                )
                .order_by(Ticket.created_at.desc())
            )
        ).all()
        return [TicketDetail.model_validate(item) for item in tickets]

    async def get(self, *, user_id: str, ticket_id: str) -> TicketDetail:
        ticket = await self._get_owned_ticket(user_id=user_id, ticket_id=ticket_id)
        return TicketDetail.model_validate(ticket)

    async def _get_owned_ticket(self, *, user_id: str, ticket_id: str) -> Ticket:
        ticket = await self._session.scalar(
            select(Ticket).where(
                Ticket.id == ticket_id,
                or_(
                    Ticket.owner_user_id == user_id,
                    Ticket.requester_union_id == user_id,
                ),
                Ticket.bind_status == TicketBindStatus.BOUND.value,
            )
        )
        if ticket is None:
            raise AppError("工单不存在或无权访问", status_code=404)
        return ticket
