"""会话生命周期：RESOLVED / CLOSED 与关闭时取消未执行轮次。"""

import pytest
from httpx import AsyncClient

from feature_assistant.common.errors import (
    CLOSED_CONVERSATION_GUIDANCE,
    ConversationClosedError,
)
from feature_assistant.models.models import Conversation
from feature_assistant.services.conversation_service import ConversationService
from tests.auth_helpers import auth_headers


def test_closed_guidance_is_terminal_and_directs_to_new_group_or_oncall() -> None:
    assert "新建工单群或联系值班" in CLOSED_CONVERSATION_GUIDANCE
    assert "新线程" not in CLOSED_CONVERSATION_GUIDANCE
    conversation = Conversation(status="CLOSED")
    with pytest.raises(ConversationClosedError) as exc:
        ConversationService._ensure_open(conversation)
    assert exc.value.status_code == 409
    assert exc.value.message == CLOSED_CONVERSATION_GUIDANCE


async def _patch_status(client: AsyncClient, conversation_id: str, status: str):
    return await client.patch(
        f"/api/v1/chat/conversations/{conversation_id}/status",
        json={"status": status},
        headers=auth_headers("algo-a"),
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

    rejected = await client.post(
        "/api/v1/chat/messages",
        json={"question": "关闭后再问", "conversation_id": conversation_id},
        headers=auth_headers("algo-a"),
    )
    assert rejected.status_code == 409
    assert "新建工单群或联系值班" in rejected.json()["detail"]
    assert "新线程" not in rejected.json()["detail"]


async def test_closing_cancels_unstarted_turns(client: AsyncClient, ask) -> None:
    asked = await ask("user_age 的单位？")
    closed = await _patch_status(client, asked["conversation_id"], "CLOSED")
    assert closed.status_code == 200

    turn = (
        await client.get(
            f"/api/v1/chat/turns/{asked['turn_id']}",
            headers=auth_headers("algo-a"),
        )
    ).json()
    assert turn["status"] == "CANCELLED"
    assert turn["runs"][0]["status"] == "CANCELLED"
