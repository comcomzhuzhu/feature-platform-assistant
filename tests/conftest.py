"""测试夹具。

隔离要点：
- 导入应用前把 DATABASE_URL 指向临时 SQLite（SQLite 仅测试使用，运行时统一 PostgreSQL）；
- 关闭进程内 worker，测试显式驱动 RunWorker / RunService；
- 建表使用真实 Alembic 迁移（upgrade head），验证迁移与模型一致；
- 每个用例清空全部表并释放连接池（每个用例独立事件循环）。
"""

import atexit
import os
import shutil
import sys
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_TMP_DIR = Path(tempfile.mkdtemp(prefix="feature-assistant-tests-"))
# 夹具 teardown 在建表失败或进程被中断时不会执行，临时库目录只能靠解释器退出兜底清理。
atexit.register(shutil.rmtree, _TMP_DIR, True)

os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{(_TMP_DIR / 'test.db').as_posix()}"
os.environ["WORKER_ENABLED"] = "false"
os.environ["AUTH_MODE"] = "dev_header"
os.environ["MAX_ATTEMPTS"] = "2"
os.environ["RETRY_DELAY_SECONDS"] = "0"
os.environ["GROUP_COLLECT_SECONDS"] = "30"
os.environ["FEISHU_HANDOFF_CHAT_ID"] = "chat_order"
os.environ["FEISHU_BOT_OPEN_ID"] = "ou_bot"
os.environ["FEISHU_PLATFORM_CALLBACK_SECRET"] = "test-secret"
os.environ["INTERNAL_SERVICE_TOKEN"] = "test-internal-token"

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from feature_assistant.app import app  # noqa: E402
from feature_assistant.common.settings import get_settings  # noqa: E402
from feature_assistant.common.utils import utcnow  # noqa: E402
from feature_assistant.infrastructure.db import SessionFactory, engine  # noqa: E402
from feature_assistant.models import Base  # noqa: E402
from feature_assistant.models.models import Run  # noqa: E402
from feature_assistant.schemas import AssistantReply  # noqa: E402
from feature_assistant.schemas.agent_runtime import (  # noqa: E402
    ExecutionFailure,
    IntentResult,
    ReplyType,
    AgentOutcome,
)
from feature_assistant.services.answer_service import build_answer_service  # noqa: E402
from feature_assistant.services.run_service import ClaimedRun, RunService  # noqa: E402
from feature_assistant.worker.run_worker import RunWorker  # noqa: E402
from tests.fake_agent_service import FakeAgentServiceClient  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def migrated_db() -> Iterator[None]:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    command.upgrade(config, "head")
    yield


@pytest_asyncio.fixture(autouse=True)
async def clean_db(migrated_db: None) -> AsyncIterator[None]:
    async with engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            await connection.execute(table.delete())
    yield
    await engine.dispose()


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest_asyncio.fixture
async def ask(client: AsyncClient) -> Callable[..., Awaitable[dict]]:
    async def _ask(question: str, user_id: str = "algo-a", **extra) -> dict:
        payload = {"question": question, **extra}
        response = await client.post(
            "/api/v1/chat/messages",
            json=payload,
            headers={"X-User-Id": user_id},
        )
        assert response.status_code == 202, response.text
        return response.json()

    return _ask


@pytest_asyncio.fixture
async def bind_group() -> Callable[..., Awaitable[None]]:
    """把群绑定成 BOUND 工单群；重复调用幂等，owner 不覆盖。"""

    async def _bind(
        chat_id: str,
        owner_open_id: str = "ou_a",
        *,
        union_id: str | None = None,
        requester_name: str | None = None,
        oncall_union_ids: list[str] | None = None,
    ) -> None:
        from feature_assistant.services.ticket_group_service import TicketGroupService

        async with SessionFactory() as session:
            await TicketGroupService(session, get_settings()).bind_ticket_group(
                chat_id,
                owner_open_id,
                requester_union_id=union_id,
                requester_name=requester_name,
                oncall_union_ids=oncall_union_ids,
            )
            await session.commit()

    return _bind


@pytest_asyncio.fixture
async def ingest(
    client: AsyncClient, bind_group: Callable[..., Awaitable[None]]
) -> Callable[..., Awaitable[dict]]:
    """飞书工单群入站消息：先按 chat_id 绑定，再提交问题。"""

    async def _ingest(
        question: str,
        *,
        user_id: str = "algo-a",
        external_ref: str = "chat_1:root_1",
        external_message_id: str | None = None,
        sender_ref: str | None = None,
    ) -> dict:
        chat_id = external_ref.split(":", 1)[0]
        await bind_group(chat_id, sender_ref or user_id)
        payload = {
            "question": question,
            "channel": "feishu_group",
            "external_ref": chat_id,
            "external_message_id": external_message_id,
            "sender_ref": sender_ref,
        }
        response = await client.post(
            "/api/v1/chat/messages",
            json=payload,
            headers={"X-User-Id": user_id},
        )
        assert response.status_code == 202, response.text
        return response.json()

    return _ingest


@pytest_asyncio.fixture
async def worker() -> RunWorker:
    settings = get_settings()
    return RunWorker(
        SessionFactory,
        settings,
        FakeAgentServiceClient(build_answer_service(settings)),
    )


@pytest_asyncio.fixture
async def claim() -> Callable[[], Awaitable[ClaimedRun | None]]:
    async def _claim() -> ClaimedRun | None:
        async with SessionFactory() as session:
            return await RunService(session, get_settings()).claim_next()

    return _claim


@pytest_asyncio.fixture
async def close_due() -> Callable[[], Awaitable[int]]:
    async def _close() -> int:
        async with SessionFactory() as session:
            return await RunService(session, get_settings()).close_collecting_turns(
                now=utcnow() + timedelta(seconds=3600)
            )

    return _close


@pytest_asyncio.fixture
async def expire() -> Callable[[], Awaitable[int]]:
    async def _expire() -> int:
        async with SessionFactory() as session:
            return await RunService(session, get_settings()).expire_stale_runs(
                now=utcnow()
            )

    return _expire


@pytest_asyncio.fixture
async def finish() -> Callable[..., Awaitable[None]]:
    """测试便捷结算：用 AgentOutcome/ExecutionFailure 调用唯一的 finish_attempt。"""

    async def _finish(
        run_id: str, reply: AssistantReply | None, error: str | None = None
    ) -> None:
        async with SessionFactory() as session:
            run = await session.get(Run, run_id)
            if run is None:
                return
            service = RunService(session, get_settings())
            if error is not None:
                await service.finish_attempt(
                    run_id=run.id,
                    attempt_no=run.attempt_no,
                    lease_token=run.lease_token or "",
                    execution_failure=ExecutionFailure(
                        code="LEGACY_TEST_ERROR", message=error, retryable=True
                    ),
                )
                return
            assert reply is not None
            await service.finish_attempt(
                run_id=run.id,
                attempt_no=run.attempt_no,
                lease_token=run.lease_token or "",
                outcome=AgentOutcome(
                    outcome_type=ReplyType.DEGRADED,
                    intent=IntentResult(
                        task_intent="knowledge_qa", confidence=0.0, provenance="rule"
                    ),
                    diagnostics={"message": reply.answer},
                ),
            )

    return _finish
