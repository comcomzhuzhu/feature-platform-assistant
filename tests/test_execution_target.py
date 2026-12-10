"""R4 执行层：按计划顺序执行、范围 fail-closed、EXISTENCE 短路。"""

from datetime import datetime, timedelta

import httpx

from ai_service.contracts.plan import (
    CatalogStep,
    CatalogStepInput,
    ClarificationQuestion,
    ExecutionPlan,
    PlanTemplate,
    RagStep,
    RagStepInput,
    RiskTier,
)
from ai_service.contracts.request import PrincipalContext, Request
from ai_service.contracts.understanding import Aspect
from ai_service.execution import ExecutionEngine
from ai_service.contracts.evidence import SourceType
from ai_service.tools import CatalogTool, CoverageState, RagTool, ToolStatus
from ai_service.utils import utcnow


def _request(
    *,
    deadline_at: datetime | None = None,
    principal: PrincipalContext | None = None,
) -> Request:
    return Request(
        request_id="req_1",
        trace_id="trace_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        conversation_id="conv_1",
        question="user_gender 存在吗？",
        principal=principal
        or PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        deadline_at=deadline_at or datetime(2099, 1, 1, 0, 0),
        cancellation_ref="run:run_1",
    )


def _catalog_tool(handler) -> tuple[CatalogTool, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return (
        CatalogTool(
            base_url="http://catalog.invalid",
            timeout_seconds=1.0,
            connect_timeout_seconds=0.5,
            client=client,
        ),
        client,
    )


def _rag_tool(handler) -> tuple[RagTool, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return (
        RagTool(
            base_url="http://rag.invalid",
            timeout_seconds=1.0,
            connect_timeout_seconds=0.5,
            client=client,
        ),
        client,
    )


def _catalog_success_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "resolved": [
                {
                    "feature_id": "f_user_gender",
                    "feature_name": "user_gender",
                    "status": "ACTIVE",
                }
            ],
            "coverage": {
                "complete": True,
                "missing_partitions": [],
                "snapshot_version": "snap_1",
            },
        },
    )


def _rag_success_response() -> httpx.Response:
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
                }
            ],
            "coverage": {"complete": True},
        },
    )


def _existence_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.EXISTENCE,
        steps=[CatalogStep(inputs=CatalogStepInput(feature_ref="user_gender"))],
        risk_tier=RiskTier.HIGH,
        aspects=[Aspect.EXISTENCE],
    )


def _consultation_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.CONSULTATION,
        steps=[
            CatalogStep(inputs=CatalogStepInput(feature_ref="user_gender")),
            RagStep(
                inputs=RagStepInput(
                    query="user_gender 的定义",
                    source_types=[SourceType.FEISHU_DOC],
                )
            ),
        ],
        risk_tier=RiskTier.MEDIUM,
        aspects=[Aspect.DEFINITION],
    )


def _clarify_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.CLARIFY,
        risk_tier=RiskTier.LOW,
        clarification_question=ClarificationQuestion.MISSING_SUBJECT,
    )


async def test_no_step_plan_does_not_call_tools() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("不应调用工具")

    catalog, catalog_client = _catalog_tool(handler)
    rag, rag_client = _rag_tool(handler)
    try:
        result = await ExecutionEngine(catalog=catalog, rag=rag).execute(
            _clarify_plan(), _request()
        )
    finally:
        await catalog_client.aclose()
        await rag_client.aclose()

    assert result.status is ToolStatus.OK
    assert result.evidence == ()
    assert result.tool_results == ()
    assert result.diagnostics["tool_calls"] == 0


async def test_existence_short_circuits_without_rag() -> None:
    rag_calls = 0

    def rag_handler(_: httpx.Request) -> httpx.Response:
        nonlocal rag_calls
        rag_calls += 1
        return _rag_success_response()

    catalog, catalog_client = _catalog_tool(lambda _: _catalog_success_response())
    rag, rag_client = _rag_tool(rag_handler)
    try:
        result = await ExecutionEngine(catalog=catalog, rag=rag).execute(
            _existence_plan(), _request()
        )
    finally:
        await catalog_client.aclose()
        await rag_client.aclose()

    assert result.status is ToolStatus.OK
    assert result.short_circuit is True
    assert result.not_found is False
    assert result.catalog_coverage is not None
    assert result.catalog_coverage.snapshot_version == "snap_1"
    assert rag_calls == 0
    assert {item.kind.value for item in result.evidence} == {
        "CATALOG_RECORD",
        "CATALOG_COVERAGE",
    }


async def test_existence_incomplete_coverage_is_failure_and_no_rag() -> None:
    def catalog_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "resolved": [],
                "coverage": {
                    "complete": False,
                    "missing_partitions": ["p1"],
                    "snapshot_version": "snap_1",
                },
            },
        )

    rag_calls = 0

    def rag_handler(_: httpx.Request) -> httpx.Response:
        nonlocal rag_calls
        rag_calls += 1
        return _rag_success_response()

    catalog, catalog_client = _catalog_tool(catalog_handler)
    rag, rag_client = _rag_tool(rag_handler)
    try:
        result = await ExecutionEngine(catalog=catalog, rag=rag).execute(
            _existence_plan(), _request()
        )
    finally:
        await catalog_client.aclose()
        await rag_client.aclose()

    assert result.status is ToolStatus.FAILED
    assert result.error_code == "INSUFFICIENT_COVERAGE"
    assert result.short_circuit is True
    assert rag_calls == 0


async def test_consultation_continues_to_rag_when_catalog_fails() -> None:
    def catalog_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={})

    catalog, catalog_client = _catalog_tool(catalog_handler)
    rag, rag_client = _rag_tool(lambda _: _rag_success_response())
    try:
        result = await ExecutionEngine(catalog=catalog, rag=rag).execute(
            _consultation_plan(), _request()
        )
    finally:
        await catalog_client.aclose()
        await rag_client.aclose()

    assert result.status is ToolStatus.OK
    assert len(result.evidence) == 1
    assert result.evidence[0].source_id == "doc_1"
    steps = result.diagnostics["steps"]
    assert steps[0]["tool"] == "catalog"
    assert steps[0]["status"] == ToolStatus.FAILED.value
    assert steps[1]["tool"] == "rag"
    assert steps[1]["status"] == ToolStatus.OK.value


async def test_empty_scope_fails_closed_before_tools() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _catalog_success_response()

    catalog, catalog_client = _catalog_tool(handler)
    rag, rag_client = _rag_tool(handler)
    principal = PrincipalContext(principal_id="u1", principal_type="user")
    try:
        result = await ExecutionEngine(catalog=catalog, rag=rag).execute(
            _existence_plan(), _request(principal=principal)
        )
    finally:
        await catalog_client.aclose()
        await rag_client.aclose()

    assert result.status is ToolStatus.DENIED
    assert result.error_code == "SCOPE_EMPTY"
    assert calls == 0


async def test_deadline_exceeded_stops_before_tools() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _catalog_success_response()

    catalog, catalog_client = _catalog_tool(handler)
    rag, rag_client = _rag_tool(handler)
    try:
        result = await ExecutionEngine(catalog=catalog, rag=rag).execute(
            _existence_plan(),
            _request(deadline_at=utcnow() - timedelta(seconds=1)),
        )
    finally:
        await catalog_client.aclose()
        await rag_client.aclose()

    assert result.status is ToolStatus.TIMEOUT
    assert result.error_code == "DEADLINE_EXCEEDED"
    assert calls == 0


async def test_rag_empty_complete_is_execution_empty() -> None:
    def rag_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": [], "coverage": {"complete": True}})

    rag, rag_client = _rag_tool(rag_handler)
    plan = ExecutionPlan(
        template=PlanTemplate.CONSULTATION,
        steps=[
            RagStep(
                inputs=RagStepInput(
                    query="user_gender 的定义",
                    source_types=[SourceType.FEISHU_DOC],
                )
            )
        ],
        risk_tier=RiskTier.MEDIUM,
    )
    try:
        result = await ExecutionEngine(rag=rag).execute(plan, _request())
    finally:
        await rag_client.aclose()

    assert result.status is ToolStatus.EMPTY
    assert result.coverage is CoverageState.COMPLETE
    assert result.error_code is None
    assert result.evidence == ()
