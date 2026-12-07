"""query_feature 工具适配器：目录命中、合法否定与覆盖不足的区分。

只有「平台确认无此特征」返回无错误码的 EMPTY；
覆盖不足必须带 INSUFFICIENT_COVERAGE，供上层禁止否定结论。
"""

import httpx

from ai_service.catalog import INSUFFICIENT_COVERAGE, HttpCatalogClient
from ai_service.contracts.agent import (
    EvidenceKind,
    PrincipalContext,
    QueryFeatureInput,
    ToolContext,
    ToolStatus,
)
from ai_service.runtime.tools import QueryFeatureAdapter
from ai_service.utils import utcnow

_RESOLVE_URL = "http://catalog.test/api/v1/catalog/features/resolve"


def _context() -> ToolContext:
    return ToolContext(
        request_id="run-1",
        trace_id="trace-1",
        turn_id="turn-1",
        run_id="run-1",
        attempt_no=1,
        principal=PrincipalContext(
            principal_id="algo-a",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        deadline_at=utcnow().replace(year=utcnow().year + 1),
        cancellation_ref="cancel-1",
    )


def _adapter(handler) -> QueryFeatureAdapter:
    client = HttpCatalogClient(
        "http://catalog.test", transport=httpx.MockTransport(handler)
    )
    return QueryFeatureAdapter(client, enabled=True)


def _payload(resolved, *, complete=True, missing=None, similar=None) -> dict:
    return {
        "resolved": resolved,
        "similar": similar or [],
        "coverage": {
            "complete": complete,
            "queried_scopes": ["feature_catalog"],
            "missing_partitions": missing or [],
            "snapshot_version": "catalog-20261205-01",
        },
    }


def _record() -> dict:
    return {
        "feature_id": "F_USER_CONTENT_CLICK_LIST",
        "feature_name": "user_content_click_list",
        "status": "ACTIVE",
        "version": "v3",
        "owner": "owner_user_behavior",
        "domain": "user_behavior",
        "storage": {
            "type": "REDIS",
            "offline_table": "dwd_user_content_click_di",
            "online_index": "fs_user_content_click_list",
        },
        "lineage": {"upstream": ["dwd_app_event_di"], "downstream": []},
        "updated_at": "2026-12-01T00:00:00Z",
    }


async def test_hit_returns_authoritative_catalog_evidence() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_payload([_record()]))

    result = await _adapter(handler).execute(
        QueryFeatureInput(feature_ref="user_content_click_list"), _context()
    )

    assert result.status is ToolStatus.OK
    assert result.error_code is None
    assert len(result.evidence) == 1
    evidence = result.evidence[0]
    assert evidence.kind is EvidenceKind.CATALOG_RECORD
    assert evidence.trust == "authoritative"
    assert evidence.source_type == "PLATFORM_API"
    assert evidence.source_id == "F_USER_CONTENT_CLICK_LIST"
    assert evidence.source_version == "v3"
    assert "存储类型：REDIS" in (evidence.snippet or "")
    assert result.coverage is not None and result.coverage.complete is True


async def test_platform_not_found_is_empty_without_error_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_payload([]))

    result = await _adapter(handler).execute(
        QueryFeatureInput(feature_ref="not_exist_feature"), _context()
    )

    assert result.status is ToolStatus.EMPTY
    assert result.error_code is None
    assert result.evidence == []
    assert result.coverage is not None and result.coverage.complete is True
    assert result.diagnostics["not_found"] is True


async def test_incomplete_coverage_is_flagged_and_blocks_negation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_payload([], complete=False))

    result = await _adapter(handler).execute(
        QueryFeatureInput(feature_ref="maybe_feature"), _context()
    )

    assert result.status is ToolStatus.EMPTY
    assert result.error_code == INSUFFICIENT_COVERAGE
    assert result.diagnostics["not_found"] is False
    assert result.diagnostics["insufficient_coverage"] is True


async def test_missing_partitions_are_flagged() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=_payload([], complete=True, missing=["domain:marketing"])
        )

    result = await _adapter(handler).execute(
        QueryFeatureInput(feature_ref="maybe_feature"), _context()
    )

    assert result.error_code == INSUFFICIENT_COVERAGE
    assert result.coverage is not None
    assert result.coverage.missing_partitions == ["domain:marketing"]


async def test_similar_candidates_are_reported_in_diagnostics_only() -> None:
    similar = [
        {
            "feature_id": "F_USER_CONTENT_CLICK_CNT_1D",
            "feature_name": "user_content_click_cnt_1d",
            "status": "ACTIVE",
            "similarity": 0.82,
            "reason": "name_prefix",
        }
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_payload([], similar=similar))

    result = await _adapter(handler).execute(
        QueryFeatureInput(feature_ref="user_content_click_list"), _context()
    )

    assert result.status is ToolStatus.EMPTY
    assert result.error_code is None
    assert result.evidence == []
    assert result.diagnostics["similar"][0]["feature_id"] == "F_USER_CONTENT_CLICK_CNT_1D"


async def test_upstream_failure_never_becomes_not_found() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={})

    result = await _adapter(handler).execute(
        QueryFeatureInput(feature_ref="any_feature"), _context()
    )

    assert result.status is ToolStatus.FAILED
    assert result.error_code == "CATALOG_UPSTREAM_UNAVAILABLE"
    assert result.retryable is True
    assert result.evidence == []


async def test_not_found_endpoint_is_failure_not_negation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={})

    result = await _adapter(handler).execute(
        QueryFeatureInput(feature_ref="any_feature"), _context()
    )

    assert result.status is ToolStatus.FAILED
    assert result.error_code == "CATALOG_NOT_FOUND"
    assert result.retryable is False
