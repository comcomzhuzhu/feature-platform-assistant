"""Web latest-wins：新提问作废旧轮次，执行中的结果整体丢弃。"""

from httpx import AsyncClient

from feature_assistant.schemas import AssistantReply
from feature_assistant.worker.run_worker import RunWorker
from tests.auth_helpers import auth_headers


async def _get_turn(client: AsyncClient, turn_id: str, user_id: str = "algo-a") -> dict:
    response = await client.get(
        f"/api/v1/chat/turns/{turn_id}", headers=auth_headers(user_id)
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_new_question_supersedes_queued_turn(
    client: AsyncClient,
    ask,
    worker: RunWorker,
) -> None:
    first = await ask("第一问：user_age 的单位？")
    second = await ask("第二问：user_city 在哪个表？")

    detail = (
        await client.get(
            f"/api/v1/chat/conversations/{first['conversation_id']}",
            headers=auth_headers("algo-a"),
        )
    ).json()
    turns = {item["id"]: item for item in detail["turns"]}
    assert turns[first["turn_id"]]["status"] == "SUPERSEDED"
    assert turns[first["turn_id"]]["superseded_by_turn_id"] == second["turn_id"]
    assert turns[first["turn_id"]]["runs"][0]["status"] == "CANCELLED"
    assert turns[second["turn_id"]]["status"] == "QUEUED"

    assert await worker.run_once() is True
    assert await worker.run_once() is False

    superseded = await _get_turn(client, first["turn_id"])
    assert superseded["status"] == "SUPERSEDED"
    assert superseded["runs"][0]["status"] == "CANCELLED"
    assert [m["direction"] for m in superseded["messages"]] == ["INBOUND"]

    completed = await _get_turn(client, second["turn_id"])
    assert completed["status"] == "COMPLETED"


async def test_running_turn_result_discarded_after_supersede(
    client: AsyncClient,
    ask,
    claim,
    finish,
) -> None:
    first = await ask("第一问：user_age 的单位？")
    claimed = await claim()
    assert claimed is not None
    assert claimed.turn_id == first["turn_id"]

    # 执行期间用户插话，第一轮作废
    await ask("第二问：user_city 在哪个表？")

    # 旧 run 仍持有租约：新轮次不得并发执行
    assert await claim() is None

    await finish(
        claimed.run_id,
        AssistantReply(answer="这条回答不应落库", citations=[]),
    )

    superseded = await _get_turn(client, first["turn_id"])
    assert superseded["status"] == "SUPERSEDED"
    assert superseded["runs"][0]["status"] == "CANCELLED"
    assert superseded["runs"][0]["answer_message_id"] is None
    assert [m["direction"] for m in superseded["messages"]] == ["INBOUND"]
