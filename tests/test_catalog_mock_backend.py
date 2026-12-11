"""S1：目录契约扩展与 mock 权威后端联调。"""

from __future__ import annotations

import httpx
import pytest

from ai_service.contracts.evidence import EvidenceKind, SourceType
from ai_service.policy.scope import KnowledgeScope
from ai_service.tools import CatalogTool, CoverageState, ToolStatus
from ai_service.tools.catalog import CatalogRecord, record_summary
from datasets.mock_catalog.app import SYNTHETIC_NOTICE, create_app
from datasets.mock_catalog.data import (
    load_entries,
    match_entries,
    tokenize,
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


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://mock"
    )


def _tool(
    app,
    *,
    token: str = "",
    timeout_seconds: float = 1.0,
) -> tuple[CatalogTool, httpx.AsyncClient]:
    client = _client(app)
    tool = CatalogTool(
        "http://mock",
        token=token,
        timeout_seconds=timeout_seconds,
        connect_timeout_seconds=min(0.2, timeout_seconds),
        client=client,
    )
    return tool, client


def test_token_match_and_data_loading() -> None:
    entries = load_entries()
    assert len(entries) >= 20
    assert len({entry.feature_id for entry in entries}) == len(entries)
    assert all(entry.feature_set.startswith("SYNTHETIC_FS_") for entry in entries)
    assert all(entry.qps >= 0 for entry in entries)
    assert tokenize("user.click-list") == ("user", "click", "list")

    matched = match_entries(entries, ["user_click_list"])
    assert matched
    assert matched[0].feature_name == "user_content_click_list"
    assert matched[0].feature_id == "F_USER_CONTENT_CLICK_LIST"


def test_resource_and_domain_filters_apply_before_matching() -> None:
    entries = load_entries()
    by_resource = match_entries(
        entries,
        ["user_content_click"],
        resource_ids=("dwd_user_content_click_di",),
    )
    assert by_resource
    assert all(
        item.resource_id == "dwd_user_content_click_di" for item in by_resource
    )

    by_domain = match_entries(
        entries, ["order_pay_amount"], feature_domains=("trade",)
    )
    assert by_domain
    assert all(item.domain == "trade" for item in by_domain)


async def test_tool_hits_content_click_list_via_mock_backend() -> None:
    tool, client = _tool(create_app())
    try:
        result = await tool.resolve("user_content_click_list", _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.OK
    records = [
        item
        for item in result.evidence
        if item.kind is EvidenceKind.CATALOG_RECORD
    ]
    assert records[0].source_id == "F_USER_CONTENT_CLICK_LIST"
    assert "特征含义：" in records[0].snippet
    assert "SYNTHETIC" in records[0].snippet


async def test_partial_name_is_not_found_under_authoritative_resolve() -> None:
    """权威核验只认全等命中：token 重叠不得被当作「目录命中」。"""

    tool, client = _tool(create_app())
    try:
        partial = await tool.resolve("user_click_list", _scope())
    finally:
        await client.aclose()

    assert partial.status is ToolStatus.EMPTY
    assert partial.not_found is True
    assert partial.error_code is None
    assert [item.kind for item in partial.evidence] == [
        EvidenceKind.CATALOG_COVERAGE
    ]


async def test_exact_name_and_include_similar_candidates() -> None:
    tool, client = _tool(create_app())
    try:
        exact = await tool.resolve("order_pay_amount_1d", _scope())
    finally:
        await client.aclose()

    exact_records = [
        item for item in exact.evidence if item.kind is EvidenceKind.CATALOG_RECORD
    ]
    assert exact_records[0].source_id == "F_TRADE_PAY_AMT_1D"

    app = create_app()
    async with _client(app) as similar_client:
        response = await similar_client.post(
            "/api/v1/catalog/features/resolve",
            json={"refs": ["user_content_click"], "include_similar": True},
        )
    assert response.status_code == 200
    similar_ids = {
        item["feature_id"] for item in response.json()["resolved"]
    }
    assert "F_USER_CONTENT_CLICK_LIST" in similar_ids
    assert "F_USER_CONTENT_CLICK_CNT_1D" in similar_ids


async def test_complete_empty_is_not_found() -> None:
    tool, client = _tool(create_app())
    try:
        result = await tool.resolve(
            "definitely_missing_feature_xyz", _scope()
        )
    finally:
        await client.aclose()

    assert result.status is ToolStatus.EMPTY
    assert result.not_found is True
    assert result.error_code is None
    assert [item.kind for item in result.evidence] == [
        EvidenceKind.CATALOG_COVERAGE
    ]


async def test_incomplete_coverage_is_not_not_found() -> None:
    app = create_app(
        load_entries(),
        complete=False,
        missing_partitions=("legacy_partition",),
    )
    tool, client = _tool(app)
    try:
        result = await tool.resolve(
            "definitely_missing_feature_xyz", _scope()
        )
    finally:
        await client.aclose()

    assert result.status is ToolStatus.FAILED
    assert result.error_code == "INSUFFICIENT_COVERAGE"
    assert result.not_found is False
    assert result.coverage is CoverageState.INCOMPLETE


async def test_missing_snapshot_is_failure_not_not_found() -> None:
    tool, client = _tool(create_app([], snapshot_version=""))
    try:
        result = await tool.resolve("user_gender", _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.FAILED
    assert result.error_code == "CATALOG_MISSING_SNAPSHOT"
    assert result.not_found is False
    assert result.evidence == ()


async def test_unauthorized_is_not_not_found() -> None:
    tool, client = _tool(create_app(token="secret"), token="wrong")
    try:
        result = await tool.resolve("user_gender", _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.DENIED
    assert result.error_code == "CATALOG_DENIED"
    assert result.not_found is False
    assert result.evidence == ()


async def test_timeout_is_not_not_found() -> None:
    """ASGITransport 不执行客户端超时；超时在工具边界用真实 TimeoutException 验证。"""

    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("catalog timeout")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tool = CatalogTool("http://mock", client=client, timeout_seconds=0.05)
    try:
        result = await tool.resolve("user_gender", _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.TIMEOUT
    assert result.error_code == "CATALOG_TIMEOUT"
    assert result.not_found is False


async def test_extended_fields_are_parsed_and_synthetic_is_labeled() -> None:
    app = create_app()
    async with _client(app) as client:
        response = await client.post(
            "/api/v1/catalog/features/resolve",
            json={"refs": ["user_content_click_list"]},
        )
    assert response.status_code == 200
    body = response.json()
    record = body["resolved"][0]
    assert record["feature_id"] == "F_USER_CONTENT_CLICK_LIST"
    assert record["description"]
    assert record["resource_id"] == "dwd_user_content_click_di"
    assert record["granularity"] == "user_id"
    assert record["window"] == "最近100条且近30天"
    assert record["data_type"] == "ARRAY<BIGINT>"
    assert record["unit"] == "item_id 序列"
    assert record["synthetic_fields"] == ["feature_set", "qps"]
    assert body["synthetic_notice"] == SYNTHETIC_NOTICE

    tool, client = _tool(app)
    try:
        result = await tool.resolve("user_content_click_list", _scope())
    finally:
        await client.aclose()
    snippet = result.evidence[0].snippet
    for label in (
        "特征含义：",
        "数据类型：",
        "单位：",
        "统计粒度：",
        "统计窗口：",
        "资源ID：",
        "特征集：SYNTHETIC_FS_",
        "QPS：",
        "（SYNTHETIC）",
    ):
        assert label in snippet


async def test_legacy_payload_without_new_fields_still_works() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "resolved": [
                    {
                        "feature_id": "F_LEGACY",
                        "feature_name": "legacy_feature",
                        "status": "ACTIVE",
                    }
                ],
                "coverage": {
                    "complete": True,
                    "missing_partitions": [],
                    "snapshot_version": "snap_legacy",
                },
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tool = CatalogTool("http://mock", client=client)
    try:
        result = await tool.resolve("legacy_feature", _scope())
    finally:
        await client.aclose()

    assert result.status is ToolStatus.OK
    assert result.evidence[0].source_id == "F_LEGACY"
    assert "特征含义：" not in result.evidence[0].snippet
    assert "特征集：" not in result.evidence[0].snippet


@pytest.mark.parametrize(
    ("scope", "code"),
    [
        (_scope(permission_codes=()), "SCOPE_EMPTY"),
        (
            _scope(source_types=(SourceType.FEISHU_DOC,)),
            "CATALOG_SCOPE_DENIED",
        ),
    ],
)
async def test_scope_prefilter_makes_no_http_call(
    scope: KnowledgeScope, code: str
) -> None:
    app = create_app([])
    tool, client = _tool(app)
    try:
        result = await tool.resolve("user_gender", scope)
    finally:
        await client.aclose()

    assert result.status is ToolStatus.DENIED
    assert result.error_code == code
    assert app.state.request_count == 0


async def test_health_reports_record_count() -> None:
    app = create_app()
    async with _client(app) as client:
        response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["record_count"] >= 20
    assert body["snapshot_version"] == "mock-catalog-20261210"


def test_record_summary_is_bounded_and_marks_synthetic() -> None:
    record = CatalogRecord(
        feature_id="F_X",
        feature_name="x_feature",
        description="含义" * 1000,
        feature_set="SYNTHETIC_FS_X",
        qps=10,
    )
    summary = record_summary(record)
    assert len(summary) <= 12000
    assert "SYNTHETIC" in summary
    assert "特征集：SYNTHETIC_FS_X（SYNTHETIC）" in summary
    assert "QPS：10（SYNTHETIC）" in summary
