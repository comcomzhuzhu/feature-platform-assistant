"""AnswerClaim × Evidence 兼容矩阵校验与确定性答案渲染。

本模块只做纯数据校验与确定性渲染，无 IO、无 ORM、无 Driver 依赖；
AI-Service 执行侧与 Session 结算侧共同依赖它，避免两套规则漂移。

模型只输出结构化 claims 与 evidence id；服务端：
- 校验证据类型、权限与版本字段；
- 拒绝零引用事实回答、伪造 evidence id 与不兼容矩阵；
- 用确定性 renderer 生成用户可见文案和 citation 标记。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from ai_service.contracts.agent import (
    FACTUAL_REPLY_TYPES,
    AgentOutcome,
    AnswerClaim,
    ClaimKind,
    Evidence,
    EvidenceKind,
    ReplyType,
)

# 除 existence / user_requirement 外，事实类 claim 允许的证据类型。
_FACT_EVIDENCE_KINDS = {
    EvidenceKind.RAG_CHUNK,
    EvidenceKind.CATALOG_RECORD,
    EvidenceKind.HTTP_RECORD,
}

DEGRADED_TEXT = (
    "当前资料未能核实这个问题。请补充特征名、所属业务域或相关文档链接，"
    "我再帮你查证；也可以转人工进一步确认。"
)
DECLINE_TEXT = "抱歉，这个问题超出当前能力范围，暂时无法处理。"
HANDOFF_TEXT = "这个问题需要人工进一步确认，建议转人工跟进。我会把上下文一并带上。"

# 只允许服务端预定义的固定收尾文案；模型生成的 closing 一律忽略。
_SERVER_CLOSINGS = frozenset(
    {"你好！我是特征平台助手，可以回答特征口径、接入用法与平台文档相关问题。"}
)

_CITATION_MARKER = re.compile(r"\[S\d+\]", re.IGNORECASE)
_URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)


def _sanitize_text(text: str) -> str:
    """移除模型自带引用标记与 URL；引用标记只能由 renderer 生成。"""
    return _CITATION_MARKER.sub("", _URL_PATTERN.sub("", text)).strip()


def _server_closing(value: str | None) -> str | None:
    if value and value in _SERVER_CLOSINGS:
        return value
    return None


class ClaimVerificationError(ValueError):
    """证据/claim 校验失败；稳定错误码用于诊断与降级。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        claim_id: str | None = None,
        evidence_ids: Sequence[str] | None = None,
    ) -> None:
        # 异常消息会进入 ExecutionFailure(last_error) 和日志，不能携带超长伪造 ID。
        super().__init__(message[:500])
        self.code = code
        self.claim_id = claim_id
        self.evidence_ids = tuple(evidence_ids or ())


@dataclass(frozen=True)
class RenderedAnswer:
    text: str
    cited_evidence: tuple[Evidence, ...] = ()
    claim_evidence: dict[str, tuple[str, ...]] = field(default_factory=dict)


def verify_outcome(outcome: AgentOutcome) -> None:
    """按契约校验 AgentOutcome；失败抛 ClaimVerificationError。"""
    if outcome.outcome_type in (ReplyType.FEATURE_GAP, ReplyType.FEATURE_CHANGE):
        raise ClaimVerificationError(
            "MVP_REPLY_TYPE_DISABLED", "MVP 不输出 FEATURE_GAP / FEATURE_CHANGE"
        )
    if outcome.outcome_type == ReplyType.CLARIFY:
        question = outcome.diagnostics.get(
            "clarification_question"
        ) or outcome.intent.clarification_question
        if not question:
            raise ClaimVerificationError(
                "CLARIFY_WITHOUT_QUESTION", "CLARIFY 必须提供一个最关键问题"
            )
        return
    if outcome.outcome_type not in FACTUAL_REPLY_TYPES:
        return
    if outcome.draft is None:
        raise ClaimVerificationError("MISSING_DRAFT", "事实型结果必须提供 AnswerDraft")

    evidence_by_id: dict[str, Evidence] = {}
    for evidence in outcome.evidence:
        if evidence.evidence_id in evidence_by_id:
            raise ClaimVerificationError(
                "DUPLICATE_EVIDENCE_ID", f"evidence_id 重复：{evidence.evidence_id}"
            )
        evidence_by_id[evidence.evidence_id] = evidence

    claim_ids: set[str] = set()
    for claim in outcome.draft.claims:
        if claim.claim_id in claim_ids:
            raise ClaimVerificationError(
                "DUPLICATE_CLAIM_ID", f"claim_id 重复：{claim.claim_id}"
            )
        claim_ids.add(claim.claim_id)
        _verify_claim(claim, evidence_by_id, outcome)


def _verify_claim(
    claim: AnswerClaim,
    evidence_by_id: dict[str, Evidence],
    outcome: AgentOutcome,
) -> None:
    try:
        _verify_claim_details(claim, evidence_by_id, outcome)
    except ClaimVerificationError as exc:
        if exc.claim_id is None:
            exc.claim_id = claim.claim_id
        if not exc.evidence_ids:
            exc.evidence_ids = tuple(claim.evidence_ids)
        raise


def _verify_claim_details(
    claim: AnswerClaim,
    evidence_by_id: dict[str, Evidence],
    outcome: AgentOutcome,
) -> None:
    resolved: list[Evidence] = []
    for evidence_id in claim.evidence_ids:
        evidence = evidence_by_id.get(evidence_id)
        if evidence is None:
            raise ClaimVerificationError(
                "EVIDENCE_NOT_FOUND", f"claim {claim.claim_id} 引用了不存在的证据 {evidence_id}"
            )
        resolved.append(evidence)

    if claim.kind is ClaimKind.USER_REQUIREMENT:
        if any(item.kind is not EvidenceKind.USER_INPUT for item in resolved):
            raise ClaimVerificationError(
                "USER_REQUIREMENT_REQUIRES_USER_INPUT",
                "USER_REQUIREMENT 只能绑定 USER_INPUT",
            )
        return

    if claim.kind is ClaimKind.EXISTENCE and not any(
        item.kind is EvidenceKind.CATALOG_RECORD for item in resolved
    ):
        raise ClaimVerificationError(
            "EXISTENCE_REQUIRES_CATALOG_RECORD",
            "存在性 claim 只能由权威目录记录支撑，不能使用 RAG 或用户输入推断",
        )

    if claim.kind is ClaimKind.VERSION:
        _verify_version_claim(claim.text, resolved)

    for evidence in resolved:
        if evidence.kind is EvidenceKind.USER_INPUT:
            raise ClaimVerificationError(
                "USER_INPUT_CANNOT_PROVE_FACT",
                "USER_INPUT 不能作为外部事实证据",
            )
        # 目录记录的业务版本可能为空；适配器用 coverage.snapshot_version 补齐。
        if not evidence.source_version:
            raise ClaimVerificationError(
                "EVIDENCE_VERSION_MISSING",
                "正式引用必须提供稳定 source_version，禁止用 UNVERSIONED 填充",
            )
        if evidence.visibility == "RESTRICTED":
            raise ClaimVerificationError(
                "EVIDENCE_RESTRICTED", "受限可见证据不能进入最终回答"
            )
        if evidence.kind is EvidenceKind.HTTP_RECORD and evidence.trust != "authoritative":
            raise ClaimVerificationError(
                "HTTP_RECORD_NOT_AUTHORITATIVE",
                "HTTP_RECORD 未登记权威来源，不能支撑事实 claim",
            )
        if evidence.kind is EvidenceKind.RAG_CHUNK and evidence.trust == "unverified":
            raise ClaimVerificationError(
                "RAG_CHUNK_UNVERIFIED", "未验证的 RAG chunk 不能作为正式引用"
            )
        if evidence.kind not in _FACT_EVIDENCE_KINDS:
            raise ClaimVerificationError(
                "EVIDENCE_KIND_INCOMPATIBLE",
                f"{evidence.kind} 不能支撑 {claim.kind}",
            )


def _verify_version_claim(text: str, evidence_items: Sequence[Evidence]) -> None:
    """版本号只能来自所绑定证据；多版本时必须逐一明确列出。

    仅做子串包含判断无法识别“当前版本为 v9（来源 v1）”这类编造，
    因此由服务端剥离固定版本前缀后，要求正文只含证据版本及连接词。
    """
    normalized = re.sub(r"\s+", "", text)
    versions = sorted(
        {str(item.source_version).strip() for item in evidence_items if item.source_version},
        key=len,
        reverse=True,
    )
    if not versions:
        raise ClaimVerificationError("VERSION_EVIDENCE_MISSING", "VERSION claim 缺少来源版本")
    remainder = normalized
    for version in versions:
        remainder = remainder.replace(re.sub(r"\s+", "", version), "")
    for prefix in (
        "资料版本为", "证据版本为", "来源版本为", "当前资料版本",
        "资料版本", "证据版本", "来源版本", "版本为", "版本",
        "：", ":", "，", ",", "。", "；", ";", "、", "和", "与", "及",
    ):
        remainder = remainder.replace(prefix, "")
    if remainder:
        raise ClaimVerificationError(
            "VERSION_TEXT_MISMATCH",
            "VERSION claim 只能陈述所绑定证据的 source_version，不得补充其他版本或当前状态",
        )


def render_outcome(outcome: AgentOutcome) -> RenderedAnswer:
    """确定性渲染回答；只持久化最终答案实际引用的证据。

    DEGRADED/DECLINE/HANDOFF 使用服务端固定模板，忽略模型提供的自由文案。
    """
    if outcome.outcome_type in FACTUAL_REPLY_TYPES:
        return _render_factual(outcome)

    if outcome.outcome_type is ReplyType.CLARIFY:
        question = outcome.diagnostics.get(
            "clarification_question"
        ) or outcome.intent.clarification_question
        text = _sanitize_text(str(question))
        return RenderedAnswer(text=text or "请补充更具体的信息。")
    if outcome.outcome_type is ReplyType.DEGRADED:
        if outcome.diagnostics.get("reason_code") == "CATALOG_NOT_FOUND":
            # 合法否定使用固定提醒，不拼接开发引导。
            return RenderedAnswer(
                text=str(outcome.diagnostics.get("message") or "特征平台未查询到相似特征。")
            )
        return RenderedAnswer(text=DEGRADED_TEXT)
    if outcome.outcome_type is ReplyType.DECLINE:
        return RenderedAnswer(text=DECLINE_TEXT)
    if outcome.outcome_type is ReplyType.HANDOFF:
        return RenderedAnswer(text=HANDOFF_TEXT)
    raise ClaimVerificationError("UNKNOWN_REPLY_TYPE", f"未知 outcome_type：{outcome.outcome_type}")


def _render_factual(outcome: AgentOutcome) -> RenderedAnswer:
    assert outcome.draft is not None  # verify_outcome 已保证
    evidence_by_id = {item.evidence_id: item for item in outcome.evidence}
    order: list[str] = []
    claim_evidence: dict[str, tuple[str, ...]] = {}
    for claim in outcome.draft.claims:
        claim_evidence[claim.claim_id] = tuple(claim.evidence_ids)
        for evidence_id in claim.evidence_ids:
            if evidence_id not in order:
                order.append(evidence_id)

    rank = {evidence_id: index + 1 for index, evidence_id in enumerate(order)}
    lines: list[str] = []
    for claim in outcome.draft.claims:
        text = _sanitize_text(claim.text)
        if not text:
            continue
        markers = "".join(
            f"[S{rank[evidence_id]}]"
            for evidence_id in dict.fromkeys(claim.evidence_ids)
        )
        lines.append(f"{text}{(' ' + markers) if markers else ''}")
    closing = _server_closing(outcome.draft.closing)
    if closing:
        lines.append(closing)
    return RenderedAnswer(
        text="\n".join(line for line in lines if line.strip()),
        cited_evidence=tuple(evidence_by_id[evidence_id] for evidence_id in order),
        claim_evidence=claim_evidence,
    )
