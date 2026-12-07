"""Session Service 内部 Agent API：NDJSON 事件接收与租约查询。"""

import json
from datetime import timedelta

from sqlalchemy import select, update

from feature_assistant.common.settings import get_settings
from feature_assistant.common.utils import utcnow
from feature_assistant.infrastructure.db import SessionFactory
from feature_assistant.models.models import Run, RunEvent
from feature_assistant.schemas.agent_runtime import AgentEvent, AgentEventType
from feature_assistant.services.run_event_service import RunEventService

_AUTH = {"Authorization": "Bearer test-internal-token"}


async def test_event_ingest_is_idempotent_and_ordered(client, ask, claim) -> None:
    await ask("user_gender 的定义？")
    claimed = await claim()
    assert claimed is not None

    event = AgentEvent(
        event_id="evt-1",
        request_id=claimed.run_id,
        trace_id=claimed.trace_id or claimed.turn_id,
        turn_id=claimed.turn_id,
        run_id=claimed.run_id,
        attempt_no=claimed.attempt_no,
        client_seq=1,
        event_type=AgentEventType.PHASE_CHANGED,
        occurred_at=utcnow(),
        payload={"to_phase": "UNDERSTAND"},
    )
    response = await client.post(
        "/internal/v1/agent/events",
        content=event.model_dump_json() + "\n",
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 200, response.text
    ack = response.json()
    assert ack["seq"] == 1 and ack["accepted"] is True

    duplicate = await client.post(
        "/internal/v1/agent/events",
        content=event.model_dump_json() + "\n",
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["seq"] == 1

    changed = event.model_copy(update={"payload": {"to_phase": "GATHER"}})
    conflict = await client.post(
        "/internal/v1/agent/events",
        content=changed.model_dump_json() + "\n",
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error_code"] == "EVENT_CONFLICT"
    assert conflict.json()["acks"] == []


async def test_event_ingest_rejects_invalid_line_and_missing_auth(client, ask) -> None:
    await ask("user_gender 的定义？")
    invalid = await client.post(
        "/internal/v1/agent/events",
        content='{"event_id":\n',
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert invalid.status_code == 400
    assert invalid.json()["error_code"] == "EVENT_INVALID"

    unauthorized = await client.post(
        "/internal/v1/agent/events",
        content="",
        headers={"Content-Type": "application/x-ndjson"},
    )
    assert unauthorized.status_code == 401


async def test_run_lease_endpoint_reflects_lease_state(client, ask, claim) -> None:
    asked = await ask("user_gender 的定义？")
    claimed = await claim()
    assert claimed is not None

    active = await client.get(
        f"/internal/v1/agent/runs/{claimed.run_id}/lease", headers=_AUTH
    )
    assert active.status_code == 200
    active_body = active.json()
    assert active_body["active"] is True
    assert active_body["turn_id"] == claimed.turn_id
    assert active_body["conversation_id"] == asked["conversation_id"]
    assert active_body["attempt_no"] == claimed.attempt_no

    async with SessionFactory() as session:
        await session.execute(
            update(Run)
            .where(Run.id == claimed.run_id)
            .values(locked_until=utcnow() - timedelta(seconds=1))
        )
        await session.commit()

    expired = await client.get(
        f"/internal/v1/agent/runs/{claimed.run_id}/lease", headers=_AUTH
    )
    assert expired.status_code == 200
    assert expired.json()["active"] is False
    assert expired.json()["turn_id"] == claimed.turn_id

    missing = await client.get("/internal/v1/agent/runs/run_missing/lease", headers=_AUTH)
    assert missing.status_code == 404
    assert missing.json()["error_code"] == "RUN_NOT_FOUND"


async def test_lease_endpoint_requires_internal_token(client) -> None:
    response = await client.get("/internal/v1/agent/runs/run_missing/lease")
    assert response.status_code == 401


def test_internal_token_is_configured_for_tests() -> None:
    assert get_settings().internal_service_token == "test-internal-token"


def _event(claimed, *, event_id: str, client_seq: int, index: int) -> AgentEvent:
    return AgentEvent(
        event_id=event_id,
        request_id=claimed.run_id,
        trace_id=claimed.trace_id or claimed.turn_id,
        turn_id=claimed.turn_id,
        run_id=claimed.run_id,
        attempt_no=claimed.attempt_no,
        client_seq=client_seq,
        event_type=AgentEventType.PHASE_CHANGED,
        occurred_at=utcnow(),
        payload={"to_phase": "UNDERSTAND", "index": index},
    )


async def test_event_batch_acks_preserve_line_order(client, ask, claim) -> None:
    await ask("user_gender 的定义？")
    claimed = await claim()
    assert claimed is not None
    content = "\n".join(
        _event(claimed, event_id=f"evt-b{index}", client_seq=index, index=index).model_dump_json()
        for index in range(1, 4)
    )

    response = await client.post(
        "/internal/v1/agent/events",
        content=content + "\n",
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 200, response.text
    acks = [json.loads(line) for line in response.text.splitlines()]
    assert [ack["event_id"] for ack in acks] == ["evt-b1", "evt-b2", "evt-b3"]
    assert [ack["client_seq"] for ack in acks] == [1, 2, 3]
    assert [ack["seq"] for ack in acks] == [1, 2, 3]


async def test_event_batch_over_100_lines_is_invalid(client) -> None:
    response = await client.post(
        "/internal/v1/agent/events",
        content="{}\n" * 101,
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 400
    assert response.json()["error_code"] == "EVENT_INVALID"
    assert response.json()["line"] == 101


async def test_event_line_over_64_kib_is_invalid(client) -> None:
    oversized = '{"event_id":"' + "x" * (64 * 1024) + '"}'
    response = await client.post(
        "/internal/v1/agent/events",
        content=oversized + "\n",
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 400
    assert response.json()["error_code"] == "EVENT_INVALID"
    assert response.json()["line"] == 1
    assert response.json()["acks"] == []


async def test_event_store_failure_returns_503_without_accepted(
    client, ask, claim, monkeypatch
) -> None:
    await ask("user_gender 的定义？")
    claimed = await claim()
    assert claimed is not None

    async def _boom(self, event):
        raise RuntimeError("db down")

    monkeypatch.setattr(RunEventService, "append", _boom)
    event = _event(claimed, event_id="evt-db", client_seq=1, index=1)
    response = await client.post(
        "/internal/v1/agent/events",
        content=event.model_dump_json() + "\n",
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 503
    body = response.json()
    assert body["error_code"] == "EVENT_STORE_UNAVAILABLE"
    assert body["acks"] == []
    assert "accepted" not in response.text

    async with SessionFactory() as session:
        assert (
            await session.scalar(select(RunEvent).where(RunEvent.event_id == "evt-db"))
        ) is None


async def test_event_body_over_total_limit_is_rejected(client) -> None:
    oversized = b"x" * (100 * (64 * 1024 + 1) + 1)
    response = await client.post(
        "/internal/v1/agent/events",
        content=oversized,
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 400
    assert response.json()["error_code"] == "EVENT_INVALID"
    assert response.json()["acks"] == []


async def test_chunked_event_body_over_total_limit_is_rejected(client) -> None:
    async def _chunks():
        chunk = b"x" * (1024 * 1024)
        for _ in range(7):
            yield chunk

    response = await client.post(
        "/internal/v1/agent/events",
        content=_chunks(),
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 400
    assert response.json()["error_code"] == "EVENT_INVALID"


async def test_event_payload_schema_is_validated(client, ask, claim) -> None:
    await ask("user_gender 的定义？")
    claimed = await claim()
    assert claimed is not None

    invalid_phase = _event(
        claimed, event_id="evt-bad-phase", client_seq=1, index=1
    ).model_copy(update={"payload": {}})
    response = await client.post(
        "/internal/v1/agent/events",
        content=invalid_phase.model_dump_json() + "\n",
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 400
    assert response.json()["error_code"] == "EVENT_INVALID"
    assert response.json()["line"] == 1

    invalid_claim = _event(
        claimed, event_id="evt-bad-claim", client_seq=1, index=1
    ).model_copy(
        update={
            "event_type": AgentEventType.CLAIM_VERIFIED,
            "payload": {"claim_id": "c1", "result": "PASS"},
        }
    )
    response = await client.post(
        "/internal/v1/agent/events",
        content=invalid_claim.model_dump_json() + "\n",
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 400
    assert response.json()["error_code"] == "EVENT_INVALID"

    async with SessionFactory() as session:
        assert (
            await session.scalar(
                select(RunEvent).where(
                    RunEvent.event_id.in_(["evt-bad-phase", "evt-bad-claim"])
                )
            )
        ) is None


async def test_invalid_payload_after_valid_line_keeps_prior_ack(client, ask, claim) -> None:
    await ask("user_gender 的定义？")
    claimed = await claim()
    assert claimed is not None

    valid = _event(claimed, event_id="evt-valid-1", client_seq=1, index=1)
    invalid = _event(
        claimed, event_id="evt-bad-2", client_seq=2, index=2
    ).model_copy(update={"payload": {}})
    response = await client.post(
        "/internal/v1/agent/events",
        content="\n".join(
            [valid.model_dump_json(), invalid.model_dump_json()]
        )
        + "\n",
        headers={**_AUTH, "Content-Type": "application/x-ndjson"},
    )
    assert response.status_code == 400
    body = response.json()
    assert body["line"] == 2
    assert [ack["event_id"] for ack in body["acks"]] == ["evt-valid-1"]
