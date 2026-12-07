"""HTTP RAG 契约：请求拼接、过滤、完整字段与 fail-closed 错误映射。"""

import json

import httpx
import pytest

from ai_service.retrieval import HttpRagRetrieval, RagRetrievalError
from ai_service.runtime.tools import (
    SearchKnowledgeAdapter,
    ToolExecutor,
    ToolRegistry,
    build_default_tool_registry,
)
from ai_service.settings import AIServiceSettings
from ai_service.contracts.agent import SearchKnowledgeInput, ToolStatus
from feature_assistant.schemas.agent_runtime import PrincipalContext, ToolContext
from feature_assistant.common.utils import utcnow
from datetime import timedelta

NOW = utcnow()


def _hit(**overrides) -> dict:
    value = {
        "source_type": "FEISHU_DOC",
        "source_id": "doc_1",
        "doc_version": "sha256:v1",
        "title": "user_gender 口径",
        "snippet": "user_gender 表示用户性别。",
        "url": "https://example.test/doc/1",
        "domain": "user_profile",
        "resource_id": "resource_1",
        "visibility": "INTERNAL",
        "trust": "trusted",
        "score": 0.91,
    }
    value.update(overrides)
    return value


def _retrieval(handler, **kwargs) -> HttpRagRetrieval:
    return HttpRagRetrieval(
        "http://rag.test/knowledge/",
        token="rag-secret",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


async def test_request_path_auth_filters_and_full_mapping() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"hits": [_hit()], "coverage": {"complete": True}})

    retrieval = _retrieval(handler)
    filters = {
        "feature_ref": "user_gender",
        "source_types": ["FEISHU_DOC", "SQL"],
        "feature_domains": ["user_profile"],
        "resource_ids": ["resource_1"],
        "as_of": "2026-12-04T00:00:00",
        "ignored": "not-sent",
    }
    batch = await retrieval.search(question="定义", top_k=7, filters=filters)
    citations = batch.citations

    assert len(seen) == 1
    request = seen[0]
    assert request.url == "http://rag.test/knowledge/retrieve"
    assert request.headers["Authorization"] == "Bearer rag-secret"
    assert json.loads(request.content) == {
        "query": "定义",
        "top_k": 7,
        "feature_ref": "user_gender",
        "source_types": ["FEISHU_DOC", "SQL"],
        "feature_domains": ["user_profile"],
        "resource_ids": ["resource_1"],
        "as_of": "2026-12-04T00:00:00",
    }
    assert len(citations) == 1
    dumped = citations[0].model_dump()
    assert dumped["source_type"] == "FEISHU_DOC"
    assert dumped["source_id"] == "doc_1"
    assert dumped["title"] == "user_gender 口径"
    assert dumped["doc_version"] == "sha256:v1"
    assert dumped["observed_at"] is None
    assert dumped["feature_key"] == ""
    assert dumped["status"] == "UNKNOWN"


async def test_feature_identity_and_resolution_are_parsed() -> None:
    hit = _hit(
        owner="owner_a",
        feature_id="fid_1",
        display_name="用户性别",
        status="DEPRECATED",
        feature_key="id:fid_1",
        feature_names=["user_gender"],
        aliases=["性别"],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["feature_key"] == "id:fid_1"
        assert body["feature_id"] == "fid_1"
        return httpx.Response(
            200,
            json={
                "hits": [hit],
                "coverage": {},
                "feature_resolution": {
                    "state": "UNIQUE",
                    "candidates": [
                        {
                            "feature_key": "id:fid_1",
                            "resource_id": "resource_1",
                            "feature_name": "user_gender",
                            "display_name": "用户性别",
                            "domain": "user_profile",
                            "owner": "owner_a",
                            "status": "DEPRECATED",
                            "source_id": "doc_1",
                            "doc_version": "sha256:v1",
                            "title": "user_gender 口径",
                        }
                    ],
                },
            },
        )

    batch = await _retrieval(handler).search(
        question="user_gender",
        filters={"feature_key": "id:fid_1", "feature_id": "fid_1"},
    )
    citation = batch.citations[0]
    assert citation.owner == "owner_a"
    assert citation.feature_id == "fid_1"
    assert citation.display_name == "用户性别"
    assert citation.status == "DEPRECATED"
    assert citation.feature_key == "id:fid_1"
    assert batch.feature_resolution.state == "UNIQUE"
    assert batch.feature_resolution.candidates[0].owner == "owner_a"


async def test_upstream_trace_id_is_bounded() -> None:
    long_trace = "t" * 70_000

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"trace_id": long_trace, "hits": [], "coverage": {}},
        )

    batch = await _retrieval(handler).search(question="x")
    assert batch.upstream_trace_id is not None
    assert len(batch.upstream_trace_id) == 128
    assert batch.upstream_trace_id != long_trace


async def test_rag_request_propagates_trace_headers() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"hits": [], "coverage": {}})

    from ai_service.telemetry import TraceContext, reset_trace_context, set_trace_context

    token = set_trace_context(
        TraceContext(trace_id="trace_t", run_id="run_r", turn_id="turn_t", attempt_no=3)
    )
    try:
        await _retrieval(handler).search(question="x")
    finally:
        reset_trace_context(token)

    assert seen[0].headers["X-Trace-ID"] == "trace_t"
    assert seen[0].headers["X-Run-ID"] == "run_r"
    assert seen[0].headers["X-Turn-ID"] == "turn_t"
    assert seen[0].headers["X-Attempt-No"] == "3"


async def test_real_retrieve_hit_extra_metadata_is_ignored() -> None:
    hit = _hit(
        source_type="MANUAL",
        chunk_id="profile",
        feature_names=["user_click_cnt_1d"],
        aliases=["点击次数"],
        owner="example_owner",
        observed_at="2026-12-04T00:00:00+00:00",
        metadata={"row_number": 2},
    )

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "hits": [hit],
                "coverage": {
                    "complete": False,
                    "queried_scope": {"collection": "kb_feature_knowledge"},
                    "missing_partitions": [],
                    "notes": ["当前仅保存最新版本"],
                },
            },
        )

    batch = await _retrieval(handler).search(question="user_click_cnt_1d")
    assert batch.citations[0].source_type == "MANUAL"
    assert batch.citations[0].doc_version == "sha256:v1"


async def test_response_envelope_extra_fields_and_observed_at() -> None:
    observed_at = "2026-12-04T08:00:00+00:00"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "trace_id": "rag-trace-new-field",
                "hits": [_hit(observed_at=observed_at)],
                "coverage": {},
            },
        )

    batch = await _retrieval(handler).search(question="f1")
    assert batch.citations[0].observed_at is not None
    assert batch.citations[0].observed_at.isoformat() == observed_at
    assert batch.upstream_trace_id == "rag-trace-new-field"
    evidence = SearchKnowledgeAdapter._to_evidence(batch.citations[0])
    # Evidence 契约统一 naive UTC：写 Postgres timestamp 列前必须去掉时区。
    assert evidence.observed_at.isoformat() == "2026-12-04T08:00:00"
    assert evidence.observed_at.tzinfo is None


async def test_empty_optional_filters_are_omitted_and_empty_hits_are_not_error() -> None:
    request_body = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_body
        request_body = json.loads(request.content)
        return httpx.Response(200, json={"hits": [], "coverage": {}})

    result = await _retrieval(handler).search(
        question="x",
        filters={
            "feature_ref": "",
            "source_types": [],
            "feature_domains": [],
            "resource_ids": [],
            "as_of": "",
        },
    )
    assert result.citations == []
    assert result.upstream_count == 0
    assert request_body == {"query": "x", "top_k": 5}


@pytest.mark.parametrize(
    ("status", "code", "tool_status", "retryable"),
    [
        (401, "RAG_DENIED", ToolStatus.DENIED, False),
        (403, "RAG_DENIED", ToolStatus.DENIED, False),
        (400, "RAG_INVALID_INPUT", ToolStatus.INVALID_INPUT, False),
        (422, "RAG_INVALID_INPUT", ToolStatus.INVALID_INPUT, False),
        (408, "RAG_TIMEOUT", ToolStatus.TIMEOUT, True),
        (429, "RAG_RATE_LIMITED", ToolStatus.FAILED, True),
        (500, "RAG_UPSTREAM_UNAVAILABLE", ToolStatus.FAILED, True),
        (503, "RAG_UPSTREAM_UNAVAILABLE", ToolStatus.FAILED, True),
    ],
)
async def test_http_errors_have_stable_codes(
    status: int, code: str, tool_status: ToolStatus, retryable: bool
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": "detail must not be copied"})

    with pytest.raises(RagRetrievalError) as caught:
        await _retrieval(handler).search(question="x")
    exc = caught.value
    assert exc.code == code
    assert exc.status is tool_status
    assert exc.retryable is retryable
    assert exc.http_status == status
    assert "detail must not be copied" not in str(exc)


async def test_timeout_and_connection_errors_are_retryable() -> None:
    def timeout_handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=httpx.Request("POST", "http://rag.test"))

    with pytest.raises(RagRetrievalError) as caught:
        await _retrieval(timeout_handler).search(question="x")
    assert caught.value.code == "RAG_TIMEOUT"
    assert caught.value.status is ToolStatus.TIMEOUT
    assert caught.value.retryable is True

    def connect_handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable")

    with pytest.raises(RagRetrievalError) as caught:
        await _retrieval(connect_handler).search(question="x")
    assert caught.value.code == "RAG_CONNECTION_ERROR"
    assert caught.value.retryable is True


@pytest.mark.parametrize(
    "payload",
    [
        b"not-json",
        json.dumps({"hits": [_hit(doc_version="")], "coverage": {}}).encode(),
        json.dumps({"hits": [_hit(source_type="CONFLUENCE")], "coverage": {}}).encode(),
        json.dumps({"hits": [_hit(visibility="PUBLICLY_EXPOSED")], "coverage": {}}).encode(),
        json.dumps({"hits": [], "coverage": {}}).encode() + b"trailing",
    ],
)
async def test_invalid_response_fails_closed(payload: bytes) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload)

    with pytest.raises(RagRetrievalError) as caught:
        await _retrieval(handler).search(question="x")
    assert caught.value.code == "RAG_INVALID_RESPONSE"
    assert caught.value.status is ToolStatus.FAILED
    assert caught.value.retryable is False


async def test_response_too_large_is_distinct() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": [_hit()], "coverage": {}})

    with pytest.raises(RagRetrievalError) as caught:
        await _retrieval(handler, max_response_bytes=64).search(question="x")
    assert caught.value.code == "RESPONSE_TOO_LARGE"
    assert caught.value.status is ToolStatus.RESPONSE_TOO_LARGE
    assert caught.value.retryable is False


async def test_adapter_preserves_rag_error_instead_of_tool_exception() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "unauthorized"})

    registry = ToolRegistry()
    registry.register(SearchKnowledgeAdapter(_retrieval(handler), enabled=True))
    registry.register_policy("kb_read_v1", lambda _context: True)
    context = ToolContext(
        request_id="run_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        principal=PrincipalContext(principal_id="u1", principal_type="user"),
        cancellation_ref="run:run_1",
        # 按调用时刻取时间：模块级 NOW 在全量回归里可能已过期。
        deadline_at=utcnow() + timedelta(seconds=30),
    )
    result = await ToolExecutor(registry).execute(
        "search_knowledge", SearchKnowledgeInput(query="x"), context
    )
    assert result.status is ToolStatus.DENIED
    assert result.error_code == "RAG_DENIED"
    assert result.error_code != "TOOL_EXCEPTION"


def test_enabled_registry_requires_url_and_disabled_default_does_not_create_client() -> None:
    with pytest.raises(ValueError, match="RAG_BASE_URL"):
        build_default_tool_registry(
            AIServiceSettings(agent_search_knowledge_enabled=True, rag_base_url=None)
        )

    registry = build_default_tool_registry(
        AIServiceSettings(agent_search_knowledge_enabled=False)
    )
    assert registry.get("search_knowledge") is not None
    assert registry.get("search_knowledge").spec.enabled is False
