"""具名工具注册、授权、状态映射与 fake adapter 契约。"""

from datetime import datetime, timedelta

import pytest

from feature_assistant.schemas.agent_runtime import (
    Evidence,
    EvidenceKind,
    PrincipalContext,
    SearchKnowledgeInput,
    ToolContext,
    ToolRiskLevel,
    ToolResult,
    ToolSpec,
    ToolStatus,
    ToolUsage,
)
from ai_service.retrieval import RetrievalCitation
from ai_service.runtime.tools import (
    SearchKnowledgeAdapter,
    StaticSearchKnowledgeAdapter,
    ToolExecutor,
    ToolRegistry,
    build_default_tool_registry,
    map_http_status,
)
from ai_service.settings import AIServiceSettings
from feature_assistant.common.utils import utcnow

NOW = utcnow()


def _context(
    *,
    permissions: list[str] | None = None,
    deadline_at: datetime | None = None,
) -> ToolContext:
    return ToolContext(
        request_id="run_1",
        trace_id="turn_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        principal=PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=permissions or [],
        ),
        cancellation_ref="run:run_1",
        deadline_at=deadline_at or (NOW + timedelta(seconds=30)),
    )


def _evidence(evidence_id: str = "ev1") -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=EvidenceKind.RAG_CHUNK,
        source_id="doc_1",
        source_version="v1",
        title="文档",
        snippet="内容",
        observed_at=NOW,
        trust="trusted",
    )


class _Cancelled:
    async def is_cancelled(self, cancellation_ref: str) -> bool:
        return True


def _executor(adapter) -> ToolExecutor:
    registry = ToolRegistry()
    registry.register(adapter)
    registry.register_policy("kb_read_v1", lambda _context: True)
    return ToolExecutor(registry)


class _StaticRetrieval:
    def __init__(self, items: list[RetrievalCitation]) -> None:
        self.items = items
        self.calls: list[dict] = []

    async def search(
        self,
        *,
        question: str,
        top_k: int = 5,
        filters: dict | None = None,
        deadline_at=None,
    ) -> list[RetrievalCitation]:
        self.calls.append(dict(filters or {}))
        return list(self.items)


def _citation(
    source_type: str = "FEISHU_DOC",
    visibility: str = "INTERNAL",
    trust: str = "trusted",
    *,
    domain: str | None = None,
    resource_id: str | None = None,
    source_id: str | None = None,
) -> RetrievalCitation:
    return RetrievalCitation(
        source_type=source_type,
        source_id=source_id or f"{source_type.lower()}_1",
        title="特征文档",
        doc_version="v1",
        snippet="user_gender 表示用户性别。",
        domain=domain,
        resource_id=resource_id,
        visibility=visibility,
        trust=trust,
    )


async def test_ok_result_and_usage() -> None:
    executor = _executor(StaticSearchKnowledgeAdapter([_evidence()]))
    result = await executor.execute(
        "search_knowledge", SearchKnowledgeInput(query="user_gender"), _context()
    )
    assert result.status is ToolStatus.OK
    assert result.tool_call_id
    assert result.usage is not None and result.usage.duration_ms >= 0
    assert result.evidence[0].tool_call_id == result.tool_call_id


async def test_downstream_timeout_is_retryable() -> None:
    class _TimeoutAdapter(StaticSearchKnowledgeAdapter):
        async def execute(self, tool_input, context) -> ToolResult:
            raise TimeoutError("downstream timeout")

    result = await _executor(_TimeoutAdapter([_evidence()])).execute(
        "search_knowledge", SearchKnowledgeInput(query="x"), _context()
    )
    assert result.status is ToolStatus.TIMEOUT
    assert result.error_code == "TOOL_TIMEOUT"
    assert result.retryable is True


async def test_retrieval_trust_is_propagated() -> None:
    adapter = SearchKnowledgeAdapter(
        _StaticRetrieval([_citation(trust="unverified")]), enabled=True
    )
    result = await _executor(adapter).execute(
        "search_knowledge",
        SearchKnowledgeInput(query="user_gender"),
        _context(permissions=["knowledge:read"]),
    )
    assert result.status is ToolStatus.OK
    assert result.evidence[0].trust == "unverified"


async def test_kept_citations_include_feature_identity() -> None:
    citation = _citation(resource_id="table_a")
    citation = citation.model_copy(
        update={
            "feature_key": "derived:profile:user_gender",
            "feature_id": "fid_1",
            "display_name": "用户性别",
            "status": "ACTIVE",
            "owner": "owner_a",
            "feature_names": ["user_gender"],
            "aliases": ["性别"],
        }
    )
    executor = _executor(SearchKnowledgeAdapter(_StaticRetrieval([citation]), enabled=True))
    result = await executor.execute(
        "search_knowledge",
        SearchKnowledgeInput(query="user_gender"),
        _context(permissions=["knowledge:read"]),
    )
    assert result.status is ToolStatus.OK
    assert result.citations[0]["feature_key"] == "derived:profile:user_gender"
    assert result.citations[0]["owner"] == "owner_a"
    assert result.citations[0]["feature_names"] == ["user_gender"]
    # 事件里的候选摘要必须带身份字段，否则失败轨迹导出只剩 score，
    # 评测样本无法核对召回了什么。
    summary = result.diagnostics["candidates"][0]
    assert summary["feature_key"] == "derived:profile:user_gender"
    assert summary["feature_id"] == "fid_1"
    assert summary["display_name"] == "用户性别"
    assert summary["resource_id"] == "table_a"
    assert summary["status"] == "ACTIVE"
    assert summary["owner"] == "owner_a"
    assert summary["snippet_chars"] > 0


async def test_empty_result_is_not_failure() -> None:
    executor = _executor(StaticSearchKnowledgeAdapter([]))
    result = await executor.execute(
        "search_knowledge", SearchKnowledgeInput(query="x"), _context()
    )
    assert result.status is ToolStatus.EMPTY
    assert result.evidence == []


async def test_invalid_input_rejected_before_handler() -> None:
    executor = _executor(StaticSearchKnowledgeAdapter([_evidence()]))
    result = await executor.execute("search_knowledge", {"query": "x"}, _context())
    assert result.status is ToolStatus.INVALID_INPUT
    assert result.error_code == "INVALID_TOOL_INPUT"


async def test_missing_permission_denied() -> None:
    spec = StaticSearchKnowledgeAdapter.spec.model_copy(
        update={"required_permissions": ["knowledge:read"]}
    )
    executor = _executor(StaticSearchKnowledgeAdapter([_evidence()], spec=spec))
    result = await executor.execute(
        "search_knowledge", SearchKnowledgeInput(query="x"), _context()
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "PERMISSION_DENIED"


async def test_resource_policy_denied() -> None:
    registry = ToolRegistry()
    registry.register(StaticSearchKnowledgeAdapter([_evidence()]))
    registry.register_policy("kb_read_v1", lambda _context: False)
    executor = ToolExecutor(registry)
    result = await executor.execute(
        "search_knowledge", SearchKnowledgeInput(query="x"), _context()
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "RESOURCE_POLICY_DENIED"


async def test_disabled_tool_is_rejected() -> None:
    spec = StaticSearchKnowledgeAdapter.spec.model_copy(update={"enabled": False})
    executor = _executor(StaticSearchKnowledgeAdapter([_evidence()], spec=spec))
    result = await executor.execute(
        "search_knowledge", SearchKnowledgeInput(query="x"), _context()
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "TOOL_DISABLED"


def test_medium_and_high_risk_tools_cannot_register() -> None:
    spec = StaticSearchKnowledgeAdapter.spec.model_copy(
        update={"risk_level": ToolRiskLevel.MEDIUM}
    )
    with pytest.raises(ValueError):
        ToolRegistry().register(StaticSearchKnowledgeAdapter([_evidence()], spec=spec))


async def test_deadline_exceeded_returns_timeout() -> None:
    executor = _executor(StaticSearchKnowledgeAdapter([_evidence()]))
    result = await executor.execute(
        "search_knowledge",
        SearchKnowledgeInput(query="x"),
        _context(deadline_at=NOW - timedelta(seconds=1)),
    )
    assert result.status is ToolStatus.TIMEOUT
    assert result.error_code == "DEADLINE_EXCEEDED"


async def test_cancelled_attempt_stops_tool_call() -> None:
    executor = _executor(StaticSearchKnowledgeAdapter([_evidence()]))
    result = await executor.execute(
        "search_knowledge",
        SearchKnowledgeInput(query="x"),
        _context(),
        cancellation=_Cancelled(),
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "CANCELLED"


async def test_duplicate_evidence_id_rejected() -> None:
    executor = _executor(
        StaticSearchKnowledgeAdapter([_evidence("ev1"), _evidence("ev1")])
    )
    result = await executor.execute(
        "search_knowledge", SearchKnowledgeInput(query="x"), _context()
    )
    assert result.status is ToolStatus.FAILED
    assert result.error_code == "DUPLICATE_EVIDENCE_ID"


def test_http_status_mapping() -> None:
    assert map_http_status(200) == (ToolStatus.OK, False)
    assert map_http_status(400) == (ToolStatus.INVALID_INPUT, False)
    assert map_http_status(401) == (ToolStatus.DENIED, False)
    assert map_http_status(403) == (ToolStatus.DENIED, False)
    assert map_http_status(404) == (ToolStatus.FAILED, False)
    assert map_http_status(404, not_found_is_empty=True) == (ToolStatus.EMPTY, False)
    assert map_http_status(429) == (ToolStatus.FAILED, True)
    assert map_http_status(503) == (ToolStatus.FAILED, True)


def test_tool_spec_has_required_risk_metadata() -> None:
    spec: ToolSpec = StaticSearchKnowledgeAdapter.spec
    assert spec.risk_level is ToolRiskLevel.LOW
    assert spec.resource_policy_id
    assert spec.principal_mode in ("delegated_user", "service")


async def test_source_type_scope_filters_retrieval_hits() -> None:
    adapter = SearchKnowledgeAdapter(
        _StaticRetrieval([_citation("FEISHU_DOC"), _citation("TICKET")]),
        enabled=True,
    )
    result = await _executor(adapter).execute(
        "search_knowledge",
        SearchKnowledgeInput(query="user_gender", filters={"source_types": ["FEISHU_DOC"]}),
        _context(permissions=["knowledge:read"]),
    )
    assert result.status is ToolStatus.OK
    assert [item.source_type for item in result.evidence] == ["FEISHU_DOC"]
    assert result.coverage is not None and result.coverage.complete is False


async def test_domain_and_resource_scope_fail_closed() -> None:
    retrieval = _StaticRetrieval(
        [
            _citation(domain="user_profile", resource_id="doc_1", source_id="doc_1"),
            _citation(domain="order", resource_id="doc_2", source_id="doc_2"),
            _citation(source_id="doc_3"),
        ]
    )
    adapter = SearchKnowledgeAdapter(retrieval, enabled=True)
    filters = {
        "feature_domains": ["user_profile"],
        "resource_ids": ["doc_1"],
    }
    result = await _executor(adapter).execute(
        "search_knowledge",
        SearchKnowledgeInput(query="user_gender", filters=filters),
        _context(permissions=["knowledge:read"]),
    )
    assert [item.source_id for item in result.evidence] == ["doc_1"]
    assert retrieval.calls[0] == filters

    unrestricted = await _executor(adapter).execute(
        "search_knowledge",
        SearchKnowledgeInput(query="user_gender"),
        _context(permissions=["knowledge:read"]),
    )
    assert {item.source_id for item in unrestricted.evidence} == {
        "doc_1",
        "doc_2",
        "doc_3",
    }


async def test_restricted_hits_require_explicit_permission() -> None:
    adapter = SearchKnowledgeAdapter(
        _StaticRetrieval([_citation(visibility="RESTRICTED")]), enabled=True
    )
    executor = _executor(adapter)

    denied = await executor.execute(
        "search_knowledge",
        SearchKnowledgeInput(query="user_gender"),
        _context(permissions=["knowledge:read"]),
    )
    assert denied.status is ToolStatus.EMPTY
    assert denied.evidence == []

    allowed = await executor.execute(
        "search_knowledge",
        SearchKnowledgeInput(query="user_gender"),
        _context(permissions=["knowledge:read", "knowledge:restricted"]),
    )
    assert allowed.status is ToolStatus.OK
    assert [item.visibility for item in allowed.evidence] == ["RESTRICTED"]


async def test_default_registry_requires_knowledge_read_permission() -> None:
    settings = AIServiceSettings(agent_search_knowledge_enabled=True)
    executor = ToolExecutor(
        build_default_tool_registry(settings, retrieval=_StaticRetrieval([_citation()]))
    )

    denied = await executor.execute(
        "search_knowledge", SearchKnowledgeInput(query="user_gender"), _context()
    )
    assert denied.status is ToolStatus.DENIED
    assert denied.error_code == "RESOURCE_POLICY_DENIED"

    allowed = await executor.execute(
        "search_knowledge",
        SearchKnowledgeInput(query="user_gender"),
        _context(permissions=["knowledge:read"]),
    )
    assert allowed.status is ToolStatus.OK


async def test_response_over_limit_is_reported_without_coverage() -> None:
    adapter = SearchKnowledgeAdapter(
        _StaticRetrieval([_citation() for _ in range(21)]), enabled=True
    )
    result = await _executor(adapter).execute(
        "search_knowledge",
        SearchKnowledgeInput(query="user_gender"),
        _context(permissions=["knowledge:read"]),
    )
    assert result.status is ToolStatus.RESPONSE_TOO_LARGE
    assert result.error_code == "RESPONSE_TOO_LARGE"
    assert result.evidence == []
    assert result.coverage is None


async def test_usage_is_measured_without_fabricating_tokens() -> None:
    result = await _executor(
        StaticSearchKnowledgeAdapter([_evidence()])
    ).execute("search_knowledge", SearchKnowledgeInput(query="x"), _context())
    assert result.usage is not None
    assert result.usage.duration_ms >= 0
    assert result.usage.input_tokens is None
    assert result.usage.cost_microusd is None


async def test_adapter_usage_is_preserved() -> None:
    class _UsageAdapter(StaticSearchKnowledgeAdapter):
        async def execute(self, tool_input, context) -> ToolResult:
            return ToolResult(
                tool_call_id="",
                tool_name=self.spec.name,
                status=ToolStatus.OK,
                evidence=self.items,
                usage=ToolUsage(input_tokens=10, output_tokens=5, duration_ms=7),
            )

    result = await _executor(_UsageAdapter([_evidence()])).execute(
        "search_knowledge", SearchKnowledgeInput(query="x"), _context()
    )
    assert result.usage is not None
    assert result.usage.input_tokens == 10
    assert result.usage.output_tokens == 5
    assert result.usage.duration_ms == 7


async def test_rag_filter_diagnostics_explain_each_disposition() -> None:
    citations = [
        _citation(source_type="SQL", source_id="returned", domain="d1", resource_id="r1"),
        _citation(
            source_type="TICKET", source_id="wrong-source", domain="d1", resource_id="r1"
        ),
        _citation(source_type="SQL", source_id="wrong-domain", domain="d2", resource_id="r1"),
        _citation(source_type="SQL", source_id="wrong-resource", domain="d1", resource_id="r2"),
        _citation(
            source_type="SQL",
            source_id="restricted",
            domain="d1",
            resource_id="r1",
            visibility="RESTRICTED",
        ),
    ]
    adapter = SearchKnowledgeAdapter(_StaticRetrieval(citations), enabled=True)
    result = await _executor(adapter).execute(
        "search_knowledge",
        SearchKnowledgeInput(
            query="x",
            filters={
                "source_types": ["SQL"],
                "feature_domains": ["d1"],
                "resource_ids": ["r1"],
            },
        ),
        _context(permissions=["knowledge:read"]),
    )
    assert result.status is ToolStatus.OK
    diagnostics = result.diagnostics
    assert diagnostics["upstream_count"] == 5
    assert diagnostics["returned_count"] == 1
    assert diagnostics["filtered_count"] == 4
    assert diagnostics["source_type_filtered"] == 1
    assert diagnostics["domain_filtered"] == 1
    assert diagnostics["resource_filtered"] == 1
    assert diagnostics["visibility_filtered"] == 1
    assert [item["disposition"] for item in diagnostics["candidates"]] == [
        "RETURNED",
        "SOURCE_TYPE_FILTERED",
        "DOMAIN_FILTERED",
        "RESOURCE_FILTERED",
        "VISIBILITY_FILTERED",
    ]
    summary = diagnostics["candidates"][0]
    assert set(summary) == {
        "source_id",
        "source_type",
        "title",
        "doc_version",
        "score",
        "trust",
        "visibility",
        "disposition",
        # 身份/状态字段与失败轨迹导出器白名单同名。
        "feature_key",
        "feature_id",
        "display_name",
        "domain",
        "resource_id",
        "status",
        "owner",
        "snippet_chars",
        "snippet_sha256_16",
    }
    assert summary["snippet_chars"] > 0
    assert len(summary["snippet_sha256_16"]) == 16
    assert "snippet" not in summary


async def test_rag_diagnostics_cap_candidates_and_cover_empty() -> None:
    citations = [_citation(source_id=f"doc_{index}") for index in range(12)]
    result = await _executor(
        SearchKnowledgeAdapter(_StaticRetrieval(citations), enabled=True)
    ).execute("search_knowledge", SearchKnowledgeInput(query="x"), _context())
    assert len(result.diagnostics["candidates"]) == 10
    assert result.diagnostics["upstream_count"] == 12
    assert result.diagnostics["returned_count"] == 12

    empty = await _executor(
        SearchKnowledgeAdapter(_StaticRetrieval([]), enabled=True)
    ).execute("search_knowledge", SearchKnowledgeInput(query="x"), _context())
    assert empty.status is ToolStatus.EMPTY
    assert empty.diagnostics["upstream_count"] == 0
    assert empty.diagnostics["candidates"] == []


async def test_rag_over_limit_is_reported_separately_from_scope_filters() -> None:
    citations = [_citation(source_id=f"doc_{index}") for index in range(21)]
    result = await _executor(
        SearchKnowledgeAdapter(_StaticRetrieval(citations), enabled=True)
    ).execute("search_knowledge", SearchKnowledgeInput(query="x"), _context())
    assert result.status is ToolStatus.RESPONSE_TOO_LARGE
    assert result.diagnostics["upstream_count"] == 21
    assert result.diagnostics["filtered_count"] == 0
    assert result.diagnostics["over_limit"] == 21
    assert result.diagnostics["rejected_count"] == 21
    assert result.diagnostics["returned_count"] == 0


async def test_fake_and_real_adapters_share_status_semantics() -> None:
    fake_hit = await _executor(
        StaticSearchKnowledgeAdapter([_evidence()])
    ).execute("search_knowledge", SearchKnowledgeInput(query="x"), _context())
    real_hit = await _executor(
        SearchKnowledgeAdapter(_StaticRetrieval([_citation()]), enabled=True)
    ).execute(
        "search_knowledge",
        SearchKnowledgeInput(query="x"),
        _context(permissions=["knowledge:read"]),
    )
    fake_empty = await _executor(StaticSearchKnowledgeAdapter([])).execute(
        "search_knowledge", SearchKnowledgeInput(query="x"), _context()
    )
    real_empty = await _executor(
        SearchKnowledgeAdapter(_StaticRetrieval([]), enabled=True)
    ).execute(
        "search_knowledge",
        SearchKnowledgeInput(query="x"),
        _context(permissions=["knowledge:read"]),
    )
    assert fake_hit.status is real_hit.status is ToolStatus.OK
    assert fake_empty.status is real_empty.status is ToolStatus.EMPTY
    assert fake_hit.coverage is not None and real_hit.coverage is not None
    assert fake_hit.coverage.complete == real_hit.coverage.complete is False
