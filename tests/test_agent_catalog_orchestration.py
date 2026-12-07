"""Driver 权威目录编排：合法否定、覆盖不足降级、目录证据合并。"""

from datetime import timedelta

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
from ai_service.catalog import CatalogCoverage, CatalogRecord, CatalogResult
from ai_service.runtime.driver import AgentDriver
from ai_service.runtime.tools import (
    QueryFeatureAdapter,
    StaticSearchKnowledgeAdapter,
    ToolRegistry,
)
from ai_service.runtime.workflows import build_default_registry
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow

NOW = utcnow()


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
    def __init__(self, result: CatalogResult | None = None, error: Exception | None = None):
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
        request_id="run_catalog_1",
        trace_id="turn_catalog_1",
        turn_id="turn_catalog_1",
        run_id="run_catalog_1",
        attempt_no=1,
        conversation_id="conv_catalog_1",
        question="user_content_click_list 这个特征的口径是什么？",
        principal=PrincipalContext(principal_id="u1", principal_type="user"),
        scope=RequestScope(),
        deadline_at=NOW + timedelta(seconds=60),
        cancellation_ref="run:catalog_1",
    )


def _settings():
    return get_settings().model_copy(
        update={
            "agent_search_knowledge_enabled": True,
            "agent_run_budget_seconds": 30,
            "agent_max_tool_calls": 3,
        }
    )


def _driver(catalog: _Catalog, draft: _Draft) -> AgentDriver:
    settings = _settings()
    registry = ToolRegistry()
    registry.register(QueryFeatureAdapter(catalog, enabled=True))
    registry.register(StaticSearchKnowledgeAdapter([]))
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    registry.register_policy("NONE", lambda _ctx: True)
    return AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=draft,
    )


def _coverage(*, complete: bool = True, missing: list[str] | None = None) -> CatalogCoverage:
    return CatalogCoverage(
        complete=complete,
        queried_scopes=["feature_catalog"],
        missing_partitions=missing or [],
        snapshot_version="catalog-snapshot-1",
    )


def _record() -> CatalogRecord:
    return CatalogRecord.model_validate(
        {
            "feature_id": "F_USER_CONTENT_CLICK_LIST",
            "feature_name": "user_content_click_list",
            "status": "ACTIVE",
            "version": "v3",
            "owner": "owner_user_behavior",
            "storage": {"type": "REDIS", "offline_table": None, "online_index": "fs_click"},
            "lineage": {"upstream": [], "downstream": []},
        }
    )


async def test_not_found_short_circuits_with_fixed_reminder() -> None:
    catalog = _Catalog(CatalogResult(resolved=[], coverage=_coverage()))
    draft = _Draft()
    sink = _Sink()

    outcome = await _driver(catalog, draft).run(_request(), sink)

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["reason_code"] == "CATALOG_NOT_FOUND"
    assert outcome.draft is None
    assert draft.seen_evidence == []
    assert catalog.calls == [["user_content_click_list"]]

    from ai_service.contracts.claims import render_outcome

    rendered = render_outcome(outcome)
    assert rendered.text == "特征平台未查询到相似特征。"
    for forbidden in ("提需求", "开发", "注册", "步骤"):
        assert forbidden not in rendered.text


async def test_incomplete_coverage_degrades_without_negation() -> None:
    catalog = _Catalog(
        CatalogResult(resolved=[], coverage=_coverage(complete=False))
    )
    draft = _Draft()

    outcome = await _driver(catalog, draft).run(_request(), _Sink())

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "INSUFFICIENT_COVERAGE"
    assert outcome.diagnostics.get("reason_code") != "CATALOG_NOT_FOUND"
    assert draft.seen_evidence == []


async def test_missing_partitions_degrade_even_if_complete_flag_true() -> None:
    catalog = _Catalog(
        CatalogResult(
            resolved=[], coverage=_coverage(missing=["domain:marketing"])
        )
    )

    outcome = await _driver(catalog, _Draft()).run(_request(), _Sink())

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "INSUFFICIENT_COVERAGE"


async def test_catalog_evidence_is_merged_for_generation() -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()

    outcome = await _driver(catalog, draft).run(_request(), _Sink())

    assert outcome.outcome_type is ReplyType.ANSWER
    kinds = [item.kind for item in draft.seen_evidence]
    assert EvidenceKind.CATALOG_RECORD in kinds
    catalog_evidence = next(
        item for item in draft.seen_evidence if item.kind is EvidenceKind.CATALOG_RECORD
    )
    assert catalog_evidence.source_id == "F_USER_CONTENT_CLICK_LIST"
    assert catalog_evidence.source_version == "v3"
    assert "存储类型：REDIS" in (catalog_evidence.snippet or "")
