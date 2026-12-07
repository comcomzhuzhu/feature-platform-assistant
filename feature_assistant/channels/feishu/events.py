"""飞书消息事件解析与入库。

工单群规则（2026-12-02 设计）：
- 只有已绑定（Ticket.bind_status=BOUND）的工单群才创建会话、进入 AI；
- 无工单的群只登记 PENDING 工单，不建 Conversation、不落消息；
- owner 所有消息都接收，其他成员必须 @；机器人消息忽略；
- 群解散 / 助手被移出关闭工单与会话；关单只由空闲卡片点击触发。
私聊仍按 chat_id 直接触发。
"""

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select

from feature_assistant.channels.feishu.cards import (
    csat_card,
    csat_submitted_card,
    status_card,
)
from feature_assistant.channels.feishu.client import FeishuClient
from feature_assistant.common import metrics
from feature_assistant.common.errors import (
    AppError,
    ConversationClosedError,
    ConversationHandedOffError,
)
from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.enums import (
    ChannelType,
    ConversationStatus,
    MessageDirection,
    MessageStatus,
    TicketBindSource,
    TicketBindStatus,
)
from feature_assistant.models.models import Conversation, Message, Turn
from feature_assistant.schemas import (
    AskRequest,
    ConversationResolveRequest,
    CsatSubmitRequest,
    FeatureSelectionRequest,
)
from feature_assistant.services.conversation_service import (
    FEATURE_SELECTION_QUESTION,
    ConversationService,
    is_conversation_owner,
)
from feature_assistant.services.feature_selection import (
    FeatureSelectionError,
    selection_request_ref,
)
from feature_assistant.services.handoff_service import HandoffService
from feature_assistant.services.ticket_group_service import TicketGroupService

logger = logging.getLogger(__name__)

COLLECT_KEYWORDS = {"/收集"}

_USER_NAME_CACHE: dict[str, str] = {}
_NAME_CLIENTS: dict[str, FeishuClient] = {}
# 姓名是展示增强，不能拖慢事件 ACK；超时后回退 open_id。
_NAME_LOOKUP_TIMEOUT_SECONDS = 1.0

_CHAT_LIFECYCLE_EVENTS = {
    "im.chat.member.bot.added_v1",
    "im.chat.member.bot.deleted_v1",
    "im.chat.disbanded_v1",
}


async def _resolve_sender_name(settings: Settings, open_id: str) -> str | None:
    """优先用缓存/通讯录姓名；未授权时返回 None，展示层回退 open_id。"""
    cached = _USER_NAME_CACHE.get(open_id)
    if cached:
        return cached
    key = f"{settings.feishu_app_id}:{settings.feishu_app_secret}"
    client = _NAME_CLIENTS.get(key)
    if client is None:
        client = build_feishu_client(settings)
        if client is None:
            return None
        _NAME_CLIENTS[key] = client
    try:
        name = await asyncio.wait_for(
            client.get_user_name(open_id=open_id),
            timeout=_NAME_LOOKUP_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001
        logger.info("获取飞书用户姓名失败或超时：%s", exc)
        return None
    if name:
        _USER_NAME_CACHE[open_id] = name
    return name


@dataclass(frozen=True)
class FeishuMessageEvent:
    message_id: str
    chat_id: str
    external_ref: str
    thread_ref: str
    sender_ref: str
    sender_union_id: str | None
    text: str
    message_type: str
    event_time: datetime | None
    mentioned_bot: bool
    channel: ChannelType
    sender_type: str


def _parse_event_time(message: dict, header: dict) -> datetime | None:
    """飞书 create_time 是毫秒时间戳字符串；统一转 naive UTC。"""
    raw = message.get("create_time") or header.get("create_time")
    if raw is None:
        return None
    try:
        millis = int(raw)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(millis / 1000, tz=timezone.utc).replace(tzinfo=None)


def parse_message_event(
    payload: dict, *, bot_open_id: str | None
) -> FeishuMessageEvent | None:
    header = payload.get("header") or {}
    if header.get("event_type") != "im.message.receive_v1":
        return None

    event = payload.get("event") or {}
    message = event.get("message") or {}
    sender = event.get("sender") or {}
    sender_type = str(sender.get("sender_type") or "")
    if sender_type != "user":
        logger.info(
            "忽略飞书消息：sender_type=%s message_id=%s",
            sender_type,
            message.get("message_id"),
        )
        return None

    message_id = message.get("message_id")
    chat_id = message.get("chat_id")
    sender_id = sender.get("sender_id") or {}
    sender_ref = sender_id.get("open_id")
    sender_union_id = sender_id.get("union_id")
    if not message_id or not chat_id or not sender_ref:
        logger.warning(
            "忽略飞书消息：缺少关键字段 message_id=%s chat_id=%s sender_ref=%s",
            message_id,
            chat_id,
            sender_ref,
        )
        return None

    message_type = str(message.get("message_type") or "")
    is_text = message_type == "text"
    try:
        content = json.loads(message.get("content") or "{}")
    except json.JSONDecodeError:
        content = {}
    if not isinstance(content, dict):
        content = {}
    text = str(content.get("text") or "") if is_text else ""

    mentions = message.get("mentions") or []
    mention_ids = [(mention.get("id") or {}).get("open_id") for mention in mentions]
    mentioned_bot = False
    for mention in mentions:
        mention_id = (mention.get("id") or {}).get("open_id")
        # 未配置 BOT_OPEN_ID 时不把任何 @ 当成 @ 机器人，避免误触发群内其他人。
        if bot_open_id is not None and mention_id == bot_open_id:
            mentioned_bot = True
        text = text.replace(str(mention.get("key") or ""), "")
    text = text.strip()
    if mentions and not mentioned_bot:
        if bot_open_id is None:
            logger.warning(
                "收到 @ 消息但未配置 FEISHU_BOT_OPEN_ID，无法识别机器人："
                "message_id=%s mentions=%s",
                message_id,
                mention_ids,
            )
        else:
            logger.info(
                "消息 @ 的不是机器人：message_id=%s mentions=%s bot_open_id=%s",
                message_id,
                mention_ids,
                bot_open_id,
            )
    if is_text and not text:
        logger.info(
            "忽略飞书消息：文本为空（可能只 @ 了其他人）message_id=%s", message_id
        )
        return None

    if message.get("chat_type") == "p2p":
        channel = ChannelType.FEISHU_P2P
        external_ref = chat_id
    else:
        # 工单群 = 一个会话；不再按 thread_root 拆会话。
        channel = ChannelType.FEISHU_GROUP
        external_ref = chat_id
    thread_root = message.get("root_id") or message.get("parent_id") or message_id
    thread_ref = f"{chat_id}:{thread_root}"

    return FeishuMessageEvent(
        message_id=message_id,
        chat_id=chat_id,
        external_ref=external_ref,
        thread_ref=thread_ref,
        sender_ref=sender_ref,
        sender_union_id=sender_union_id,
        text=text,
        message_type=message_type,
        event_time=_parse_event_time(message, header),
        mentioned_bot=mentioned_bot,
        channel=channel,
        sender_type=sender_type,
    )


def parse_recalled_message_id(payload: dict) -> str | None:
    """撤回事件：im.message.recalled_v1 携带 event.message_id。"""
    header = payload.get("header") or {}
    if header.get("event_type") != "im.message.recalled_v1":
        return None
    event = payload.get("event") or {}
    message_id = event.get("message_id")
    return str(message_id) if message_id else None


def parse_chat_lifecycle_event(payload: dict) -> tuple[str, str, str | None] | None:
    """解析群生命周期事件：返回 (event_type, chat_id, group_name)。"""
    header = payload.get("header") or {}
    event_type = header.get("event_type")
    if event_type not in _CHAT_LIFECYCLE_EVENTS:
        return None
    event = payload.get("event") or {}
    chat_id = event.get("chat_id")
    if not chat_id:
        logger.warning("群生命周期事件缺少 chat_id：type=%s", event_type)
        return None
    return str(event_type), str(chat_id), event.get("name")


async def _process_recalled(message_id: str) -> bool:
    """标记入站消息已撤回；未封口的 Turn 在合并时会自动跳过。"""
    async with SessionFactory() as session:
        message = await session.scalar(
            select(Message).where(
                Message.external_message_id == message_id,
                Message.direction == MessageDirection.INBOUND.value,
            )
        )
        if message is None or message.status == MessageStatus.RECALLED.value:
            return False
        message.status = MessageStatus.RECALLED.value
        message.error = "recalled"
        await session.commit()
        return True


async def _process_chat_lifecycle(
    event_type: str, chat_id: str, group_name: str | None, settings: Settings
) -> None:
    """群事件只做本地落库/关单，不调用外部接口。"""
    async with SessionFactory() as session:
        service = TicketGroupService(session, settings)
        if event_type == "im.chat.member.bot.added_v1":
            ticket = await service.ensure_pending_ticket(
                chat_id,
                source=TicketBindSource.GROUP_EVENT,
                group_name=group_name,
            )
            logger.info(
                "助手被拉入群，登记待绑定工单：chat_id=%s ticket=%s", chat_id, ticket.id
            )
        else:
            reason = (
                "工单群已解散"
                if event_type == "im.chat.disbanded_v1"
                else "助手被移出工单群"
            )
            closed = await service.close_ticket_group(chat_id, reason=reason)
            logger.info(
                "群生命周期关单：chat_id=%s type=%s closed=%s",
                chat_id,
                event_type,
                closed,
            )
        await session.commit()


async def process_feishu_event(
    payload: dict, settings: Settings | None = None
) -> dict | None:
    """处理一条飞书事件；触发条件不满足或重复消息时静默返回。

    Returns:
        卡片操作需要原地更新时返回新卡片 JSON；其他事件返回 ``None``。
    """
    settings = settings or get_settings()
    header = payload.get("header") or {}
    logger.info(
        "处理飞书事件：type=%s event_id=%s",
        header.get("event_type"),
        header.get("event_id"),
    )
    if _is_card_action(payload):
        return await _process_card_action(payload, settings)

    recalled_id = parse_recalled_message_id(payload)
    if recalled_id is not None:
        metrics.incr("events_recalled", channel="feishu")
        await _process_recalled(recalled_id)
        return

    lifecycle = parse_chat_lifecycle_event(payload)
    if lifecycle is not None:
        await _process_chat_lifecycle(*lifecycle, settings)
        return

    event = parse_message_event(payload, bot_open_id=settings.feishu_bot_open_id)
    if event is None:
        return
    metrics.incr("events_received", channel="feishu")
    logger.info(
        "飞书消息进入链路：message_id=%s chat_id=%s mentioned=%s",
        event.message_id,
        event.chat_id,
        event.mentioned_bot,
    )

    # 姓名查询放在 DB session 外，避免外部调用占用事务。
    sender_name = await _resolve_sender_name(settings, event.sender_ref)

    async with SessionFactory() as session:
        service = ConversationService(session, settings)
        raw_message = (payload.get("event") or {}).get("message")
        text = event.text.strip()

        # 转人工线程：群内消息桥接回网页会话，不再触发 AI（P2 旧链路保留）。
        relayed = await HandoffService(session, settings).relay_group_message(
            external_ref=event.thread_ref,
            sender_ref=event.sender_ref,
            sender_union_id=event.sender_union_id,
            sender_name=sender_name,
            external_message_id=event.message_id,
            content=text or _message_placeholder(event.message_type),
        )
        if relayed:
            logger.info("群消息已桥接到人工会话：message_id=%s", event.message_id)
            await session.commit()
            return

        # 工单群闸门：没有绑定工单的群不建会话、不落消息、不进入 AI。
        if event.channel == ChannelType.FEISHU_GROUP:
            ticket_service = TicketGroupService(session, settings)
            ticket = await ticket_service.get_by_chat_id(event.chat_id)
            if ticket is None:
                ticket = await ticket_service.ensure_pending_ticket(
                    event.chat_id, source=TicketBindSource.FIRST_MESSAGE
                )
                await session.commit()
                logger.info(
                    "群消息来自未绑定群，登记 PENDING 工单：chat_id=%s ticket=%s",
                    event.chat_id,
                    ticket.id,
                )
                metrics.incr("events_pending_group", channel="feishu")
                return
            if ticket.bind_status != TicketBindStatus.BOUND.value:
                logger.info(
                    "群消息来自待绑定工单群，暂不处理：chat_id=%s ticket=%s",
                    event.chat_id,
                    ticket.id,
                )
                metrics.incr("events_pending_group", channel="feishu")
                return

        # 非文本消息：绑定群内按触发条件提示“暂不支持”。
        if event.message_type != "text":
            if not await _should_handle_event(service, event):
                metrics.incr("events_ignored", channel="feishu")
                return
            logger.info(
                "收到非文本消息：message_id=%s type=%s",
                event.message_id,
                event.message_type,
            )
            metrics.incr("events_unsupported", channel="feishu")
            _schedule_receipt(settings, event.message_id)
            try:
                await service.record_unsupported_message(
                    user_id=event.sender_ref,
                    channel=event.channel,
                    external_ref=event.external_ref,
                    external_message_id=event.message_id,
                    message_type=event.message_type,
                    sender_union_id=event.sender_union_id,
                    raw_payload={"message": raw_message},
                )
            except ConversationHandedOffError:
                await _record_handoff_notice(session, service, event, raw_message)
                return
            except ConversationClosedError:
                await _record_closed_notice(session, service, event, raw_message)
                return
            await session.commit()
            return

        # /收集：只恢复已有会话；群聊不允许创建新会话。
        if text in COLLECT_KEYWORDS:
            allow_create = event.channel != ChannelType.FEISHU_GROUP
            started = await service.start_session(
                user_id=event.sender_ref,
                channel=event.channel,
                external_ref=event.external_ref,
                allow_create=allow_create,
                union_id=event.sender_union_id,
            )
            logger.info(
                "收到 /收集 指令：message_id=%s chat_id=%s sender=%s started=%s",
                event.message_id,
                event.chat_id,
                event.sender_ref,
                started,
            )
            if started:
                await session.commit()
            return

        if not await _should_handle_event(service, event):
            metrics.incr("events_ignored", channel="feishu")
            return

        _schedule_receipt(settings, event.message_id)
        try:
            response = await service.ask(
                user_id=event.sender_ref,
                payload=AskRequest(
                    question=event.text,
                    channel=event.channel,
                    external_ref=event.external_ref,
                    external_message_id=event.message_id,
                    event_time=event.event_time,
                    sender_ref=event.sender_ref,
                    sender_union_id=event.sender_union_id,
                    sender_name=sender_name,
                    raw_payload={"message": raw_message},
                ),
            )
            logger.info(
                "飞书提问已入队：message_id=%s conversation=%s turn=%s run=%s status=%s",
                event.message_id,
                response.conversation_id,
                response.turn_id,
                response.run_id,
                response.turn_status,
            )
        except ConversationHandedOffError:
            await _record_handoff_notice(session, service, event, raw_message)
            return
        except ConversationClosedError:
            await _record_closed_notice(session, service, event, raw_message)
            return
        await session.commit()


async def _should_handle_event(
    service: ConversationService, event: FeishuMessageEvent
) -> bool:
    """工单群触发判定：owner 全收，其他成员必须 @；私聊直接处理。"""
    if event.channel != ChannelType.FEISHU_GROUP:
        return True
    if event.mentioned_bot:
        return True
    handled = await service.should_collect_owner_message(
        external_ref=event.external_ref,
        sender_ref=event.sender_ref,
        sender_union_id=event.sender_union_id,
    )
    if not handled:
        logger.info(
            "群消息未触发：message_id=%s chat_id=%s sender=%s mentioned=False 非工单发起人",
            event.message_id,
            event.chat_id,
            event.sender_ref,
        )
    return handled


_MESSAGE_TYPE_LABELS = {
    "image": "[图片]",
    "file": "[文件]",
    "audio": "[语音]",
    "media": "[视频]",
    "post": "[富文本]",
    "sticker": "[表情]",
}


def _message_placeholder(message_type: str) -> str:
    """非文本消息在网页桥接时的占位文本。"""
    return _MESSAGE_TYPE_LABELS.get(message_type, f"[{message_type}]")


async def _record_closed_notice(
    session,
    service: ConversationService,
    event: FeishuMessageEvent,
    raw_message: dict | None,
) -> None:
    """CLOSED 会话拒绝后落库提示；重复事件或非 CLOSED 时回滚本次查询。"""
    recorded = await service.record_closed_notice(
        channel=event.channel,
        external_ref=event.external_ref,
        sender_ref=event.sender_ref,
        external_message_id=event.message_id,
        content=event.text or f"[暂不支持的消息类型：{event.message_type}]",
        sender_union_id=event.sender_union_id,
        raw_payload={"message": raw_message},
    )
    if recorded:
        await session.commit()
    else:
        await session.rollback()


async def _record_handoff_notice(
    session,
    service: ConversationService,
    event: FeishuMessageEvent,
    raw_message: dict | None,
) -> None:
    """已转人工会话：落库原消息与“AI 暂停”提示，避免 500 重试。"""
    recorded = await service.record_handoff_notice(
        channel=event.channel,
        external_ref=event.external_ref,
        sender_ref=event.sender_ref,
        external_message_id=event.message_id,
        content=event.text or _message_placeholder(event.message_type),
        sender_union_id=event.sender_union_id,
        raw_payload={"message": raw_message},
    )
    if recorded:
        await session.commit()
    else:
        await session.rollback()


def _is_card_action(payload: dict) -> bool:
    return (payload.get("header") or {}).get("event_type") == "card.action.trigger"


async def _process_card_action(payload: dict, settings: Settings) -> dict | None:
    """处理交互卡片按钮：只有发起人可以操作自己的会话。

    Returns:
        需要原地替换原卡片的 JSON；不需要更新卡片时返回 ``None``。
    """
    event = payload.get("event") or {}
    action = event.get("action") or {}
    value = action.get("value") or {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None

    conversation_id = value.get("conversation_id")
    action_name = value.get("action")
    operator_info = event.get("operator") or {}
    operator = operator_info.get("open_id")
    operator_union_id = operator_info.get("union_id")
    logger.info(
        "收到卡片操作：action=%s conversation=%s operator=%s union=%s",
        action_name,
        conversation_id,
        operator,
        operator_union_id,
    )
    if not conversation_id or not action_name or not (operator or operator_union_id):
        return None

    card_update: dict | None = None
    async with SessionFactory() as session:
        conversation = await session.get(Conversation, conversation_id)
        if conversation is None:
            logger.info("忽略卡片操作：会话不存在 conversation=%s", conversation_id)
            return None
        is_owner = is_conversation_owner(
            conversation,
            user_id=operator,
            union_id=operator_union_id,
        )
        if action_name != "select_feature" and not is_owner:
            logger.info(
                "忽略非发起人的卡片操作：conversation=%s operator=%s union=%s action=%s",
                conversation_id,
                operator,
                operator_union_id,
                action_name,
            )
            return None

        active = conversation.status == ConversationStatus.ACTIVE.value
        if action_name not in (
            "csat_submit",
            "feedback_up",
            "feedback_down",
        ) and not active:
            logger.info(
                "忽略已结束会话的卡片操作：conversation=%s action=%s status=%s",
                conversation_id,
                action_name,
                conversation.status,
            )
            return None

        service = ConversationService(session, settings)
        try:
            if action_name == "select_feature":
                source_turn_id = value.get("source_turn_id")
                feature_key = value.get("feature_key")
                selection_token = value.get("selection_token")
                resource_id = value.get("resource_id")
                status = value.get("status")
                if (
                    not isinstance(source_turn_id, str)
                    or not feature_key
                    or not isinstance(selection_token, str)
                    or not selection_token
                    or (resource_id is not None and not isinstance(resource_id, str))
                    or status not in (None, "ACTIVE", "DEPRECATED", "UNKNOWN")
                ):
                    return status_card(
                        "选择未生效", "候选信息不完整，请重新提问。", template="orange"
                    )
                source_turn = await session.get(Turn, source_turn_id)
                if (
                    source_turn is None
                    or source_turn.conversation_id != conversation_id
                ):
                    return status_card(
                        "选择未生效",
                        "原澄清轮次不存在，请重新提问。",
                        template="orange",
                    )
                duplicate = await session.scalar(
                    select(Turn.id).where(
                        Turn.conversation_id == conversation_id,
                        Turn.client_request_id == selection_request_ref(selection_token),
                    )
                )
                if duplicate is not None:
                    card_update = status_card(
                        "已提交选择",
                        "该特征已提交，请等待查询结果；无需重复点击。",
                        template="green",
                    )
                else:
                    await service.ask(
                        user_id=operator or operator_union_id or "",
                        payload=AskRequest(
                            question=FEATURE_SELECTION_QUESTION,
                            conversation_id=conversation_id,
                            channel=conversation.channel,
                            external_ref=conversation.external_ref,
                            sender_ref=operator,
                            sender_union_id=operator_union_id,
                            feature_selection=FeatureSelectionRequest(
                                feature_key=feature_key,
                                resource_id=resource_id or None,
                                status=status,
                                selection_token=selection_token,
                            ),
                        ),
                    )
                    card_update = status_card(
                        "已提交选择",
                        "已按所选特征继续查询，结果会在本线程回复。",
                        template="green",
                    )
            elif (
                action_name == "resolve_confirm"
                and conversation.channel == ChannelType.FEISHU_GROUP.value
            ):
                # 工单群关单：只由空闲卡片点击触发；工单 RESOLVED、会话 CLOSED。
                ticket = await TicketGroupService(session, settings).close_by_card(
                    conversation.id,
                    resolved_by=operator_union_id or operator,
                )
                card_update = status_card(
                    "已标记解决"
                    if ticket is not None
                    else "会话已关闭",
                    "工单已关闭，感谢反馈。",
                    template="green",
                )
            elif action_name == "resolve_confirm":
                await service.resolve(
                    user_id=operator or operator_union_id or "",
                    conversation_id=conversation_id,
                    payload=ConversationResolveRequest(close_ticket=True),
                    csat_in_place=True,
                    union_id=operator_union_id,
                )
                # 不新建满意度卡片消息：直接把原卡片替换成评分卡。
                if conversation.csat_score is not None:
                    card_update = csat_submitted_card(score=conversation.csat_score)
                elif conversation.csat_requested_at is not None:
                    card_update = csat_card(conversation.id)
                else:
                    card_update = status_card(
                        "已标记解决", "已记录你的选择，感谢反馈。", template="green"
                    )
            elif action_name == "need_help":
                # 空闲单卡不重复发送：只记录，不再排下一轮提醒。
                conversation.last_reminded_at = utcnow()
                conversation.next_reminder_at = None
                card_update = status_card(
                    "已记录",
                    "问题还没解决，请继续在群里追问，值班同学会跟进。",
                    template="orange",
                )
            elif action_name == "csat_submit":
                score = value.get("score")
                if isinstance(score, int) and 1 <= score <= 5:
                    try:
                        await service.submit_csat(
                            user_id=operator or operator_union_id or "",
                            conversation_id=conversation_id,
                            payload=CsatSubmitRequest(score=score),
                            union_id=operator_union_id,
                        )
                    except AppError as exc:
                        # 重复提交/过期不报错，卡片统一更新为最终状态，避免反复点击。
                        logger.info(
                            "满意度提交未生效：conversation=%s error=%s",
                            conversation_id,
                            exc,
                        )
                    card_update = csat_submitted_card(score=conversation.csat_score)
            elif action_name in ("feedback_up", "feedback_down"):
                message_id = value.get("message_id")
                if not message_id:
                    return None
                answer = await session.get(Message, message_id)
                if (
                    answer is None
                    or answer.conversation_id != conversation_id
                    or answer.direction != MessageDirection.OUTBOUND.value
                ):
                    return None
                answer.feedback = (
                    "UP" if action_name == "feedback_up" else "DOWN"
                )
            else:
                logger.info("未知卡片操作：%s", action_name)
                return None
        except FeatureSelectionError as exc:
            await session.rollback()
            return status_card("选择未生效", exc.message, template="orange")
        except AppError as exc:
            if action_name == "select_feature":
                await session.rollback()
                return status_card("选择未生效", exc.message, template="orange")
            logger.warning(
                "卡片业务操作失败：%s action=%s error=%s",
                conversation_id,
                action_name,
                exc,
            )
            await session.rollback()
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("卡片操作失败：%s action=%s error=%s", conversation_id, action_name, exc)
            await session.rollback()
            return None
        await session.commit()
    return card_update


def _schedule_receipt(settings: Settings, message_id: str) -> None:
    """异步加表情回执，不阻塞事件 ACK；失败只记日志。"""
    if not settings.feishu_receipt_reaction_enabled:
        return
    client = build_feishu_client(settings)
    if client is None:
        return

    async def _run() -> None:
        try:
            await client.add_reaction(message_id=message_id, emoji_type="Typing")
        except Exception as exc:  # noqa: BLE001
            logger.info("飞书消息回执失败：%s", exc)

    asyncio.create_task(_run())


def build_feishu_client(settings: Settings | None = None) -> FeishuClient | None:
    settings = settings or get_settings()
    if not settings.feishu_app_id or not settings.feishu_app_secret:
        return None
    return FeishuClient(
        app_id=settings.feishu_app_id,
        app_secret=settings.feishu_app_secret,
        base_url=settings.feishu_api_base,
    )
