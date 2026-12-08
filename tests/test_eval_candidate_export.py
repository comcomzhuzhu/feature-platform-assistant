"""失败轨迹评测候选导出的独立 SQLite 测试。

运行：``python -m pytest --noconftest tests/test_eval_candidate_export.py``。
不加载全局 Alembic 夹具，不依赖 PostgreSQL。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from feature_assistant.cli import export_eval_candidates as cli
from feature_assistant.common.settings import Settings
from feature_assistant.models import Base
from feature_assistant.models.models import (
    AnswerClaim,
    Citation,
    Conversation,
    Message,
    Run,
    RunEvent,
    Turn,
)
from feature_assistant.services.eval_candidate_export import (
    ExportConfigurationError,
    _rag_summary,
    export_candidates,
    redact_text,
    resolve_hmac_key,
    write_jsonl,
)

HMAC_KEY = "unit-test-eval-hmac-key"
BASE_TIME = datetime(2026, 12, 1, 8, 0, 0)
RAW_CONVERSATION_ID = "conv_sensitive_1234567890"
RAW_USER_ID = "ou_sensitive_user_123"
RAW_CHAT_ID = "oc_sensitive_chat_123"
RAW_RUN_IDS = {
    "degraded": "run_degraded_1234567890",
    "clarify": "run_clarify_1234567890",
    "handoff": "run_handoff_1234567890",
    "down": "run_down_1234567890",
    "version": "run_version_1234567890",
    "failed": "run_failed_1234567890",
    "last_error": "run_last_error_1234567890",
    "diagnostics": "run_diagnostics_1234567890",
    "empty_failed": "run_empty_failed_1234567890",
    "excluded": "run_excluded_1234567890",
}


async def _make_session_factory(path: Path | None = None):
    if path is None:
        url = "sqlite+aiosqlite:///:memory:"
        engine = create_async_engine(
            url,
            poolclass=StaticPool,
            connect_args={"check_same_thread": False},
        )
    else:
        url = f"sqlite+aiosqlite:///{path.as_posix()}"
        engine = create_async_engine(url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _conversation(conversation_id: str = RAW_CONVERSATION_ID) -> Conversation:
    return Conversation(
        id=conversation_id,
        channel="feishu_group",
        external_ref=RAW_CHAT_ID,
        owner_user_id=RAW_USER_ID,
        status="ACTIVE",
        title="sensitive title",
        created_at=BASE_TIME,
        last_active_at=BASE_TIME,
        csat_score=1,
    )


def _turn(
    turn_id: str,
    *,
    question: str = "特征口径是什么？",
    created_at: datetime = BASE_TIME,
    conversation_id: str = RAW_CONVERSATION_ID,
) -> Turn:
    return Turn(
        id=turn_id,
        conversation_id=conversation_id,
        status="COMPLETED",
        merged_question=question,
        message_count=2,
        created_at=created_at,
        updated_at=created_at,
    )


def _message(
    message_id: str,
    turn_id: str,
    *,
    direction: str = "OUTBOUND",
    content: str = "回答正文",
    feedback: str | None = None,
    created_at: datetime = BASE_TIME,
) -> Message:
    return Message(
        id=message_id,
        conversation_id=RAW_CONVERSATION_ID,
        turn_id=turn_id,
        direction=direction,
        sender_type="BOT" if direction == "OUTBOUND" else "USER",
        sender_ref="bot" if direction == "OUTBOUND" else RAW_USER_ID,
        external_message_id=f"om_external_{message_id}",
        delivery_chat_id=RAW_CHAT_ID if direction == "OUTBOUND" else None,
        content_type="TEXT",
        content=content,
        status="SENT",
        feedback=feedback,
        created_at=created_at,
    )


def _run(
    key: str,
    turn_id: str,
    *,
    outcome_type: str | None = "DEGRADED",
    status: str = "SUCCEEDED",
    diagnostics: dict[str, Any] | None = None,
    last_error: str | None = None,
    handoff_reason: str | None = None,
    created_at: datetime = BASE_TIME,
    answer_message_id: str | None = None,
) -> Run:
    return Run(
        id=RAW_RUN_IDS[key],
        turn_id=turn_id,
        attempt_no=1,
        status=status,
        outcome_type=outcome_type,
        diagnostics=diagnostics,
        last_error=last_error,
        handoff_reason=handoff_reason,
        answer_message_id=answer_message_id,
        provider="test",
        model="test-model",
        created_at=created_at,
        started_at=created_at - timedelta(seconds=2),
        finished_at=created_at,
    )


def _event(
    event_id: str,
    run: Run,
    *,
    event_type: str,
    payload: dict[str, Any],
    seq: int = 1,
) -> RunEvent:
    return RunEvent(
        event_id=event_id,
        turn_id=run.turn_id,
        run_id=run.id,
        attempt_no=run.attempt_no,
        client_seq=seq,
        seq=seq,
        event_type=event_type,
        payload=payload,
        created_at=run.created_at,
    )


async def _seed(session: AsyncSession, *, sensitive: bool = True) -> None:
    question = (
        "联系 alex@example.com 或 13800138000，open_id=ou_sensitive_user_123，"
        "chat_id=oc_sensitive_chat_123，conversation_id=conv_sensitive_1234567890，"
        "Bearer abcdefghijklmnop，api_key=sk-1234567890abcdef1234"
        if sensitive
        else "无敏感信息的问题"
    )
    answer = (
        "文档见 https://alex:secret@docs.example.com/page，run_degraded_1234567890，"
        "独立编号 oc_standalone_group_987654。"
        if sensitive
        else "无敏感信息的回答"
    )
    conversation = _conversation()
    session.add(conversation)

    # 1) DEGRADED + NO_EVIDENCE，同时带 VERSION_TEXT_MISMATCH 校验事件。
    degraded_turn = _turn("turn_degraded_1234567890", question=question)
    degraded_answer = _message("msg_degraded_1234567890", degraded_turn.id, content=answer)
    degraded_run = _run(
        "degraded",
        degraded_turn.id,
        diagnostics={"error_code": "NO_EVIDENCE", "raw_payload": {"secret": "must-not-export"}},
        answer_message_id=degraded_answer.id,
    )
    session.add_all([degraded_turn, degraded_answer, degraded_run])
    session.add(
        _event(
            "evt_validation_degraded",
            degraded_run,
            event_type="VALIDATION_FINISHED",
            payload={
                "check_name": "claim_version",
                "error_code": "EVIDENCE_NOT_FOUND",
                "result": "FAIL",
                "attempt_no": 1,
                "repair_index": 1,
                "duration_ms": 12,
                "evidence_ids": ["ev_sensitive_123"],
            },
        )
    )
    session.add(
        AnswerClaim(
            id="claim_degraded_1234567890",
            run_id=degraded_run.id,
            claim_id="c1",
            kind="version",
            text="版本 v9，联系 alex@example.com",
            position=1,
        )
    )
    session.add(
        Citation(
            id="cite_degraded_1234567890",
            run_id=degraded_run.id,
            source_type="FEISHU_DOC",
            source_id="raw-source-id",
            title="敏感文档标题",
            doc_version="v1",
            snippet="raw snippet must not be exported",
            url="https://user:password@example.com/private",
            rank=1,
            score=0.91,
            evidence_kind="RAG_CHUNK",
            visibility="INTERNAL",
            trust="trusted",
        )
    )

    # 2) CLARIFY + FEATURE_AMBIGUOUS，候选只保留白名单字段。
    clarify_turn = _turn("turn_clarify_1234567890", created_at=BASE_TIME + timedelta(minutes=1))
    clarify_answer = _message(
        "msg_clarify_1234567890",
        clarify_turn.id,
        content="你指的是以下哪个特征？",
        created_at=BASE_TIME + timedelta(minutes=1),
    )
    clarify_run = _run(
        "clarify",
        clarify_turn.id,
        outcome_type="CLARIFY",
        diagnostics={"reason_code": "FEATURE_AMBIGUOUS"},
        created_at=BASE_TIME + timedelta(minutes=1),
        answer_message_id=clarify_answer.id,
    )
    session.add_all([clarify_turn, clarify_answer, clarify_run])
    session.add(
        _event(
            "evt_rag_clarify",
            clarify_run,
            event_type="RAG_RETRIEVAL_FINISHED",
            payload={
                "status": "OK",
                "returned_count": 2,
                "upstream_count": 2,
                "filtered_count": 0,
                "candidates": [
                    {
                        "feature_key": "order|click_cnt",
                        "display_name": "点击量",
                        "domain": "order",
                        "resource": "table_a",
                        "status": "ACTIVE",
                        "raw_metadata": {"secret": "must-not-export"},
                    }
                ],
                "coverage": {
                    "complete": True,
                    "queried_scope": {"feature_ref": "click cnt", "resource_ids": ["table_a"]},
                    "missing_partitions": [],
                    "next_cursor": "secret-cursor",
                },
            },
        )
    )

    # 3) HANDOFF。
    handoff_turn = _turn("turn_handoff_1234567890", created_at=BASE_TIME + timedelta(minutes=2))
    handoff_answer = _message(
        "msg_handoff_1234567890",
        handoff_turn.id,
        content="正在为你转人工",
        created_at=BASE_TIME + timedelta(minutes=2),
    )
    handoff_run = _run(
        "handoff",
        handoff_turn.id,
        outcome_type="HANDOFF",
        handoff_reason="用户要求人工，open_id=ou_sensitive_user_123",
        created_at=BASE_TIME + timedelta(minutes=2),
        answer_message_id=handoff_answer.id,
    )
    session.add_all([handoff_turn, handoff_answer, handoff_run])

    # 4) 正常 ANSWER，但回答被点踩。
    down_turn = _turn("turn_down_1234567890", created_at=BASE_TIME + timedelta(minutes=3))
    down_answer = _message(
        "msg_down_1234567890",
        down_turn.id,
        content="错误答案",
        feedback="DOWN",
        created_at=BASE_TIME + timedelta(minutes=3),
    )
    down_run = _run(
        "down",
        down_turn.id,
        outcome_type="ANSWER",
        created_at=BASE_TIME + timedelta(minutes=3),
        answer_message_id=down_answer.id,
    )
    session.add_all([down_turn, down_answer, down_run])

    # 5) VERSION_TEXT_MISMATCH 位于失败 run 的 last_error，而非 diagnostics。
    version_turn = _turn("turn_version_1234567890", created_at=BASE_TIME + timedelta(minutes=4))
    version_run = _run(
        "version",
        version_turn.id,
        outcome_type="DEGRADED",
        last_error="VERSION_TEXT_MISMATCH: 版本只能来自证据",
        created_at=BASE_TIME + timedelta(minutes=4),
    )
    session.add_all([version_turn, version_run])

    # 6) outcome 为空但 FAILED + EXECUTION_FAILED，必须入选。
    failed_turn = _turn("turn_failed_1234567890", created_at=BASE_TIME + timedelta(minutes=5))
    failed_run = _run(
        "failed",
        failed_turn.id,
        outcome_type=None,
        status="FAILED",
        diagnostics=None,
        last_error=None,
        created_at=BASE_TIME + timedelta(minutes=5),
    )
    session.add_all([failed_turn, failed_run])
    session.add(
        _event(
            "evt_execution_failed",
            failed_run,
            event_type="EXECUTION_FAILED",
            payload={"error_code": "FEATURE_REF_ERROR", "retryable": False},
        )
    )

    # 6b) 旧数据：FAILED + last_error，outcome/diagnostics 为空。
    last_error_turn = _turn(
        "turn_last_error_1234567890", created_at=BASE_TIME + timedelta(minutes=5, seconds=1)
    )
    last_error_run = _run(
        "last_error",
        last_error_turn.id,
        outcome_type=None,
        status="FAILED",
        diagnostics=None,
        last_error="EVIDENCE_NOT_FOUND in legacy trace",
        created_at=BASE_TIME + timedelta(minutes=5, seconds=1),
    )
    session.add_all([last_error_turn, last_error_run])

    # 6c) 旧数据：FAILED + diagnostics，last_error 为空。
    diagnostics_turn = _turn(
        "turn_diagnostics_1234567890", created_at=BASE_TIME + timedelta(minutes=5, seconds=2)
    )
    diagnostics_run = _run(
        "diagnostics",
        diagnostics_turn.id,
        outcome_type=None,
        status="FAILED",
        diagnostics={"reason_code": "FEATURE_AMBIGUOUS"},
        last_error=None,
        created_at=BASE_TIME + timedelta(minutes=5, seconds=2),
    )
    session.add_all([diagnostics_turn, diagnostics_run])

    # 6d) FAILED 但没有任何失败证据，不应仅凭状态导出。
    empty_failed_turn = _turn(
        "turn_empty_failed_1234567890", created_at=BASE_TIME + timedelta(minutes=5, seconds=3)
    )
    empty_failed_run = _run(
        "empty_failed",
        empty_failed_turn.id,
        outcome_type=None,
        status="FAILED",
        diagnostics=None,
        last_error=None,
        created_at=BASE_TIME + timedelta(minutes=5, seconds=3),
    )
    session.add_all([empty_failed_turn, empty_failed_run])

    # 7) 无失败信号、无 DOWN：不得导出。
    excluded_turn = _turn(
        "turn_excluded_1234567890", created_at=BASE_TIME + timedelta(minutes=6)
    )
    excluded_answer = _message(
        "msg_excluded_1234567890",
        excluded_turn.id,
        content="正常答案",
        feedback="UP",
        created_at=BASE_TIME + timedelta(minutes=6),
    )
    excluded_run = _run(
        "excluded",
        excluded_turn.id,
        outcome_type="ANSWER",
        created_at=BASE_TIME + timedelta(minutes=6),
        answer_message_id=excluded_answer.id,
    )
    session.add_all([excluded_turn, excluded_answer, excluded_run])
    await session.commit()


@pytest.mark.asyncio
async def test_export_four_sources_classification_schema_and_redaction() -> None:
    engine, session_factory = await _make_session_factory()
    try:
        async with session_factory() as session:
            await _seed(session)
        async with session_factory() as session:
            records = await export_candidates(session, limit=100, hmac_key=HMAC_KEY)

        assert len(records) == 8
        by_outcome = {record["run"]["run_ref"]: record for record in records}
        assert len(by_outcome) == 8
        assert {record["outcome_type"] for record in records} >= {
            "DEGRADED",
            "CLARIFY",
            "HANDOFF",
        }
        assert any("USER_DOWN" in record["suggested_reasons"] for record in records)
        assert any("RECALL_EMPTY_OR_WRONG" in record["suggested_reasons"] for record in records)
        assert any("EVIDENCE_UNSUPPORTED" in record["suggested_reasons"] for record in records)
        assert any("VERSION_ERROR" in record["suggested_reasons"] for record in records)
        assert any("AMBIGUITY_CLARIFY" in record["suggested_reasons"] for record in records)
        assert any("FEATURE_REF_ERROR" in record["suggested_reasons"] for record in records)
        assert any("HANDOFF" in record["suggested_reasons"] for record in records)

        all_text = json.dumps(records, ensure_ascii=False)
        for raw in (
            RAW_CONVERSATION_ID,
            RAW_USER_ID,
            RAW_CHAT_ID,
            *RAW_RUN_IDS.values(),
            "alex@example.com",
            "13800138000",
            "ou_sensitive_user_123",
            "oc_sensitive_chat_123",
            "oc_standalone_group_987654",
            "alex:secret",
            "abcdefghijklmnop",
            "sk-1234567890abcdef1234",
            "must-not-export",
            "raw snippet must not be exported",
            "raw-source-id",
            "secret-cursor",
        ):
            assert raw not in all_text

        for record in records:
            assert record["schema_version"] == 1
            assert record["review_status"] == "PENDING"
            assert record["expected_answer"] is None
            assert record["human_labels"] == []
            assert record["redaction_applied"] is True
            assert record["classification"]["is_human_label"] is False
            assert record["sample_id"]
            assert record["created_at"].endswith("Z")
            assert record["channel"] == "feishu_group"
            assert record["classification_evidence"]
            assert "conversation_id" not in record
            assert "raw_payload" not in record
            parsed = json.loads(json.dumps(record, ensure_ascii=False))
            assert parsed["sample_id"] == record["sample_id"]

        degraded = next(
            record
            for record in records
            if "NO_EVIDENCE" in record["error"]["codes"]
        )
        assert degraded["question"] is not None
        assert "[REDACTED_EMAIL]" in degraded["question"]
        assert "[REDACTED_PHONE]" in degraded["question"]
        assert degraded["claims"]["items"][0]["text"].endswith("[REDACTED_EMAIL]")
        assert "url" not in degraded["citations"]["items"][0]
        assert "snippet" not in degraded["citations"]["items"][0]

        clarify = next(record for record in records if record["outcome_type"] == "CLARIFY")
        assert clarify["rag"]["candidates"][0]["feature_key"] == "order|click_cnt"
        # 候选身份字段必须与检索适配器同名（含旧事件的 resource 键归一）。
        assert clarify["rag"]["candidates"][0]["resource_id"] == "table_a"
        assert clarify["rag"]["candidates"][0]["display_name"] == "点击量"
        assert clarify["rag"]["candidates"][0]["status"] == "ACTIVE"
        assert clarify["rag"]["coverage"]["queried_scope"]["resource_id_count"] == 1
        assert "resource_ids" not in clarify["rag"]["coverage"]["queried_scope"]
        assert "raw_metadata" not in json.dumps(clarify)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_no_text_and_hmac_key_fail_closed() -> None:
    engine, session_factory = await _make_session_factory()
    try:
        async with session_factory() as session:
            await _seed(session)
        async with session_factory() as session:
            records = await export_candidates(
                session, include_text=False, hmac_key=HMAC_KEY
            )
        serialized = json.dumps(records, ensure_ascii=False)
        assert "alex@example.com" not in serialized
        assert "无敏感信息" not in serialized
        for record in records:
            assert record["question"] is None
            assert record["answer"] is None
            assert record["handoff_reason"] is None
            assert record["error"]["last_error"] is None
            assert all(claim["text"] is None for claim in record["claims"]["items"])
            assert all(citation["title"] is None for citation in record["citations"]["items"])
            assert isinstance(record["error"]["codes"], list)
            assert all(
                code == code.upper() and code.replace("_", "").isalnum()
                for code in record["error"]["codes"]
            )

        with pytest.raises(ExportConfigurationError):
            resolve_hmac_key("")
        with pytest.raises(ExportConfigurationError):
            await export_candidates(session, hmac_key="")
        with pytest.raises(ExportConfigurationError):
            resolve_hmac_key(None, Settings(internal_service_token=""))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_since_until_limit_conversation_filter_and_read_only() -> None:
    engine, session_factory = await _make_session_factory()
    statements: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        async with session_factory() as session:
            await _seed(session)
        async with session_factory() as session:
            before = {
                table: await session.scalar(select(func.count()).select_from(table))
                for table in (Run, Turn, Message, RunEvent, AnswerClaim, Citation)
            }

        statements.clear()
        async with session_factory() as session:
            filtered = await export_candidates(
                session,
                since=BASE_TIME + timedelta(minutes=1),
                until=BASE_TIME + timedelta(minutes=3),
                conversation_id=RAW_CONVERSATION_ID,
                limit=2,
                hmac_key=HMAC_KEY,
            )
            assert len(filtered) == 2
            assert [item["outcome_type"] for item in filtered] == ["CLARIFY", "HANDOFF"]

            window = await export_candidates(
                session,
                since=BASE_TIME + timedelta(minutes=3),
                until=BASE_TIME + timedelta(minutes=4),
                hmac_key=HMAC_KEY,
            )
            assert [item["outcome_type"] for item in window] == ["ANSWER", "DEGRADED"]

            no_match = await export_candidates(
                session,
                conversation_id="conv_other_not_output",
                hmac_key=HMAC_KEY,
            )
            assert no_match == []

            after = {
                table: await session.scalar(select(func.count()).select_from(table))
                for table in (Run, Turn, Message, RunEvent, AnswerClaim, Citation)
            }
            assert before == after

        write_statements = [
            statement
            for statement in statements
            if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        ]
        assert write_statements == []
        assert not any("conv_other_not_output" in json.dumps(record) for record in no_match)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
        await engine.dispose()


@pytest.mark.asyncio
async def test_failed_without_outcome_and_execution_failed_is_selected() -> None:
    engine, session_factory = await _make_session_factory()
    try:
        async with session_factory() as session:
            await _seed(session)
        async with session_factory() as session:
            records = await export_candidates(session, hmac_key=HMAC_KEY)
        failed = next(record for record in records if record["outcome"] == "FAILED")
        assert "EXECUTION_FAILED" in failed["selection_sources"]
        assert "FEATURE_REF_ERROR" in failed["suggested_reasons"]
        assert failed["error_code"] == "FEATURE_REF_ERROR"

        legacy_error = next(
            record
            for record in records
            if "EVIDENCE_NOT_FOUND" in record["error"]["codes"]
            and "run.last_error" in {item["source"] for item in record["classification_evidence"]}
        )
        assert "EVIDENCE_UNSUPPORTED" in legacy_error["suggested_reasons"]
        legacy_diagnostics = next(
            record
            for record in records
            if "FEATURE_AMBIGUOUS" in record["error"]["codes"]
            and any(
                item["source"].startswith("run.diagnostics")
                for item in record["classification_evidence"]
            )
        )
        assert "AMBIGUITY_CLARIFY" in legacy_diagnostics["suggested_reasons"]
        assert len(records) == 8
    finally:
        await engine.dispose()


def test_write_jsonl_no_overwrite(tmp_path: Path) -> None:
    record = {"schema_version": 1, "text": "中文", "nested": {"ok": True}}
    output = tmp_path / "candidates.jsonl"
    write_jsonl([record], output)
    first = output.read_bytes()
    assert first.endswith(b"\n")
    assert json.loads(first.decode("utf-8")) == record
    with pytest.raises(FileExistsError):
        write_jsonl([record], output)
    assert output.read_bytes() == first


def test_cli_missing_key_fails_closed_before_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "should-not-exist.jsonl"
    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: Settings(database_url="sqlite+aiosqlite:///:memory:", internal_service_token=""),
    )
    code = cli.main(["--output", str(output)])
    assert code == 2
    assert not output.exists()


@pytest.mark.asyncio
async def test_cli_run_reads_settings_and_writes_jsonl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "cli-candidates.jsonl"
    engine, session_factory = await _make_session_factory()
    try:
        async with session_factory() as session:
            await _seed(session, sensitive=False)
        monkeypatch.setattr(cli, "create_async_engine", lambda *args, **kwargs: engine)
        monkeypatch.setattr(cli, "async_sessionmaker", lambda *args, **kwargs: session_factory)
        monkeypatch.setattr(
            cli,
            "get_settings",
            lambda: Settings(
                database_url="sqlite+aiosqlite:///:memory:",
                internal_service_token=HMAC_KEY,
            ),
        )
        args = cli.build_parser().parse_args(
            ["--output", str(output), "--limit", "1", "--no-text"]
        )
        code = await cli._run(args)
    finally:
        await engine.dispose()
    assert code == 0
    lines = output.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["schema_version"] == 1
    assert row["question"] is None
    assert row["answer"] is None


def test_rag_summary_tolerates_malformed_missing_partitions() -> None:
    for value in ({"bad": 1}, 123, None, ["p1", {"bad": 2}, ["nested"], 7]):
        summary = _rag_summary(
            {"coverage": {"missing_partitions": value}},
            include_text=True,
        )
        partitions = summary["coverage"]["missing_partitions"]
        assert isinstance(partitions, list)
        assert all(item is None or isinstance(item, str) for item in partitions)
        if isinstance(value, list) and value[0] == "p1":
            assert partitions == ["p1", "7"]


def test_redact_text_common_patterns() -> None:
    raw = (
        "a@b.com 13912345678 ou_abcdef oc_abcdef chat_abcdef "
        "https://u:p@host x Bearer abcdefgh12345678"
    )
    redacted = redact_text(raw, max_chars=1000)
    assert redacted is not None
    for secret in (
        "a@b.com",
        "13912345678",
        "ou_abcdef",
        "oc_abcdef",
        "chat_abcdef",
        "u:p@host",
        "abcdefgh12345678",
    ):
        assert secret not in redacted
