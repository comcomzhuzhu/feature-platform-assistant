"""工单查询路由。

工单只由工单群绑定链路创建；对外不提供手工建单与状态更新入口。
"""

from fastapi import APIRouter

from feature_assistant.dependencies import CurrentUserDep, TicketServiceDep
from feature_assistant.schemas import TicketDetail

router = APIRouter(prefix="/api/v1/tickets", tags=["tickets"])


@router.get("", response_model=list[TicketDetail])
async def list_tickets_endpoint(
    service: TicketServiceDep,
    user: CurrentUserDep,
) -> list[TicketDetail]:
    return await service.list_for_user(user_id=user.user_id)


@router.get("/{ticket_id}", response_model=TicketDetail)
async def get_ticket_endpoint(
    ticket_id: str,
    service: TicketServiceDep,
    user: CurrentUserDep,
) -> TicketDetail:
    return await service.get(user_id=user.user_id, ticket_id=ticket_id)
