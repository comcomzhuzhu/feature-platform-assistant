"""静态 Workflow Registry。

模型不能选择未注册或未启用的 workflow；业务请求超出 MVP 能力时拒绝执行。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ai_service.contracts.agent import IntentResult, TaskIntent
from ai_service.settings import AIServiceSettings, get_ai_settings


class WorkflowId(StrEnum):
    KNOWLEDGE_QA = "knowledge_qa"
    FEATURE_CONSULTATION = "feature_consultation"
    FEATURE_REQUIREMENT = "feature_requirement"
    SMALLTALK = "smalltalk"
    UNSUPPORTED = "unsupported"
    BUSINESS_QUERY = "business_query"


@dataclass(frozen=True)
class WorkflowSpec:
    id: WorkflowId
    enabled: bool
    requires_knowledge: bool

    @property
    def gathers_evidence(self) -> bool:
        return self.requires_knowledge


_INTENT_TO_WORKFLOW = {
    TaskIntent.KNOWLEDGE_QA: WorkflowId.KNOWLEDGE_QA,
    TaskIntent.FEATURE_CONSULTATION: WorkflowId.FEATURE_CONSULTATION,
    TaskIntent.FEATURE_REQUIREMENT: WorkflowId.FEATURE_REQUIREMENT,
    TaskIntent.SMALLTALK: WorkflowId.SMALLTALK,
    TaskIntent.UNSUPPORTED: WorkflowId.UNSUPPORTED,
    TaskIntent.CLARIFICATION: WorkflowId.UNSUPPORTED,
    TaskIntent.BUSINESS_QUERY: WorkflowId.BUSINESS_QUERY,
}


class WorkflowRegistry:
    def __init__(self, specs: dict[WorkflowId, WorkflowSpec]) -> None:
        self._specs = specs

    def get(self, workflow_id: WorkflowId) -> WorkflowSpec | None:
        return self._specs.get(workflow_id)

    def resolve(self, intent: IntentResult) -> WorkflowSpec | None:
        workflow_id = _INTENT_TO_WORKFLOW.get(intent.task_intent)
        if workflow_id is None:
            return None
        spec = self._specs.get(workflow_id)
        return spec if spec is not None and spec.enabled else None


def build_default_registry(
    settings: AIServiceSettings | None = None,
) -> WorkflowRegistry:
    """按实施契约的 MVP 能力边界构建注册表。

    - knowledge_qa：真实 RAG 接入前 enabled=false（当前调用会得到 DECLINE；
      实际运行中由 GATHER 阶段无证据降级为 DEGRADED）；
    - feature_consultation：只回答文档证据支持的内容，不确认存在性；
    - feature_requirement：检索已有文档并整理需求草案；
    - business_query：禁用，请求映射为 unsupported。
    """
    settings = settings or get_ai_settings()
    return WorkflowRegistry(
        {
            WorkflowId.KNOWLEDGE_QA: WorkflowSpec(
                WorkflowId.KNOWLEDGE_QA,
                enabled=settings.agent_search_knowledge_enabled,
                requires_knowledge=True,
            ),
            WorkflowId.FEATURE_CONSULTATION: WorkflowSpec(
                WorkflowId.FEATURE_CONSULTATION,
                enabled=True,
                requires_knowledge=True,
            ),
            WorkflowId.FEATURE_REQUIREMENT: WorkflowSpec(
                WorkflowId.FEATURE_REQUIREMENT,
                enabled=True,
                requires_knowledge=True,
            ),
            WorkflowId.SMALLTALK: WorkflowSpec(
                WorkflowId.SMALLTALK, enabled=True, requires_knowledge=False
            ),
            WorkflowId.UNSUPPORTED: WorkflowSpec(
                WorkflowId.UNSUPPORTED, enabled=True, requires_knowledge=False
            ),
            WorkflowId.BUSINESS_QUERY: WorkflowSpec(
                WorkflowId.BUSINESS_QUERY, enabled=False, requires_knowledge=False
            ),
        }
    )
