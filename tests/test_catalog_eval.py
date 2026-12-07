"""L2 权威目录评测用例（C01–C10）。

评测分层见 docs/DESIGN.md §14.1：本层**无模型依赖、可离线、确定性**，是 CI 门禁的一部分。
判定对象是 Driver 对权威目录结果的编排口径，重点保护「否定结论的合法来源」：
只有平台确认无此特征（空结果 + 覆盖完整）才允许否定，任何调用失败都不得当作「不存在」。

用例 ID 与 docs/DESIGN.md §14.1 的 L2 层对应，报告即 pytest 输出。
"""

from datetime import timedelta

from ai_service.catalog import (
    CatalogCoverage,
    CatalogError,
    CatalogRecord,
    CatalogResult,
)
from ai_service.contracts.agent import ToolStatus
from ai_service.contracts.claims import render_outcome
from ai_service.runtime.driver import AgentDriver
from ai_service.runtime.tools import (
    QueryFeatureAdapter,
    StaticSearchKnowledgeAdapter,
    ToolRegistry,
)
from ai_service.runtime.workflows import build_default_registry
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas.agent_runtime import (
    AgentRequest,
    AnswerClaim,
    AnswerDraft,
    ClaimKind,
    EventAck,
    Evidence,
    EvidenceKind,
    PrincipalContext,
    ReplyType,
    RequestScope,
)

NOW = utcnow()

# 合法否定文案中的引导词；否定提醒一律不得出现，避免把「不存在」变成「去提需求」。
_FORBIDDEN_GUIDANCE = ("提需求", "开发", "注册", "步骤", "找谁")
_NEGATION_TEXT = "特征平台未查询到相似特征。"


class _Sink:
    def __init__(self) -> None:
        self.events = []

    async def emit(self, event) -> EventAck:
        self.events.append(event)
        return EventAck(
            event_id=event.event_id,
            accepted=True,
            turn_id=event.turn_id,
            run_id=event.run_id,
            client_seq=event.client_seq,
            seq=len(self.events),
            persisted_at=event.occurred_at,
        )


class _Catalog:
    """目录桩：可返回结果或抛出 CatalogError，并记录被调用的 refs。"""

    def __init__(
        self,
        result: CatalogResult | None = None,
        error: CatalogError | None = None,
    ) -> None:
        self._result = result
        self._error = error
        self.calls: list[list[str]] = []

    async def resolve(self, **kwargs):
        self.calls.append(list(kwargs["refs"]))
        if self._error is not None:
            raise self._error
        assert self._result is not None
        return self._result


class _Draft:
    """草稿桩：记录进入生成的证据，并始终引用目录证据。"""

    def __init__(self) -> None:
        self.seen_evidence: list[Evidence] = []

    async def build(self, *, request, intent, evidence):
        self.seen_evidence = list(evidence)
        catalog = next(
            (item for item in evidence if item.kind is EvidenceKind.CATALOG_RECORD),
            evidence[0],
        )
        return AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text=catalog.snippet or catalog.title,
                    evidence_ids=[catalog.evidence_id],
                )
            ]
        )


def _request() -> AgentRequest:
    return AgentRequest(
        request_id="run_l2_eval",
        trace_id="turn_l2_eval",
        turn_id="turn_l2_eval",
        run_id="run_l2_eval",
        attempt_no=1,
        conversation_id="conv_l2_eval",
        question="user_content_click_list 这个特征的口径是什么？",
        principal=PrincipalContext(principal_id="u1", principal_type="user"),
        scope=RequestScope(),
        deadline_at=NOW + timedelta(seconds=60),
        cancellation_ref="run:l2_eval",
    )


def _driver(catalog: _Catalog, draft: _Draft, *, enabled: bool = True) -> AgentDriver:
    settings = get_settings().model_copy(
        update={
            "agent_search_knowledge_enabled": True,
            "agent_run_budget_seconds": 30,
            "agent_max_tool_calls": 3,
        }
    )
    registry = ToolRegistry()
    registry.register(QueryFeatureAdapter(catalog, enabled=enabled))
    registry.register(StaticSearchKnowledgeAdapter([]))
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    registry.register_policy("NONE", lambda _ctx: True)
    return AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=draft,
    )


def _coverage(
    *, complete: bool = True, missing: list[str] | None = None
) -> CatalogCoverage:
    return CatalogCoverage(
        complete=complete,
        queried_scopes=["feature_catalog"],
        missing_partitions=missing or [],
        snapshot_version="catalog-snapshot-1",
    )


def _record(*, version: str | None = "v3") -> CatalogRecord:
    return CatalogRecord.model_validate(
        {
            "feature_id": "F_USER_CONTENT_CLICK_LIST",
            "feature_name": "user_content_click_list",
            "status": "ACTIVE",
            "version": version,
            "owner": "owner_user_behavior",
            "storage": {"type": "REDIS", "offline_table": None, "online_index": "fs_click"},
            "lineage": {"upstream": [], "downstream": []},
        }
    )


def _assert_not_negated(outcome) -> None:
    """任何目录调用失败都不得被解释为「特征不存在」。"""
    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics.get("reason_code") != "CATALOG_NOT_FOUND"
    rendered = render_outcome(outcome)
    assert _NEGATION_TEXT not in rendered.text


async def test_c01_resolved_record_merges_catalog_evidence() -> None:
    """C01 精确命中：目录证据与 RAG 证据合并后进入生成。"""
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()

    outcome = await _driver(catalog, draft).run(_request(), _Sink())

    assert outcome.outcome_type is ReplyType.ANSWER
    assert catalog.calls == [["user_content_click_list"]]
    catalog_evidence = next(
        item for item in draft.seen_evidence if item.kind is EvidenceKind.CATALOG_RECORD
    )
    assert catalog_evidence.source_id == "F_USER_CONTENT_CLICK_LIST"
    assert catalog_evidence.source_version == "v3"
    assert catalog_evidence.trust == "authoritative"
    assert "存储类型：REDIS" in (catalog_evidence.snippet or "")


async def test_c02_not_found_is_the_only_legitimate_negation() -> None:
    """C02 合法否定：空结果且覆盖完整时输出固定提醒，不引导开发、不调用模型。"""
    catalog = _Catalog(CatalogResult(resolved=[], coverage=_coverage()))
    draft = _Draft()

    outcome = await _driver(catalog, draft).run(_request(), _Sink())

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["reason_code"] == "CATALOG_NOT_FOUND"
    assert outcome.draft is None
    assert draft.seen_evidence == []
    rendered = render_outcome(outcome)
    assert rendered.text == _NEGATION_TEXT
    for forbidden in _FORBIDDEN_GUIDANCE:
        assert forbidden not in rendered.text


async def test_c03_incomplete_coverage_degrades_without_negation() -> None:
    """C03 覆盖不足（complete=false）：降级且禁止否定。"""
    catalog = _Catalog(
        CatalogResult(resolved=[], coverage=_coverage(complete=False))
    )
    draft = _Draft()

    outcome = await _driver(catalog, draft).run(_request(), _Sink())

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "INSUFFICIENT_COVERAGE"
    assert draft.seen_evidence == []
    _assert_not_negated(outcome)


async def test_c04_missing_partitions_degrade_even_when_complete_flag_true() -> None:
    """C04 覆盖不足（missing_partitions 非空）：即使 complete=true 也禁止否定。"""
    catalog = _Catalog(
        CatalogResult(resolved=[], coverage=_coverage(missing=["domain:marketing"]))
    )

    outcome = await _driver(catalog, _Draft()).run(_request(), _Sink())

    assert outcome.diagnostics["error_code"] == "INSUFFICIENT_COVERAGE"
    _assert_not_negated(outcome)


async def test_c05_http_404_is_not_treated_as_feature_absent() -> None:
    """C05 404：端点或资源不存在，按不可用处理，不得输出否定提醒。

    目录客户端对 404 使用 ``CATALOG_NOT_FOUND`` 错误码，与合法否定的 ``reason_code``
    同名但语义不同；本用例锁定两者不会被混淆。
    """
    catalog = _Catalog(
        error=CatalogError("CATALOG_NOT_FOUND", ToolStatus.FAILED, http_status=404)
    )

    outcome = await _driver(catalog, _Draft()).run(_request(), _Sink())

    assert outcome.diagnostics["error_code"] == "CATALOG_NOT_FOUND"
    _assert_not_negated(outcome)


async def test_c06_upstream_5xx_is_not_treated_as_feature_absent() -> None:
    """C06 5xx：上游不可用，降级且不否定。"""
    catalog = _Catalog(
        error=CatalogError(
            "CATALOG_UPSTREAM_UNAVAILABLE",
            ToolStatus.FAILED,
            retryable=True,
            http_status=503,
        )
    )

    outcome = await _driver(catalog, _Draft()).run(_request(), _Sink())

    assert outcome.diagnostics["error_code"] == "CATALOG_UPSTREAM_UNAVAILABLE"
    assert outcome.diagnostics["retryable"] is True
    _assert_not_negated(outcome)


async def test_c07_denied_is_not_treated_as_feature_absent() -> None:
    """C07 401/403：鉴权失败，降级且不否定。"""
    catalog = _Catalog(
        error=CatalogError("CATALOG_DENIED", ToolStatus.DENIED, http_status=403)
    )

    outcome = await _driver(catalog, _Draft()).run(_request(), _Sink())

    assert outcome.diagnostics["error_code"] == "CATALOG_DENIED"
    _assert_not_negated(outcome)


async def test_c08_timeout_is_not_treated_as_feature_absent() -> None:
    """C08 超时：降级且不否定。"""
    catalog = _Catalog(
        error=CatalogError("CATALOG_TIMEOUT", ToolStatus.TIMEOUT, retryable=True)
    )

    outcome = await _driver(catalog, _Draft()).run(_request(), _Sink())

    assert outcome.diagnostics["error_code"] == "CATALOG_TIMEOUT"
    _assert_not_negated(outcome)


async def test_c09_record_without_version_falls_back_to_snapshot_version() -> None:
    """C09 记录无业务版本时，用 coverage.snapshot_version 作为 source_version。"""
    catalog = _Catalog(
        CatalogResult(resolved=[_record(version=None)], coverage=_coverage())
    )
    draft = _Draft()

    outcome = await _driver(catalog, draft).run(_request(), _Sink())

    assert outcome.outcome_type is ReplyType.ANSWER
    catalog_evidence = next(
        item for item in draft.seen_evidence if item.kind is EvidenceKind.CATALOG_RECORD
    )
    assert catalog_evidence.source_version == "catalog-snapshot-1"


async def test_c10_disabled_catalog_tool_is_not_called() -> None:
    """C10 目录工具未启用：不调用目录，走原有 RAG 路径。"""
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()

    outcome = await _driver(catalog, draft, enabled=False).run(_request(), _Sink())

    assert catalog.calls == []
    assert all(
        item.kind is not EvidenceKind.CATALOG_RECORD for item in draft.seen_evidence
    )
    assert outcome.outcome_type is ReplyType.DEGRADED
