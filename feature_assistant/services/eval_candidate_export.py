"""失败轨迹评测候选的只读、脱敏 JSONL 导出。

本模块只读取既有 ORM 表，不提交业务写入、不调用模型或检索服务。所有事件与
诊断 payload 均按白名单提取；问题、回答和错误文本在输出前统一脱敏。标签只是
基于规则的排查建议，样本仍必须由人工复核。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Text, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from feature_assistant.common.settings import Settings, get_settings
from feature_assistant.models.models import (
    AnswerClaim,
    Citation,
    Conversation,
    Message,
    Run,
    RunEvent,
    Turn,
)

SCHEMA_VERSION = 1
PENDING_REVIEW = "PENDING"
OUTCOME_TYPES = frozenset({"DEGRADED", "CLARIFY", "HANDOFF"})
SUGGESTED_REASONS = (
    "FEATURE_REF_ERROR",
    "RECALL_EMPTY_OR_WRONG",
    "VERSION_ERROR",
    "EVIDENCE_UNSUPPORTED",
    "AMBIGUITY_CLARIFY",
    "HANDOFF",
    "USER_DOWN",
    "OTHER",
)

_MAX_QUESTION_CHARS = 4000
_MAX_ANSWER_CHARS = 8000
_MAX_ERROR_CHARS = 1000
_MAX_TEXT_CHARS = 500
_MAX_EVENTS = 20
_MAX_RAG_CALLS = 10
_MAX_CLAIMS = 50
_MAX_CITATIONS = 100
_MAX_CODE_VALUES = 50
_MAX_PAYLOAD_NODES = 120

_CODE_REASONS: dict[str, frozenset[str]] = {
    "EVIDENCE_NOT_FOUND": frozenset({"EVIDENCE_UNSUPPORTED"}),
    "NO_EVIDENCE": frozenset({"RECALL_EMPTY_OR_WRONG"}),
    "VERSION_TEXT_MISMATCH": frozenset({"VERSION_ERROR"}),
    "FEATURE_AMBIGUOUS": frozenset({"AMBIGUITY_CLARIFY"}),
    "FEATURE_REF_ERROR": frozenset({"FEATURE_REF_ERROR"}),
    "FEATURE_REF_INVALID": frozenset({"FEATURE_REF_ERROR"}),
    "FEATURE_REF_NOT_FOUND": frozenset({"FEATURE_REF_ERROR"}),
    "FEATURE_SELECTION_INVALID": frozenset({"FEATURE_REF_ERROR"}),
    "FEATURE_SELECTION_EXPIRED": frozenset({"FEATURE_REF_ERROR"}),
    "SELECTION_TOKEN_INVALID": frozenset({"FEATURE_REF_ERROR"}),
    "SELECTION_TOKEN_EXPIRED": frozenset({"FEATURE_REF_ERROR"}),
    "MULTIPLE_FEATURE_CANDIDATES": frozenset({"AMBIGUITY_CLARIFY"}),
    "FEATURE_STATUS_CONFLICT": frozenset({"AMBIGUITY_CLARIFY"}),
    "RAG_EMPTY": frozenset({"RECALL_EMPTY_OR_WRONG"}),
    "RETRIEVAL_EMPTY": frozenset({"RECALL_EMPTY_OR_WRONG"}),
    "SEARCH_EMPTY": frozenset({"RECALL_EMPTY_OR_WRONG"}),
}

_KNOWN_CODES = frozenset(_CODE_REASONS) | {
    "VERSION_EVIDENCE_MISSING",
    "EVIDENCE_VERSION_MISSING",
    "EVIDENCE_RESTRICTED",
    "EVIDENCE_KIND_INCOMPATIBLE",
    "USER_INPUT_CANNOT_PROVE_FACT",
    "RAG_CHUNK_UNVERIFIED",
    "HTTP_RECORD_NOT_AUTHORITATIVE",
    "EXISTENCE_NOT_SUPPORTED",
    "USER_REQUIREMENT_REQUIRES_USER_INPUT",
}

_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,63}\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?86[\s-]?)?1[3-9]\d(?:[\s-]?\d){8}(?!\d)"
)
_FEISHU_ID_RE = re.compile(r"\b(?:ou|on|om|oc)_[A-Za-z0-9_-]{4,}\b")
_CHAT_ID_RE = re.compile(r"\b(?:chat|group)_[A-Za-z0-9_-]{4,}\b", re.IGNORECASE)
_INTERNAL_ID_RE = re.compile(
    r"\b(?:conv|turn|run|msg|message|evt|event|ev|cite|claim|tm|cc|tc|houtbox)_"
    r"[A-Za-z0-9_-]{6,}\b",
    re.IGNORECASE,
)
_URL_USERINFO_RE = re.compile(
    r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+(?::[^/\s@]*)?@"
)
_BEARER_RE = re.compile(
    r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}"
)
_SECRET_LABEL_RE = re.compile(
    r"(?i)([\"']?\b[A-Za-z0-9_.-]*(?:api[_-]?key|access[_-]?key|secret|token|password|"
    r"passwd|private[_-]?key|credential)[A-Za-z0-9_.-]*[\"']?\s*[:=]\s*)"
    r"([\"']?)([^\s\"',;}&]+)"
)
_DIRECT_ID_LABEL_RE = re.compile(
    r"(?i)([\"']?\b[A-Za-z0-9_.-]*(?:user_id|open_id|union_id|chat_id|group_id|"
    r"conversation_id|turn_id|run_id|message_id|sender_ref|external_ref|"
    r"external_message_id|reply_external_message_id|delivery_chat_id|trace_id|"
    r"execution_request_id|lease_token|citation_id|claim_id)[\"']?\s*[:=]\s*)"
    r"([\"']?)([^\s,，;；\"'}]+)"
)
_COMMON_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")
_AWS_KEY_RE = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_SAFE_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_.-]{1,79}$")
_SAFE_CHANNEL_RE = re.compile(r"^[a-z][a-z0-9_-]{0,29}$")


class ExportConfigurationError(ValueError):
    """导出密钥等必要配置缺失或无效。"""


def resolve_hmac_key(
    hmac_key: str | bytes | None = None,
    settings: Settings | None = None,
) -> bytes:
    """解析 HMAC 密钥。

    CLI 应使用 Settings 中的 ``internal_service_token``。显式 ``hmac_key`` 供
    单元测试或受控嵌入调用使用；任何空密钥都拒绝执行，避免退化为固定哈希。
    """
    if hmac_key is None:
        current_settings = settings or get_settings()
        hmac_key = current_settings.internal_service_token
    if isinstance(hmac_key, str):
        if not hmac_key.strip() or "CHANGE_ME" in hmac_key.upper():
            raise ExportConfigurationError(
                "评测导出必须配置真实的 INTERNAL_SERVICE_TOKEN，"
                "或由受控调用方显式提供 HMAC key（不能为空或 CHANGE_ME 占位值）"
            )
        return hmac_key.encode("utf-8")
    if not hmac_key.strip():
        raise ExportConfigurationError("评测导出 HMAC key 不能为空")
    return hmac_key


def _pseudonym(key: bytes, purpose: str, raw_id: str | None) -> str | None:
    if raw_id is None:
        return None
    digest = hmac.new(
        key,
        f"eval-candidate-v1:{purpose}:{raw_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return digest[:20]


def redact_text(value: Any, *, max_chars: int = _MAX_TEXT_CHARS) -> str | None:
    """替换文本中的直接标识和常见凭据，并限制长度。"""
    if value is None:
        return None
    text = str(value)
    if not text:
        return None
    text = _URL_USERINFO_RE.sub(r"\1[REDACTED_USERINFO]@", text)
    text = _BEARER_RE.sub(r"\1 [REDACTED]", text)
    text = _SECRET_LABEL_RE.sub(r"\1\2[REDACTED]", text)
    text = _JWT_RE.sub("[REDACTED_JWT]", text)
    text = _COMMON_KEY_RE.sub("[REDACTED_API_KEY]", text)
    text = _AWS_KEY_RE.sub("[REDACTED_ACCESS_KEY]", text)
    text = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    text = _PHONE_RE.sub("[REDACTED_PHONE]", text)
    text = _FEISHU_ID_RE.sub("[REDACTED_FEISHU_ID]", text)
    text = _CHAT_ID_RE.sub("[REDACTED_CHAT_ID]", text)
    text = _DIRECT_ID_LABEL_RE.sub(r"\1\2[REDACTED_ID]", text)
    text = _INTERNAL_ID_RE.sub("[REDACTED_INTERNAL_ID]", text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    return text[:max_chars]


def _code(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().upper()
    if not normalized or normalized == "NONE" or not _SAFE_CODE_RE.fullmatch(normalized):
        return None
    return normalized


def _integer(value: Any, *, minimum: int = 0) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= minimum else None


def _float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.isoformat(timespec="seconds") + "Z"


def normalize_datetime(value: datetime | None) -> datetime | None:
    """把带时区时间转为 naive UTC，与 ORM 中既有时间保持一致。"""
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _channel(value: str | None) -> str:
    normalized = (value or "").strip().lower()
    if _SAFE_CHANNEL_RE.fullmatch(normalized):
        return normalized
    return "unknown"


def _chunks(values: Sequence[str], size: int = 400) -> Iterable[Sequence[str]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


async def _fetch_by_run_ids(
    session: AsyncSession,
    model: type[Any],
    run_ids: Sequence[str],
    *,
    order_by: Any,
) -> list[Any]:
    rows: list[Any] = []
    for chunk in _chunks(run_ids):
        result = await session.scalars(
            select(model).where(model.run_id.in_(chunk)).order_by(order_by)
        )
        rows.extend(result.all())
    return rows


async def export_candidates(
    session: AsyncSession,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int | None = 100,
    conversation_id: str | None = None,
    include_text: bool = True,
    hmac_key: str | bytes | None = None,
    settings: Settings | None = None,
) -> list[dict[str, Any]]:
    """查询并组装候选记录；不提交事务，也不修改业务表。

    Args:
        session: 已连接的异步 SQLAlchemy Session。
        since: 可选起始创建时间（含），naive 值按 UTC 解释。
        until: 可选结束创建时间（含），naive 值按 UTC 解释。
        limit: 最多导出条数；``None`` 表示不额外限制。
        conversation_id: 仅用于 WHERE 过滤，绝不写入输出。
        include_text: false 时问题、回答、自由文本和 claim 正文均为 null。
        hmac_key: 受控调用方显式密钥；正常 CLI 使用 Settings。
        settings: 配置对象；未显式传 key 时读取 internal_service_token。

    Returns:
        可直接 JSON 序列化的字典列表，按 run 创建时间和 ID 升序排列。
    """
    key = resolve_hmac_key(hmac_key, settings)
    if limit is not None and limit < 0:
        raise ValueError("limit 不能为负数")
    since = normalize_datetime(since)
    until = normalize_datetime(until)
    if since is not None and until is not None and since > until:
        raise ValueError("since 不能晚于 until")

    owns_transaction = not session.in_transaction()
    connection = await session.connection(
        execution_options={"postgresql_readonly": True}
    )
    sqlite_query_only = connection.dialect.name == "sqlite"
    previous_query_only: int | None = None
    if sqlite_query_only:
        pragma_result = await connection.exec_driver_sql("PRAGMA query_only")
        previous_query_only = int(pragma_result.scalar() or 0)
        await connection.exec_driver_sql("PRAGMA query_only=ON")
    try:
        down_answer_exists = (
            select(Message.id)
            .where(
                or_(
                    Message.id == Run.answer_message_id,
                    and_(
                        Run.answer_message_id.is_(None),
                        Run.status == "SUCCEEDED",
                        Message.turn_id == Turn.id,
                    ),
                ),
                Message.direction == "OUTBOUND",
                func.upper(Message.feedback) == "DOWN",
            )
            .exists()
        )
        execution_failed_exists = (
            select(RunEvent.event_id)
            .where(
                RunEvent.run_id == Run.id,
                RunEvent.event_type.in_(("EXECUTION_FAILED", "RUN_FAILED")),
            )
            .exists()
        )
        diagnostics_text = func.trim(cast(Run.diagnostics, Text))
        failed_with_diagnostics = and_(
            Run.status == "FAILED",
            or_(
                and_(Run.last_error.is_not(None), func.length(Run.last_error) > 0),
                and_(
                    Run.diagnostics.is_not(None),
                    diagnostics_text.not_in(("null", "{}", "[]", '""')),
                ),
            ),
        )
        conditions = [
            func.upper(Run.outcome_type).in_(sorted(OUTCOME_TYPES)),
            down_answer_exists,
            execution_failed_exists,
            failed_with_diagnostics,
        ]
        filters = [or_(*conditions)]
        if since is not None:
            filters.append(Run.created_at >= since)
        if until is not None:
            filters.append(Run.created_at <= until)
        if conversation_id:
            filters.append(Turn.conversation_id == conversation_id)

        statement = (
            select(Run, Turn, Conversation)
            .join(Turn, Turn.id == Run.turn_id)
            .outerjoin(Conversation, Conversation.id == Turn.conversation_id)
            .options(
                lazyload(Run.citations),
                lazyload(Turn.messages),
                lazyload(Turn.input_messages),
                lazyload(Turn.runs),
                lazyload(Conversation.messages),
                lazyload(Conversation.turns),
            )
            .where(*filters)
            .order_by(Run.created_at.asc(), Run.id.asc())
        )
        if limit is not None:
            statement = statement.limit(limit)
        rows = (await session.execute(statement)).all()
        if not rows or limit == 0:
            return []

        runs = [row[0] for row in rows]
        turns = [row[1] for row in rows]
        conversations = [row[2] for row in rows]
        run_ids = [run.id for run in runs]
        turn_ids = list(dict.fromkeys(turn.id for turn in turns))

        messages = await _fetch_by_turn_ids(session, turn_ids)
        events = await _fetch_by_run_ids(
            session, RunEvent, run_ids, order_by=RunEvent.client_seq.asc()
        )
        claims = await _fetch_by_run_ids(
            session, AnswerClaim, run_ids, order_by=AnswerClaim.position.asc()
        )
        citations = await _fetch_by_run_ids(
            session, Citation, run_ids, order_by=Citation.rank.asc()
        )

        messages_by_turn = _group(messages, lambda item: item.turn_id)
        events_by_run = _group(events, lambda item: item.run_id)
        claims_by_run = _group(claims, lambda item: item.run_id)
        citations_by_run = _group(citations, lambda item: item.run_id)
        turn_by_id = {turn.id: turn for turn in turns}
        conversation_by_id = {
            conversation.id: conversation for conversation in conversations if conversation
        }

        records: list[dict[str, Any]] = []
        for run in runs:
            turn = turn_by_id[run.turn_id]
            conversation = conversation_by_id.get(turn.conversation_id)
            records.append(
                _build_record(
                    key=key,
                    run=run,
                    turn=turn,
                    conversation=conversation,
                    messages=messages_by_turn.get(turn.id, []),
                    events=events_by_run.get(run.id, []),
                    claims=claims_by_run.get(run.id, []),
                    citations=citations_by_run.get(run.id, []),
                    include_text=include_text,
                )
            )
        return records
    finally:
        if sqlite_query_only and previous_query_only is not None:
            await connection.exec_driver_sql(
                f"PRAGMA query_only={1 if previous_query_only else 0}"
            )
        if owns_transaction:
            await session.rollback()


async def _fetch_by_turn_ids(session: AsyncSession, turn_ids: Sequence[str]) -> list[Message]:
    messages: list[Message] = []
    for chunk in _chunks(turn_ids):
        rows = await session.scalars(
            select(Message)
            .where(Message.turn_id.in_(chunk))
            .order_by(Message.created_at.asc(), Message.id.asc())
        )
        messages.extend(rows.all())
    return messages


def _group(items: Iterable[Any], key: Any) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = {}
    for item in items:
        grouped.setdefault(key(item), []).append(item)
    return grouped


def _iter_code_values(value: Any, prefix: str = "diagnostics") -> Iterable[tuple[str, str]]:
    """只遍历有限深度的结构并返回 code 类字段，不输出其余 payload。"""
    stack: list[tuple[Any, str, int]] = [(value, prefix, 0)]
    visited = 0
    while stack and visited < _MAX_PAYLOAD_NODES:
        current, path, depth = stack.pop()
        visited += 1
        if isinstance(current, dict):
            for raw_key, raw_value in list(current.items())[:40]:
                field = str(raw_key)[:80]
                if field in {"error_code", "reason_code", "failure_code", "code"}:
                    normalized = _code(raw_value)
                    if normalized:
                        yield normalized, f"{path}.{field}"
                elif depth < 3 and isinstance(raw_value, (dict, list)):
                    # 不把任意 payload key 写入 classification evidence。
                    stack.append((raw_value, path, depth + 1))
        elif isinstance(current, list) and depth < 3:
            for index, raw_value in enumerate(current[:20]):
                if isinstance(raw_value, (dict, list)):
                    stack.append((raw_value, f"{path}[{index}]", depth + 1))


def _known_codes_in_text(text: str | None) -> Iterable[str]:
    if not text:
        return
    upper = text.upper()
    for code in sorted(_KNOWN_CODES, key=len, reverse=True):
        if re.search(rf"(?<![A-Z0-9_]){re.escape(code)}(?![A-Z0-9_])", upper):
            yield code


def _reasons_for_code(code: str) -> frozenset[str]:
    explicit = _CODE_REASONS.get(code)
    if explicit is not None:
        return explicit
    reasons: set[str] = set()
    if "AMBIG" in code or "MULTIPLE_FEATURE" in code or "STATUS_CONFLICT" in code:
        reasons.add("AMBIGUITY_CLARIFY")
    if "VERSION" in code:
        reasons.add("VERSION_ERROR")
    if (
        code.startswith("EVIDENCE_")
        or code in _KNOWN_CODES
        or "CLAIM_" in code
        or "UNSUPPORTED" in code
    ):
        reasons.add("EVIDENCE_UNSUPPORTED")
    if (
        "NO_EVIDENCE" in code
        or ("EMPTY" in code and any(word in code for word in ("RAG", "RETRIEV", "SEARCH")))
        or "RECALL" in code
    ):
        reasons.add("RECALL_EMPTY_OR_WRONG")
    if "FEATURE_REF" in code or "FEATURE_SELECTION" in code or "SELECTION_TOKEN" in code:
        reasons.add("FEATURE_REF_ERROR")
    return frozenset(reasons)


def _build_record(
    *,
    key: bytes,
    run: Run,
    turn: Turn,
    conversation: Conversation | None,
    messages: list[Message],
    events: list[RunEvent],
    claims: list[AnswerClaim],
    citations: list[Citation],
    include_text: bool,
) -> dict[str, Any]:
    outcome_type = _code(run.outcome_type)
    run_status = _code(run.status)
    outbound = [message for message in messages if message.direction == "OUTBOUND"]
    linked_answer = next(
        (
            message
            for message in messages
            if message.id == run.answer_message_id and message.turn_id == run.turn_id
        ),
        None,
    )
    if linked_answer is not None:
        answer = linked_answer
    elif run.answer_message_id is None and run.status == "SUCCEEDED" and outbound:
        # 兼容旧数据未回填 answer_message_id：只允许成功 run 使用同轮回答。
        answer = outbound[-1]
    else:
        answer = None

    reasons: set[str] = set()
    evidence: list[dict[str, str]] = []
    error_codes: list[str] = []

    def add_reason(reason: str, source: str, code_value: str) -> None:
        reasons.add(reason)
        item = {"reason": reason, "source": source, "code": code_value}
        if item not in evidence:
            evidence.append(item)

    def add_code(code_value: str | None, source: str) -> None:
        if code_value is None:
            return
        if code_value not in error_codes and len(error_codes) < _MAX_CODE_VALUES:
            error_codes.append(code_value)
        for reason in _reasons_for_code(code_value):
            add_reason(reason, source, code_value)

    for code_value, source in _iter_code_values(run.diagnostics or {}):
        add_code(code_value, f"run.{source}")

    validation_items: list[dict[str, Any]] = []
    failure_items: list[dict[str, Any]] = []
    rag_calls: list[dict[str, Any]] = []
    for event in events:
        payload = event.payload if isinstance(event.payload, dict) else {}
        for code_value, source in _iter_code_values(
            {name: payload.get(name) for name in ("error_code", "reason_code")},
            f"event:{event.event_type}",
        ):
            add_code(code_value, source)

        if event.event_type == "VALIDATION_FINISHED":
            validation_items.append(
                {
                    "event_ref": _pseudonym(key, "event", event.event_id),
                    "attempt_no": _integer(payload.get("attempt_no")),
                    "check_name": _safe_token(payload.get("check_name"), max_chars=80),
                    "result": _safe_token(payload.get("result"), max_chars=30),
                    "error_code": _code(payload.get("error_code")),
                    "repair_index": _integer(payload.get("repair_index")),
                    "duration_ms": _integer(payload.get("duration_ms")),
                    "side": _safe_token(payload.get("side"), max_chars=40),
                    "evidence_count": _list_len(payload.get("evidence_ids")),
                }
            )
        elif event.event_type == "RAG_RETRIEVAL_FINISHED":
            rag_summary = _rag_summary(payload, include_text=include_text)
            rag_summary["event_ref"] = _pseudonym(key, "event", event.event_id)
            rag_calls.append(rag_summary)
        elif event.event_type in {"EXECUTION_FAILED", "RUN_FAILED"}:
            failure_items.append(
                {
                    "event_type": event.event_type,
                    "attempt_no": _integer(payload.get("attempt_no")),
                    "error_code": _code(payload.get("error_code")),
                    "retryable": payload.get("retryable")
                    if isinstance(payload.get("retryable"), bool)
                    else None,
                    "will_retry": payload.get("will_retry")
                    if isinstance(payload.get("will_retry"), bool)
                    else None,
                }
            )

    for known_code in _known_codes_in_text(run.last_error):
        add_code(known_code, "run.last_error")
    for rag_call in rag_calls:
        if rag_call.get("error_code"):
            add_code(rag_call["error_code"], "event:RAG_RETRIEVAL_FINISHED")
        if rag_call.get("status") == "EMPTY" or rag_call.get("returned_count") == 0:
            add_reason(
                "RECALL_EMPTY_OR_WRONG",
                "event:RAG_RETRIEVAL_FINISHED",
                "EMPTY_RESULT",
            )

    if outcome_type == "CLARIFY":
        add_reason("AMBIGUITY_CLARIFY", "run.outcome_type", "CLARIFY")
    elif outcome_type == "HANDOFF":
        add_reason("HANDOFF", "run.outcome_type", "HANDOFF")
    if answer is not None and (answer.feedback or "").upper() == "DOWN":
        add_reason("USER_DOWN", "message.feedback", "DOWN")

    if not reasons:
        fallback_code = error_codes[0] if error_codes else outcome_type or run_status or "UNKNOWN"
        add_reason("OTHER", "rule.fallback", fallback_code)

    repair_indexes = {
        item["repair_index"]
        for item in validation_items
        if isinstance(item.get("repair_index"), int) and item["repair_index"] > 0
    }
    latest_rag = rag_calls[-1] if rag_calls else {}
    validation = {
        "event_count": len(validation_items),
        "repair_count": len(repair_indexes),
        "error_codes": _unique(
            item["error_code"]
            for item in validation_items
            if isinstance(item.get("error_code"), str)
        ),
        "events": validation_items[-_MAX_EVENTS:],
        "truncated": len(validation_items) > _MAX_EVENTS,
    }
    rag = {
        "call_count": len(rag_calls),
        "status": latest_rag.get("status"),
        "error_code": latest_rag.get("error_code"),
        "upstream_count": latest_rag.get("upstream_count"),
        "returned_count": latest_rag.get("returned_count"),
        "filtered_count": latest_rag.get("filtered_count"),
        "source_type_filtered": latest_rag.get("source_type_filtered"),
        "domain_filtered": latest_rag.get("domain_filtered"),
        "resource_filtered": latest_rag.get("resource_filtered"),
        "visibility_filtered": latest_rag.get("visibility_filtered"),
        "coverage": latest_rag.get("coverage", {}),
        "top_scores": latest_rag.get("top_scores", []),
        "candidates": latest_rag.get("candidates", []),
        "calls": rag_calls[-_MAX_RAG_CALLS:],
        "truncated": len(rag_calls) > _MAX_RAG_CALLS,
    }

    claim_items = [
        {
            "claim_ref": _pseudonym(key, "claim", claim.id),
            "kind": _safe_token(claim.kind, max_chars=40),
            "position": claim.position,
            "text": redact_text(claim.text, max_chars=_MAX_TEXT_CHARS)
            if include_text
            else None,
        }
        for claim in sorted(claims, key=lambda item: item.position)[:_MAX_CLAIMS]
    ]
    citation_items = [
        {
            "source_type": _safe_token(citation.source_type, max_chars=40),
            "doc_version": redact_text(citation.doc_version, max_chars=80),
            "rank": citation.rank,
            "score": _float(citation.score),
            "evidence_kind": _safe_token(citation.evidence_kind, max_chars=40),
            "visibility": _safe_token(citation.visibility, max_chars=40),
            "trust": _safe_token(citation.trust, max_chars=30),
            "title": redact_text(citation.title, max_chars=200) if include_text else None,
            "snippet_chars": len(citation.snippet or ""),
        }
        for citation in sorted(citations, key=lambda item: item.rank)[:_MAX_CITATIONS]
    ]

    question_source = turn.merged_question
    if not question_source and include_text:
        inbound = [message for message in messages if message.direction == "INBOUND"]
        if inbound:
            question_source = inbound[-1].content

    selection_sources: list[str] = []
    if outcome_type in OUTCOME_TYPES:
        selection_sources.append(f"OUTCOME_{outcome_type}")
    if run.status == "FAILED":
        selection_sources.append("RUN_FAILED")
    for failure_event_type in ("EXECUTION_FAILED", "RUN_FAILED"):
        if any(event.event_type == failure_event_type for event in events):
            selection_sources.append(failure_event_type)
    if answer is not None and (answer.feedback or "").upper() == "DOWN":
        selection_sources.append("MESSAGE_FEEDBACK_DOWN")

    primary_error_code = error_codes[0] if error_codes else None
    sample_created_at = run.created_at or turn.created_at
    return {
        "schema_version": SCHEMA_VERSION,
        "sample_id": _pseudonym(key, "sample", run.id),
        "created_at": _iso_utc(sample_created_at),
        "channel": _channel(conversation.channel if conversation else None),
        "conversation_ref": _pseudonym(key, "conversation", turn.conversation_id),
        "question": redact_text(question_source, max_chars=_MAX_QUESTION_CHARS)
        if include_text
        else None,
        "answer": redact_text(answer.content, max_chars=_MAX_ANSWER_CHARS)
        if include_text and answer is not None
        else None,
        "answer_created_at": _iso_utc(answer.created_at) if answer is not None else None,
        "outcome": outcome_type or run_status or "UNKNOWN",
        "outcome_type": outcome_type,
        "run_status": run_status,
        "error_code": primary_error_code,
        "error": {
            "code": primary_error_code,
            "codes": error_codes,
            "last_error": redact_text(run.last_error, max_chars=_MAX_ERROR_CHARS)
            if include_text
            else None,
            "events": failure_items[-_MAX_EVENTS:],
        },
        "handoff_reason": redact_text(run.handoff_reason, max_chars=_MAX_ERROR_CHARS)
        if include_text
        else None,
        "run": {
            "run_ref": _pseudonym(key, "run", run.id),
            "turn_ref": _pseudonym(key, "turn", run.turn_id),
            "answer_message_ref": _pseudonym(key, "message", run.answer_message_id),
            "attempt_no": run.attempt_no,
            "started_at": _iso_utc(run.started_at),
            "finished_at": _iso_utc(run.finished_at),
        },
        "attempt_no": run.attempt_no,
        "selection_sources": selection_sources,
        "validation": validation,
        "rag": rag,
        "claims": {
            "count": len(claims),
            "items": claim_items,
            "truncated": len(claims) > _MAX_CLAIMS,
        },
        "citations": {
            "count": len(citations),
            "items": citation_items,
            "truncated": len(citations) > _MAX_CITATIONS,
        },
        "claim_count": len(claims),
        "citation_count": len(citations),
        "feedback": {
            "answer_feedback": _safe_token(answer.feedback, max_chars=20)
            if answer is not None
            else None,
            "answer_message_ref": _pseudonym(key, "message", answer.id)
            if answer is not None
            else None,
            "csat_score": conversation.csat_score if conversation else None,
        },
        "answer_feedback": _safe_token(answer.feedback, max_chars=20)
        if answer is not None
        else None,
        "suggested_reasons": [reason for reason in SUGGESTED_REASONS if reason in reasons],
        "classification_evidence": evidence,
        "classification": {
            "method": "DETERMINISTIC_RULES",
            "is_human_label": False,
            "evidence": evidence,
        },
        "review_status": PENDING_REVIEW,
        "expected_answer": None,
        "human_labels": [],
        "redaction_applied": True,
        "text_included": include_text,
    }


def _safe_token(value: Any, *, max_chars: int) -> str | None:
    """只输出枚举/标识符形态的元数据，异常自由文本直接丢弃。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text or len(text) > max_chars:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_.:/-]+", text):
        return None
    return text


def _list_len(value: Any) -> int:
    return len(value) if isinstance(value, list) else 0


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _rag_summary(payload: dict[str, Any], *, include_text: bool) -> dict[str, Any]:
    coverage = payload.get("coverage") if isinstance(payload.get("coverage"), dict) else {}
    scope = coverage.get("queried_scope")
    safe_scope: dict[str, Any] = {}
    if isinstance(scope, dict):
        allowed_scalars = {"as_of", "feature_ref", "feature_key"}
        allowed_lists = {"source_types", "feature_domains"}
        if include_text:
            for field in allowed_scalars:
                if field in scope:
                    safe_scope[field] = redact_text(scope[field], max_chars=300)
            for field in allowed_lists:
                value = scope.get(field)
                if isinstance(value, list):
                    safe_scope[field] = [
                        redact_text(item, max_chars=200) for item in value[:20]
                    ]
        # resource_ids 可能是群/内部资源标识，只导出数量，不保留原值或短码。
        resource_ids = scope.get("resource_ids")
        if isinstance(resource_ids, list):
            safe_scope["resource_id_count"] = len(resource_ids)
    missing_partitions = coverage.get("missing_partitions")
    safe_partitions: list[str | None] = []
    if include_text and isinstance(missing_partitions, list):
        for item in missing_partitions[:20]:
            if isinstance(item, (str, int, float)) and not isinstance(item, bool):
                safe_partitions.append(redact_text(item, max_chars=200))
    safe_coverage = {
        "complete": bool(coverage.get("complete", False)),
        "queried_scope": safe_scope,
        "missing_partitions": safe_partitions,
    }

    candidates: list[dict[str, Any]] = []
    raw_candidates = payload.get("candidates")
    if isinstance(raw_candidates, list):
        for candidate in raw_candidates[:5]:
            if not isinstance(candidate, dict):
                continue
            item: dict[str, Any] = {}
            # 与 SearchKnowledgeAdapter._candidate_summary 的字段名保持一致；
            # 兼容旧事件的 resource 键，避免评测样本看不到召回对象身份。
            for field in (
                "feature_key",
                "feature_id",
                "display_name",
                "domain",
                "status",
                "owner",
                "source_type",
                "trust",
                "visibility",
                "disposition",
            ):
                if field in candidate:
                    item[field] = (
                        redact_text(candidate.get(field), max_chars=200)
                        if include_text
                        else None
                    )
            resource = candidate.get("resource_id", candidate.get("resource"))
            if resource is not None:
                item["resource_id"] = (
                    redact_text(resource, max_chars=200) if include_text else None
                )
            if "score" in candidate:
                item["score"] = _float(candidate.get("score"))
            if "snippet_chars" in candidate:
                item["snippet_chars"] = _integer(candidate.get("snippet_chars"))
            if "exact_name_match" in candidate:
                item["exact_name_match"] = bool(candidate["exact_name_match"])
            candidates.append(item)

    top_scores = []
    if isinstance(payload.get("top_scores"), list):
        top_scores = [
            number
            for number in (_float(item) for item in payload["top_scores"][:10])
            if number is not None
        ]

    return {
        "attempt_no": _integer(payload.get("attempt_no")),
        "status": _safe_token(payload.get("status"), max_chars=30),
        "error_code": _code(payload.get("error_code")),
        "duration_ms": _integer(payload.get("duration_ms")),
        "upstream_count": _integer(payload.get("upstream_count")),
        "returned_count": _integer(payload.get("returned_count")),
        "filtered_count": _integer(payload.get("filtered_count")),
        "source_type_filtered": _integer(payload.get("source_type_filtered")),
        "domain_filtered": _integer(payload.get("domain_filtered")),
        "resource_filtered": _integer(payload.get("resource_filtered")),
        "visibility_filtered": _integer(payload.get("visibility_filtered")),
        "over_limit": _integer(payload.get("over_limit")),
        "rejected_count": _integer(payload.get("rejected_count")),
        "coverage": safe_coverage,
        "candidates": candidates,
        "candidate_count": len(candidates),
        "top_scores": top_scores,
        "payload_truncated": bool(payload.get("payload_truncated", False)),
    }


def ensure_output_available(output: str | Path) -> Path:
    """在任何耗时查询前检查输出路径；最终写入仍使用 O_EXCL。"""
    path = Path(output)
    if path.exists():
        raise FileExistsError(f"输出文件已存在，拒绝覆盖：{path}")
    return path


def serialize_jsonl(records: Sequence[dict[str, Any]]) -> str:
    """序列化为紧凑、合法的 UTF-8 JSONL；记录中的非有限浮点数应已清洗。"""
    return "".join(
        json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        for record in records
    )


def write_jsonl(records: Sequence[dict[str, Any]], output: str | Path) -> Path:
    """以 ``O_EXCL`` 创建新文件；任何情况下都不覆盖已有输出。"""
    path = ensure_output_available(output)
    payload = serialize_jsonl(records)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path
