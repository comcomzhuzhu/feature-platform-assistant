"""S2：SOP 手册供给、映射表与「注册/新增特征」直接返回手册。"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from ai_service.contracts.evidence import EvidenceKind, SourceType
from ai_service.contracts.outcome import OutcomeType
from ai_service.contracts.plan import DenyReason, PlanTemplate
from ai_service.contracts.request import PrincipalContext, Request
from ai_service.contracts.understanding import (
    Aspect,
    FeatureMention,
    SopScenario,
    TaskIntent,
    Understanding,
)
from ai_service.execution import ExecutionEngine
from ai_service.execution.generation import GenerationResult, SkipReason
from ai_service.execution.sop_source import (
    DEFAULT_SOP_PATH,
    LocalSopSource,
    load_sop_records,
)
from ai_service.policy import (
    SOP_HANDBOOK_SCENARIO_BY_SOP,
    SOP_QUERY_BY_SCENARIO,
    PolicyEngine,
    PolicySignals,
)
from ai_service.render import AnswerRenderer
from ai_service.tools.base import ToolStatus
from ai_service.utils import utcnow
from ai_service.verification import ClaimVerifier
from datasets.scripts import import_sop

FEISHU_URL = "https://my.feishu.cn/wiki/Xdl1wcIeQiPXYnksUI1c8BKZnzd"
DEFAULT_SOURCE_TYPES = (
    SourceType.FEISHU_DOC,
    SourceType.TICKET,
    SourceType.CODE,
    SourceType.SQL,
    SourceType.MANUAL,
    SourceType.SOP,
)


def _request(
    *,
    permission_codes: tuple[str, ...] = ("knowledge:read",),
    source_types: tuple[SourceType, ...] = DEFAULT_SOURCE_TYPES,
) -> Request:
    return Request(
        request_id="run_sop",
        trace_id="trace_sop",
        turn_id="turn_sop",
        run_id="run_sop",
        attempt_no=1,
        conversation_id="conv_sop",
        question="怎么注册特征？",
        principal=PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=list(permission_codes),
            allowed_source_types=list(source_types),
        ),
        deadline_at=utcnow() + timedelta(seconds=30),
        cancellation_ref="run:run_sop",
    )


def _understanding(
    scenario: SopScenario,
    *,
    aspects: tuple[Aspect, ...] = (),
    mentions: tuple[FeatureMention, ...] = (),
) -> Understanding:
    return Understanding(
        task_intent=TaskIntent.FEATURE_CONSULTATION,
        aspects=list(aspects),
        feature_mentions=list(mentions),
        sop_scenario=scenario,
        confidence=0.9,
    )


def _plan(understanding: Understanding, request: Request):
    return PolicyEngine().decide(
        understanding,
        request,
        signals=PolicySignals(
            catalog_available=False,
            retrieval_available=False,
        ),
    )


class _CountingCatalog:
    def __init__(self) -> None:
        self.calls = 0

    async def resolve(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("SOP 路径不得调用 catalog")


class _CountingRag:
    def __init__(self) -> None:
        self.calls = 0

    async def retrieve(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("SOP 路径不得调用外部 RAG")


def _skipped_generation() -> GenerationResult:
    return GenerationResult(
        draft=None,
        skipped=True,
        skip_reason=SkipReason.SOP_TEMPLATE,
        failure=None,
        attempts=0,
        repairs=0,
        latency_ms=0,
        prompt_tokens=None,
        completion_tokens=None,
        model="test",
    )


def test_sop_mapping_covers_all_understanding_scenarios() -> None:
    assert set(SOP_QUERY_BY_SCENARIO) == set(SopScenario)
    assert set(SOP_HANDBOOK_SCENARIO_BY_SOP) == set(SopScenario)
    assert (
        SOP_HANDBOOK_SCENARIO_BY_SOP[SopScenario.REGISTER_FEATURE]
        == "REGISTER_EXISTING"
    )
    assert (
        SOP_HANDBOOK_SCENARIO_BY_SOP[SopScenario.CHANGE_DEFINITION]
        == "SPEC_CHANGE"
    )
    assert (
        SOP_HANDBOOK_SCENARIO_BY_SOP[SopScenario.REQUEST_PERMISSION]
        == "ACCESS_APPLY"
    )
    assert SOP_HANDBOOK_SCENARIO_BY_SOP[SopScenario.ONCALL] is None
    assert SOP_HANDBOOK_SCENARIO_BY_SOP[SopScenario.OTHER] is None


def test_register_feature_policy_is_sop_without_catalog() -> None:
    request = _request()
    for aspects in ((), (Aspect.EXISTENCE,)):
        plan = _plan(
            _understanding(SopScenario.REGISTER_FEATURE, aspects=aspects),
            request,
        )
        assert plan.template is PlanTemplate.SOP
        assert [step.tool for step in plan.steps] == ["rag"]
        assert plan.steps[0].inputs.source_types == [SourceType.SOP]
        assert all(step.tool != "catalog" for step in plan.steps)


def test_sop_policy_does_not_clarify_on_multiple_mentions() -> None:
    plan = _plan(
        _understanding(
            SopScenario.REGISTER_FEATURE,
            mentions=(
                FeatureMention(text="user_gender"),
                FeatureMention(text="user_age"),
            ),
        ),
        _request(),
    )
    assert plan.template is PlanTemplate.SOP
    assert plan.clarification_question is None


def test_sop_policy_requires_sop_in_principal_source_types() -> None:
    denied = _plan(
        _understanding(SopScenario.REGISTER_FEATURE),
        _request(source_types=(SourceType.FEISHU_DOC,)),
    )
    assert denied.template is PlanTemplate.DECLINE
    assert denied.deny_reason is DenyReason.PERMISSION_DENIED

    allowed = _plan(
        _understanding(SopScenario.REGISTER_FEATURE),
        _request(source_types=(SourceType.SOP,)),
    )
    assert allowed.template is PlanTemplate.SOP


def test_sop_data_is_active_linked_and_not_fabricated() -> None:
    records = load_sop_records()
    assert set(records) == {
        "NO_FEATURE",
        "REGISTER_EXISTING",
        "SPEC_CHANGE",
        "ACCESS_APPLY",
    }
    for record in records.values():
        assert record.status == "ACTIVE"
        assert record.source_version == "sop-20261210"
        assert record.entry_url == FEISHU_URL
        assert record.trust == "trusted"
        assert "待确认" in record.owner_role
        assert record.steps
        assert record.required_fields


async def test_sop_execution_uses_local_handbook_and_zero_tool_calls() -> None:
    request = _request()
    plan = _plan(_understanding(SopScenario.REGISTER_FEATURE), request)
    catalog = _CountingCatalog()
    rag = _CountingRag()
    engine = ExecutionEngine(
        catalog=catalog,
        rag=rag,
        sop_source=LocalSopSource(),
    )

    execution = await engine.execute(plan, request)

    assert execution.status is ToolStatus.OK
    assert catalog.calls == 0
    assert rag.calls == 0
    sop = [
        item
        for item in execution.evidence
        if item.kind is EvidenceKind.SOP_RECORD
    ]
    assert len(sop) == 1
    assert sop[0].source_id == "sop:REGISTER_EXISTING"
    assert sop[0].source_version == "sop-20261210"
    assert f"入口链接：{FEISHU_URL}" in sop[0].snippet
    assert "必填项：" in sop[0].snippet
    assert "步骤：" in sop[0].snippet


async def test_sop_verify_and_render_include_summary_and_link() -> None:
    request = _request()
    plan = _plan(_understanding(SopScenario.REGISTER_FEATURE), request)
    execution = await ExecutionEngine(
        catalog=_CountingCatalog(),
        rag=_CountingRag(),
        sop_source=LocalSopSource(),
    ).execute(plan, request)

    outcome = ClaimVerifier().verify(execution, _skipped_generation(), request)
    assert outcome.outcome_type is OutcomeType.ANSWER
    rendered = AnswerRenderer().render(outcome, execution)

    assert "【流程说明】已有特征如何注册" in rendered.text
    assert "场景：REGISTER_EXISTING" in rendered.text
    assert "必填项：" in rendered.text
    assert "步骤：" in rendered.text
    assert f"飞书手册：{FEISHU_URL}" in rendered.text
    assert "负责人角色：待确认" in rendered.text
    assert rendered.citations[0].source_id == "sop:REGISTER_EXISTING"


async def test_unmapped_scenario_degrades_sop_not_found() -> None:
    request = _request()
    for scenario in (SopScenario.ONCALL, SopScenario.OTHER):
        plan = _plan(_understanding(scenario), request)
        assert plan.template is PlanTemplate.SOP
        execution = await ExecutionEngine(
            catalog=_CountingCatalog(),
            rag=_CountingRag(),
            sop_source=LocalSopSource(),
        ).execute(plan, request)
        assert execution.status is ToolStatus.EMPTY

        outcome = ClaimVerifier().verify(
            execution, _skipped_generation(), request
        )
        assert outcome.outcome_type is OutcomeType.DEGRADED
        assert outcome.diagnostics["error_code"] == "SOP_NOT_FOUND"
        rendered = AnswerRenderer().render(outcome, execution)
        assert "暂无流程记录" in rendered.text


async def test_link_comes_from_sop_data_not_model(tmp_path: Path) -> None:
    rows = [
        json.loads(line)
        for line in DEFAULT_SOP_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    custom_url = "https://example.com/sop-handbook-test"
    for row in rows:
        if row["scenario"] == "REGISTER_EXISTING":
            row["entry_url"] = custom_url
    path = tmp_path / "sop.jsonl"
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )

    request = _request()
    plan = _plan(_understanding(SopScenario.REGISTER_FEATURE), request)
    execution = await ExecutionEngine(
        catalog=_CountingCatalog(),
        rag=_CountingRag(),
        sop_source=LocalSopSource(path=path),
    ).execute(plan, request)
    outcome = ClaimVerifier().verify(execution, _skipped_generation(), request)
    rendered = AnswerRenderer().render(outcome, execution)

    assert f"飞书手册：{custom_url}" in rendered.text
    assert FEISHU_URL not in rendered.text


def test_import_sop_exports_one_chunk_per_scenario(tmp_path: Path) -> None:
    rows = import_sop.load_rows()
    chunks = import_sop.build_chunks(rows)
    assert len(chunks) == 4
    by_id = {chunk["source_id"]: chunk for chunk in chunks}
    assert set(by_id) == {
        "sop:NO_FEATURE",
        "sop:REGISTER_EXISTING",
        "sop:SPEC_CHANGE",
        "sop:ACCESS_APPLY",
    }
    for chunk in chunks:
        assert chunk["source_type"] == "SOP"
        assert chunk["doc_version"] == "sop-20261210"
        assert chunk["collection"] == "kb_sop_chunks_placeholder"
        assert "必填项：" in chunk["content"]
        assert "步骤：" in chunk["content"]
        assert FEISHU_URL in chunk["content"]

    output = tmp_path / "sop_chunks.jsonl"
    assert import_sop.main(["--output", str(output)]) == 0
    assert len(output.read_text(encoding="utf-8").splitlines()) == 4

    draft_rows = [dict(row) for row in rows]
    draft_rows[0]["status"] = "DRAFT"
    assert len(import_sop.build_chunks(draft_rows)) == 3
    assert len(
        import_sop.build_chunks(draft_rows, include_non_active=True)
    ) == 4


def test_session_default_allowed_sources_include_sop() -> None:
    from feature_assistant.common.settings import Settings

    assert "SOP" in Settings().agent_allowed_source_types
