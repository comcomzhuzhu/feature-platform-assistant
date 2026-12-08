"""内部评测通道路由。

鉴权与 ``internal_agent`` 一致：Bearer INTERNAL_SERVICE_TOKEN。
消息语义复用生产 feishu_group 链路，仅新增建会话与读状态的薄适配。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from feature_assistant.dependencies import EvalSessionServiceDep
from feature_assistant.routers.internal_agent import require_internal_token_dependency
from feature_assistant.schemas.eval_channel import (
    EvalMessageRequest,
    EvalMessageResponse,
    EvalSessionCreateRequest,
    EvalSessionResponse,
    EvalSessionSnapshot,
)
from feature_assistant.services.eval_session_service import EvalSessionNotFound

router = APIRouter(
    prefix="/internal/v1/eval",
    tags=["internal-eval"],
    dependencies=[Depends(require_internal_token_dependency)],
)


@router.post(
    "/sessions",
    response_model=EvalSessionResponse,
    status_code=status.HTTP_201_CREATED,
    description="幂等创建评测会话（feishu_group 通道，免工单绑定）",
)
async def create_eval_session_endpoint(
    payload: EvalSessionCreateRequest,
    service: EvalSessionServiceDep,
) -> EvalSessionResponse:
    return await service.ensure_session(payload.eval_session_id)


@router.post(
    "/messages",
    response_model=EvalMessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
    description="提交评测消息；粘性合并与历史继承走生产链路",
)
async def submit_eval_message_endpoint(
    payload: EvalMessageRequest,
    service: EvalSessionServiceDep,
) -> EvalMessageResponse:
    return await service.submit(
        eval_session_id=payload.eval_session_id,
        question=payload.question,
        event_time=payload.event_time,
        client_message_id=payload.client_message_id,
    )


@router.get(
    "/sessions/{eval_session_id}",
    response_model=EvalSessionSnapshot,
    description="读取评测会话的轮次与 run 状态",
)
async def get_eval_session_endpoint(
    eval_session_id: str,
    service: EvalSessionServiceDep,
) -> EvalSessionSnapshot:
    try:
        return await service.snapshot(eval_session_id)
    except EvalSessionNotFound as exc:
        raise HTTPException(
            status_code=404,
            detail={"error_code": "EVAL_SESSION_NOT_FOUND"},
        ) from exc
