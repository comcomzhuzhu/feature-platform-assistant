"""内部评测通道的请求/响应模型。

评测复用 `feishu_group` 通道以覆盖粘性消息合并；这些模型只服务内部端点，
不进入公开 API。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

# 评测会话 id 只允许安全字符，避免拼进 external_ref 后产生歧义。
_EVAL_ID_PATTERN = r"^[A-Za-z0-9_.-]{1,64}$"


class EvalSessionCreateRequest(BaseModel):
    eval_session_id: str = Field(pattern=_EVAL_ID_PATTERN)


class EvalMessageRequest(BaseModel):
    eval_session_id: str = Field(pattern=_EVAL_ID_PATTERN)
    question: str = Field(min_length=1, max_length=4000)
    event_time: datetime | None = Field(
        default=None, description="消息发生时间；用于验证乱序合并，缺省按到达时间"
    )
    client_message_id: str | None = Field(
        default=None, max_length=128, description="幂等键；重复提交返回既有结果"
    )


class EvalSessionResponse(BaseModel):
    conversation_id: str
    external_ref: str


class EvalMessageResponse(BaseModel):
    conversation_id: str
    turn_id: str
    message_id: str
    run_id: str | None = None
    turn_status: str


class EvalRunItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    run_id: str
    attempt_no: int
    status: str
    outcome_type: str | None = None
    last_error: str | None = None


class EvalTurnItem(BaseModel):
    turn_id: str
    status: str
    merged_question: str
    message_count: int
    created_at: datetime
    runs: list[EvalRunItem] = Field(default_factory=list)


class EvalSessionSnapshot(BaseModel):
    conversation_id: str
    external_ref: str
    turns: list[EvalTurnItem] = Field(default_factory=list)
