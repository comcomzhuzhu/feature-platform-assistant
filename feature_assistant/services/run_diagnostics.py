"""Run/trace 只读诊断查询与组装。

本模块不修改 run 状态、不提交事务、不调用模型或 RAG。查询范围以入口
run/turn 为边界；历史 ``runs.trace_id`` 为空时使用 turn_id 兼容。
"""

from __future__ import annotations

import hashlib

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from feature_assistant.models.models import (
    AnswerClaim,
    Citation,
    ClaimCitation,
    Message,
    Run,
    RunEvent,
    Turn,
)
from feature_assistant.schemas.diagnostics import (
    DiagnosticAnswer,
    DiagnosticCitation,
    DiagnosticClaim,
    DiagnosticEvent,
    DiagnosticValidation,
    RunDiagnosticItem,
    RunDiagnosticsResponse,
    TurnDiagnostic,
)

MAX_RUNS = 100
MAX_EVENTS_PER_RUN = 1000
MAX_CLAIMS_PER_RUN = 100
_SELECTION_TOKEN_MASK = "***"


def _mask_selection_tokens(diagnostics: dict | None) -> dict:
    """复制 diagnostics 并掩码候选里的签名 token。

    ``selection_token`` 持久化在 ``Run.diagnostics`` 是为了让 Web/飞书在下一轮
    校验选择，但它是可用的短期凭证，不应通过只读诊断接口原样回显。这里只做
    展示层掩码，不改库内数据，也不影响既有验签（token 本身已强制 ``exp``）。
    """
    if not isinstance(diagnostics, dict):
        return {}
    masked = dict(diagnostics)
    candidates = masked.get("candidates")
    if not isinstance(candidates, list):
        return masked
    masked["candidates"] = [
        (
            {**item, "selection_token": _SELECTION_TOKEN_MASK}
            if isinstance(item, dict) and item.get("selection_token")
            else item
        )
        for item in candidates
    ]
    return masked


class DiagnosticNotFound(LookupError):
    """指定 run/trace 不存在或没有可诊断记录。"""


class RunDiagnosticsService:
    """从既有 ORM 表组装跨 attempt 的运行时间线。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_run(self, run_id: str) -> RunDiagnosticsResponse:
        run = await self._session.scalar(
            select(Run).options(lazyload(Run.citations)).where(Run.id == run_id)
        )
        if run is None:
            raise DiagnosticNotFound(run_id)
        trace_id = run.trace_id or run.turn_id
        return await self._build(
            run_filters=[or_(Run.trace_id == trace_id, Run.turn_id == trace_id)],
            trace_id=trace_id,
            query={"run_id": run_id, "trace_id": None},
        )

    async def get_by_trace(self, trace_id: str) -> RunDiagnosticsResponse:
        return await self._build(
            run_filters=[or_(Run.trace_id == trace_id, Run.turn_id == trace_id)],
            trace_id=trace_id,
            query={"run_id": None, "trace_id": trace_id},
        )

    async def _build(
        self, *, run_filters: list, trace_id: str, query: dict[str, str | None]
    ) -> RunDiagnosticsResponse:
        runs = list(
            (
                await self._session.scalars(
                    select(Run)
                    .options(lazyload(Run.citations))
                    .where(*run_filters)
                    .order_by(Run.turn_id, Run.attempt_no, Run.created_at)
                    .limit(MAX_RUNS + 1)
                )
            ).all()
        )
        if not runs:
            raise DiagnosticNotFound(trace_id)
        runs_truncated = len(runs) > MAX_RUNS
        runs = runs[:MAX_RUNS]
        turn_ids = list(dict.fromkeys(run.turn_id for run in runs))
        turns = list(
            (
                await self._session.scalars(
                    select(Turn)
                    .options(
                        lazyload(Turn.messages),
                        lazyload(Turn.input_messages),
                        lazyload(Turn.runs),
                    )
                    .where(Turn.id.in_(turn_ids))
                    .order_by(Turn.created_at)
                    .limit(MAX_RUNS)
                )
            ).all()
        )
        run_ids = [run.id for run in runs]
        events: list[RunEvent] = []
        claims: list[AnswerClaim] = []
        events_truncated_by_run: set[str] = set()
        claims_truncated_by_run: set[str] = set()
        # 逐 run 取 MAX+1，避免跨 run 全局 LIMIT 让某个 run 悄悄缺少尾部。
        for run_id in run_ids:
            run_events = list(
                (
                    await self._session.scalars(
                        select(RunEvent)
                        .where(RunEvent.run_id == run_id)
                        .order_by(RunEvent.client_seq)
                        .limit(MAX_EVENTS_PER_RUN + 1)
                    )
                ).all()
            )
            if len(run_events) > MAX_EVENTS_PER_RUN:
                events_truncated_by_run.add(run_id)
            events.extend(run_events[:MAX_EVENTS_PER_RUN])

            run_claims = list(
                (
                    await self._session.scalars(
                        select(AnswerClaim)
                        .where(AnswerClaim.run_id == run_id)
                        .order_by(AnswerClaim.position)
                        .limit(MAX_CLAIMS_PER_RUN + 1)
                    )
                ).all()
            )
            if len(run_claims) > MAX_CLAIMS_PER_RUN:
                claims_truncated_by_run.add(run_id)
            claims.extend(run_claims[:MAX_CLAIMS_PER_RUN])
        claim_ids = [claim.id for claim in claims]
        links = (
            list(
                (
                    await self._session.scalars(
                        select(ClaimCitation).where(
                            ClaimCitation.answer_claim_id.in_(claim_ids)
                        )
                    )
                ).all()
            )
            if claim_ids
            else []
        )
        citation_ids = list(dict.fromkeys(link.citation_id for link in links))
        citations = (
            list(
                (
                    await self._session.scalars(
                        select(Citation)
                        .where(Citation.id.in_(citation_ids))
                        .order_by(Citation.rank)
                    )
                ).all()
            )
            if citation_ids
            else []
        )
        message_ids = [run.answer_message_id for run in runs if run.answer_message_id]
        messages = (
            list(
                (
                    await self._session.scalars(
                        select(Message).where(Message.id.in_(message_ids))
                    )
                ).all()
            )
            if message_ids
            else []
        )

        events_by_run: dict[str, list[RunEvent]] = {}
        for event in events:
            events_by_run.setdefault(event.run_id, []).append(event)
        # seq 是 turn 级序号；单 attempt 视图仍需按自身 client_seq 排序，
        # 避免同一响应混合多个 attempt 时按全局 seq 造成误解。
        for run_events in events_by_run.values():
            run_events.sort(key=lambda item: item.client_seq)
        claims_by_run: dict[str, list[AnswerClaim]] = {}
        for claim in claims:
            claims_by_run.setdefault(claim.run_id, []).append(claim)
        links_by_claim: dict[str, list[ClaimCitation]] = {}
        for link in links:
            links_by_claim.setdefault(link.answer_claim_id, []).append(link)
        citation_by_id = {citation.id: citation for citation in citations}
        message_by_id = {message.id: message for message in messages}

        items = [
            self._run_item(
                run,
                events=events_by_run.get(run.id, []),
                claims=claims_by_run.get(run.id, []),
                links_by_claim=links_by_claim,
                citation_by_id=citation_by_id,
                message=message_by_id.get(run.answer_message_id)
                if run.answer_message_id
                else None,
                events_truncated=run.id in events_truncated_by_run,
                claims_truncated=run.id in claims_truncated_by_run,
            )
            for run in runs
        ]
        return RunDiagnosticsResponse(
            trace_id=trace_id,
            query=query,
            truncated=(
                runs_truncated
                or bool(events_truncated_by_run)
                or bool(claims_truncated_by_run)
            ),
            turns=[
                TurnDiagnostic(
                    turn_id=turn.id,
                    conversation_id=turn.conversation_id,
                    status=turn.status,
                    merged_question=turn.merged_question,
                    created_at=turn.created_at,
                )
                for turn in turns
            ],
            runs=items,
        )

    @staticmethod
    def _run_item(
        run: Run,
        *,
        events: list[RunEvent],
        claims: list[AnswerClaim],
        links_by_claim: dict[str, list[ClaimCitation]],
        citation_by_id: dict[str, Citation],
        message: Message | None,
        events_truncated: bool = False,
        claims_truncated: bool = False,
    ) -> RunDiagnosticItem:
        validations: list[DiagnosticValidation] = []
        digest: str | None = None
        observed_model: str | None = None
        input_tokens: list[int] = []
        output_tokens: list[int] = []
        for event in events:
            payload = event.payload if isinstance(event.payload, dict) else {}
            if event.event_type == "VALIDATION_FINISHED":
                try:
                    validations.append(
                        DiagnosticValidation(
                            event_id=event.event_id,
                            seq=event.seq,
                            check_name=str(payload.get("check_name") or ""),
                            error_code=str(payload.get("error_code") or ""),
                            result=str(payload.get("result") or ""),
                            attempt_no=int(payload.get("attempt_no") or run.attempt_no),
                            repair_index=int(payload.get("repair_index") or 0),
                            duration_ms=int(payload.get("duration_ms") or 0),
                            side=payload.get("side"),
                            claim_id=payload.get("claim_id"),
                            evidence_ids=[
                                str(item)
                                for item in payload.get("evidence_ids", [])
                                if isinstance(item, (str, int))
                            ]
                            if isinstance(payload.get("evidence_ids", []), list)
                            else [],
                        )
                    )
                except (TypeError, ValueError):
                    # 历史/异常 payload 不应让整个只读诊断端点 500；原始事件仍保留。
                    continue
            if event.event_type == "MODEL_CALL_FINISHED":
                observed_model = str(payload.get("model") or "") or observed_model
                for key, bucket in (
                    ("input_tokens", input_tokens),
                    ("output_tokens", output_tokens),
                ):
                    value = payload.get(key)
                    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                        bucket.append(value)
            if (
                event.event_type == "EXECUTION_FINISHED"
                and payload.get("outcome_digest")
            ):
                digest = str(payload["outcome_digest"])

        claim_items: list[DiagnosticClaim] = []
        for claim in claims[:MAX_CLAIMS_PER_RUN]:
            links = links_by_claim.get(claim.id, [])
            evidence = [
                _citation_detail(citation_by_id[link.citation_id])
                for link in links
                if link.citation_id in citation_by_id
            ]
            claim_items.append(
                DiagnosticClaim(
                    claim_id=claim.claim_id,
                    kind=claim.kind,
                    text=claim.text,
                    position=claim.position,
                    citation_ids=[item.citation_id for item in evidence],
                    evidence=evidence,
                )
            )

        answer = None
        if message is not None:
            answer = DiagnosticAnswer(
                message_id=message.id,
                text=message.content,
                created_at=message.created_at,
            )
            digest = digest or hashlib.sha256(message.content.encode("utf-8")).hexdigest()[:16]

        return RunDiagnosticItem(
            run_id=run.id,
            turn_id=run.turn_id,
            attempt_no=run.attempt_no,
            status=run.status,
            trace_id=run.trace_id or run.turn_id,
            outcome_type=run.outcome_type,
            last_error=run.last_error,
            diagnostics=_mask_selection_tokens(run.diagnostics),
            provider=run.provider,
            model=run.model or observed_model,
            prompt_tokens=run.prompt_tokens
            if run.prompt_tokens is not None
            else (sum(input_tokens) if input_tokens else None),
            completion_tokens=run.completion_tokens
            if run.completion_tokens is not None
            else (sum(output_tokens) if output_tokens else None),
            started_at=run.started_at,
            finished_at=run.finished_at,
            created_at=run.created_at,
            outcome_digest=digest,
            events_truncated=events_truncated,
            claims_truncated=claims_truncated,
            repair_count=len(
                {item.repair_index for item in validations if item.repair_index > 0}
            ),
            validations=validations,
            events=[
                DiagnosticEvent(
                    event_id=event.event_id,
                    client_seq=event.client_seq,
                    seq=event.seq,
                    event_type=event.event_type,
                    payload=event.payload if isinstance(event.payload, dict) else {},
                    created_at=event.created_at,
                )
                for event in events[:MAX_EVENTS_PER_RUN]
            ],
            claims=claim_items,
            answer=answer,
        )


def _citation_detail(citation: Citation) -> DiagnosticCitation:
    return DiagnosticCitation(
        citation_id=citation.id,
        rank=citation.rank,
        source_type=citation.source_type,
        source_id=citation.source_id,
        title=citation.title,
        doc_version=citation.doc_version,
        snippet_chars=len(citation.snippet or ""),
        snippet_sha256_16=(
            hashlib.sha256(citation.snippet.encode("utf-8")).hexdigest()[:16]
            if citation.snippet
            else None
        ),
        url=citation.url,
        evidence_kind=citation.evidence_kind,
        visibility=citation.visibility,
        trust=citation.trust,
        observed_at=citation.observed_at,
        tool_call_id=citation.tool_call_id,
    )
