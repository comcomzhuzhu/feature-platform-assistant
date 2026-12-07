"""Session Service 内部 Agent 接口：NDJSON 事件接收与租约查询。"""

from __future__ import annotations

import hmac
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.enums import RunStatus
from feature_assistant.models.models import Run, Turn
from feature_assistant.schemas.agent_runtime import AgentEvent
from feature_assistant.services.run_diagnostics import (
    DiagnosticNotFound,
    RunDiagnosticsService,
)
from feature_assistant.services.run_event_service import (
    RunEventConflictError,
    RunEventService,
    validate_event_payload,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal/v1/agent", tags=["internal-agent"])

_MAX_BATCH_EVENTS = 100
_MAX_LINE_BYTES = 64 * 1024
# 单批 body 上限：100 行 × (64 KiB + 换行)。
_MAX_BODY_BYTES = _MAX_BATCH_EVENTS * (_MAX_LINE_BYTES + 1)


def require_internal_token_dependency(
    request: Request, settings: Settings = Depends(get_settings)
) -> None:
    """FastAPI 依赖形式的内部鉴权：先于查询参数校验执行。"""
    _require_internal_token(request, settings)


def _require_internal_token(request: Request, settings: Settings) -> None:
    authorization = request.headers.get("authorization", "")
    expected = f"Bearer {settings.internal_service_token}"
    if not settings.internal_service_token or not hmac.compare_digest(
        authorization, expected
    ):
        raise HTTPException(status_code=401, detail={"error_code": "UNAUTHORIZED"})


def _acks_payload(acks: list) -> list[dict]:
    return [ack.model_dump(mode="json") for ack in acks]


def _invalid(line: int, acks: list) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={
            "error_code": "EVENT_INVALID",
            "line": line,
            "acks": _acks_payload(acks),
        },
    )


async def _read_ndjson_lines(
    request: Request,
) -> tuple[list[bytes], JSONResponse | None]:
    """有界读取 NDJSON：先看 Content-Length，chunked 时按块累计总字节。"""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length)
        except ValueError:
            return [], _invalid(1, [])
        if declared > _MAX_BODY_BYTES:
            return [], _invalid(1, [])

    lines: list[bytes] = []
    buffer = b""
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > _MAX_BODY_BYTES:
            return [], _invalid(len(lines) + 1, [])
        buffer += chunk
        while b"\n" in buffer:
            raw, _, buffer = buffer.partition(b"\n")
            raw = raw.rstrip(b"\r")
            if raw.strip():
                lines.append(raw)
            if len(lines) > _MAX_BATCH_EVENTS:
                return [], _invalid(len(lines), [])
    if buffer.strip():
        lines.append(buffer.rstrip(b"\r"))
    if len(lines) > _MAX_BATCH_EVENTS:
        return [], _invalid(len(lines), [])
    return lines, None


@router.post("/events")
async def ingest_events(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    _require_internal_token(request, settings)
    lines, error = await _read_ndjson_lines(request)
    if error is not None:
        return error

    acks = []
    for line_no, raw_line in enumerate(lines, start=1):
        if len(raw_line) > _MAX_LINE_BYTES:
            return _invalid(line_no, acks)
        try:
            event = AgentEvent.model_validate_json(raw_line)
        except ValueError:
            return _invalid(line_no, acks)

        payload_error = validate_event_payload(
            event.event_type.value, event.payload
        )
        if payload_error is not None:
            logger.warning(
                "内部事件 payload 非法：event=%s type=%s detail=%s",
                event.event_id,
                event.event_type.value,
                payload_error,
            )
            return _invalid(line_no, acks)

        async with SessionFactory() as session:
            try:
                ack = await RunEventService(session).append(event)
                await session.commit()
            except RunEventConflictError:
                return JSONResponse(
                    status_code=409,
                    content={
                        "error_code": "EVENT_CONFLICT",
                        "event_id": event.event_id,
                        "acks": _acks_payload(acks),
                    },
                )
            except Exception:
                logger.exception("内部事件写入失败：event=%s", event.event_id)
                return JSONResponse(
                    status_code=503,
                    content={
                        "error_code": "EVENT_STORE_UNAVAILABLE",
                        "acks": _acks_payload(acks),
                    },
                )
        acks.append(ack)

    return Response(
        content="\n".join(ack.model_dump_json() for ack in acks),
        media_type="application/x-ndjson",
    )


@router.get("/diagnostics", dependencies=[Depends(require_internal_token_dependency)])
async def get_diagnostics(
    run_id: str | None = Query(default=None, max_length=64),
    trace_id: str | None = Query(default=None, max_length=64),
):
    """按 run_id 或 trace_id 二选一查询跨 attempt 只读诊断。"""
    if bool(run_id) == bool(trace_id):
        raise HTTPException(
            status_code=400,
            detail={"error_code": "RUN_OR_TRACE_ID_REQUIRED"},
        )
    async with SessionFactory() as session:
        try:
            service = RunDiagnosticsService(session)
            if run_id:
                return await service.get_by_run(run_id)
            return await service.get_by_trace(trace_id or "")
        except DiagnosticNotFound:
            raise HTTPException(
                status_code=404,
                detail={
                    "error_code": "RUN_NOT_FOUND" if run_id else "TRACE_NOT_FOUND"
                },
            ) from None


@router.get("/runs/{run_id}/lease")
async def get_run_lease(
    run_id: str,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    _require_internal_token(request, settings)
    async with SessionFactory() as session:
        run = await session.get(Run, run_id)
        turn = await session.get(Turn, run.turn_id) if run is not None else None
    if run is None:
        return JSONResponse(status_code=404, content={"error_code": "RUN_NOT_FOUND"})
    locked_until = run.locked_until
    active = (
        run.status == RunStatus.RUNNING.value
        and locked_until is not None
        and locked_until > utcnow()
    )
    return JSONResponse(
        content={
            "run_id": run.id,
            "turn_id": run.turn_id,
            "conversation_id": turn.conversation_id if turn is not None else None,
            "attempt_no": run.attempt_no,
            "active": active,
            "status": run.status,
            "locked_until": locked_until.isoformat() if locked_until else None,
        }
    )
