r"""手工补绑定：对 tickets.json 里已建但绑定失败的工单群重放 bind 回调。

用法：

    python rebind_ticket.py --chat-id oc_xxx
    python rebind_ticket.py --all
    python rebind_ticket.py --chat-id oc_xxx --requester-name 张三

依赖同目录 config.json 里的 bind_callback_url / bind_callback_secret，
以及 tickets.json 里的 requester_union_id / requester_open_id_bot1。
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import time
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def post_bind(
    cfg: dict,
    chat_id: str,
    record: dict,
    *,
    requester_name: str | None = None,
) -> bool:
    url = (cfg.get("bind_callback_url") or "").strip()
    secret = (cfg.get("bind_callback_secret") or "").strip()
    if not url or not secret:
        raise SystemExit("config.json 缺少 bind_callback_url / bind_callback_secret")

    payload = {
        "chat_id": chat_id,
        "initiator_union_id": record.get("requester_union_id") or "",
        "initiator_open_id": record.get("requester_open_id_bot1") or "",
        "requester_name": requester_name or record.get("requester_name") or None,
        "oncall_union_ids": [],
        "group_name": record.get("name"),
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
            text = resp.read().decode("utf-8", errors="replace")
            print(f"{chat_id}: status={resp.status} body={text[:300]}")
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"{chat_id}: 失败 {type(exc).__name__}: {exc}")
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="重放工单群绑定回调")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--chat-id", help="只绑定指定 chat_id")
    group.add_argument("--all", action="store_true", help="绑定 tickets.json 里全部群")
    parser.add_argument("--requester-name", help="覆盖发起人姓名（默认取台账里的值）")
    args = parser.parse_args()

    cfg = json.loads((BASE_DIR / "config.json").read_text(encoding="utf-8"))
    tickets = json.loads((BASE_DIR / "tickets.json").read_text(encoding="utf-8"))

    if args.all:
        targets = list(tickets.items())
    else:
        record = tickets.get(args.chat_id)
        if record is None:
            raise SystemExit(f"tickets.json 里没有 {args.chat_id}")
        targets = [(args.chat_id, record)]

    ok = 0
    for chat_id, record in targets:
        if post_bind(cfg, chat_id, record, requester_name=args.requester_name):
            ok += 1
    print(f"完成：成功 {ok}/{len(targets)}")


if __name__ == "__main__":
    main()
