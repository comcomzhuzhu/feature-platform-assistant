"""权威目录适配器：否定结论、覆盖不足与错误映射。

否定结论只允许来自「200 + resolved 为空 + coverage.complete=true」；
404、超时、complete=false、missing_partitions 非空都必须标记为覆盖不足。
"""

import json

import httpx
import pytest

from ai_service.catalog import (
    INSUFFICIENT_COVERAGE,
    CatalogError,
    CatalogRecord,
    HttpCatalogClient,
    PlaceholderCatalog,
    catalog_record_summary,
)
from ai_service.contracts.agent import ToolStatus

_RESOLVE_URL = "http://catalog.test/api/v1/catalog/features/resolve"


def _client(handler) -> HttpCatalogClient:
    return HttpCatalogClient(
        "http://catalog.test", transport=httpx.MockTransport(handler)
    )


def _record(**overrides) -> dict:
    record = {
        "feature_id": "F_USER_CONTENT_CLICK_LIST",
        "feature_name": "user_content_click_list",
        "display_name": "用户内容点击列表",
        "aliases": ["内容点击列表"],
        "status": "ACTIVE",
        "version": "v3",
        "owner": "owner_user_behavior",
        "domain": "user_behavior",
        "storage": {
            "type": "REDIS",
            "offline_table": "dwd_user_content_click_di",
            "online_index": "fs_user_content_click_list",
        },
        "lineage": {
            "upstream": ["dwd_app_event_di"],
            "downstream": ["dws_user_click_1d"],
        },
        "updated_at": "2026-12-01T00:00:00Z",
    }
    record.update(overrides)
    return record


def _response(resolved, *, complete=True, missing=None, similar=None) -> dict:
    return {
        "resolved": resolved,
        "similar": similar or [],
        "coverage": {
            "complete": complete,
            "queried_scopes": ["feature_catalog"],
            "missing_partitions": missing or [],
            "as_of": "2026-12-05T00:00:00Z",
            "snapshot_version": "catalog-20261205-01",
        },
    }


async def test_resolved_record_is_authoritative() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/catalog/features/resolve"
        body = json.loads(request.content)
        assert body["refs"] == ["user_content_click_list"]
        return httpx.Response(200, json=_response([_record()]))

    result = await _client(handler).resolve(refs=["user_content_click_list"])

    assert len(result.resolved) == 1
    record = result.resolved[0]
    assert record.feature_id == "F_USER_CONTENT_CLICK_LIST"
    assert record.storage.type == "REDIS"
    assert record.storage.offline_table == "dwd_user_content_click_di"
    assert record.storage.online_index == "fs_user_content_click_list"
    assert record.lineage.upstream == ["dwd_app_event_di"]
    assert result.not_found is False
    assert result.insufficient_coverage is False


async def test_empty_resolved_with_complete_coverage_is_only_valid_negation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_response([]))

    result = await _client(handler).resolve(refs=["not_exist_feature"])

    assert result.resolved == []
    assert result.not_found is True
    assert result.insufficient_coverage is False


async def test_incomplete_coverage_blocks_negation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_response([], complete=False))

    result = await _client(handler).resolve(refs=["maybe_feature"])

    assert result.not_found is False
    assert result.insufficient_coverage is True


async def test_missing_partitions_block_negation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=_response([], complete=True, missing=["domain:marketing"])
        )

    result = await _client(handler).resolve(refs=["maybe_feature"])

    assert result.not_found is False
    assert result.insufficient_coverage is True
    assert result.coverage.missing_partitions == ["domain:marketing"]


async def test_similar_candidates_are_returned_without_being_resolved() -> None:
    similar = [
        {
            "feature_id": "F_USER_CONTENT_CLICK_CNT_1D",
            "feature_name": "user_content_click_cnt_1d",
            "display_name": "用户内容点击次数（近1天）",
            "status": "ACTIVE",
            "similarity": 0.82,
            "reason": "name_prefix",
        }
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_response([], similar=similar))

    result = await _client(handler).resolve(refs=["user_content_click_list"])

    assert result.not_found is True
    assert len(result.similar) == 1
    assert result.similar[0].similarity == pytest.approx(0.82)
    assert result.similar[0].reason == "name_prefix"


async def test_not_found_is_never_inferred_from_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error_code": "NOT_FOUND"})

    with pytest.raises(CatalogError) as excinfo:
        await _client(handler).resolve(refs=["any_feature"])

    assert excinfo.value.code == "CATALOG_NOT_FOUND"
    assert excinfo.value.status is ToolStatus.FAILED


async def test_denied_and_invalid_input_are_not_negations() -> None:
    def denied(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={})

    def invalid(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={})

    with pytest.raises(CatalogError) as denied_exc:
        await _client(denied).resolve(refs=["f"])
    assert denied_exc.value.status is ToolStatus.DENIED
    assert denied_exc.value.retryable is False

    with pytest.raises(CatalogError) as invalid_exc:
        await _client(invalid).resolve(refs=["f"])
    assert invalid_exc.value.status is ToolStatus.INVALID_INPUT


async def test_upstream_error_and_timeout_are_retryable() -> None:
    def upstream(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={})

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout")

    with pytest.raises(CatalogError) as upstream_exc:
        await _client(upstream).resolve(refs=["f"])
    assert upstream_exc.value.code == "CATALOG_UPSTREAM_UNAVAILABLE"
    assert upstream_exc.value.retryable is True

    with pytest.raises(CatalogError) as timeout_exc:
        await _client(timeout).resolve(refs=["f"])
    assert timeout_exc.value.code == "CATALOG_TIMEOUT"
    assert timeout_exc.value.status is ToolStatus.TIMEOUT
    assert timeout_exc.value.retryable is True


async def test_invalid_response_is_not_treated_as_empty() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"resolved": "not-a-list"})

    with pytest.raises(CatalogError) as excinfo:
        await _client(handler).resolve(refs=["f"])

    assert excinfo.value.code == "CATALOG_INVALID_RESPONSE"
    assert excinfo.value.retryable is False


async def test_bearer_token_and_resource_scope_are_forwarded() -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization", "")
        seen["body"] = request.content.decode("utf-8")
        return httpx.Response(200, json=_response([_record()]))

    client = HttpCatalogClient(
        "http://catalog.test",
        token="catalog-token",
        transport=httpx.MockTransport(handler),
    )
    await client.resolve(refs=["f"], resource_id="dwd_user_content_click_di")

    assert seen["auth"] == "Bearer catalog-token"
    assert json.loads(seen["body"])["resource_id"] == "dwd_user_content_click_di"


async def test_placeholder_catalog_never_fakes_records() -> None:
    with pytest.raises(CatalogError) as excinfo:
        await PlaceholderCatalog().resolve(refs=["f"])

    assert excinfo.value.code == "FEATURE_CATALOG_NOT_AVAILABLE"
    assert excinfo.value.status is ToolStatus.NOT_IMPLEMENTED


def test_record_summary_only_uses_interface_fields() -> None:
    summary = catalog_record_summary(CatalogRecord.model_validate(_record()))

    assert "特征ID：F_USER_CONTENT_CLICK_LIST" in summary
    assert "存储类型：REDIS" in summary
    assert "离线表：dwd_user_content_click_di" in summary
    assert "在线索引：fs_user_content_click_list" in summary
    assert "上游：dwd_app_event_di" in summary
    assert "下游：dws_user_click_1d" in summary
    assert INSUFFICIENT_COVERAGE == "INSUFFICIENT_COVERAGE"
