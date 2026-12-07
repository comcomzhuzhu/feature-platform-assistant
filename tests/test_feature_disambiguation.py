"""特征确定性消歧：真实 citations、唯一硬过滤、多候选不生成事实答案。"""

from datetime import timedelta

from ai_service.contracts.agent import FeatureSelection
from ai_service.retrieval import RetrievalCitation
from ai_service.settings import AIServiceSettings
from ai_service.runtime.driver import AgentDriver
from ai_service.runtime.tools import SearchKnowledgeAdapter, ToolRegistry
from ai_service.runtime.workflows import build_default_registry
from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.schemas.agent_runtime import (
    AgentRequest,
    AnswerClaim,
    AnswerDraft,
    ClaimKind,
    PrincipalContext,
    ReplyType,
)

NOW = utcnow()


class RecordingSink:
    def __init__(self) -> None:
        self.events = []

    async def emit(self, event) -> None:
        self.events.append(event)


class CountingDraftBuilder:
    def __init__(self) -> None:
        self.calls = 0

    async def build(self, *, request, intent, evidence):
        self.calls += 1
        return AnswerDraft(
            claims=[
                AnswerClaim(
                    claim_id="c1",
                    kind=ClaimKind.DEFINITION,
                    text=evidence[0].snippet or evidence[0].title,
                    evidence_ids=[evidence[0].evidence_id],
                )
            ]
        )


class CapturingRetrieval:
    def __init__(self, items: list[RetrievalCitation]) -> None:
        self.items = items
        self.calls: list[dict] = []

    async def search(
        self, *, question, top_k=5, filters=None, deadline_at=None
    ) -> list[RetrievalCitation]:
        self.calls.append(dict(filters or {}))
        return list(self.items)


def _request(
    question: str = "user_gender 的定义是什么？",
    *,
    selection: FeatureSelection | None = None,
    resources: list[str] | None = None,
) -> AgentRequest:
    return AgentRequest(
        request_id="run_1",
        trace_id="turn_1",
        turn_id="turn_1",
        run_id="run_1",
        attempt_no=1,
        conversation_id="conv_1",
        question=question,
        principal=PrincipalContext(principal_id="u1", principal_type="user"),
        feature_selection=selection,
        scope={"resource_ids": resources or []},
        deadline_at=NOW + timedelta(seconds=60),
        cancellation_ref="run:run_1",
    )


def _citation(
    *,
    key: str = "derived:profile:user_gender",
    resource: str = "table_a",
    domain: str = "profile",
    status: str = "ACTIVE",
    title: str = "user_gender 口径",
    owner: str = "owner_a",
    source_id: str = "doc_a",
    names: list[str] | None = None,
    aliases: list[str] | None = None,
) -> RetrievalCitation:
    return RetrievalCitation(
        source_type="MANUAL",
        source_id=source_id,
        doc_version="v1",
        title=title,
        snippet=f"{key} 的真实资料片段。",
        domain=domain,
        resource_id=resource,
        owner=owner,
        trust="trusted",
        status=status,
        feature_key=key,
        feature_id="",
        display_name="用户性别",
        feature_names=names or ["user_gender"],
        aliases=aliases or ["性别"],
    )


def _driver(retrieval: CapturingRetrieval, builder: CountingDraftBuilder) -> AgentDriver:
    settings = get_settings().model_copy(
        update={
            "agent_search_knowledge_enabled": True,
            "agent_max_tool_calls": 4,
            "agent_max_model_calls": 2,
        }
    )
    registry = ToolRegistry()
    registry.register(SearchKnowledgeAdapter(retrieval, enabled=True))
    registry.register_policy("kb_read_v1", lambda _ctx: True)
    return AgentDriver(
        settings,
        workflows=build_default_registry(settings),
        tools=registry,
        draft_builder=builder,
    )


async def test_unique_candidate_refines_with_feature_key_and_resource() -> None:
    retrieval = CapturingRetrieval([_citation()])
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(_request(), RecordingSink())

    assert outcome.outcome_type is ReplyType.ANSWER
    assert builder.calls == 1
    assert "feature_key" not in retrieval.calls[0]
    assert retrieval.calls[1]["feature_key"] == "derived:profile:user_gender"
    assert retrieval.calls[1]["resource_ids"] == ["table_a"]


async def test_noise_feature_ref_is_only_query_enhancement() -> None:
    retrieval = CapturingRetrieval(
        [_citation(names=["unrelated_field"], aliases=[])]
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(_request(), RecordingSink())

    assert outcome.outcome_type is ReplyType.ANSWER
    assert len(retrieval.calls) == 1
    assert "feature_key" not in retrieval.calls[0]


async def test_configured_table_prefix_applies_to_candidate_names(monkeypatch) -> None:
    settings = AIServiceSettings(feature_qualifier_prefixes="db")
    monkeypatch.setattr("ai_service.runtime.intent.get_ai_settings", lambda: settings)
    monkeypatch.setattr("ai_service.runtime.driver.get_ai_settings", lambda: settings)
    retrieval = CapturingRetrieval(
        [_citation(names=["db.user_gender"], aliases=[])]
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(
        _request("db.user_gender 的定义是什么？"), RecordingSink()
    )

    assert outcome.outcome_type is ReplyType.ANSWER
    assert builder.calls == 1


async def test_multiple_resources_clarify_without_draft() -> None:
    retrieval = CapturingRetrieval(
        [
            _citation(resource="table_a", owner="owner_a"),
            _citation(resource="table_b", domain="realtime", owner="owner_b"),
        ]
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(_request(), RecordingSink())

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "FEATURE_AMBIGUOUS"
    assert len(outcome.diagnostics["candidates"]) == 2
    assert {item["owner"] for item in outcome.diagnostics["candidates"]} == {
        "owner_a",
        "owner_b",
    }
    assert all("snippet" not in item for item in outcome.diagnostics["candidates"])
    assert builder.calls == 0


async def test_active_and_deprecated_same_identity_are_two_choices() -> None:
    retrieval = CapturingRetrieval(
        [_citation(status="ACTIVE"), _citation(status="DEPRECATED", source_id="doc_old")]
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(_request(), RecordingSink())

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "FEATURE_STATUS_CONFLICT"
    assert [item["status"] for item in outcome.diagnostics["candidates"]] == [
        "ACTIVE",
        "DEPRECATED",
    ]
    assert builder.calls == 0


async def test_unknown_and_active_same_identity_expand_deterministically() -> None:
    # UNKNOWN + ACTIVE 不能靠集合迭代顺序挑一个状态：必须稳定展开为两个真实
    # 选项，且顺序固定，否则同一提问在不同进程可能给出不同答案或候选。
    retrieval = CapturingRetrieval(
        [
            _citation(status="UNKNOWN", source_id="doc_unknown"),
            _citation(status="ACTIVE", source_id="doc_new"),
        ]
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(_request(), RecordingSink())

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "FEATURE_STATUS_CONFLICT"
    assert [item["status"] for item in outcome.diagnostics["candidates"]] == [
        "ACTIVE",
        "UNKNOWN",
    ]
    assert builder.calls == 0


async def test_selected_deprecated_status_uses_only_deprecated_evidence() -> None:
    selection = FeatureSelection(
        feature_key="derived:profile:user_gender",
        resource_id="table_a",
        status="DEPRECATED",
        source_turn_id="turn_clarify",
        selection_ref="fsel_test",
    )
    retrieval = CapturingRetrieval(
        [
            _citation(status="ACTIVE", source_id="doc_new"),
            _citation(status="DEPRECATED", source_id="doc_old"),
        ]
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(
        _request(selection=selection), RecordingSink()
    )

    assert outcome.outcome_type is ReplyType.ANSWER
    assert builder.calls == 1
    assert len(outcome.evidence) == 1
    assert outcome.evidence[0].source_id == "doc_old"


async def test_history_question_filters_mixed_status_to_deprecated() -> None:
    retrieval = CapturingRetrieval(
        [
            _citation(status="ACTIVE", source_id="doc_new"),
            _citation(status="DEPRECATED", source_id="doc_old"),
        ]
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(
        _request("user_gender 的历史废弃口径是什么？"), RecordingSink()
    )

    assert outcome.outcome_type is ReplyType.ANSWER
    assert len(outcome.evidence) == 1
    assert outcome.evidence[0].source_id == "doc_old"


async def test_history_question_does_not_auto_select_across_domains() -> None:
    retrieval = CapturingRetrieval(
        [
            _citation(domain="profile", status="ACTIVE", source_id="doc_new"),
            _citation(
                key="derived:realtime:user_gender",
                domain="realtime",
                resource="table_b",
                status="DEPRECATED",
                source_id="doc_old",
            ),
        ]
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(
        _request("user_gender 的历史口径是什么？"), RecordingSink()
    )

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "FEATURE_AMBIGUOUS"
    assert len(outcome.diagnostics["candidates"]) == 2
    assert builder.calls == 0


async def test_status_question_is_not_treated_as_historical_filter() -> None:
    retrieval = CapturingRetrieval(
        [
            _citation(status="ACTIVE", source_id="doc_new"),
            _citation(status="DEPRECATED", source_id="doc_old"),
        ]
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(
        _request("user_gender 现在是否已下线？"), RecordingSink()
    )

    # 状态询问不应被误当成“只查历史资料”；新旧状态冲突仍需用户确认。
    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "FEATURE_STATUS_CONFLICT"
    assert builder.calls == 0


async def test_only_deprecated_requires_history_intent() -> None:
    retrieval = CapturingRetrieval([_citation(status="DEPRECATED")])
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(_request(), RecordingSink())
    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "FEATURE_AMBIGUOUS"
    assert builder.calls == 0

    history_builder = CountingDraftBuilder()
    history_outcome = await _driver(retrieval, history_builder).run(
        _request("user_gender 的历史废弃口径是什么？"), RecordingSink()
    )
    assert history_outcome.outcome_type is ReplyType.ANSWER
    assert history_builder.calls == 1


async def test_valid_selection_uses_stable_identity_without_text_match() -> None:
    selection = FeatureSelection(
        feature_key="derived:profile:user_gender",
        resource_id="table_a",
        source_turn_id="turn_clarify",
        selection_ref="fsel_test",
    )
    retrieval = CapturingRetrieval([_citation(names=["stored_other_name"])])
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(
        _request("继续", selection=selection), RecordingSink()
    )

    assert outcome.outcome_type is ReplyType.ANSWER
    assert retrieval.calls[0]["feature_key"] == selection.feature_key
    assert retrieval.calls[0]["resource_ids"] == ["table_a"]
    assert builder.calls == 1


async def test_selection_with_null_resource_is_not_wildcard() -> None:
    selection = FeatureSelection(
        feature_key="derived:profile:user_gender",
        resource_id=None,
        source_turn_id="turn_clarify",
        selection_ref="fsel_test",
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(
        CapturingRetrieval([_citation(resource="table_a")]), builder
    ).run(_request(selection=selection), RecordingSink())

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "SELECTION_NOT_IN_SCOPE"
    assert builder.calls == 0


async def test_selection_without_status_does_not_mix_conflicting_evidence() -> None:
    selection = FeatureSelection(
        feature_key="derived:profile:user_gender",
        resource_id="table_a",
        source_turn_id="turn_clarify",
        selection_ref="fsel_test",
    )
    retrieval = CapturingRetrieval(
        [_citation(status="ACTIVE"), _citation(status="DEPRECATED", source_id="doc_old")]
    )
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(
        _request(selection=selection), RecordingSink()
    )

    # 兼容旧 token：无 status 时不把新旧证据混合成事实答案；要求重新选择。
    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "SELECTION_STATUS_REQUIRED"
    assert [item["status"] for item in outcome.diagnostics["candidates"]] == [
        "ACTIVE",
        "DEPRECATED",
    ]
    assert builder.calls == 0


async def test_selection_outside_scope_does_not_query_or_generate() -> None:
    selection = FeatureSelection(
        feature_key="derived:profile:user_gender",
        resource_id="table_b",
        source_turn_id="turn_clarify",
        selection_ref="fsel_test",
    )
    retrieval = CapturingRetrieval([_citation()])
    builder = CountingDraftBuilder()
    outcome = await _driver(retrieval, builder).run(
        _request(selection=selection, resources=["table_a"]), RecordingSink()
    )

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert outcome.diagnostics["reason_code"] == "SELECTION_NOT_IN_SCOPE"
    assert retrieval.calls == []
    assert builder.calls == 0


async def test_more_than_five_candidates_are_bounded() -> None:
    items = [_citation(resource=f"table_{index}") for index in range(8)]
    outcome = await _driver(
        CapturingRetrieval(items), CountingDraftBuilder()
    ).run(_request(), RecordingSink())

    assert outcome.outcome_type is ReplyType.CLARIFY
    assert len(outcome.diagnostics["candidates"]) == 5
    assert [item["candidate_id"] for item in outcome.diagnostics["candidates"]] == [
        f"f{index}" for index in range(1, 6)
    ]


def test_event_payload_allows_feature_candidate_count() -> None:
    from feature_assistant.services.run_event_service import validate_event_payload

    payload = {
        "check_name": "feature_resolution",
        "error_code": "FEATURE_AMBIGUOUS",
        "result": "DEGRADED",
        "attempt_no": 1,
        "repair_index": 0,
        "duration_ms": 0,
        "side": "ai_service",
        "candidate_count": 2,
    }
    assert validate_event_payload("VALIDATION_FINISHED", payload) is None

    # 缺失或 null 都放行（非消歧事件不带该字段）。
    without_count = {
        key: value for key, value in payload.items() if key != "candidate_count"
    }
    assert validate_event_payload("VALIDATION_FINISHED", without_count) is None
    assert (
        validate_event_payload("VALIDATION_FINISHED", {**payload, "candidate_count": None})
        is None
    )

    # 字段一旦存在就必须是非负整数，不能再被静默忽略。
    for invalid in (-1, "2", 1.5, True, []):
        error = validate_event_payload(
            "VALIDATION_FINISHED", {**payload, "candidate_count": invalid}
        )
        assert error == "candidate_count 必须是非负整数或 null", invalid
