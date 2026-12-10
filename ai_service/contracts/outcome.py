"""Outcome 契约：一次 attempt 的最终结算形状。

设计依据：``docs/agent-runtime-selection.md`` §4.3 / §8 / §9。

- 只有 ``ANSWER`` 是事实型结果，必须携带 draft 与证据；
- 非事实结果（CLARIFY / DECLINE / HANDOFF / DEGRADED）不得携带 draft/evidence，
  用户可见文案由确定性 renderer 按固定模板生成；
- claim 引用的 evidence id 必须存在于本次 outcome 的证据集合中。
"""

from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from ai_service.contracts.claim import AnswerDraft
from ai_service.contracts.common import ContractModel
from ai_service.contracts.evidence import Evidence
from ai_service.contracts.plan import HandoffReason


class OutcomeType(StrEnum):
    ANSWER = "ANSWER"
    CLARIFY = "CLARIFY"
    DECLINE = "DECLINE"
    HANDOFF = "HANDOFF"
    DEGRADED = "DEGRADED"


class Outcome(ContractModel):
    outcome_type: OutcomeType
    draft: AnswerDraft | None = None
    evidence: list[Evidence] = Field(default_factory=list, max_length=100)
    handoff_reason: HandoffReason | None = None
    diagnostics: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_shape(self) -> "Outcome":
        if self.outcome_type is OutcomeType.ANSWER:
            if self.draft is None:
                raise ValueError("ANSWER 必须提供 AnswerDraft")
            if not self.evidence:
                raise ValueError("ANSWER 必须至少提供一条证据")
        elif self.draft is not None or self.evidence:
            raise ValueError("非事实 outcome 不得携带 draft 或 evidence")

        if self.outcome_type is OutcomeType.HANDOFF:
            if self.handoff_reason is None:
                raise ValueError("HANDOFF 必须说明 handoff_reason")
        elif self.handoff_reason is not None:
            raise ValueError("只有 HANDOFF 才能携带 handoff_reason")

        ids = [item.evidence_id for item in self.evidence]
        if len(set(ids)) != len(ids):
            raise ValueError("evidence_id 不得重复")
        if self.draft is not None:
            known = set(ids)
            for claim in self.draft.claims:
                if not set(claim.evidence_ids) <= known:
                    raise ValueError("claim 引用了不存在的 evidence_id")
        return self
