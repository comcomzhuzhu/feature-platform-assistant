"""Claim / AnswerDraft 契约：模型唯一可产出的结构化事实单元。

设计依据：``docs/agent-runtime-selection.md`` §1 / §4.3 / §8。

- 模型只产 claim 与 evidence id，不产最终用户可见文案；
- 每条事实 claim 必须至少绑定一条证据；
- claim id 与 evidence id 在各自容器内唯一。
"""

from enum import StrEnum

from pydantic import Field, field_validator, model_validator

from ai_service.contracts.common import ContractModel


class ClaimKind(StrEnum):
    DEFINITION = "definition"
    UNIT = "unit"
    SOURCE = "source"
    VERSION = "version"
    USAGE = "usage"
    LINEAGE = "lineage"
    QUALITY = "quality"
    LOOKUP = "lookup"
    EXISTENCE = "existence"
    USER_REQUIREMENT = "user_requirement"


class Claim(ContractModel):
    claim_id: str = Field(min_length=1, max_length=64)
    kind: ClaimKind
    text: str = Field(min_length=1, max_length=4000)
    evidence_ids: list[str] = Field(min_length=1, max_length=20)

    @field_validator("evidence_ids")
    @classmethod
    def _check_evidence_ids(cls, value: list[str]) -> list[str]:
        if any(not item.strip() for item in value):
            raise ValueError("evidence_ids 不得包含空值")
        if len(set(value)) != len(value):
            raise ValueError("evidence_ids 不得重复")
        return value


class AnswerDraft(ContractModel):
    """模型草稿：只包含 claim 列表，不含自由结束语或渲染文案。"""

    claims: list[Claim] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def _check_claim_ids_unique(self) -> "AnswerDraft":
        ids = [claim.claim_id for claim in self.claims]
        if len(set(ids)) != len(ids):
            raise ValueError("claim_id 不得重复")
        return self
