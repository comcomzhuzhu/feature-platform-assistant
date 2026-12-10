"""固定模板文案（R5）：所有非事实回答与降级码的确定性文案。

设计依据：``docs/agent-runtime-selection.md`` §8。

renderer 只能使用本模块的固定文案或已验证 claims，不得使用模型自由文本。
"""

from ai_service.contracts.plan import DenyReason, HandoffReason

MAX_CITATIONS = 5

SMALLTALK_TEXT = (
    "你好，我是特征平台助手，可以帮你确认特征口径、来源、使用方式与流程。"
    "请直接描述你的问题。"
)

DENY_TEXTS: dict[DenyReason, str] = {
    DenyReason.OUT_OF_SCOPE: "这个问题不在当前服务范围内，暂时无法处理。",
    DenyReason.UNSUPPORTED: "抱歉，这个问题超出当前能力范围，暂时无法处理。",
    DenyReason.BUSINESS_QUERY_DISABLED: (
        "暂不支持直接查询数据；我可以帮你确认特征口径、来源或使用方式。"
    ),
    DenyReason.PERMISSION_DENIED: (
        "当前账号没有访问所需知识范围的权限；请申请权限或联系值班同学。"
    ),
    DenyReason.SCOPE_EMPTY: (
        "当前没有可用的知识范围，无法检索；请联系管理员确认权限配置。"
    ),
}

HANDOFF_TEXTS: dict[HandoffReason, str] = {
    HandoffReason.EXPLICIT_REQUEST: "已为你转接人工，请稍候。",
    HandoffReason.CLARIFICATION_FAILED: "多次澄清仍未确认问题，已转人工跟进。",
    HandoffReason.HIGH_RISK_UNAVAILABLE: (
        "该问题风险较高，但权威目录与知识检索暂不可用，已转人工确认。"
    ),
    HandoffReason.PRECONDITION_BLOCKED: "当前不在自动应答的服务范围内，已转人工处理。",
}

DEGRADED_TEXTS: dict[str, str] = {
    "INSUFFICIENT_COVERAGE": (
        "权威目录覆盖不完整，无法确认该特征是否存在；请稍后重试或转人工。"
    ),
    "CATALOG_MISSING_SNAPSHOT": (
        "权威目录未返回快照版本，无法给出可追责结论；请稍后重试或转人工。"
    ),
    "COVERAGE_NOT_REPORTED": (
        "知识检索未报告覆盖范围，无法确认结果是否完整；请稍后重试或转人工。"
    ),
    "SCOPE_EMPTY": (
        "当前没有可用的知识范围，无法检索；请联系管理员确认权限配置。"
    ),
    "CATALOG_SCOPE_DENIED": (
        "当前账号无权访问该目录范围，无法核验；请申请权限或转人工。"
    ),
    "RAG_SCOPE_DENIED": "当前账号无权检索该知识范围；请申请权限或转人工。",
    "CATALOG_DENIED": "权威目录拒绝了本次访问，无法核验；请稍后重试或转人工。",
    "RAG_DENIED": "知识检索拒绝了本次访问，无法检索；请稍后重试或转人工。",
    "UPSTREAM_DENIED": "上游拒绝了本次访问，无法完成回答；请稍后重试或转人工。",
    "MODEL_INVALID_OUTPUT": (
        "模型输出未通过校验，已停止生成；请稍后重试或转人工。"
    ),
    "MODEL_UNAVAILABLE": "答案生成服务暂不可用；请稍后重试或转人工。",
    "UNDERSTANDING_UNAVAILABLE": (
        "问题理解服务暂不可用，无法开始回答；请稍后重试或转人工。"
    ),
    "TOOL_BUDGET_EXHAUSTED": (
        "本次问题需要的工具调用超出预算，已停止执行；请拆分问题或转人工。"
    ),
    "CATALOG_TIMEOUT": "权威目录查询超时，无法核验；请稍后重试或转人工。",
    "RAG_TIMEOUT": "知识检索超时，无法取得证据；请稍后重试或转人工。",
    "UPSTREAM_TIMEOUT": "上游服务超时，无法完成本次回答；请稍后重试或转人工。",
    "DEADLINE_EXCEEDED": "本次执行超出时间预算，已停止；请稍后重试或转人工。",
    "CATALOG_UPSTREAM_UNAVAILABLE": (
        "权威目录暂不可用，无法核验；请稍后重试或转人工。"
    ),
    "RAG_UPSTREAM_UNAVAILABLE": "知识检索暂不可用，无法取得证据；请稍后重试或转人工。",
    "UPSTREAM_UNAVAILABLE": "上游服务暂不可用，无法完成本次回答；请稍后重试或转人工。",
    "TOOL_NOT_CONFIGURED": "所需工具未配置，无法完成本次回答；请联系值班同学。",
    "NO_EVIDENCE": "没有检索到可引用的证据，暂时无法回答；请补充信息或转人工。",
    "SOP_NOT_FOUND": "暂无流程记录。请确认场景描述，或转人工确认。",
    "CLAIM_VERIFICATION_FAILED": (
        "回答未通过证据校验，已停止输出；请稍后重试或转人工。"
    ),
    "EXISTENCE_BINDING": (
        "存在性结论未能绑定权威目录证据，已停止输出；请转人工确认。"
    ),
    "CATALOG_NOT_FOUND": (
        "权威目录接口未找到对应资源，无法核验；请稍后重试或转人工。"
    ),
    "RAG_NOT_FOUND": "知识检索接口未找到对应资源，无法检索；请稍后重试或转人工。",
    "CATALOG_INVALID_RESPONSE": "权威目录返回了无法解析的数据；请稍后重试或转人工。",
    "RAG_INVALID_RESPONSE": "知识检索返回了无法解析的数据；请稍后重试或转人工。",
    "CATALOG_RESPONSE_TOO_LARGE": "权威目录响应超出限制；请稍后重试或转人工。",
    "RAG_RESPONSE_TOO_LARGE": "知识检索响应超出限制；请稍后重试或转人工。",
    "CATALOG_INVALID_INPUT": "目录查询参数无效，无法核验；请转人工确认。",
    "RAG_INVALID_INPUT": "检索参数无效，无法取得证据；请转人工确认。",
    "CATALOG_REQUEST_TOO_LARGE": "目录查询请求超出限制；请转人工确认。",
}

_DEGRADED_FALLBACK = "暂时无法完成本次回答；请稍后重试或转人工。"


def degraded_text(error_code: str | None) -> str:
    """按错误码返回固定降级文案；未知码也必须有确定文案。"""

    if not error_code:
        return _DEGRADED_FALLBACK
    if error_code in DEGRADED_TEXTS:
        return DEGRADED_TEXTS[error_code]
    if error_code.endswith("_TIMEOUT"):
        return DEGRADED_TEXTS["UPSTREAM_TIMEOUT"]
    if error_code.endswith("_DENIED"):
        return DEGRADED_TEXTS["UPSTREAM_DENIED"]
    if error_code.endswith("_UNAVAILABLE"):
        return DEGRADED_TEXTS["UPSTREAM_UNAVAILABLE"]
    if error_code.endswith(
        (
            "_CONNECTION_ERROR",
            "_HTTP_ERROR",
            "_RATE_LIMITED",
            "_INVALID_RESPONSE",
            "_RESPONSE_TOO_LARGE",
            "_INVALID_INPUT",
        )
    ):
        return DEGRADED_TEXTS["UPSTREAM_UNAVAILABLE"]
    return _DEGRADED_FALLBACK


def deny_text(reason: DenyReason | None) -> str:
    if reason is None:
        return DENY_TEXTS[DenyReason.UNSUPPORTED]
    return DENY_TEXTS.get(reason, DENY_TEXTS[DenyReason.UNSUPPORTED])


def handoff_text(reason: HandoffReason | None) -> str:
    if reason is None:
        return HANDOFF_TEXTS[HandoffReason.CLARIFICATION_FAILED]
    return HANDOFF_TEXTS.get(
        reason, HANDOFF_TEXTS[HandoffReason.CLARIFICATION_FAILED]
    )
