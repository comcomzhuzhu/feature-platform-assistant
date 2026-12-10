"""Driver 权威目录编排：合法否定、覆盖不足降级、目录证据合并。"""

from datetime import datetime, timedelta, timezone

import pytest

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
from ai_service.contracts.claims import CATALOG_UNAVAILABLE_TEXT, render_outcome
from ai_service.runtime.driver import AgentDriver
from ai_service.runtime.tools import (
    QueryFeatureAdapter,
    SearchKnowledgeAdapter,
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
        self.resource_ids: list[str | None] = []

    async def resolve(self, **kwargs):
        self.calls.append(list(kwargs["refs"]))
        self.resource_ids.append(kwargs.get("resource_id"))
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


class _CountingKnowledge:
    def __init__(self) -> None:
        self.calls = 0

    async def search(self, **kwargs):
        self.calls += 1
        return []


def _existence_request(question: str = "user_content_click_list 是否存在？") -> AgentRequest:
    return _request().model_copy(update={"question": question})


def _existence_driver(
    catalog: _Catalog | None,
    draft: _Draft,
    knowledge: _CountingKnowledge,
) -> AgentDriver:
    settings = _settings()
    registry = ToolRegistry()
    if catalog is not None:
        registry.register(QueryFeatureAdapter(catalog, enabled=True))
    # RAG 适配器内部调用计数 provider；存在性短路时 search 不得被调用。
    registry.register(SearchKnowledgeAdapter(knowledge, enabled=True))
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    registry.register_policy("NONE", lambda _ctx: True)
    return AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=draft,
    )


async def test_existence_unique_record_uses_fixed_positive_template_without_rag_or_model() -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request(), _Sink()
    )

    assert outcome.outcome_type is ReplyType.ANSWER
    assert outcome.draft is not None
    assert [claim.kind for claim in outcome.draft.claims] == [ClaimKind.EXISTENCE]
    assert outcome.draft.claims[0].text.startswith("存在。")
    assert "catalog-snapshot-1" in outcome.draft.claims[0].text
    assert outcome.evidence[0].kind is EvidenceKind.CATALOG_RECORD
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_existence_complete_empty_result_uses_coverage_evidence() -> None:
    catalog = _Catalog(CatalogResult(resolved=[], coverage=_coverage()))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request(), _Sink()
    )

    assert outcome.outcome_type is ReplyType.ANSWER
    assert outcome.draft is not None
    claim = outcome.draft.claims[0]
    assert claim.kind is ClaimKind.EXISTENCE
    assert claim.text.startswith("在权威特征目录快照")
    assert "不存在" in claim.text
    assert len(outcome.evidence) == 1
    assert outcome.evidence[0].kind is EvidenceKind.CATALOG_COVERAGE
    assert outcome.evidence[0].source_version == "catalog-snapshot-1"
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_existence_multiple_records_clarifies_without_choosing() -> None:
    second = _record().model_copy(update={"feature_id": "F_OTHER", "version": "v4"})
    catalog = _Catalog(
        CatalogResult(resolved=[_record(), second], coverage=_coverage())
    )
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request(), _Sink()
    )

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "CATALOG_MULTIPLE_MATCHES"
    assert len(outcome.diagnostics["candidates"]) == 2
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_existence_incomplete_coverage_degrades_without_rag_or_model() -> None:
    catalog = _Catalog(
        CatalogResult(resolved=[], coverage=_coverage(complete=False))
    )
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request(), _Sink()
    )

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "INSUFFICIENT_COVERAGE"
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_existence_catalog_error_degrades_without_rag_or_model() -> None:
    from ai_service.catalog import CatalogError
    from ai_service.contracts.agent import ToolStatus

    catalog = _Catalog(error=CatalogError("CATALOG_TIMEOUT", ToolStatus.TIMEOUT))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request(), _Sink()
    )

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "CATALOG_TIMEOUT"
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_existence_disabled_catalog_degrades_without_rag_or_model() -> None:
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(None, draft, knowledge).run(
        _existence_request(), _Sink()
    )

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "CATALOG_UNAVAILABLE"
    assert render_outcome(outcome).text == CATALOG_UNAVAILABLE_TEXT
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_existence_multiple_names_clarifies_before_catalog_call() -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request("user_content_click_list 和 user_gender 是否都存在？"),
        _Sink(),
    )

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert "一次请只查询一个特征" in outcome.diagnostics["clarification_question"]
    assert catalog.calls == []
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


@pytest.mark.parametrize(
    "question",
    [
        "它是否存在？",
        "其是否存在？",
        "该指标是否存在？",
        "平台有 user_content_click_list 和用户年龄吗？",
        "user_content_click_list 跟用户年龄是否存在？",
        "user_content_click_list，“用户年龄”是否存在？",
        "Does user_content_click_list and 用户年龄 exist?",
    ],
)
async def test_unresolved_or_mixed_names_have_zero_external_calls(
    question: str,
) -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request(question), _Sink()
    )

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert catalog.calls == []
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_chinese_spoken_name_queries_catalog_and_answers() -> None:
    """中文口语名称进入目录；单条命中走固定「存在」模板。"""
    record = CatalogRecord.model_validate(
        {
            "feature_id": "F_USER_GENDER",
            "feature_name": "user_gender",
            "display_name": "用户性别",
            "status": "ACTIVE",
            "version": "v3",
        }
    )
    catalog = _Catalog(CatalogResult(resolved=[record], coverage=_coverage()))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request("用户性别是否存在？"), _Sink()
    )

    assert outcome.outcome_type is ReplyType.ANSWER
    assert catalog.calls == [["用户性别"]]
    assert knowledge.calls == 0
    text = render_outcome(outcome).text
    assert "存在" in text and "用户性别" in text


async def test_document_mixed_existence_clarifies_before_external_calls() -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request(
            "有没有 user_content_click_list 的接入文档以及 user_gender 是否存在？"
        ),
        _Sink(),
    )

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert "拆分存在性" in outcome.diagnostics["clarification_question"]
    assert catalog.calls == []
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


@pytest.mark.parametrize(
    "question",
    [
        "有没有 user_content_click_list 的接入文档，user_gender 是否存在？",
        "有没有 user_content_click_list 的接入文档或 user_gender 是否存在？",
    ],
)
async def test_r13_comma_or_mixed_document_clarifies_before_external_calls(
    question: str,
) -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request(question), _Sink()
    )

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert "拆分存在性" in outcome.diagnostics["clarification_question"]
    assert outcome.intent.feature_ref is None
    assert catalog.calls == []
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_which_exists_choice_clarifies_before_external_calls() -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request("user_content_click_list 和 user_gender 哪个存在？"),
        _Sink(),
    )

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.intent.feature_ref is None
    assert catalog.calls == []
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_multiple_catalog_records_with_offline_still_clarify() -> None:
    active = _record()
    offline = active.model_copy(
        update={"feature_id": "F_OFFLINE", "status": "OFFLINE"}
    )
    catalog = _Catalog(CatalogResult(resolved=[active, offline], coverage=_coverage()))
    outcome = await _existence_driver(catalog, _Draft(), _CountingKnowledge()).run(
        _existence_request(), _Sink()
    )
    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "CATALOG_MULTIPLE_MATCHES"
    assert outcome.diagnostics["selection_required"] is False
    assert all("status" not in item for item in outcome.diagnostics["candidates"])


@pytest.mark.parametrize(
    "question",
    [
        "Does the platform have user_content_click_list?",
        "Can user_content_click_list be found?",
        "user_content_click_list 是否已收录？",
        "user_content_click_list 在平台中是否存在？",
        "平台里的 user_content_click_list 存在吗？",
        "能找到 user_content_click_list 吗？",
        "查得到 user_content_click_list 吗？",
        "user_content_click_list 找到了吗？",
        "user_content_click_list 是否已登记？",
        "user_content_click_list 有无？",
        "Is there user_content_click_list?",
        "Is user_content_click_list present?",
        "Is user_content_click_list in the catalog?",
        "user_content_click_list 存在么？",
        "Did you find user_content_click_list?",
        "user_content_click_list 找到了没有？",
        "Isn't user_content_click_list in the catalog?",
        "user_content_click_list is missing from the catalog?",
        "user_content_click_list 未列入特征目录吗？",
        "user_content_click_list 还在吗？",
        "我想确认 user_content_click_list 是否存在？",
        "user_content_click_list 收录于目录吗？",
        "user_content_click_list 已收录到特征目录吗？",
        "user_content_click_list 已在目录中吗？",
        "user_content_click_list 被添加进特征目录吗？",
        "目录中已经添加了 user_content_click_list 吗？",
        "特征目录包含 user_content_click_list 吗？",
    ],
)
async def test_more_existence_forms_use_catalog_short_circuit(question: str) -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request(question), _Sink()
    )

    assert outcome.outcome_type is ReplyType.ANSWER
    assert outcome.draft is not None
    assert [claim.kind for claim in outcome.draft.claims] == [ClaimKind.EXISTENCE]
    assert catalog.calls == [["user_content_click_list"]]
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_existence_without_name_clarifies_before_catalog_call() -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request("有没有这个特征？"), _Sink()
    )

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert "字段名" in outcome.diagnostics["clarification_question"]
    assert catalog.calls == []
    assert knowledge.calls == 0
    assert draft.seen_evidence == []


async def test_catalog_uses_single_request_resource_scope() -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    driver = _existence_driver(catalog, _Draft(), _CountingKnowledge())
    request = _existence_request().model_copy(
        update={
            "scope": RequestScope(
                resource_ids=["resource-1"],
                as_of=datetime(2026, 12, 8, 10, 30, tzinfo=timezone.utc),
            ),
        }
    )

    outcome = await driver.run(request, _Sink())

    assert catalog.resource_ids == ["resource-1"]
    assert outcome.diagnostics["catalog_query"]["resource_id"] == "resource-1"
    assert outcome.diagnostics["catalog_query"]["feature_ref"] == (
        "user_content_click_list"
    )
    assert outcome.diagnostics["catalog_query"]["as_of"] == "2026-12-08T10:30:00+00:00"


@pytest.mark.parametrize(
    "scope",
    [
        RequestScope(resource_ids=["r1", "r2"]),
        RequestScope(feature_domains=["user_profile"]),
    ],
)
async def test_catalog_rejects_scope_it_cannot_enforce(scope: RequestScope) -> None:
    catalog = _Catalog(CatalogResult(resolved=[_record()], coverage=_coverage()))
    driver = _existence_driver(catalog, _Draft(), _CountingKnowledge())
    request = _existence_request().model_copy(update={"scope": scope})

    outcome = await driver.run(request, _Sink())

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "CATALOG_SCOPE_UNSUPPORTED"
    assert catalog.calls == []


async def test_existence_empty_result_without_snapshot_degrades() -> None:
    catalog = _Catalog(
        CatalogResult(
            resolved=[],
            coverage=_coverage().model_copy(update={"snapshot_version": None}),
        )
    )
    draft = _Draft()
    knowledge = _CountingKnowledge()

    outcome = await _existence_driver(catalog, draft, knowledge).run(
        _existence_request(), _Sink()
    )

    assert outcome.outcome_type is ReplyType.DEGRADED
    assert outcome.diagnostics["error_code"] == "CATALOG_SNAPSHOT_MISSING"
    assert knowledge.calls == 0
    assert draft.seen_evidence == []
