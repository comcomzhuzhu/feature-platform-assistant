"""会话生命周期：RESOLVED / CLOSED 与关闭时取消未执行轮次。"""

from httpx import AsyncClient


async def _patch_status(client: AsyncClient, conversation_id: str, status: str):
    return await client.patch(
        f"/api/v1/chat/conversations/{conversation_id}/status",
        json={"status": status},
        headers={"X-User-Id": "algo-a"},
    )


async def test_conversation_status_transitions(client: AsyncClient, ask) -> None:
    asked = await ask("user_age 的单位？")
    conversation_id = asked["conversation_id"]

    resolved = await _patch_status(client, conversation_id, "RESOLVED")
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "RESOLVED"

    reopened = await _patch_status(client, conversation_id, "ACTIVE")
    assert reopened.status_code == 200
    assert reopened.json()["status"] == "ACTIVE"

    closed = await _patch_status(client, conversation_id, "CLOSED")
    assert closed.status_code == 200
    assert closed.json()["status"] == "CLOSED"

    invalid = await _patch_status(client, conversation_id, "ACTIVE")
    assert invalid.status_code == 400


async def test_closing_cancels_unstarted_turns(client: AsyncClient, ask) -> None:
    asked = await ask("user_age 的单位？")
    closed = await _patch_status(client, asked["conversation_id"], "CLOSED")
    assert closed.status_code == 200

    turn = (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers={"X-User-Id": "algo-a"},
        )
    ).json()
    assert turn["status"] == "CANCELLED"
    assert turn["runs"][0]["status"] == "CANCELLED"
