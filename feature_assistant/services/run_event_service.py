"""RunEvent 持久化：seq 分配、event_id 幂等、冲突检测与 after_seq 读取。

Session Service 是事件唯一持久化所有者。写入使用短事务：
- ``(turn_id, seq)`` 跨 attempt 单调递增，是用户可见投影的唯一顺序；
- ``(run_id, client_seq)`` 唯一，用于识别单次 attempt 内的缺口；
- ``event_id`` 是全局幂等键，重复上报返回原 ack，不重复插入。

SQLite（仅测试）不支持 ``SELECT ... FOR UPDATE``，行锁退化为无操作；
唯一约束仍是最终并发保护。PostgreSQL 下按契约锁 Turn 行后分配 seq。
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ai_service.telemetry import bound_event_payload
from feature_assistant.common.errors import AppError
from feature_assistant.common.utils import new_id, utcnow
from feature_assistant.models.enums import RunStatus
from feature_assistant.models.models import Run, RunEvent, Turn

logger = logging.getLogger(__name__)

# 并发抢同一 turn seq 时最多尝试 2 次；第二次带抖动，避免再次同步撞车。
_SEQ_CONFLICT_MAX_ATTEMPTS = 2

# 固定事件类型的必需 payload 字段（值为类型标记）。
_PAYLOAD_RULES: dict[str, dict[str, str]] = {
    "PHASE_CHANGED": {"to_phase": "str"},
    "TOOL_STARTED": {"tool_call_id": "str", "tool_name": "str"},
    "TOOL_FINISHED": {"tool_call_id": "str", "status": "str"},
    "CLAIM_VERIFIED": {
        "claim_id": "str",
        "result": "str",
        "evidence_ids": "str_list",
    },
    "EXECUTION_FINISHED": {"outcome_type": "str"},
    "EXECUTION_FAILED": {"error_code": "str", "retryable": "bool"},
    "VALIDATION_FINISHED": {
        "check_name": "str",
        "error_code": "str",
        "result": "str",
        "attempt_no": "nonnegative_int",
        "repair_index": "nonnegative_int",
        "duration_ms": "nonnegative_int",
        # 特征消歧澄清时上报候选数量；可选，缺失或 null 都放行。
        "candidate_count": "optional_nonnegative_int",
    },
    "MODEL_CALL_FINISHED": {
        "status": "str",
        "duration_ms": "nonnegative_int",
        "call_index": "nonnegative_int",
        "repair_index": "nonnegative_int",
        "attempt_no": "nonnegative_int",
        "model": "str",
        "prompt_version": "str",
        "contract_version": "str",
    },
    "RAG_RETRIEVAL_FINISHED": {
        "status": "str",
        "duration_ms": "nonnegative_int",
        "attempt_no": "nonnegative_int",
        "upstream_count": "optional_nonnegative_int",
        "returned_count": "nonnegative_int",
        "candidates": "list",
    },
}


def validate_event_payload(event_type: str, payload: dict) -> str | None:
    """校验固定事件类型的必需 payload 字段；返回错误描述或 None。"""
    rules = _PAYLOAD_RULES.get(event_type)
    if rules is None:
        return None
    for field, kind in rules.items():
        if field not in payload:
            # optional_* 字段允许整体缺省；一旦出现就仍按类型校验。
            if kind.startswith("optional_"):
                continue
            return f"{field} 为必填字段"
        value = payload.get(field)
        if kind == "str":
            if not isinstance(value, str) or not value.strip():
                return f"{field} 必须是非空字符串"
        elif kind == "bool":
            if not isinstance(value, bool):
                return f"{field} 必须是布尔值"
        elif kind == "str_list":
            if (
                not isinstance(value, list)
                or not value
                or any(not isinstance(item, str) or not item.strip() for item in value)
            ):
                return f"{field} 必须是非空字符串数组"
        elif kind == "nonnegative_int":
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                return f"{field} 必须是非负整数"
        elif kind == "optional_nonnegative_int":
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                return f"{field} 必须是非负整数或 null"
        elif kind == "list":
            if not isinstance(value, list):
                return f"{field} 必须是数组"

    if event_type == "VALIDATION_FINISHED" and payload.get("result") not in {
        "FAIL",
        "REPAIRED",
        "DEGRADED",
    }:
        return "result 必须是 FAIL/REPAIRED/DEGRADED"
    if event_type == "RAG_RETRIEVAL_FINISHED" and len(payload.get("candidates", [])) > 10:
        return "candidates 最多 10 条"
    if event_type == "VALIDATION_FINISHED":
        evidence_ids = payload.get("evidence_ids")
        if evidence_ids is not None and (
            not isinstance(evidence_ids, list)
            or len(evidence_ids) > 20
            or any(not isinstance(item, str) or len(item) > 256 for item in evidence_ids)
        ):
            return "evidence_ids 最多 20 条且每项不超过 256 字符"
    return None


class RunEventConflictError(AppError):
    """同一 event_id 内容不一致，或同一 (run_id, client_seq) 对应不同事件。"""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409)


class RunEventService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def append(self, event) -> "object":
        """持久化 AI-Service 事件；返回 EventAck，不提交事务。"""
        return await self._append(
            event_id=event.event_id,
            turn_id=event.turn_id,
            run_id=event.run_id,
            attempt_no=event.attempt_no,
            client_seq=event.client_seq,
            event_type=event.event_type.value
            if hasattr(event.event_type, "value")
            else str(event.event_type),
            payload=event.payload,
            allow_terminal=False,
        )

    async def append_session_event(
        self,
        *,
        turn_id: str,
        run_id: str,
        attempt_no: int,
        event_type: str,
        payload: dict | None = None,
        event_id: str | None = None,
        client_seq: int | None = None,
    ) -> object:
        """写入 Session Service 权威终态事件（finish / 取消事务内调用）。"""
        if client_seq is None:
            client_seq = await self._next_client_seq(run_id)
        return await self._append(
            event_id=event_id or new_id("evt"),
            turn_id=turn_id,
            run_id=run_id,
            attempt_no=attempt_no,
            client_seq=client_seq,
            event_type=event_type,
            payload=payload or {},
            allow_terminal=True,
        )

    async def list_events(
        self, turn_id: str, *, after_seq: int = 0
    ) -> Sequence[RunEvent]:
        """内部事件读取：返回 seq 大于 ``after_seq`` 的事件，按 seq 升序。

        仅供内部诊断/重放使用，**不得直接作为用户 API 响应**。接入用户 SSE 前
        必须增加投影白名单：默认只暴露安全 PHASE 文案与最终结果，
        TOOL/EVIDENCE/CLAIM 等内部字段不得下发。
        """
        return (
            await self._session.scalars(
                select(RunEvent)
                .where(RunEvent.turn_id == turn_id, RunEvent.seq > after_seq)
                .order_by(RunEvent.seq)
            )
        ).all()

    # ------------------------------------------------------------------ 内部

    async def _append(
        self,
        *,
        event_id: str,
        turn_id: str,
        run_id: str,
        attempt_no: int,
        client_seq: int,
        event_type: str,
        payload: dict | None,
        allow_terminal: bool = False,
    ):
        from feature_assistant.schemas.agent_runtime import EventAck

        payload = bound_event_payload(payload or {})
        existing = await self._session.get(RunEvent, event_id)
        if existing is not None:
            return self._duplicate_or_conflict(
                existing,
                turn_id=turn_id,
                run_id=run_id,
                attempt_no=attempt_no,
                client_seq=client_seq,
                event_type=event_type,
                payload=payload,
            )

        run = await self._session.get(Run, run_id)
        if run is None or run.turn_id != turn_id or run.attempt_no != attempt_no:
            raise RunEventConflictError(
                f"事件归属不匹配：run={run_id} turn={turn_id} attempt={attempt_no}"
            )
        if not allow_terminal and run.status != RunStatus.RUNNING.value:
            raise RunEventConflictError(
                f"attempt 已终结，拒绝迟到事件：run={run_id} status={run.status}"
            )

        # seq 冲突（并发 writer 抢到同一 turn seq）只自动重试一次，并带抖动。
        # client_seq / event_id 冲突属于调用方错误，直接 409，不重试。
        for attempt_index in range(_SEQ_CONFLICT_MAX_ATTEMPTS):
            same_client_seq = await self._session.scalar(
                select(RunEvent).where(
                    RunEvent.run_id == run_id, RunEvent.client_seq == client_seq
                )
            )
            if same_client_seq is not None:
                raise RunEventConflictError(
                    f"client_seq 冲突：run={run_id} client_seq={client_seq} "
                    f"已属于事件 {same_client_seq.event_id}"
                )

            # 锁 Turn 行后分配下一个 seq；SQLite 忽略 FOR UPDATE，靠唯一约束兜底。
            await self._session.execute(
                select(Turn.id).where(Turn.id == turn_id).with_for_update()
            )
            max_seq = await self._session.scalar(
                select(func.max(RunEvent.seq)).where(RunEvent.turn_id == turn_id)
            )
            seq = int(max_seq or 0) + 1
            row = RunEvent(
                event_id=event_id,
                turn_id=turn_id,
                run_id=run_id,
                attempt_no=attempt_no,
                client_seq=client_seq,
                seq=seq,
                event_type=event_type,
                payload=payload,
                created_at=utcnow(),
            )
            try:
                # SAVEPOINT：事件写入失败只回滚这条插入，不破坏调用方更大的事务。
                async with self._session.begin_nested():
                    self._session.add(row)
                    await self._session.flush()
            except IntegrityError:
                existing = await self._session.get(RunEvent, event_id)
                if existing is not None:
                    return self._duplicate_or_conflict(
                        existing,
                        turn_id=turn_id,
                        run_id=run_id,
                        attempt_no=attempt_no,
                        client_seq=client_seq,
                        event_type=event_type,
                        payload=payload,
                    )
                conflicting = await self._session.scalar(
                    select(RunEvent).where(
                        RunEvent.run_id == run_id,
                        RunEvent.client_seq == client_seq,
                    )
                )
                if conflicting is not None:
                    raise RunEventConflictError(
                        f"client_seq 冲突：run={run_id} client_seq={client_seq} "
                        f"已属于事件 {conflicting.event_id}"
                    ) from None
                if attempt_index + 1 >= _SEQ_CONFLICT_MAX_ATTEMPTS:
                    raise RunEventConflictError(
                        f"事件 seq 冲突重试后仍失败：event={event_id} "
                        f"turn={turn_id} seq={seq}"
                    ) from None
                await asyncio.sleep(random.uniform(0.002, 0.01))
                continue
            return EventAck(
                event_id=event_id,
                accepted=True,
                duplicate=False,
                turn_id=turn_id,
                run_id=run_id,
                client_seq=client_seq,
                seq=seq,
                persisted_at=row.created_at,
            )
        raise RunEventConflictError(  # pragma: no cover - 循环内必返回或抛错
            f"事件写入循环结束：event={event_id} turn={turn_id}"
        )

    async def _next_client_seq(self, run_id: str) -> int:
        current = await self._session.scalar(
            select(func.max(RunEvent.client_seq)).where(RunEvent.run_id == run_id)
        )
        return int(current or 0) + 1

    def _duplicate_or_conflict(
        self,
        existing: RunEvent,
        *,
        turn_id: str,
        run_id: str,
        attempt_no: int,
        client_seq: int,
        event_type: str,
        payload: dict,
    ):
        from feature_assistant.schemas.agent_runtime import EventAck

        same_identity = (
            existing.turn_id == turn_id
            and existing.run_id == run_id
            and existing.attempt_no == attempt_no
            and existing.client_seq == client_seq
            and existing.event_type == event_type
            and (existing.payload or {}) == payload
        )
        if not same_identity:
            raise RunEventConflictError(
                f"event_id 重复但内容不一致：{existing.event_id}"
            )
        return EventAck(
            event_id=existing.event_id,
            accepted=True,
            duplicate=True,
            turn_id=existing.turn_id,
            run_id=existing.run_id,
            client_seq=existing.client_seq,
            seq=existing.seq,
            persisted_at=existing.created_at,
        )


class DbRunEventSink:
    """DB 版 EventSink：每条事件一个短事务，COMMIT 后才返回 ack。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def emit(self, event):
        async with self._session_factory() as session:
            ack = await RunEventService(session).append(event)
            await session.commit()
            return ack
