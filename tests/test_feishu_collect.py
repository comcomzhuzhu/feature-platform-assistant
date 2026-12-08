"""飞书群聊：COLLECTING 合并、入站幂等、会话内串行排队。"""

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


async def test_collecting_merges_messages_and_is_idempotent(
    client: AsyncClient,
    ingest,
    close_due,
    worker: RunWorker,
) -> None:
    first = await ingest("请问 user_gender", external_message_id="om_1")
    second = await ingest("它的单位是什么", external_message_id="om_2")
    assert first["turn_id"] == second["turn_id"]
    assert first["turn_status"] == "COLLECTING"
    assert first["run_id"] is None

    # 同一 external_message_id 重复投递：返回既有消息，不新增记录
    duplicated = await ingest("它的单位是什么", external_message_id="om_2")
    assert duplicated["message_id"] == second["message_id"]
    assert duplicated["turn_id"] == second["turn_id"]

    turn = await _get_turn(client, first["turn_id"])
    assert len(turn["messages"]) == 2
    assert turn["message_count"] == 2

    assert await close_due() == 1
    turn = await _get_turn(client, first["turn_id"])
    assert turn["status"] == "QUEUED"
    assert turn["merged_question"] == "请问 user_gender\n它的单位是什么"
    assert len(turn["runs"]) == 1
    assert turn["runs"][0]["status"] == "QUEUED"
    assert turn["runs"][0]["attempt_no"] == 1

    assert await worker.run_once() is True
    turn = await _get_turn(client, first["turn_id"])
    assert turn["status"] == "COMPLETED"
    assert len(turn["messages"]) == 3
    outbound = turn["messages"][-1]
    assert outbound["direction"] == "OUTBOUND"
    # 飞书回答先落库为 PENDING，由渠道层发送后置 SENT
    assert outbound["status"] == "PENDING"
    assert turn["runs"][0]["status"] == "SUCCEEDED"


async def test_conversation_serializes_turns(
    client: AsyncClient,
    ingest,
    close_due,
    claim,
    finish,
) -> None:
    await ingest("第一问", external_message_id="om_a")
    assert await close_due() == 1
    await ingest("第二问", external_message_id="om_b")
    assert await close_due() == 1

    first_claim = await claim()
    assert first_claim is not None
    # 同一会话已有 RUNNING，第二轮的 run 不得被领取
    assert await claim() is None

    await finish(
        first_claim.run_id,
        AssistantReply(answer="第一问的回答", citations=[]),
    )
    second_claim = await claim()
    assert second_claim is not None
    assert second_claim.turn_id != first_claim.turn_id

    first_turn = await _get_turn(client, first_claim.turn_id)
    second_turn = await _get_turn(client, second_claim.turn_id)
    assert first_turn["status"] == "COMPLETED"
    assert first_turn["runs"][0]["status"] == "SUCCEEDED"
    assert second_turn["status"] == "RUNNING"
