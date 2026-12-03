"""资源归属校验：跨用户一律 404，缺省身份为 dev-user。"""

from httpx import AsyncClient


async def test_turn_and_conversation_are_scoped_to_owner(
    client: AsyncClient,
    ask,
) -> None:
    asked = await ask("user_age 的单位？", user_id="algo-a")

    assert (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers={"X-User-Id": "algo-b"},
        )
    ).status_code == 404
    assert (
        await client.get(
            f"/api/v1/chat/conversations/{asked['conversation_id']}",
            headers={"X-User-Id": "algo-b"},
        )
    ).status_code == 404
    assert (
        await client.get(
            "/api/v1/chat/conversations",
            headers={"X-User-Id": "algo-b"},
        )
    ).json() == []


async def test_missing_header_falls_back_to_dev_user(
    client: AsyncClient,
    ask,
) -> None:
    asked = await ask("没有显式身份时的提问", user_id="dev-user")

    assert (await client.get(f"/api/v1/chat/turns/{asked['turn_id']}")).status_code == 200
    assert (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers={"X-User-Id": "algo-b"},
        )
    ).status_code == 404



