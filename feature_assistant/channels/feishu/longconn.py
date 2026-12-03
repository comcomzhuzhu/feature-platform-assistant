"""飞书长连接（WebSocket）事件入口。

开启 ``FEISHU_LONG_CONNECTION_ENABLED=true`` 后，应用主动连接飞书网关接收事件，
不再需要公网 Request URL；适合内网机器或临时隧道域名频繁变化的场景。

实现要点：
- SDK 的回调是同步函数，运行在独立线程的事件循环里；这里把 SDK 事件对象还原成
  与 webhook 完全一致的事件字典，再交给 ``process_feishu_event``，两种入口共享
  同一套触发、幂等与落库逻辑。
- 处理完成（落库）后才返回 ACK；处理失败向上抛出，让飞书按其策略重试。
- ``lark_oapi`` 在导入时会绑定当前事件循环，因此必须在长连接线程内先建循环再导入。
"""

import asyncio
import json
import logging
import threading
import time
from typing import TYPE_CHECKING, Any

from feature_assistant.channels.feishu.cards import card_action_response
from feature_assistant.channels.feishu.events import process_feishu_event
from feature_assistant.common.settings import Settings

if TYPE_CHECKING:
    from lark_oapi.event.dispatcher_handler import EventDispatcherHandler

logger = logging.getLogger(__name__)

# 飞书要求长连接事件在 3 秒内处理完成，否则超时重推；这里留 0.5 秒余量。
_HANDLER_TIMEOUT_SECONDS = 2.5


def sdk_event_to_payload(event: Any) -> dict:
    """把 SDK 事件对象序列化成 webhook 事件的原始结构。

    Args:
        event: ``lark_oapi`` 事件模型实例。

    Returns:
        与 HTTP 回调 body 一致的字典；序列化失败时返回空字典。
    """
    from lark_oapi.core.json import JSON

    raw = JSON.marshal(event)
    if not raw:
        return {}
    payload = json.loads(raw)
    return payload if isinstance(payload, dict) else {}


def _submit(
    app_loop: asyncio.AbstractEventLoop, settings: Settings, event: Any
) -> dict | None:
    """把事件提交回应用主循环处理，并等待落库完成。

    Returns:
        卡片操作返回的原地更新卡片 JSON；其他事件返回 ``None``。

    Raises:
        Exception: 处理失败时原样抛出，由 SDK 回 500 让飞书重试。
    """
    payload = sdk_event_to_payload(event)
    if not payload:
        logger.warning(
            "长连接事件序列化失败，已忽略：event_class=%s", type(event).__name__
        )
        return None
    header = payload.get("header") or {}
    event_type = header.get("event_type") or "unknown"
    message = (payload.get("event") or {}).get("message") or {}
    logger.info(
        "长连接收到事件：type=%s event_id=%s message_id=%s",
        event_type,
        header.get("event_id"),
        message.get("message_id"),
    )
    started = time.perf_counter()
    try:
        future = asyncio.run_coroutine_threadsafe(
            process_feishu_event(payload, settings), app_loop
        )
        return future.result(timeout=_HANDLER_TIMEOUT_SECONDS)
    except Exception:
        logger.exception("飞书长连接事件处理失败：type=%s", event_type)
        raise
    finally:
        logger.info(
            "长连接事件处理完成：type=%s elapsed_ms=%.0f",
            event_type,
            (time.perf_counter() - started) * 1000,
        )


def build_dispatcher(
    settings: Settings, app_loop: asyncio.AbstractEventLoop
) -> "EventDispatcherHandler":
    """构造事件分发器：消息接收、撤回、卡片回调三类事件。"""
    import lark_oapi as lark
    from lark_oapi.event.callback.model.p2_card_action_trigger import (
        P2CardActionTriggerResponse,
    )

    def on_message(event: Any) -> None:
        _submit(app_loop, settings, event)

    def on_recalled(event: Any) -> None:
        _submit(app_loop, settings, event)

    def on_card_action(event: Any) -> Any:
        card = _submit(app_loop, settings, event)
        return P2CardActionTriggerResponse(card_action_response(card))

    return (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message)
        .register_p2_im_message_recalled_v1(on_recalled)
        .register_p2_card_action_trigger(on_card_action)
        .build()
    )


def start_long_connection(
    settings: Settings, app_loop: asyncio.AbstractEventLoop
) -> threading.Thread | None:
    """启动守护线程维持长连接。

    Args:
        settings: 应用配置，需开启 ``feishu_long_connection_enabled`` 且提供应用凭证。
        app_loop: FastAPI 运行中的事件循环，用于回调 ``process_feishu_event``。

    Returns:
        已启动的线程；未启用或缺少 ``FEISHU_APP_ID`` / ``FEISHU_APP_SECRET`` 时返回 None。
    """
    if not settings.feishu_long_connection_enabled:
        return None
    if not settings.feishu_app_id or not settings.feishu_app_secret:
        logger.warning(
            "已开启飞书长连接，但缺少 FEISHU_APP_ID / FEISHU_APP_SECRET，跳过启动"
        )
        return None

    def _run() -> None:
        # 先绑定独立循环再导入 SDK：SDK 模块导入时会缓存当前事件循环。
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        logger.info("长连接线程已启动：独立事件循环就绪")
        try:
            import lark_oapi as lark

            dispatcher = build_dispatcher(settings, app_loop)
            logger.info(
                "长连接事件已注册：im.message.receive_v1 / "
                "im.message.recalled_v1 / card.action.trigger"
            )
            client = lark.ws.Client(
                settings.feishu_app_id,
                settings.feishu_app_secret,
                event_handler=dispatcher,
                log_level=lark.LogLevel.INFO,
            )
            logger.info("飞书长连接客户端启动，等待握手：app_id=%s", settings.feishu_app_id)
            client.start()
        except Exception:
            logger.exception("飞书长连接异常退出")

    thread = threading.Thread(target=_run, name="feishu-longconn", daemon=True)
    thread.start()
    return thread
