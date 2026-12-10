"""principal → 知识范围解析（fail-closed 的输入）。

设计依据：``docs/agent-runtime-selection.md`` §6。

- ``source_types`` 为空表示 principal 未限制来源类型，不是“全量放宽”；
- 所有授权字段都为空时 ``is_empty`` 为真，策略层必须拒绝而不是全量检索；
- ``as_of`` 原样携带，由执行层作为工具过滤输入。
"""

from dataclasses import dataclass
from datetime import datetime

from ai_service.contracts.evidence import SourceType
from ai_service.contracts.request import PrincipalContext


@dataclass(frozen=True)
class KnowledgeScope:
    """一次请求可用的知识范围；空范围必须 fail-closed。"""

    permission_codes: tuple[str, ...]
    source_types: tuple[SourceType, ...]
    resource_ids: tuple[str, ...]
    feature_domains: tuple[str, ...]
    as_of: datetime | None

    @property
    def is_empty(self) -> bool:
        return not (
            self.permission_codes
            or self.source_types
            or self.resource_ids
            or self.feature_domains
        )


def resolve_knowledge_scope(principal: PrincipalContext) -> KnowledgeScope:
    """把 principal 解析为去重后的知识范围；不做任何默认放宽。"""

    ordered: list[SourceType] = []
    for item in principal.allowed_source_types:
        if item not in ordered:
            ordered.append(item)
    return KnowledgeScope(
        permission_codes=tuple(principal.permission_codes),
        source_types=tuple(ordered),
        resource_ids=tuple(principal.scope.resource_ids),
        feature_domains=tuple(principal.scope.feature_domains),
        as_of=principal.scope.as_of,
    )
