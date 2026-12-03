"""飞书长连接入口：SDK 事件还原与启动开关。"""

import asyncio
import json

from lark_oapi.api.im.v1.model.p2_im_message_recalled_v1 import P2ImMessageRecalledV1
from lark_oapi.api.im.v1.model.p2_im_message_receive_v1 import P2ImMessageReceiveV1
from lark_oapi.core.json import JSON

from feature_assistant.channels.feishu.events import (
    parse_message_event,
    parse_recalled_message_id,
)
from feature_assistant.channels.feishu.longconn import (
    sdk_event_to_payload,
    start_long_connection,
)
from feature_assistant.common.settings import Settings

_RAW_MESSAGE = {
    "schema": "2.0",
    "header": {
        "event_id": "ev_1",
        "event_type": "im.message.receive_v1",
        "create_time": "1700000000000",
        "token": "test-token",
        "app_id": "cli_test",
        "tenant_key": "tk",
    },
    "event": {
        "sender": {
            "sender_id": {"open_id": "ou_a", "union_id": "un_1", "user_id": "uid_1"},
            "sender_type": "user",
            "tenant_key": "tk",
        },
        "message": {
            "message_id": "om_1",
            "root_id": "",
            "parent_id": "",
            "create_time": "1700000000000",
            "chat_id": "oc_1",
            "chat_type": "group",
            "message_type": "text",
            "content": json.dumps({"text": "@_user_1 请问单位"}, ensure_ascii=False),
            "mentions": [
                {
                    "key": "@_user_1",
                    "id": {"open_id": "ou_bot", "union_id": "un_2", "user_id": "uid_2"},
                    "name": "AI",
                    "tenant_key": "tk",
                }
            ],
        },
    },
}


def test_sdk_message_event_matches_webhook_shape() -> None:
    event = JSON.unmarshal(json.dumps(_RAW_MESSAGE), P2ImMessageReceiveV1)
    payload = sdk_event_to_payload(event)

    parsed = parse_message_event(payload, bot_open_id="ou_bot")
    assert parsed is not None
    assert parsed.message_id == "om_1"
    assert parsed.chat_id == "oc_1"
    assert parsed.external_ref == "oc_1"
    assert parsed.thread_ref == "oc_1:om_1"
    assert parsed.sender_type == "user"
    assert parsed.mentioned_bot is True
    assert parsed.text == "请问单位"


def test_sdk_recalled_event_matches_webhook_shape() -> None:
    raw = {
        "schema": "2.0",
        "header": {
            "event_id": "ev_2",
            "event_type": "im.message.recalled_v1",
            "token": "test-token",
        },
        "event": {"message_id": "om_1"},
    }
    event = JSON.unmarshal(json.dumps(raw), P2ImMessageRecalledV1)
    payload = sdk_event_to_payload(event)
    assert parse_recalled_message_id(payload) == "om_1"


async def test_long_connection_disabled_returns_none() -> None:
    settings = Settings(
        feishu_long_connection_enabled=False,
        feishu_app_id="cli_test",
        feishu_app_secret="secret",
    )
    assert start_long_connection(settings, asyncio.get_running_loop()) is None


async def test_long_connection_without_credentials_returns_none() -> None:
    settings = Settings(
        feishu_long_connection_enabled=True,
        feishu_app_id=None,
        feishu_app_secret=None,
    )
    assert start_long_connection(settings, asyncio.get_running_loop()) is None
