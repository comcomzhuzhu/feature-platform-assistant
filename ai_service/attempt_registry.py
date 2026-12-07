"""AI-Service 进程内活动 attempt 注册表。

只拒绝同一 run_id 的并发重复进入；进程重启后不承诺识别已执行过的 run_id，
Session Service 的 at-most-once dispatch marker 才是防重权威。
"""

from __future__ import annotations

import asyncio


class AttemptAlreadyExecuting(RuntimeError):
    pass


class AttemptRegistry:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._active: set[str] = set()

    async def acquire(self, run_id: str) -> None:
        async with self._lock:
            if run_id in self._active:
                raise AttemptAlreadyExecuting(run_id)
            self._active.add(run_id)

    async def release(self, run_id: str) -> None:
        async with self._lock:
            self._active.discard(run_id)
