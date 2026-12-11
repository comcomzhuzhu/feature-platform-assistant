"""S6：结构化 SOP 字段生产与渲染双路径。"""

from __future__ import annotations

from datetime import datetime

from ai_service.contracts.claim import AnswerDraft, Claim, ClaimKind
from ai_service.contracts.evidence import (
    Evidence,
    EvidenceKind,
    SourceType,
    Trust,
    Visibility,
)
from ai_service.contracts.outcome import Outcome, OutcomeType
from ai_service.contracts.plan import (
    ExecutionPlan,
    PlanTemplate,
    RagStep,
    RagStepInput,
    RiskTier,
)
from ai_service.execution import ExecutionResult
from ai_service.execution.sop_source import LocalSopSource, load_sop_records
from ai_service.render import AnswerRenderer
from ai_service.tools.base import CoverageState, ToolStatus

FEISHU_URL = "https://my.feishu.cn/wiki/Xdl1wcIeQiPXYnksUI1c8BKZnzd"
OLD_URL = "https://old.example.com/sop"


def _sop_plan() -> ExecutionPlan:
    return ExecutionPlan(
        template=PlanTemplate.SOP,
        steps=[
            RagStep(
                inputs=RagStepInput(
                    query="注册特征SOP",
                    source_types=[SourceType.SOP],
                )
            )
        ],
        risk_tier=RiskTier.MEDIUM,
    )


def _sop_evidence(**overrides) -> Evidence:
    payload = {
        "evidence_id": "ev_sop_1",
        "kind": EvidenceKind.SOP_RECORD,
        "source_type": SourceType.SOP,
        "source_id": "sop:REGISTER_EXISTING",
        "source_version": "sop-20261210",
        "visibility": Visibility.INTERNAL,
        "trust": Trust.TRUSTED,
        "observed_at": datetime(2026, 12, 10, 8, 0),
        "snippet": "标题：注册流程\n步骤：\n1. 打开注册入口",
    }
    payload.update(overrides)
    return Evidence(**payload)


def _render(evidence: Evidence):
    execution = ExecutionResult(
        plan=_sop_plan(),
        status=ToolStatus.OK,
        evidence=(evidence,),
        coverage=CoverageState.COMPLETE,
    )
    outcome = Outcome(
        outcome_type=OutcomeType.ANSWER,
        draft=AnswerDraft(
            claims=[
                Claim(
                    claim_id="c_sop",
                    kind=ClaimKind.USAGE,
                    text=evidence.snippet,
                    evidence_ids=[evidence.evidence_id],
                )
            ]
        ),
        evidence=[evidence],
    )
    return AnswerRenderer().render(outcome, execution)


def test_local_sop_evidence_populates_structured_fields() -> None:
    record = load_sop_records()["REGISTER_EXISTING"]
    result = LocalSopSource().resolve("注册特征SOP")
    assert result.status is ToolStatus.OK
    evidence = result.evidence[0]

    assert evidence.kind is EvidenceKind.SOP_RECORD
    assert evidence.sop_scenario == "REGISTER_EXISTING"
    assert evidence.owner_role == record.owner_role
    assert evidence.entry_url == record.entry_url == FEISHU_URL
    assert tuple(evidence.required_fields) == record.required_fields
    assert tuple(evidence.steps) == record.steps
    assert tuple(evidence.prerequisites) == record.prerequisites
    assert evidence.sop_status == "ACTIVE"
    assert evidence.sop_trust == "trusted"
    # snippet 保留，旧渲染与审计仍可用。
    assert "标题：已有特征如何注册" in evidence.snippet
    assert f"入口链接：{FEISHU_URL}" in evidence.snippet


def test_renderer_prefers_structured_fields_when_present() -> None:
    snippet = (
        "标题：注册流程\n"
        "场景：OLD\n"
        "必填项：\n"
        "- 旧必填\n"
        "步骤：\n"
        "1. 旧步骤\n"
        f"入口链接：{OLD_URL}"
    )
    evidence = _sop_evidence(
        snippet=snippet,
        sop_scenario="REGISTER_EXISTING",
        owner_role="待确认",
        entry_url=FEISHU_URL,
        required_fields=["新必填"],
        steps=["新步骤"],
        prerequisites=["前置条件A"],
        sop_status="ACTIVE",
        sop_trust="trusted",
    )
    rendered = _render(evidence)

    assert "场景：REGISTER_EXISTING" in rendered.text
    assert "新必填" in rendered.text
    assert "新步骤" in rendered.text
    assert "前置条件A" in rendered.text
    assert f"飞书手册：{FEISHU_URL}" in rendered.text
    assert "旧必填" not in rendered.text
    assert "旧步骤" not in rendered.text
    assert "old.example.com" not in rendered.text
    assert rendered.diagnostics["sop_source"] == "structured"
    assert rendered.diagnostics["sop_inconsistent"] is True
    assert rendered.diagnostics["step_count"] == 1


def test_renderer_falls_back_to_snippet_when_structured_missing() -> None:
    evidence = _sop_evidence(
        snippet=(
            "标题：旧格式流程\n"
            "场景：REGISTER_EXISTING\n"
            "必填项：\n"
            "- 特征名\n"
            "步骤：\n"
            "1. 打开入口\n"
            f"入口链接：{FEISHU_URL}"
        )
    )
    rendered = _render(evidence)

    assert "【流程说明】旧格式流程" in rendered.text
    assert "场景：REGISTER_EXISTING" in rendered.text
    assert "特征名" in rendered.text
    assert "打开入口" in rendered.text
    assert f"飞书手册：{FEISHU_URL}" in rendered.text
    assert rendered.diagnostics["sop_source"] == "snippet"
    assert rendered.diagnostics["sop_inconsistent"] is False


def test_renderer_structured_without_title_falls_back_to_source_id() -> None:
    evidence = _sop_evidence(
        snippet="纯文本旧格式，无固定标签",
        sop_scenario="REGISTER_EXISTING",
        steps=["新步骤"],
        entry_url=FEISHU_URL,
    )
    rendered = _render(evidence)

    assert "【流程说明】sop:REGISTER_EXISTING" in rendered.text
    assert "新步骤" in rendered.text
    assert f"飞书手册：{FEISHU_URL}" in rendered.text
    assert rendered.diagnostics["sop_source"] == "structured"


def test_structured_fields_remain_optional_for_existing_evidence() -> None:
    evidence = _sop_evidence()
    assert evidence.sop_scenario is None
    assert evidence.steps == []
    rendered = _render(evidence)
    assert "打开注册入口" in rendered.text
