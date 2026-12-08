"""可预期的业务异常，由 app 层统一转换为 HTTP 响应。"""


class AppError(Exception):
    """带 HTTP 状态码的业务异常。"""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


CLOSED_CONVERSATION_GUIDANCE = (
    "当前会话已关闭归档，无法继续应答；请新建工单群或联系值班同学。"
)


class ConversationClosedError(AppError):
    """会话已归档（CLOSED）：拒绝继续问答，但允许渠道层落一条可追踪提示。"""

    def __init__(self, message: str = CLOSED_CONVERSATION_GUIDANCE) -> None:
        super().__init__(message, status_code=409)


class ConversationHandedOffError(AppError):
    """会话已转人工：暂停 AI，由值班接管；渠道层落提示而不是 500。"""

    def __init__(self, message: str = "会话已转人工，请等待值班同学回复") -> None:
        super().__init__(message, status_code=409)
