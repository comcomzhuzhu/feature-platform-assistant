"""工单查询：只读接口、PENDING 不对外展示、绑定后按 owner 可见。"""

from httpx import AsyncClient

from feature_assistant.common.settings import get_settings
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.enums import TicketBindSource
from feature_assistant.services.ticket_group_service import TicketGroupService
from tests.auth_helpers import auth_headers


async def test_manual_ticket_endpoints_are_removed(client: AsyncClient) -> None:
    created = await client.post(
        "/api/v1/tickets",
        json={"summary": "手工建单已删除"},
        headers=auth_headers("algo-a"),
    )
    assert created.status_code == 405

    updated = await client.patch(
        "/api/v1/tickets/ticket_x/status",
        json={"status": "RESOLVED"},
        headers=auth_headers("algo-a"),
    )
    assert updated.status_code in (404, 405)


async def test_pending_ticket_hidden_until_bound(
    client: AsyncClient, bind_group
) -> None:
    async with SessionFactory() as session:
        ticket = await TicketGroupService(session, get_settings()).ensure_pending_ticket(
            "chat_query", source=TicketBindSource.GROUP_EVENT, group_name="工单-查询"
        )
        await session.commit()
        ticket_id = ticket.id

    listed = await client.get("/api/v1/tickets", headers=auth_headers("ou_a"))
    assert listed.status_code == 200
    assert listed.json() == []
    detail = await client.get(
        f"/api/v1/tickets/{ticket_id}", headers=auth_headers("ou_a")
    )
    assert detail.status_code == 404

    await bind_group("chat_query", "ou_a")

    listed = await client.get("/api/v1/tickets", headers=auth_headers("ou_a"))
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    bound = listed.json()[0]
    assert bound["id"] == ticket_id
    assert bound["bind_status"] == "BOUND"
    assert bound["owner_user_id"] == "ou_a"
    assert bound["chat_id"] == "chat_query"

    other = await client.get("/api/v1/tickets", headers=auth_headers("ou_b"))
    assert other.json() == []


async def test_ticket_can_be_queried_by_requester_union_id(
    client: AsyncClient, bind_group
) -> None:
    await bind_group("chat_union_query", "ou_bot1_owner", union_id="on_owner")
    listed = await client.get("/api/v1/tickets", headers=auth_headers("on_owner"))
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["requester_union_id"] == "on_owner"
    assert listed.json()[0]["requester_name"] is None

    conversations = await client.get(
        "/api/v1/chat/conversations", headers=auth_headers("on_owner")
    )
    assert conversations.status_code == 200
    assert len(conversations.json()) == 1
    assert conversations.json()[0]["owner_union_id"] == "on_owner"

    other = await client.get("/api/v1/tickets", headers=auth_headers("on_other"))
    assert other.json() == []
