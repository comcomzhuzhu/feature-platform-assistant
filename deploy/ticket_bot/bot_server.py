#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
特征平台工单机器人
------------------
一个进程只跑一个长连接，用 --role 指定角色（由 run_all.py 拉起两个子进程）：

  python bot_server.py --role bot1
      bot1「特征平台机器人」：在「机器人测试」群被 @ 或命中关键词时建私有工单群，
      拉发起人 + 「特征平台AI小助手」进群，并把发起人 union_id 记进 tickets.json

  python bot_server.py --role bot2
      bot2「特征平台AI小助手」：在工单群里收消息，发起人（及白名单）免 @，
      其他人必须 @；消息落 collected.jsonl，可转发到后端接口

为什么不是一个进程跑两个连接：lark-oapi 的 ws 客户端共用一个模块级 event loop，
第二个 Client 启动会报 "This event loop is already running"。

依赖：lark-oapi
"""

import argparse
import hashlib
import hmac
import json
import os
import sys
import threading
import time
import urllib.request
import uuid
from datetime import datetime

import lark_oapi as lark
from lark_oapi.api.im.v1 import (
    CreateChatMembersRequest,
    CreateChatMembersRequestBody,
    CreateChatRequest,
    CreateChatRequestBody,
    CreateMessageRequest,
    CreateMessageRequestBody,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
LOG_PATH = os.path.join(BASE_DIR, "bot_server.log")
TICKETS_PATH = os.path.join(BASE_DIR, "tickets.json")
COLLECT_PATH = os.path.join(BASE_DIR, "collected.jsonl")


def log(msg: str) -> None:
    """同时写文件和标准输出，便于无人值守时排查。"""
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    print(line, flush=True)


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    for key in ("bot1", "bot2"):
        if not cfg[key]["app_id"] or not cfg[key]["app_secret"]:
            sys.exit(f"config.json 里 {key} 的 app_id / app_secret 还没填写")
    return cfg


CFG = load_config()
SOURCE_CHAT_ID = CFG["source_chat_id"]
GROUP_PREFIX = CFG.get("group_name_prefix", "工单群")
BOT1_NAME = CFG["bot1"]["bot_name"]
BOT2_NAME = CFG["bot2"]["bot_name"]
BOT2_APP_ID = CFG["bot2"]["app_id"]
BOT1_IDS = {
    v
    for v in (CFG["bot1"].get("bot_open_id"), CFG["bot1"].get("bot_member_open_id"))
    if v
}
BOT2_IDS = {v for v in (CFG["bot2"].get("bot_open_id"),) if v}
KEYWORDS = CFG.get("trigger_keywords", [])
WELCOME = CFG.get("welcome_text", "工单群已自动创建。")
# 允许免 @ 说话的额外成员（值班同学等），填 union_id
ASSISTANT_WHITELIST = set(CFG.get("assistant_whitelist") or [])
# 收到消息后转发的后端地址，留空则只落本地文件
FORWARD_URL = (CFG.get("collect_forward_url") or "").strip()
# 超过这个秒数的旧事件直接忽略（服务重启后飞书会重投历史事件，不能拿旧消息建群）
MAX_EVENT_AGE = int(CFG.get("max_event_age_seconds", 300))

# 建群、拉人、发消息都用 bot1 的凭证
api = (
    lark.Client.builder()
    .app_id(CFG["bot1"]["app_id"])
    .app_secret(CFG["bot1"]["app_secret"])
    .log_level(lark.LogLevel.INFO)
    .build()
)

_lock = threading.Lock()
_processed = set()
_assistant_seen = set()
SEEN_PATH = os.path.join(BASE_DIR, "processed.json")


def _load_seen() -> None:
    """已处理的消息 ID 落盘，避免进程重启后飞书重投同一事件又建一个群。"""
    if not os.path.exists(SEEN_PATH):
        return
    try:
        with open(SEEN_PATH, "r", encoding="utf-8") as f:
            ids = json.load(f)
        _processed.update(ids[-2000:])
        log(f"[dedupe] 载入 {len(_processed)} 条已处理消息")
    except (OSError, json.JSONDecodeError):
        pass


def _save_seen() -> None:
    try:
        with open(SEEN_PATH, "w", encoding="utf-8") as f:
            json.dump(list(_processed)[-2000:], f)
    except OSError as exc:
        log(f"[dedupe] 写入失败：{exc}")

_tickets = {}
_tickets_mtime = 0.0


# ---------------------------------------------------------------- 工单台账

def load_tickets(force: bool = False) -> None:
    """重新读台账；force=False 时只在文件变更后重读（bot2 靠这个看到 bot1 新建的群）。"""
    global _tickets, _tickets_mtime
    try:
        mtime = os.path.getmtime(TICKETS_PATH)
    except OSError:
        return
    if not force and mtime == _tickets_mtime:
        return
    try:
        with open(TICKETS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        log(f"[tickets] 读取失败，沿用内存台账：{exc}")
        return
    _tickets = data
    _tickets_mtime = mtime


def save_tickets() -> None:
    global _tickets_mtime
    tmp = TICKETS_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_tickets, f, ensure_ascii=False, indent=2)
        os.replace(tmp, TICKETS_PATH)
        _tickets_mtime = os.path.getmtime(TICKETS_PATH)
    except OSError as exc:
        log(f"[tickets] 写入失败：{exc}")


def register_ticket(chat_id: str, name: str, union_id: str, open_id: str, member_name: str):
    load_tickets()
    record = {
        "name": name,
        "requester_union_id": union_id or "",
        "requester_open_id_bot1": open_id or "",
        "requester_name": member_name or "发起人",
        "created_at": f"{datetime.now():%Y-%m-%d %H:%M:%S}",
        "status": "open",
    }
    _tickets[chat_id] = record
    save_tickets()
    return record


# ---------------------------------------------------------------- 消息工具

def _text_of(message) -> str:
    """把 text / post 消息里的纯文本抽出来。"""
    try:
        content = json.loads(message.content or "{}")
    except json.JSONDecodeError:
        return ""
    if isinstance(content, dict) and "text" in content:
        return content["text"]
    parts = []
    if isinstance(content, dict) and isinstance(content.get("content"), list):
        for line in content["content"]:
            for item in line:
                if isinstance(item, dict) and item.get("text"):
                    parts.append(item["text"])
    return "".join(parts)


def _mentions_any(message, ids, name) -> bool:
    for m in (message.mentions or []):
        mid = getattr(m, "id", None)
        if mid is not None and getattr(mid, "open_id", None) in ids:
            return True
        if getattr(m, "name", None) == name:
            return True
    return False


def _hit_keyword(text: str) -> bool:
    return any(k and k in text for k in KEYWORDS)


# ---------------------------------------------------------------- 飞书调用

def create_ticket_group(requester_open_id: str):
    name = f"{GROUP_PREFIX}-{datetime.now():%m%d-%H%M%S}"
    body = (
        CreateChatRequestBody.builder()
        .name(name)
        .description("由特征平台机器人自动创建，用于工单跟进")
        .chat_mode("group")
        .chat_type("private")
        .user_id_list([requester_open_id])
        .build()
    )
    req = CreateChatRequest.builder().request_body(body).build()
    resp = api.im.v1.chat.create(req)
    if not resp.success():
        raise RuntimeError(
            f"建群失败 code={resp.code} msg={resp.msg} log_id={resp.get_log_id()}"
        )
    return resp.data.chat_id, name


def add_helper_bot(chat_id: str):
    body = (
        CreateChatMembersRequestBody.builder()
        .id_list([BOT2_APP_ID])
        .build()
    )
    req = (
        CreateChatMembersRequest.builder()
        .chat_id(chat_id)
        .member_id_type("app_id")
        .request_body(body)
        .build()
    )
    resp = api.im.v1.chat_members.create(req)
    if not resp.success():
        raise RuntimeError(
            f"拉机器人进群失败 code={resp.code} msg={resp.msg} log_id={resp.get_log_id()}"
        )
    invalid = getattr(resp.data, "invalid_id_list", None)
    return invalid or []


def send_text(chat_id: str, text: str):
    body = (
        CreateMessageRequestBody.builder()
        .receive_id(chat_id)
        .msg_type("text")
        .content(json.dumps({"text": text}, ensure_ascii=False))
        .build()
    )
    req = CreateMessageRequest.builder().receive_id_type("chat_id").request_body(body).build()
    resp = api.im.v1.message.create(req)
    if not resp.success():
        log(f"[warn] 发消息失败 code={resp.code} msg={resp.msg}")
    return resp.success()


# ---------------------------------------------------------------- bot1：建群

def fetch_user_name(open_id: str) -> str:
    """用 bot1 应用身份查发起人姓名；无权限或失败时回退「发起人」。"""
    if not open_id:
        return "发起人"
    try:
        from lark_oapi.api.contact.v3 import GetUserRequest

        req = GetUserRequest.builder().user_id(open_id).user_id_type("open_id").build()
        resp = api.contact.v3.user.get(req)
        if resp.success() and resp.data and resp.data.user and resp.data.user.name:
            return resp.data.user.name
        log(f"[bot1][warn] 查询姓名失败 code={resp.code} msg={resp.msg}")
    except Exception as exc:  # noqa: BLE001
        log(f"[bot1][warn] 查询姓名异常：{exc}")
    return "发起人"


def bind_assistant_group(
    chat_id: str,
    requester_union_id: str,
    requester_open_id: str,
    requester_name: str,
    group_name: str,
) -> None:
    """建群后回调 Session Service，把工单推进到 BOUND。"""
    url = (CFG.get("bind_callback_url") or "").strip()
    secret = (CFG.get("bind_callback_secret") or "").strip()
    if not url or not secret:
        log("[bot1][warn] 未配置 bind_callback_url / bind_callback_secret，跳过绑定")
        return
    if not requester_union_id:
        log("[bot1][warn] 事件缺少 requester union_id，服务端会拒绝绑定")
    payload = {
        "chat_id": chat_id,
        "initiator_union_id": requester_union_id,
        "initiator_open_id": requester_open_id,
        "requester_name": requester_name,
        "oncall_union_ids": [],
        "group_name": group_name,
        "group_created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    ts = str(int(time.time()))
    nonce = uuid.uuid4().hex
    signature = hmac.new(
        secret.encode("utf-8"),
        ts.encode("utf-8") + b"\n" + nonce.encode("utf-8") + b"\n" + body,
        hashlib.sha256,
    ).hexdigest()
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "X-Service-Name": "feature-platform-bot",
            "X-Service-Timestamp": ts,
            "X-Service-Nonce": nonce,
            "X-Service-Signature": signature,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            log(f"[bot1][bind] status={resp.status}")
    except Exception as exc:  # noqa: BLE001
        log(f"[bot1][bind][error] {exc}")



def handle_ticket_trigger(data: lark.im.v1.P2ImMessageReceiveV1) -> None:
    event = data.event
    message = event.message
    log(
        "[bot1][event] chat=%s msg=%s type=%s"
        % (message.chat_id, message.message_id, getattr(message, "message_type", "?"))
    )
    if message.chat_id != SOURCE_CHAT_ID:
        return
    if event.sender.sender_type != "user":
        return

    with _lock:
        if message.message_id in _processed:
            log(f"[bot1][dup] 忽略重复投递 msg={message.message_id}")
            return
        _processed.add(message.message_id)
        _save_seen()

    text = _text_of(message)
    if not (_mentions_any(message, BOT1_IDS, BOT1_NAME) or _hit_keyword(text)):
        return

    try:
        age = time.time() - int(getattr(message, "create_time", 0) or 0) / 1000
    except (TypeError, ValueError):
        age = 0
    if age > MAX_EVENT_AGE:
        log(f"[bot1][stale] 忽略 {int(age)} 秒前的旧事件 msg={message.message_id}")
        return

    sender_id = event.sender.sender_id
    requester_open_id = getattr(sender_id, "open_id", "") or ""
    requester_union_id = getattr(sender_id, "union_id", "") or ""
    requester_name = fetch_user_name(requester_open_id)

    log(f"[bot1][hit] msg={message.message_id} text={text[:60]}")
    try:
        chat_id, name = create_ticket_group(requester_open_id)
        log(f"[bot1][ok] 已创建 {name} chat_id={chat_id}")
    except Exception as exc:  # noqa: BLE001
        log(f"[bot1][error] {exc}")
        send_text(SOURCE_CHAT_ID, f"建群失败：{exc}")
        return

    register_ticket(chat_id, name, requester_union_id, requester_open_id, requester_name)

    try:
        invalid = add_helper_bot(chat_id)
        if invalid:
            log(f"[bot1][warn] 以下成员未能加入：{invalid}")
        else:
            log(f"[bot1][ok] {BOT2_NAME} 已加入 {name}")
    except Exception as exc:  # noqa: BLE001
        log(f"[bot1][error] 拉机器人失败：{exc}")
        send_text(chat_id, f"{BOT2_NAME} 未能加入，原因：{exc}")

    bind_assistant_group(
        chat_id, requester_union_id, requester_open_id, requester_name, name
    )
    send_text(chat_id, WELCOME.format(requester=requester_name))
    time.sleep(0.3)
    send_text(
        SOURCE_CHAT_ID,
        f"已创建工单群「{name}」，{BOT2_NAME} 已进群。",
    )


# ---------------------------------------------------------------- bot2：收消息

def _forward(record: dict) -> None:
    if not FORWARD_URL:
        return
    data = json.dumps(record, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        FORWARD_URL,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            if resp.status >= 300:
                log(f"[bot2][warn] 转发返回 {resp.status}")
    except Exception as exc:  # noqa: BLE001
        log(f"[bot2][warn] 转发失败：{exc}")


def handle_assistant(data: lark.im.v1.P2ImMessageReceiveV1) -> None:
    event = data.event
    message = event.message
    chat_id = message.chat_id

    load_tickets()  # bot2 在另一个进程里，每次按 mtime 重读
    ticket = _tickets.get(chat_id)
    if not ticket:
        return  # 不是工单群，忽略

    if event.sender.sender_type != "user":
        return  # 忽略机器人自己的消息，避免回路

    with _lock:
        if message.message_id in _assistant_seen:
            return
        _assistant_seen.add(message.message_id)

    sender_id = event.sender.sender_id
    uid = getattr(sender_id, "union_id", "") or ""
    mentioned = _mentions_any(message, BOT2_IDS, BOT2_NAME)
    exempt = bool(uid) and (
        uid == ticket.get("requester_union_id") or uid in ASSISTANT_WHITELIST
    )
    if not (exempt or mentioned):
        return

    text = _text_of(message)
    record = {
        "chat_id": chat_id,
        "ticket": ticket.get("name"),
        "message_id": message.message_id,
        "sender_union_id": uid,
        "sender_open_id_bot2": getattr(sender_id, "open_id", "") or "",
        "sender_name": ticket.get("requester_name") if exempt else "",
        "exempt": exempt,
        "mentioned": mentioned,
        "message_type": getattr(message, "message_type", ""),
        "create_time": getattr(message, "create_time", ""),
        "text": text,
        "content": message.content,
        "received_at": f"{datetime.now():%Y-%m-%d %H:%M:%S}",
    }
    try:
        with open(COLLECT_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        log(f"[bot2][warn] 落盘失败：{exc}")

    log(
        f"[bot2][collect] {ticket.get('name')} sender={uid or '?'} "
        f"exempt={exempt} mentioned={mentioned} text={text[:40]}"
    )
    _forward(record)


# ---------------------------------------------------------------- 启动

def run_role(role: str) -> None:
    import logging

    root = logging.getLogger()
    fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
    fh.setFormatter(
        logging.Formatter("[%(asctime)s] [" + role + "] %(levelname)s %(message)s")
    )
    root.addHandler(fh)
    root.setLevel(logging.INFO)

    if role == "bot1":
        _load_seen()
        handler = (
            lark.EventDispatcherHandler.builder("", "")
            .register_p2_im_message_receive_v1(handle_ticket_trigger)
            .build()
        )
        log(f"[bot1] 监听 {SOURCE_CHAT_ID}，@ {BOT1_NAME} 即建群")
        ws = lark.ws.Client(
            CFG["bot1"]["app_id"],
            CFG["bot1"]["app_secret"],
            event_handler=handler,
            log_level=lark.LogLevel.INFO,
        )
    else:
        load_tickets(force=True)
        handler = (
            lark.EventDispatcherHandler.builder("", "")
            .register_p2_im_message_receive_v1(handle_assistant)
            .build()
        )
        log(
            f"[bot2] {BOT2_NAME} 在工单群收消息 | 台账 {len(_tickets)} 个群 | "
            f"转发={'开' if FORWARD_URL else '关（只落 collected.jsonl）'}"
        )
        if not BOT2_IDS:
            log("[bot2][warn] config.bot2.bot_open_id 为空，@ 判断只能靠显示名")
        ws = lark.ws.Client(
            CFG["bot2"]["app_id"],
            CFG["bot2"]["app_secret"],
            event_handler=handler,
            log_level=lark.LogLevel.INFO,
        )

    ws.start()  # 阻塞；断线由 SDK 自己重连
    log(f"[{role}] 长连接已退出")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", choices=("bot1", "bot2"), required=True)
    args = parser.parse_args()
    run_role(args.role)


if __name__ == "__main__":
    main()
