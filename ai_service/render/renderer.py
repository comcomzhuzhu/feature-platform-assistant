"""渲染层（R5）：只把已验证 Outcome 渲染为用户可见文本与引用。

设计依据：``docs/agent-runtime-selection.md`` §8。

- ANSWER 只拼接已验证 claims；``[S#]`` 由本模块生成；
- 引用上限默认 5 条，超出按首次引用顺序截断并记录被截断数；
- DEGRADED / DECLINE / HANDOFF / CLARIFY / SMALLTALK 使用固定模板；
- 存在性模板包含查询对象、快照版本、结论范围与下一步；
- SOP 模板只使用 SOP 证据，无命中明确「暂无流程记录」，不拼接其他来源。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ai_service.contracts.evidence import Evidence, EvidenceKind
from ai_service.contracts.outcome import Outcome, OutcomeType
from ai_service.contracts.plan import DenyReason, PlanTemplate
from ai_service.execution.engine import ExecutionResult
from ai_service.observability import metrics
from ai_service.render.templates import (
    MAX_CITATIONS,
    SMALLTALK_TEXT,
    degraded_text,
    deny_text,
    handoff_text,
)
from ai_service.tools.base import ToolStatus


@dataclass(frozen=True)
class RenderedCitation:
    marker: str
    evidence_id: str
    source_type: str
    source_id: str
    source_version: str


@dataclass(frozen=True)
class RenderedAnswer:
    text: str
    outcome_type: OutcomeType
    citations: tuple[RenderedCitation, ...] = ()
    truncated_citations: int = 0
    dropped_claims: int = 0
    diagnostics: dict = field(default_factory=dict)


class AnswerRenderer:
    """确定性渲染器；不调用模型、不引入证据之外的事实。"""

    def __init__(self, max_citations: int = MAX_CITATIONS) -> None:
        if max_citations < 1:
            raise ValueError("max_citations 必须 >= 1")
        self._max_citations = max_citations

    def render(self, outcome: Outcome, execution: ExecutionResult) -> RenderedAnswer:
        template = execution.plan.template
        if outcome.outcome_type is OutcomeType.CLARIFY:
            return self._clarify(outcome, execution)
        if outcome.outcome_type is OutcomeType.DECLINE:
            return self._decline(outcome, execution)
        if outcome.outcome_type is OutcomeType.HANDOFF:
            return self._handoff(outcome, execution)
        if outcome.outcome_type is OutcomeType.DEGRADED:
            return self._degraded_with_catalog(outcome, execution)
        if template is PlanTemplate.SMALLTALK:
            return RenderedAnswer(
                text=SMALLTALK_TEXT,
                outcome_type=OutcomeType.ANSWER,
                diagnostics={"template": PlanTemplate.SMALLTALK.value},
            )
        if template is PlanTemplate.EXISTENCE:
            return self._existence(outcome, execution)
        if template is PlanTemplate.SOP:
            return self._sop(outcome)
        return self._claims(outcome, execution)

    def render_degraded(self, error_code: str | None) -> RenderedAnswer:
        """理解/预算/租约等没有计划时的固定降级文案。"""

        return RenderedAnswer(
            text=degraded_text(error_code),
            outcome_type=OutcomeType.DEGRADED,
            diagnostics={"error_code": error_code},
        )

    # ---------------------------------------------------------------- templates

    @staticmethod
    def _clarify(outcome: Outcome, execution: ExecutionResult) -> RenderedAnswer:
        question = outcome.diagnostics.get("clarification_question")
        if not isinstance(question, str) or not question.strip():
            planned = execution.plan.clarification_question
            question = planned.value if planned is not None else None
        text = question or "请补充更完整的特征名或问题描述。"
        candidates = outcome.diagnostics.get("candidate_features")
        if isinstance(candidates, list) and candidates:
            lines = [text, "", "可能相关的特征："]
            lines.extend(
                f"{index}. {item}"
                for index, item in enumerate(candidates[:5], start=1)
            )
            lines.append("请回复其中一个字段名继续。")
            text = "\n".join(lines)
        return RenderedAnswer(
            text=text,
            outcome_type=OutcomeType.CLARIFY,
            diagnostics={
                "template": PlanTemplate.CLARIFY.value,
                "candidate_count": len(candidates) if isinstance(candidates, list) else 0,
            },
        )

    @staticmethod
    def _decline(outcome: Outcome, execution: ExecutionResult) -> RenderedAnswer:
        raw = outcome.diagnostics.get("deny_reason")
        reason = None
        if isinstance(raw, str):
            try:
                reason = DenyReason(raw)
            except ValueError:
                reason = execution.plan.deny_reason
        else:
            reason = execution.plan.deny_reason
        return RenderedAnswer(
            text=deny_text(reason),
            outcome_type=OutcomeType.DECLINE,
            diagnostics={
                "template": PlanTemplate.DECLINE.value,
                "deny_reason": reason.value if reason else None,
            },
        )

    @staticmethod
    def _handoff(outcome: Outcome, execution: ExecutionResult) -> RenderedAnswer:
        reason = outcome.handoff_reason or execution.plan.handoff_reason
        return RenderedAnswer(
            text=handoff_text(reason),
            outcome_type=OutcomeType.HANDOFF,
            diagnostics={
                "template": PlanTemplate.HANDOFF.value,
                "handoff_reason": reason.value if reason else None,
            },
        )

    @staticmethod
    def _degraded(outcome: Outcome) -> RenderedAnswer:
        raw = outcome.diagnostics.get("error_code")
        error_code = raw if isinstance(raw, str) else None
        return RenderedAnswer(
            text=degraded_text(error_code),
            outcome_type=OutcomeType.DEGRADED,
            diagnostics={"error_code": error_code},
        )

    def _degraded_with_catalog(
        self,
        outcome: Outcome,
        execution: ExecutionResult,
    ) -> RenderedAnswer:
        """降级时仍输出目录核验段：目录命中是事实证据，不随 RAG 故障消失。

        只对 CONSULTATION 追加；EXISTENCE 的降级文案本身就是目录结论，不再重复。
        """

        rendered = self._degraded(outcome)
        if execution.plan.template is not PlanTemplate.CONSULTATION:
            return rendered
        citations: list[RenderedCitation] = []
        catalog_text, catalog_check = _catalog_check(execution, citations)
        if not catalog_text:
            return rendered
        return RenderedAnswer(
            text=f"{rendered.text}\n\n{catalog_text}",
            outcome_type=rendered.outcome_type,
            citations=tuple(citations),
            diagnostics={**rendered.diagnostics, "catalog_check": catalog_check},
        )

    # ---------------------------------------------------------------- answer

    def _existence(
        self,
        outcome: Outcome,
        execution: ExecutionResult,
    ) -> RenderedAnswer:
        feature_ref = _feature_ref(execution)
        not_found = bool(execution.not_found)
        evidence = list(outcome.evidence)
        citation = _first_citation(
            evidence,
            EvidenceKind.CATALOG_COVERAGE if not_found else EvidenceKind.CATALOG_RECORD,
        )
        snapshot = (
            execution.catalog_coverage.snapshot_version
            if execution.catalog_coverage is not None
            else None
        )
        if outcome.draft is not None and outcome.draft.claims:
            conclusion = outcome.draft.claims[0].text
        else:
            conclusion = (
                f"特征 {feature_ref} 不在权威特征目录的本次完整查询范围内。"
                if not_found
                else f"特征 {feature_ref} 在权威特征目录中存在。"
            )
        lines = [
            f"【存在性核验】{feature_ref}",
            f"结论：{conclusion}",
            f"查询对象：{feature_ref}",
            f"快照版本：{snapshot or '未提供'}",
            (
                "结论范围：仅代表本次权威目录查询的完整覆盖范围，不代表其他系统。"
                if not_found
                else "结论范围：仅限本次权威目录查询覆盖范围。"
            ),
            (
                "下一步：请确认字段名拼写，或转人工确认。"
                if not_found
                else "下一步：如需查看口径、来源或使用方式，请继续提问。"
            ),
        ]
        if not not_found:
            record = _first_evidence(evidence, EvidenceKind.CATALOG_RECORD)
            if record is not None:
                lines.insert(3, "目录记录：")
                lines.insert(4, record.snippet)
        if citation is not None:
            lines.append(f"依据：{citation.marker}")
        citations = (citation,) if citation is not None else ()
        return RenderedAnswer(
            text="\n".join(lines),
            outcome_type=OutcomeType.ANSWER,
            citations=citations,
            diagnostics={
                "template": PlanTemplate.EXISTENCE.value,
                "not_found": not_found,
                "snapshot_version": snapshot,
            },
        )

    def _sop(self, outcome: Outcome) -> RenderedAnswer:
        sop = [
            item for item in outcome.evidence if item.kind is EvidenceKind.SOP_RECORD
        ]
        if not sop:
            return RenderedAnswer(
                text=degraded_text("SOP_NOT_FOUND"),
                outcome_type=outcome.outcome_type,
                diagnostics={"template": PlanTemplate.SOP.value, "sop_found": False},
            )
        record = sop[0]
        citation = _make_citation("[S1]", record)
        snippet_sections = _parse_sop_sections(record.snippet)
        structured = _has_structured_sop(record)
        if structured:
            sections = _sop_sections_from_evidence(record)
            # 优先用结构化 title；缺失时回退 snippet 标题，再回退 source_id。
            title = record.title or next(
                (item for item in snippet_sections.get("标题", []) if item),
                "",
            )
            sections["标题"] = [title or record.source_id]
            url = _safe_sop_url(record.entry_url)
            body = _format_sop_sections(sections, url)
            step_count = len(record.steps)
            inconsistent = _sop_inconsistent(record, snippet_sections)
            if inconsistent:
                metrics.incr("agent_sop_inconsistent")
            source_kind = "structured"
        else:
            sections = snippet_sections
            if record.title:
                sections["标题"] = [record.title]
            url = _sop_entry_url(sections)
            if sections:
                body = _format_sop_sections(sections, url)
                step_count = len(
                    [item for item in sections.get("步骤", []) if item]
                )
            else:
                lines = [
                    line.strip()
                    for line in record.snippet.splitlines()
                    if line.strip()
                ]
                numbered = [
                    f"{index}. {line}"
                    for index, line in enumerate(lines[:30], start=1)
                ]
                if len(lines) > 30:
                    numbered.append("……")
                body = "【流程说明】\n" + "\n".join(numbered) if numbered else (
                    "【流程说明】\n" + record.snippet
                )
                step_count = min(len(lines), 30)
            inconsistent = False
            source_kind = "snippet"
        text = (
            f"{body}\n"
            "以上内容来自受控 SOP 记录，如需进一步确认请联系值班同学。\n"
            f"依据：{citation.marker}"
        )
        return RenderedAnswer(
            text=text,
            outcome_type=outcome.outcome_type,
            citations=(citation,),
            diagnostics={
                "template": PlanTemplate.SOP.value,
                "sop_found": True,
                "step_count": step_count,
                "handbook_url": url,
                "sop_source": source_kind,
                "sop_inconsistent": inconsistent,
            },
        )

    def _claims(self, outcome: Outcome, execution: ExecutionResult) -> RenderedAnswer:
        if outcome.draft is None:
            return RenderedAnswer(
                text=degraded_text("NO_EVIDENCE"),
                outcome_type=OutcomeType.DEGRADED,
                diagnostics={"error_code": "NO_EVIDENCE"},
            )
        evidence_map = {item.evidence_id: item for item in outcome.evidence}
        ordered_ids: list[str] = []
        for claim in outcome.draft.claims:
            for evidence_id in claim.evidence_ids:
                if evidence_id in evidence_map and evidence_id not in ordered_ids:
                    ordered_ids.append(evidence_id)
        retained = ordered_ids[: self._max_citations]
        truncated = max(0, len(ordered_ids) - len(retained))
        markers = {
            evidence_id: f"[S{index}]"
            for index, evidence_id in enumerate(retained, start=1)
        }

        lines: list[str] = []
        dropped_claims = 0
        for claim in outcome.draft.claims:
            claim_markers: list[str] = []
            for evidence_id in claim.evidence_ids:
                marker = markers.get(evidence_id)
                if marker is not None and marker not in claim_markers:
                    claim_markers.append(marker)
            if not claim_markers:
                dropped_claims += 1
                continue
            text = _strip_model_markup(claim.text)
            if not text:
                dropped_claims += 1
                continue
            lines.append(text + " " + "".join(claim_markers))

        if not lines:
            return RenderedAnswer(
                text=degraded_text("NO_EVIDENCE"),
                outcome_type=OutcomeType.DEGRADED,
                citations=(),
                truncated_citations=truncated,
                dropped_claims=dropped_claims,
                diagnostics={"error_code": "NO_EVIDENCE"},
            )

        citations = [
            _make_citation(markers[evidence_id], evidence_map[evidence_id])
            for evidence_id in retained
        ]
        catalog_text, catalog_check = _catalog_check(execution, citations)
        if catalog_text:
            lines.extend(["", catalog_text])

        return RenderedAnswer(
            text="\n".join(lines),
            outcome_type=OutcomeType.ANSWER,
            citations=tuple(citations),
            truncated_citations=truncated,
            dropped_claims=dropped_claims,
            diagnostics={
                "template": PlanTemplate.CONSULTATION.value,
                "citation_count": len(citations),
                "catalog_check": catalog_check,
            },
        )


_CITATION_MARKER_RE = re.compile(r"\[\s*S\s*(?:#|\d+)\s*\]", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^\s*```.*$", re.MULTILINE)
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE)
_BULLET_RE = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
_LINK_RE = re.compile(r"\[([^\]\n]+)\]\([^)\n]+\)")
_SPACES_RE = re.compile(r"[ \t]{2,}")


def _strip_model_markup(text: str) -> str:
    """兜底剥离模型自造引用标记与结构性 Markdown。

    「引用标记只由 renderer 生成」必须在最终文本上成立：即使生成层被绕过，
    这里也要去掉 ``[S9]`` / ``[S#]`` 与标题、列表、链接、代码围栏；
    不匹配 ``[注]`` 等正常方括号文本。
    """

    cleaned = _CODE_FENCE_RE.sub("", text)
    cleaned = _HEADING_RE.sub("", cleaned)
    cleaned = _BULLET_RE.sub("", cleaned)
    cleaned = _LINK_RE.sub(r"\1", cleaned)
    cleaned = _CITATION_MARKER_RE.sub("", cleaned)
    cleaned = _SPACES_RE.sub(" ", cleaned)
    return "\n".join(line.strip() for line in cleaned.splitlines()).strip()


_CATALOG_UNVERIFIABLE_REASONS: dict[ToolStatus, str] = {
    ToolStatus.NOT_CONFIGURED: "目录未配置",
    ToolStatus.TIMEOUT: "目录查询超时",
    ToolStatus.DENIED: "目录范围未授权",
    ToolStatus.FAILED: "目录覆盖不完整或查询失败",
    ToolStatus.EMPTY: "目录未返回可核验结果",
    ToolStatus.INVALID_INPUT: "目录查询参数不合法",
    ToolStatus.RESPONSE_TOO_LARGE: "目录响应过大",
}


def _catalog_check(
    execution: ExecutionResult,
    citations: list[RenderedCitation],
) -> tuple[str | None, str]:
    """把目录工具结果渲染为确定性「目录核验」段；不阻断 RAG 回答。"""

    result = execution.catalog_result
    if result is None:
        return None, "not_applicable"
    snapshot = (
        result.catalog_coverage.snapshot_version
        if result.catalog_coverage is not None
        else None
    )
    suffix = f"（快照 {snapshot}）" if snapshot else "（快照未提供）"
    if result.status is ToolStatus.OK:
        text = f"【目录核验】权威目录命中{suffix}"
        kind = "hit"
    elif result.status is ToolStatus.EMPTY and result.not_found:
        text = f"【目录核验】本次完整查询范围内未收录{suffix}"
        kind = "not_found"
    else:
        reason = _CATALOG_UNVERIFIABLE_REASONS.get(result.status, "目录查询失败")
        text = f"【目录核验】无法核验（{reason}）"
        kind = "unverifiable"

    evidence = next(
        (item for item in result.evidence if item.kind is EvidenceKind.CATALOG_RECORD),
        None,
    ) or next(
        (
            item
            for item in result.evidence
            if item.kind is EvidenceKind.CATALOG_COVERAGE
        ),
        None,
    )
    if evidence is not None:
        existing = next(
            (item for item in citations if item.evidence_id == evidence.evidence_id),
            None,
        )
        if existing is not None:
            marker = existing.marker
        else:
            marker = f"[S{len(citations) + 1}]"
            citations.append(_make_citation(marker, evidence))
        text = f"{text} {marker}"
    return text, kind


_SOP_LABELS = (
    "标题",
    "场景",
    "前置条件",
    "必填项",
    "步骤",
    "入口链接",
    "负责人角色",
    "备注",
)


def _parse_sop_sections(snippet: str) -> dict[str, list[str]]:
    """解析执行层生成的 SOP 证据；只识别固定标签，不推断新事实。"""

    sections: dict[str, list[str]] = {}
    current: str | None = None
    for raw in snippet.splitlines():
        line = raw.strip()
        if not line:
            continue
        matched: str | None = None
        value = ""
        for label in _SOP_LABELS:
            prefix = f"{label}："
            if line.startswith(prefix):
                matched = label
                value = line[len(prefix) :].strip()
                break
        if matched is not None:
            current = matched
            sections.setdefault(matched, []).append(value)
        elif current is not None:
            sections[current].append(line)
    return sections


def _has_structured_sop(evidence: Evidence) -> bool:
    """是否携带 S3 结构化 SOP 字段；全空时回退 snippet 解析。"""

    return bool(
        evidence.sop_scenario
        or evidence.owner_role
        or evidence.entry_url
        or evidence.required_fields
        or evidence.steps
        or evidence.prerequisites
        or evidence.sop_status
        or evidence.sop_trust
    )


def _sop_sections_from_evidence(evidence: Evidence) -> dict[str, list[str]]:
    """把结构化字段转成渲染所需的固定标签；不引入字段之外的事实。"""

    sections: dict[str, list[str]] = {}
    if evidence.sop_scenario:
        sections["场景"] = [evidence.sop_scenario]
    if evidence.prerequisites:
        sections["前置条件"] = [
            f"- {item}" for item in evidence.prerequisites
        ]
    if evidence.required_fields:
        sections["必填项"] = [
            f"- {item}" for item in evidence.required_fields
        ]
    if evidence.steps:
        sections["步骤"] = [
            f"{index}. {item}"
            for index, item in enumerate(evidence.steps, start=1)
        ]
    if evidence.entry_url:
        sections["入口链接"] = [evidence.entry_url]
    if evidence.owner_role:
        sections["负责人角色"] = [evidence.owner_role]
    return sections


def _safe_sop_url(value: str | None) -> str | None:
    if value and value.startswith(("http://", "https://")):
        return value
    return None


def _normalize_sop_item(value: str) -> str:
    text = value.strip()
    if text.startswith("- "):
        return text[2:].strip()
    head, separator, tail = text.partition(". ")
    if separator and head.isdigit():
        return tail.strip()
    return text


def _sop_inconsistent(
    evidence: Evidence,
    snippet_sections: dict[str, list[str]],
) -> bool:
    """结构化字段与 snippet 同时存在且不一致时返回 True；结构化字段优先。"""

    comparisons: list[bool] = []
    for label, values in (
        ("前置条件", list(evidence.prerequisites)),
        ("必填项", list(evidence.required_fields)),
        ("步骤", list(evidence.steps)),
    ):
        snippet_values = snippet_sections.get(label, [])
        if values and snippet_values:
            comparisons.append(
                values
                == [
                    _normalize_sop_item(item)
                    for item in snippet_values
                    if item
                ]
            )
    snippet_url = _sop_entry_url(snippet_sections)
    if evidence.entry_url and snippet_url:
        comparisons.append(evidence.entry_url == snippet_url)
    snippet_title = next(
        (item for item in snippet_sections.get("标题", []) if item), ""
    )
    if evidence.title and snippet_title:
        comparisons.append(evidence.title == snippet_title)
    return any(not matched for matched in comparisons)


def _sop_entry_url(sections: dict[str, list[str]]) -> str | None:
    """链接只来自 SOP 证据；非 http(s) 一律不展示。"""

    values = [item for item in sections.get("入口链接", []) if item]
    if not values:
        return None
    url = values[0]
    return url if url.startswith(("http://", "https://")) else None


def _format_sop_sections(
    sections: dict[str, list[str]],
    url: str | None,
) -> str:
    title = next((item for item in sections.get("标题", []) if item), "")
    lines = [f"【流程说明】{title}".rstrip()]
    scenario = next((item for item in sections.get("场景", []) if item), "")
    if scenario:
        lines.append(f"场景：{scenario}")
    for label in ("前置条件", "必填项", "步骤"):
        values = [item for item in sections.get(label, []) if item]
        if values:
            lines.append(f"{label}：")
            lines.extend(values)
    lines.append(f"飞书手册：{url}" if url else "飞书手册：暂无入口链接")
    owner = next((item for item in sections.get("负责人角色", []) if item), "")
    if owner:
        lines.append(f"负责人角色：{owner}")
    return "\n".join(lines)


def _feature_ref(execution: ExecutionResult) -> str:
    for step in execution.plan.steps:
        if step.tool == "catalog":
            return step.inputs.feature_ref
    return "该特征"


def _first_evidence(
    evidence: list[Evidence],
    kind: EvidenceKind,
) -> Evidence | None:
    for item in evidence:
        if item.kind is kind:
            return item
    return None


def _first_citation(
    evidence: list[Evidence],
    kind: EvidenceKind,
) -> RenderedCitation | None:
    item = _first_evidence(evidence, kind)
    if item is None:
        return None
    return _make_citation("[S1]", item)


def _make_citation(marker: str, evidence: Evidence) -> RenderedCitation:
    return RenderedCitation(
        marker=marker,
        evidence_id=evidence.evidence_id,
        source_type=evidence.source_type.value,
        source_id=evidence.source_id,
        source_version=evidence.source_version,
    )
