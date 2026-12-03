"""会话与提问路由。"""

from fastapi import APIRouter, status

from feature_assistant.dependencies import (
    ConversationServiceDep,
    CurrentUserDep,
    HandoffServiceDep,
)
from feature_assistant.schemas import (
    AskRequest,
    AskResponse,
    BridgeMessageRequest,
    ConversationDetail,
    ConversationResolveRequest,
    ConversationStatusUpdateRequest,
    ConversationSummary,
    CsatSubmitRequest,
    HandoffRequest,
    HandoffResponse,
    MessageDetail,
    TraceDetail,
    TurnDetail,
)

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


@router.post(
    "/messages",
    response_model=AskResponse,
    status_code=status.HTTP_202_ACCEPTED,
    description="提交提问；回答由后台 worker 异步生成，可轮询 /turns/{turn_id}",
)
async def ask_endpoint(
    payload: AskRequest,
    service: ConversationServiceDep,
    user: CurrentUserDep,
) -> AskResponse:
    return await service.ask(user_id=user.user_id, payload=payload)


@router.get("/conversations", response_model=list[ConversationSummary])
async def list_conversations_endpoint(
    service: ConversationServiceDep,
    user: CurrentUserDep,
) -> list[ConversationSummary]:
    return await service.list_conversations(user_id=user.user_id)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation_endpoint(
    conversation_id: str,
    service: ConversationServiceDep,
    user: CurrentUserDep,
) -> ConversationDetail:
    return await service.get_conversation(user_id=user.user_id, conversation_id=conversation_id)


@router.get("/turns/{turn_id}", response_model=TurnDetail)
async def get_turn_endpoint(
    turn_id: str,
    service: ConversationServiceDep,
    user: CurrentUserDep,
) -> TurnDetail:
    return await service.get_turn(user_id=user.user_id, turn_id=turn_id)


@router.get("/traces/{message_id}", response_model=TraceDetail)
async def trace_endpoint(
    message_id: str,
    service: ConversationServiceDep,
    user: CurrentUserDep,
) -> TraceDetail:
    """按飞书 message_id 或内部消息 id 追溯 message → turn → run。"""
    return await service.get_trace(user_id=user.user_id, message_id=message_id)


@router.patch("/conversations/{conversation_id}/status", response_model=ConversationSummary)
async def update_conversation_status_endpoint(
    conversation_id: str,
    payload: ConversationStatusUpdateRequest,
    service: ConversationServiceDep,
    user: CurrentUserDep,
) -> ConversationSummary:
    return await service.update_status(
        user_id=user.user_id,
        conversation_id=conversation_id,
        status=payload.status,
    )


@router.post(
    "/conversations/{conversation_id}/handoff",
    response_model=HandoffResponse,
    status_code=status.HTTP_201_CREATED,
    description="网页转人工：创建工单、通知飞书工单群，并暂停该会话的 AI 回答",
)
async def handoff_endpoint(
    conversation_id: str,
    payload: HandoffRequest,
    service: HandoffServiceDep,
    user: CurrentUserDep,
) -> HandoffResponse:
    return await service.create(
        user_id=user.user_id,
        conversation_id=conversation_id,
        payload=payload,
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=MessageDetail,
    status_code=status.HTTP_201_CREATED,
    description="转人工期间网页用户发消息：写入会话并桥接到飞书线程",
)
async def bridge_message_endpoint(
    conversation_id: str,
    payload: BridgeMessageRequest,
    service: HandoffServiceDep,
    user: CurrentUserDep,
) -> MessageDetail:
    return await service.relay_web_message(
        user_id=user.user_id,
        conversation_id=conversation_id,
        content=payload.content,
    )


@router.post(
    "/conversations/{conversation_id}/resolve",
    response_model=ConversationSummary,
    description="发起人确认已解决；可同时提交满意度，未提交则发起评价",
)
async def resolve_conversation_endpoint(
    conversation_id: str,
    payload: ConversationResolveRequest,
    service: ConversationServiceDep,
    user: CurrentUserDep,
) -> ConversationSummary:
    return await service.resolve(
        user_id=user.user_id,
        conversation_id=conversation_id,
        payload=payload,
    )


@router.post(
    "/conversations/{conversation_id}/csat",
    response_model=ConversationSummary,
    description="提交满意度评分（1-5）",
)
async def submit_csat_endpoint(
    conversation_id: str,
    payload: CsatSubmitRequest,
    service: ConversationServiceDep,
    user: CurrentUserDep,
) -> ConversationSummary:
    return await service.submit_csat(
        user_id=user.user_id,
        conversation_id=conversation_id,
        payload=payload,
    )
