"""Execute 响应契约：Session Service 消费的最终结算载荷。

设计依据：``docs/agent-runtime-selection.md`` §9。

- ``outcome`` 与 ``failure`` 恰好一个非空；
- ``answer_text`` 只由确定性 renderer 生成；
- ``citations`` 是 renderer 实际保留下来的证据引用（含 ``[S#]`` 标记）。
"""

from typing import Any

from pydantic import Field, model_validator

from ai_service.contracts.common import ContractModel
from ai_service.contracts.outcome import Outcome


class Citation(ContractModel):
    marker: str
    evidence_id: str
    source_type: str
    source_id: str
    source_version: str


class AgentFailure(ContractModel):
    code: str
    message: str
    retryable: bool = True
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class AgentExecuteResponse(ContractModel):
    outcome: Outcome | None = None
    answer_text: str = ""
    citations: list[Citation] = Field(default_factory=list)
    failure: AgentFailure | None = None
    diagnostics: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_exactly_one(self) -> "AgentExecuteResponse":
        if (self.outcome is None) == (self.failure is None):
            raise ValueError("outcome 与 failure 必须恰好一个非空")
        return self
