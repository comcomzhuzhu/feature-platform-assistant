"""问答主链路：健康检查、web 提问 -> worker -> 完成、消息与引用落库、CORS。"""

from httpx import AsyncClient

from feature_assistant import __version__
from feature_assistant.worker.run_worker import RunWorker


async def test_healthz(client: AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["version"] == __version__
    assert payload["feishu_event_mode"] in ("webhook", "long_connection")
    assert payload["worker_enabled"] is False
    assert payload["model_provider"] == "placeholder"
    assert payload["retrieval_provider"] == "placeholder"


async def test_web_ask_then_worker_completes_turn(
    client: AsyncClient,
    ask,
    worker: RunWorker,
) -> None:
    question = "user_gender 这个特征的定义和单位是什么？"
    asked = await ask(question, user_id="algo-a")
    assert asked["turn_status"] == "QUEUED"
    assert asked["run_id"]
    assert asked["message_id"]

    assert await worker.run_once() is True

    turn = (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers={"X-User-Id": "algo-a"},
        )
    ).json()
    assert turn["status"] == "COMPLETED"
    assert turn["merged_question"] == question
    assert turn["message_count"] == 1

    assert len(turn["messages"]) == 2
    inbound, outbound = turn["messages"]
    assert inbound["direction"] == "INBOUND"
    assert inbound["content"] == question
    assert inbound["status"] == "RECEIVED"
    assert outbound["direction"] == "OUTBOUND"
    assert outbound["sender_type"] == "BOT"
    assert "【占位回答】" not in outbound["content"]
    assert "当前资料未能核实这个问题" in outbound["content"]
    assert outbound["status"] == "SENT"

    assert len(turn["runs"]) == 1
    run = turn["runs"][0]
    assert run["status"] == "SUCCEEDED"
    assert run["attempt_no"] == 1
    assert run["answer_message_id"] == outbound["id"]
    assert run["locked_until"] is None
    assert run["last_error"] is None
    assert run["citations"] == []

    detail = (
        await client.get(
            f"/api/v1/chat/conversations/{asked['conversation_id']}",
            headers={"X-User-Id": "algo-a"},
        )
    ).json()
    assert [item["id"] for item in detail["turns"]] == [asked["turn_id"]]
    assert len(detail["messages"]) == 2

    conversations = (
        await client.get(
            "/api/v1/chat/conversations",
            headers={"X-User-Id": "algo-a"},
        )
    ).json()
    assert [item["id"] for item in conversations] == [asked["conversation_id"]]


async def test_cors_preflight_allowed(client: AsyncClient) -> None:
    response = await client.options(
        "/api/v1/chat/messages",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
