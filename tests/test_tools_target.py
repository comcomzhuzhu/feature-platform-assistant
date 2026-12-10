"""R4 工具：目录证据、coverage 三态、范围 fail-closed 与 SOP 占位。"""

import json
from datetime import datetime

import httpx
import pytest

from ai_service.contracts.evidence import EvidenceKind, SourceType
from ai_service.policy.scope import KnowledgeScope
from ai_service.tools import (
    SOP_COLLECTION_PLACEHOLDER,
    SOP_DOCUMENT_PLACEHOLDER,
    CatalogTool,
    CoverageState,
    RagTool,
    ToolStatus,
    normalize_rag_coverage,
)


def _scope(**overrides) -> KnowledgeScope:
    payload = {
        "permission_codes": ("knowledge:read",),
        "source_types": (),
        "resource_ids": (),
        "feature_domains": (),
        "as_of": None,
    }
    payload.update(overrides)
    return KnowledgeScope(**payload)


def _catalog(handler) -> tuple[CatalogTool, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tool = CatalogTool(
        base_url="http://catalog.invalid",
        token="test-token",
        timeout_seconds=1.0,
        connect_timeout_seconds=0.5,
        max_response_bytes=200_000,
        client=client,
    )
    return tool, client


def _rag(handler) -> tuple[RagTool, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tool = RagTool(
        base_url="http://rag.invalid",
        token="test-token",
        timeout_seconds=1.0,
        connect_timeout_seconds=0.5,
        max_response_bytes=200_000,
        client=client,
    )
    return tool, client


def _catalog_success() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "resolved": [
                {
                    "feature_id": "f_user_gender",
                    "feature_name": "user_gender",
                    "display_name": "用户性别",
                    "status": "ACTIVE",
                    "version": "v2",
                    "owner": "owner_1",
                    "domain": "user",
                    "storage": {"type": "HIVE_TABLE", "offline_table": "dw.user_gender"},
                    "lineage": {"upstream": ["a"], "downstream": ["b"]},
                }
            ],
            "coverage": {
                "complete": True,
                "queried_scopes": ["user"],
                "missing_partitions": [],
                "snapshot_version": "snap_1",
                "as_of": "2026-12-10T00:00:00",
            },
        },
    )


async def test_catalog_success_returns_records_and_coverage_evidence() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _catalog_success()

    tool, client = _catalog(handler)
    try:
        result = await tool.resolve(
            "user_gender",
            _scope(resource_ids=("res_1",), as_of=datetime(2026, 12, 9, 8, 0)),
        )
    finally:
        await client.aclose()

    assert result.status is ToolStatus.OK
    assert result.coverage is CoverageState.COMPLETE
    assert result.not_found is False
    assert [item.kind for item in result.evidence] == [
        EvidenceKind.CATALOG_RECORD,
        EvidenceKind.CATALOG_COVERAGE,
    ]
    record = result.evidence[0]
    assert record.source_id == "f_user_gender"
    assert record.source_version == "snap_1"
    assert record.source_type is SourceType.PLATFORM_API
    assert record.trust == "authoritative"
    assert "user_gender" in record.snippet

    payload = json.loads(captured[0].content)
    assert payload["refs"] == ["user_gender"]
    assert payload["resource_id"] == "res_1"
    assert payload["as_of"] == "2026-12-09T08:00:00"
    assert captured[0].headers["Authorization"] == "Bearer test-token"
    assert str(captured[0].url).endswith("/api/v1/catalog/features/resolve")


async def test_catalog_complete_empty_is_not_found() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "resolved": [],
                "coverage": {
                    "complete": True,
                    "missing_partitions": [],
                    "snapshot_version": "snap_1",
                },
            },
        )

    tool, client = _catalog(handler)
    try:
        result = await tool.resolve("missing_feature", _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.EMPTY
    assert result.not_found is True
    assert result.error_code is None
    assert [item.kind for item in result.evidence] == [EvidenceKind.CATALOG_COVERAGE]


async def test_catalog_incomplete_coverage_is_not_not_found() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "resolved": [],
                "coverage": {
                    "complete": False,
                    "missing_partitions": ["partition_a"],
                    "snapshot_version": "snap_1",
                },
            },
        )

    tool, client = _catalog(handler)
    try:
        result = await tool.resolve("missing_feature", _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.FAILED
    assert result.not_found is False
    assert result.error_code == "INSUFFICIENT_COVERAGE"
    assert result.coverage is CoverageState.INCOMPLETE


async def test_catalog_missing_snapshot_is_failure_not_not_found() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "resolved": [],
                "coverage": {"complete": True, "missing_partitions": []},
            },
        )

    tool, client = _catalog(handler)
    try:
        result = await tool.resolve("user_gender", _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.FAILED
    assert result.error_code == "CATALOG_MISSING_SNAPSHOT"
    assert result.evidence == ()


@pytest.mark.parametrize(
    ("response", "status", "code"),
    [
        (httpx.Response(404, json={}), ToolStatus.FAILED, "CATALOG_NOT_FOUND"),
        (httpx.Response(401, json={}), ToolStatus.DENIED, "CATALOG_DENIED"),
        (httpx.Response(403, json={}), ToolStatus.DENIED, "CATALOG_DENIED"),
        (httpx.Response(500, json={}), ToolStatus.FAILED, "CATALOG_UPSTREAM_UNAVAILABLE"),
    ],
)
async def test_catalog_upstream_errors_are_not_not_found(
    response: httpx.Response, status: ToolStatus, code: str
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return response

    tool, client = _catalog(handler)
    try:
        result = await tool.resolve("user_gender", _scope())
    finally:
        await client.aclose()

    assert result.status is status
    assert result.error_code == code
    assert result.not_found is False
    assert result.evidence == ()


async def test_catalog_timeout_is_not_empty() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timeout")

    tool, client = _catalog(handler)
    try:
        result = await tool.resolve("user_gender", _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.TIMEOUT
    assert result.error_code == "CATALOG_TIMEOUT"
    assert result.not_found is False


async def test_catalog_response_size_is_bounded() -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: _catalog_success())
    )
    tool = CatalogTool(
        base_url="http://catalog.invalid",
        timeout_seconds=1.0,
        connect_timeout_seconds=0.5,
        max_response_bytes=16,
        client=client,
    )
    try:
        result = await tool.resolve("user_gender", _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.RESPONSE_TOO_LARGE
    assert result.error_code == "CATALOG_RESPONSE_TOO_LARGE"


@pytest.mark.parametrize(
    ("scope", "code"),
    [
        (
            KnowledgeScope(
                permission_codes=(),
                source_types=(),
                resource_ids=(),
                feature_domains=(),
                as_of=None,
            ),
            "SCOPE_EMPTY",
        ),
        (
            KnowledgeScope(
                permission_codes=("knowledge:read",),
                source_types=(SourceType.FEISHU_DOC,),
                resource_ids=(),
                feature_domains=(),
                as_of=None,
            ),
            "CATALOG_SCOPE_DENIED",
        ),
        (
            KnowledgeScope(
                permission_codes=("knowledge:read",),
                source_types=(),
                resource_ids=("a", "b"),
                feature_domains=(),
                as_of=None,
            ),
            "CATALOG_SCOPE_UNSUPPORTED",
        ),
        (
            KnowledgeScope(
                permission_codes=("knowledge:read",),
                source_types=(),
                resource_ids=(),
                feature_domains=("user",),
                as_of=None,
            ),
            "CATALOG_SCOPE_UNSUPPORTED",
        ),
    ],
)
async def test_catalog_scope_is_enforced_before_http(
    scope: KnowledgeScope, code: str
) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _catalog_success()

    tool, client = _catalog(handler)
    try:
        result = await tool.resolve("user_gender", scope)
    finally:
        await client.aclose()

    assert result.status is ToolStatus.DENIED
    assert result.error_code == code
    assert calls == 0


async def test_rag_success_filters_sources_and_visibility() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "source_type": "FEISHU_DOC",
                        "source_id": "doc_1",
                        "doc_version": "v1",
                        "title": "用户性别口径",
                        "snippet": "用户性别的定义。",
                        "visibility": "INTERNAL",
                        "trust": "trusted",
                        "observed_at": "2026-12-10T08:00:00+08:00",
                    },
                    {
                        "source_type": "MANUAL",
                        "source_id": "doc_2",
                        "doc_version": "v1",
                        "title": "其他来源",
                        "snippet": "不应进入聚合。",
                        "visibility": "INTERNAL",
                        "trust": "trusted",
                    },
                    {
                        "source_type": "FEISHU_DOC",
                        "source_id": "doc_3",
                        "doc_version": "v1",
                        "title": "受限文档",
                        "snippet": "不应进入回答。",
                        "visibility": "RESTRICTED",
                        "trust": "trusted",
                    },
                ],
                "coverage": {"complete": True},
            },
        )

    tool, client = _rag(handler)
    try:
        result = await tool.retrieve(
            "user_gender 的定义",
            [SourceType.FEISHU_DOC],
            _scope(
                resource_ids=("res_1",),
                feature_domains=("user",),
                as_of=datetime(2026, 12, 9, 8, 0),
            ),
        )
    finally:
        await client.aclose()

    assert result.status is ToolStatus.OK
    assert result.coverage is CoverageState.COMPLETE
    assert len(result.evidence) == 1
    assert result.evidence[0].kind is EvidenceKind.RAG_CHUNK
    assert result.evidence[0].source_id == "doc_1"
    assert result.evidence[0].source_version == "v1"
    assert result.diagnostics["source_type_filtered"] == 1
    assert result.diagnostics["restricted_filtered"] == 1

    payload = json.loads(captured[0].content)
    assert payload["source_types"] == ["FEISHU_DOC"]
    assert payload["resource_ids"] == ["res_1"]
    assert payload["feature_domains"] == ["user"]
    assert payload["as_of"] == "2026-12-09T08:00:00"
    assert "collection" not in payload
    assert str(captured[0].url).endswith("/retrieve")


async def test_rag_empty_with_complete_coverage_is_empty_not_failure() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": [], "coverage": {"complete": True}})

    tool, client = _rag(handler)
    try:
        result = await tool.retrieve("x", [SourceType.FEISHU_DOC], _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.EMPTY
    assert result.coverage is CoverageState.COMPLETE
    assert result.error_code is None


async def test_rag_empty_with_incomplete_coverage_is_failure() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": [], "coverage": {"complete": False}})

    tool, client = _rag(handler)
    try:
        result = await tool.retrieve("x", [SourceType.FEISHU_DOC], _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.FAILED
    assert result.coverage is CoverageState.INCOMPLETE
    assert result.error_code == "INSUFFICIENT_COVERAGE"


async def test_rag_missing_coverage_is_not_reported() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": []})

    tool, client = _rag(handler)
    try:
        result = await tool.retrieve("x", [SourceType.FEISHU_DOC], _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.EMPTY
    assert result.coverage is CoverageState.NOT_REPORTED
    assert result.error_code == "COVERAGE_NOT_REPORTED"


@pytest.mark.parametrize(
    ("response", "status", "code"),
    [
        (httpx.Response(401, json={}), ToolStatus.DENIED, "RAG_DENIED"),
        (httpx.Response(403, json={}), ToolStatus.DENIED, "RAG_DENIED"),
        (httpx.Response(404, json={}), ToolStatus.FAILED, "RAG_NOT_FOUND"),
        (httpx.Response(500, json={}), ToolStatus.FAILED, "RAG_UPSTREAM_UNAVAILABLE"),
    ],
)
async def test_rag_upstream_errors_are_not_empty(
    response: httpx.Response, status: ToolStatus, code: str
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return response

    tool, client = _rag(handler)
    try:
        result = await tool.retrieve("x", [SourceType.FEISHU_DOC], _scope())
    finally:
        await client.aclose()

    assert result.status is status
    assert result.error_code == code
    assert result.evidence == ()


async def test_rag_timeout_is_not_empty() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timeout")

    tool, client = _rag(handler)
    try:
        result = await tool.retrieve("x", [SourceType.FEISHU_DOC], _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.TIMEOUT
    assert result.error_code == "RAG_TIMEOUT"


async def test_rag_response_size_is_bounded() -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={"hits": [], "coverage": {"complete": True}},
            )
        )
    )
    tool = RagTool(
        base_url="http://rag.invalid",
        timeout_seconds=1.0,
        connect_timeout_seconds=0.5,
        max_response_bytes=16,
        client=client,
    )
    try:
        result = await tool.retrieve("x", [SourceType.FEISHU_DOC], _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.RESPONSE_TOO_LARGE
    assert result.error_code == "RAG_RESPONSE_TOO_LARGE"


async def test_sop_uses_placeholder_collection_and_sop_record() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "source_type": "SOP",
                        "source_id": "sop:register_feature:placeholder",
                        "doc_version": "placeholder-v1",
                        "title": "注册特征SOP",
                        "snippet": "占位 SOP 文档。",
                        "visibility": "INTERNAL",
                        "trust": "unverified",
                    }
                ],
                "coverage": {"complete": True},
            },
        )

    tool, client = _rag(handler)
    try:
        result = await tool.retrieve(
            "注册特征SOP", [SourceType.SOP], _scope()
        )
    finally:
        await client.aclose()

    assert result.status is ToolStatus.OK
    assert result.evidence[0].kind is EvidenceKind.SOP_RECORD
    assert result.evidence[0].source_type is SourceType.SOP
    assert result.diagnostics["collection"] == SOP_COLLECTION_PLACEHOLDER
    assert result.diagnostics["target_document"] == SOP_DOCUMENT_PLACEHOLDER

    payload = json.loads(captured[0].content)
    assert payload["collection"] == SOP_COLLECTION_PLACEHOLDER
    assert payload["source_types"] == ["SOP"]


async def test_rag_rejects_catalog_source_and_mixed_sop() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"hits": [], "coverage": {"complete": True}})

    tool, client = _rag(handler)
    try:
        catalog_source = await tool.retrieve(
            "x", [SourceType.PLATFORM_API], _scope()
        )
        mixed_sop = await tool.retrieve(
            "x", [SourceType.SOP, SourceType.FEISHU_DOC], _scope()
        )
    finally:
        await client.aclose()

    assert catalog_source.status is ToolStatus.INVALID_INPUT
    assert catalog_source.error_code == "RAG_CATALOG_SOURCE_FORBIDDEN"
    assert mixed_sop.status is ToolStatus.INVALID_INPUT
    assert mixed_sop.error_code == "RAG_SOP_MIXED_SOURCES"
    assert calls == 0


@pytest.mark.parametrize(
    ("scope", "code"),
    [
        (
            KnowledgeScope(
                permission_codes=(),
                source_types=(),
                resource_ids=(),
                feature_domains=(),
                as_of=None,
            ),
            "SCOPE_EMPTY",
        ),
        (
            KnowledgeScope(
                permission_codes=("knowledge:read",),
                source_types=(SourceType.MANUAL,),
                resource_ids=(),
                feature_domains=(),
                as_of=None,
            ),
            "RAG_SCOPE_DENIED",
        ),
    ],
)
async def test_rag_scope_is_enforced_before_http(
    scope: KnowledgeScope, code: str
) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"hits": [], "coverage": {"complete": True}})

    tool, client = _rag(handler)
    try:
        result = await tool.retrieve("x", [SourceType.FEISHU_DOC], scope)
    finally:
        await client.aclose()

    assert result.status is ToolStatus.DENIED
    assert result.error_code == code
    assert calls == 0


def test_normalize_rag_coverage_three_states() -> None:
    assert normalize_rag_coverage(None).state is CoverageState.NOT_REPORTED
    assert normalize_rag_coverage({}).state is CoverageState.NOT_REPORTED
    assert normalize_rag_coverage("bad").state is CoverageState.INCOMPLETE
    assert normalize_rag_coverage({"complete": True}).state is CoverageState.COMPLETE
    assert (
        normalize_rag_coverage({"complete": True, "missing_partitions": ["p"]}).state
        is CoverageState.INCOMPLETE
    )
    assert normalize_rag_coverage({"complete": "yes"}).state is CoverageState.INCOMPLETE
