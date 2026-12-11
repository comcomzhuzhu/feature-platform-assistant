"""S7：硬约束缺口与契约一致性。

覆盖：生成层拒绝引用标记/Markdown、renderer 兜底剥离、
``CONTRACT_VERSION`` 单一真源、``Evidence.title`` 双路径、
``sop_inconsistent`` 指标（仅告警不拦截）。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

import ai_service
from ai_service import contracts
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
from ai_service.contracts.request import PrincipalContext, Request
from ai_service.execution import ClaimGenerator, ExecutionResult, GenerationFailure
from ai_service.execution.sop_source import LocalSopSource
from ai_service.observability import metrics
from ai_service.render import AnswerRenderer, RenderedAnswer
from ai_service.tools import ToolStatus
from ai_service.tools.base import CoverageState

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- generation


def _claim(text: str, evidence_id: str = "ev_1") -> dict:
    return {
        "claim_id": "c1",
        "kind": "definition",
        "text": text,
        "evidence_ids": [evidence_id],
    }


def _draft_content(text: str) -> str:
    return json.dumps({"claims": [_claim(text)]}, ensure_ascii=False)


def _response(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def _evidence(evidence_id: str = "ev_1") -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=EvidenceKind.RAG_CHUNK,
        source_type=SourceType.FEISHU_DOC,
        source_id="doc_1",
        source_version="v1",
        visibility=Visibility.INTERNAL,
        trust=Trust.TRUSTED,
        observed_at=datetime(2026, 12, 10, 8, 0),
        snippet="用户性别的口径：user_gender 表示用户性别。",
    )


def _consultation_plan() -> ExecutionPlan:
    return ExecutionPlan(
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


def _execution(**overrides) -> ExecutionResult:
    payload = {
        "plan": _consultation_plan(),
        "status": ToolStatus.OK,
        "evidence": (_evidence(),),
        "coverage": CoverageState.COMPLETE,
    }
    payload.update(overrides)
    return ExecutionResult(**payload)


def _request() -> Request:
    return Request(
        request_id="req_s7",
        trace_id="trace_s7",
        turn_id="turn_s7",
        run_id="run_s7",
        attempt_no=1,
        conversation_id="conv_s7",
        question="user_gender 的定义是什么？",
        principal=PrincipalContext(
            principal_id="u1",
            principal_type="user",
            permission_codes=["knowledge:read"],
        ),
        deadline_at=datetime(2099, 1, 1, 0, 0),
        cancellation_ref="run:run_s7",
    )


def _generator(handler) -> tuple[ClaimGenerator, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    generator = ClaimGenerator(
        base_url="http://model.invalid/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=1.0,
        max_tokens=128,
        client=client,
    )
    return generator, client


@pytest.mark.parametrize(
    "text",
    [
        "事实[S9]。",
        "事实[S#]。",
        "## 标题",
        "- 条目",
        "[官网](example)",
        "```json",
    ],
)
async def test_generation_rejects_citation_markers_and_markdown(text: str) -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _response(_draft_content(text))
        return _response(_draft_content("正常事实。"))

    generator, client = _generator(handler)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.ok
    assert result.repairs == 1
    assert result.draft is not None
    assert result.draft.claims[0].text == "正常事实。"


async def test_generation_fake_citation_survives_repair_as_failure() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return _response(_draft_content("事实[S1]。"))

    generator, client = _generator(handler)
    try:
        result = await generator.generate(_execution(), _request())
    finally:
        await client.aclose()

    assert result.draft is None
    assert result.failure is GenerationFailure.FORBIDDEN_CONTENT
    assert result.error_code == "MODEL_INVALID_OUTPUT"


# ---------------------------------------------------------------- renderer


def _render_claims(claim_texts: list[str]) -> RenderedAnswer:
    evidence = [_evidence(f"ev_{index}") for index in range(1, len(claim_texts) + 1)]
    claims = [
        Claim(
            claim_id=f"c{index}",
            kind=ClaimKind.DEFINITION,
            text=text,
            evidence_ids=[f"ev_{index}"],
        )
        for index, text in enumerate(claim_texts, start=1)
    ]
    return AnswerRenderer().render(
        Outcome(
            outcome_type=OutcomeType.ANSWER,
            draft=AnswerDraft(claims=claims),
            evidence=evidence,
        ),
        _execution(evidence=tuple(evidence)),
    )


def test_renderer_strips_model_authored_citation_markers() -> None:
    rendered = _render_claims(["事实[S9]。"])

    assert "[S9]" not in rendered.text
    assert "事实。 [S1]" in rendered.text


@pytest.mark.parametrize("text", ["说明[注]内容", "区间 [0, 1] 表示取值"])
def test_renderer_preserves_non_citation_brackets(text: str) -> None:
    rendered = _render_claims([text])

    assert text in rendered.text
    assert "[S1]" in rendered.text


def test_renderer_strips_markdown_structure_from_claims() -> None:
    rendered = _render_claims(["## 标题\n- 条目\n[官网](example)"])

    assert "##" not in rendered.text
    assert "- 条目" not in rendered.text
    assert "](example)" not in rendered.text
    assert "标题" in rendered.text
    assert "条目" in rendered.text
    assert "官网" in rendered.text
    assert "[S1]" in rendered.text


# ---------------------------------------------------------------- contract version


def test_contract_version_has_single_definition() -> None:
    assert ai_service.CONTRACT_VERSION == contracts.CONTRACT_VERSION == "2026-12-10"

    definitions: list[str] = []
    for path in (ROOT / "ai_service").rglob("*.py"):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("CONTRACT_VERSION ="):
                definitions.append(path.relative_to(ROOT).as_posix())

    assert definitions == ["ai_service/contracts/common.py"]


# ---------------------------------------------------------------- evidence title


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


def test_sop_evidence_fills_title_from_handbook() -> None:
    result = LocalSopSource().resolve("注册特征SOP")

    assert result.status is ToolStatus.OK
    assert result.evidence[0].title == "已有特征如何注册"


def test_evidence_title_is_optional_and_bounded() -> None:
    assert _sop_evidence().title is None
    assert _sop_evidence(title="已有特征如何注册").title == "已有特征如何注册"

    with pytest.raises(ValidationError):
        _sop_evidence(title="x" * 256)


def test_non_sop_evidence_rejects_title() -> None:
    payload = _evidence().model_dump()
    payload["title"] = "标题"

    with pytest.raises(ValidationError):
        Evidence(**payload)


def _sop_execution(evidence: Evidence) -> ExecutionResult:
    plan = ExecutionPlan(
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
    return ExecutionResult(
        plan=plan,
        status=ToolStatus.OK,
        evidence=(evidence,),
        coverage=CoverageState.COMPLETE,
    )


def _render_sop(evidence: Evidence) -> RenderedAnswer:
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
    return AnswerRenderer().render(outcome, _sop_execution(evidence))


def test_renderer_prefers_structured_title_over_snippet() -> None:
    evidence = _sop_evidence(
        title="结构化标题",
        snippet="标题：旧标题\n步骤：\n1. 旧步骤",
        sop_scenario="REGISTER_EXISTING",
        steps=["新步骤"],
    )
    rendered = _render_sop(evidence)

    assert "【流程说明】结构化标题" in rendered.text
    assert "旧标题" not in rendered.text
    assert rendered.diagnostics["sop_inconsistent"] is True


def test_renderer_falls_back_to_snippet_title_when_title_missing() -> None:
    evidence = _sop_evidence(
        snippet="标题：旧标题\n步骤：\n1. 新步骤",
        sop_scenario="REGISTER_EXISTING",
        steps=["新步骤"],
    )
    rendered = _render_sop(evidence)

    assert "【流程说明】旧标题" in rendered.text
    assert rendered.diagnostics["sop_inconsistent"] is False


# ---------------------------------------------------------------- sop_inconsistent metric


def test_sop_inconsistent_increments_metric_without_blocking() -> None:
    metrics.reset()
    evidence = _sop_evidence(
        snippet="标题：注册流程\n步骤：\n1. 旧步骤",
        sop_scenario="REGISTER_EXISTING",
        steps=["新步骤"],
    )
    rendered = _render_sop(evidence)

    assert rendered.diagnostics["sop_inconsistent"] is True
    # 仅告警：结构化字段仍渲染，不拦截。
    assert "新步骤" in rendered.text
    assert "agent_sop_inconsistent_total 1" in metrics.render_prometheus()


def test_consistent_sop_does_not_increment_metric() -> None:
    metrics.reset()
    evidence = _sop_evidence(
        snippet="标题：注册流程\n步骤：\n1. 新步骤",
        sop_scenario="REGISTER_EXISTING",
        steps=["新步骤"],
    )
    rendered = _render_sop(evidence)

    assert rendered.diagnostics["sop_inconsistent"] is False
    assert "agent_sop_inconsistent" not in metrics.render_prometheus()
