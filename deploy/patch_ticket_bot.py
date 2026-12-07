r"""一次性改造「特征平台工单机器人」：Windows 只保留 bot1，并让 bot1 建群后回调 Session Service。

用法（Windows PowerShell）：

    d:\pyproject\dewu-feature-platform-assistant\.venv\Scripts\python.exe `
      d:\pyproject\dewu-feature-platform-assistant\deploy\patch_ticket_bot.py `
      --bot-dir "C:\Users\alex\.doubao\lark-chats\2026-11-26\new-chat\特征平台工单机器人" `
      --callback-url "http://<Linux局域网IP>:8080/api/v1/internal/feishu/ticket-groups/bind" `
      --callback-secret "<与 Linux .env.production 的 FEISHU_PLATFORM_CALLBACK_SECRET 完全一致>"

改动：

1. ``run_all.py``：ROLES 只保留 bot1；bot2（AI 小助手）由 Linux 服务接管，
   否则同一个飞书应用两条长连接会分摊事件。
2. ``bot_server.py``：
   - 新增 ``fetch_user_name``：建群时用 bot1 身份查发起人姓名，失败回退「发起人」；
   - 新增 ``bind_assistant_group``：HMAC-SHA256 签名回调绑定接口；
   - 建群、拉机器人后先绑定，再发开场白；
   - ``requester_name`` 不再硬编码。
3. ``config.json``：写入 ``bind_callback_url`` / ``bind_callback_secret``。

所有文件修改前备份为 ``*.bak-YYYYmmddHHMMSS``；重复执行幂等。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

IMPORTS_OLD = """import argparse
import json
import os
import sys
import threading
import time
import urllib.request
from datetime import datetime
"""

IMPORTS_NEW = """import argparse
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
"""

FUNCTIONS = '''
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
        ts.encode("utf-8") + b"\\n" + nonce.encode("utf-8") + b"\\n" + body,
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


'''

ANCHOR_OLD = (
    "# ---------------------------------------------------------------- bot1：建群\n"
    "\n"
    "def handle_ticket_trigger("
)
ANCHOR_NEW = (
    "# ---------------------------------------------------------------- bot1：建群\n"
    + FUNCTIONS
    + "\ndef handle_ticket_trigger("
)

NAME_OLD = '    requester_name = "发起人"\n'
NAME_NEW = "    requester_name = fetch_user_name(requester_open_id)\n"

BIND_OLD = "    send_text(chat_id, WELCOME.format(requester=requester_name))\n"
BIND_NEW = (
    "    bind_assistant_group(\n"
    "        chat_id, requester_union_id, requester_open_id, requester_name, name\n"
    "    )\n"
    "    send_text(chat_id, WELCOME.format(requester=requester_name))\n"
)

ROLES_OLD = 'ROLES = ("bot1", "bot2")'
ROLES_NEW = 'ROLES = ("bot1",)'

NO_BACKUP = False


def _backup(path: Path) -> None:
    if NO_BACKUP:
        print(f"跳过备份（--no-backup）：{path.name}")
        return
    target = path.with_name(path.name + time.strftime(".bak-%Y%m%d%H%M%S"))
    try:
        shutil.copy2(path, target)
    except PermissionError as exc:
        raise SystemExit(
            f"无法创建备份：{target}\n"
            "该目录不允许新建文件。请加 --no-backup 直接改写，"
            "或把整个机器人目录复制到可写位置后重试。"
        ) from exc
    print(f"备份：{target}")


def _read(path: Path) -> str:
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def _write(path: Path, text: str) -> None:
    try:
        path.write_text(text, encoding="utf-8", newline="\n")
    except PermissionError as exc:
        raise SystemExit(
            f"无写权限：{path}\n"
            f"原始错误：{exc}\n"
            "常见原因：文件被占用（机器人进程未完全退出）或安全软件拦截。"
            "请确认进程已全部结束；仍失败时把整个机器人目录复制到新的可写位置后重试。"
        ) from exc


def _patch_replace(path: Path, old: str, new: str, *, label: str) -> None:
    text = _read(path)
    if old not in text:
        raise SystemExit(f"{path.name} 未找到待替换内容：{label}")
    _backup(path)
    _write(path, text.replace(old, new, 1))
    print(f"已修改 {path.name}：{label}")


def patch_run_all(bot_dir: Path) -> None:
    path = bot_dir / "run_all.py"
    text = _read(path)
    if ROLES_NEW in text and ROLES_OLD not in text:
        print("run_all.py 已是仅 bot1，跳过")
        return
    _patch_replace(path, ROLES_OLD, ROLES_NEW, label="ROLES 只保留 bot1")


def patch_bot_server(bot_dir: Path) -> None:
    path = bot_dir / "bot_server.py"
    text = _read(path)
    changed = False

    if "import hashlib" not in text:
        if IMPORTS_OLD not in text:
            raise SystemExit("bot_server.py 导入块与预期不一致，请手工检查")
        text = text.replace(IMPORTS_OLD, IMPORTS_NEW, 1)
        changed = True

    if "def bind_assistant_group(" not in text:
        if ANCHOR_OLD not in text:
            raise SystemExit("bot_server.py 未找到 bot1 建群函数锚点，请手工检查")
        text = text.replace(ANCHOR_OLD, ANCHOR_NEW, 1)
        changed = True

    if NAME_OLD in text:
        text = text.replace(NAME_OLD, NAME_NEW, 1)
        changed = True

    if BIND_OLD in text:
        text = text.replace(BIND_OLD, BIND_NEW, 1)
        changed = True

    if not changed:
        print("bot_server.py 已改造过，跳过")
        return
    if "bind_assistant_group(" not in text:
        raise SystemExit("bot_server.py 改造后缺少绑定调用，请手工检查")
    _backup(path)
    _write(path, text)
    print("已修改 bot_server.py：姓名查询 + 绑定回调 + 导入")


def patch_config(bot_dir: Path, url: str, secret: str) -> None:
    path = bot_dir / "config.json"
    cfg = json.loads(_read(path))
    cfg["bind_callback_url"] = url.strip()
    cfg["bind_callback_secret"] = secret.strip()
    _backup(path)
    _write(path, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    print("已修改 config.json：bind_callback_url / bind_callback_secret")


def main() -> None:
    global NO_BACKUP
    parser = argparse.ArgumentParser(description="改造特征平台工单机器人")
    parser.add_argument("--bot-dir", required=True, help="机器人目录")
    parser.add_argument("--callback-url", required=True, help="绑定回调地址")
    parser.add_argument("--callback-secret", required=True, help="绑定回调 HMAC 密钥")
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="目录不允许新建文件时使用：不生成 .bak，直接改写原文件",
    )
    args = parser.parse_args()
    NO_BACKUP = args.no_backup

    bot_dir = Path(args.bot_dir).expanduser().resolve()
    for name in ("run_all.py", "bot_server.py", "config.json"):
        if not (bot_dir / name).is_file():
            raise SystemExit(f"目录缺少 {name}：{bot_dir}")

    patch_run_all(bot_dir)
    patch_bot_server(bot_dir)
    patch_config(bot_dir, args.callback_url, args.callback_secret)
    print("完成。重新启动 start_bot.ps1 后只会有 bot1 一条长连接。")


if __name__ == "__main__":
    sys.exit(main())
