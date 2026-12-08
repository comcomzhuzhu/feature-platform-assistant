"""资源归属校验：跨用户一律 404，缺少 JWT 为 401。"""

from httpx import AsyncClient
from tests.auth_helpers import auth_headers


async def test_turn_and_conversation_are_scoped_to_owner(
    client: AsyncClient,
    ask,
) -> None:
    asked = await ask("user_age 的单位？", user_id="algo-a")

    assert (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers=auth_headers("algo-b"),
        )
    ).status_code == 404
    assert (
        await client.get(
            f"/api/v1/chat/conversations/{asked['conversation_id']}",
            headers=auth_headers("algo-b"),
        )
    ).status_code == 404
    assert (
        await client.get(
            "/api/v1/chat/conversations",
            headers=auth_headers("algo-b"),
        )
    ).json() == []


async def test_missing_or_spoofed_identity_is_rejected(
    client: AsyncClient,
    ask,
) -> None:
    asked = await ask("有效 JWT 的提问", user_id="algo-a")

    assert (
        await client.get(f"/api/v1/chat/turns/{asked['turn_id']}")
    ).status_code == 401
    assert (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers={"X-User-Id": "algo-a"},
        )
    ).status_code == 401
    assert (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers=auth_headers("algo-b"),
        )
    ).status_code == 404



