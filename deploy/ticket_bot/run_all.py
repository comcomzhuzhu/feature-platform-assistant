#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
一个入口拉起两个机器人（每个一条长连接）。

  python -u run_all.py

bot1 / bot2 各是一个子进程，任一退出会被自动重启（间隔 5 秒）。
Ctrl+C 或关窗口会一起退出。
"""

import os
import signal
import subprocess
import sys
import time
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(BASE_DIR, "bot_server.py")
LOG_PATH = os.path.join(BASE_DIR, "bot_server.log")
ROLES = ("bot1",)


def log(msg: str) -> None:
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [supervisor] {msg}"
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    print(line, flush=True)


def spawn(role: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-u", SCRIPT, "--role", role],
        cwd=BASE_DIR,
    )


def main():
    os.chdir(BASE_DIR)
    procs = {}
    for role in ROLES:
        procs[role] = spawn(role)
        log(f"已启动 {role} pid={procs[role].pid}")
    time.sleep(1)

    stopping = {"flag": False}

    def _stop(*_args):
        stopping["flag"] = True

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    try:
        while not stopping["flag"]:
            for role in ROLES:
                code = procs[role].poll()
                if code is not None:
                    log(f"{role} 退出 code={code}，5 秒后重启")
                    time.sleep(5)
                    procs[role] = spawn(role)
                    log(f"已重启 {role} pid={procs[role].pid}")
            time.sleep(2)
    finally:
        for role, p in procs.items():
            if p.poll() is None:
                p.terminate()
        log("已停止所有机器人")


if __name__ == "__main__":
    main()
