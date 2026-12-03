"""数据库引擎与会话管理。

- 运行时统一 PostgreSQL（asyncpg）；SQLite 分支仅用于 pytest 临时库。
- 建表与变更统一交给 Alembic 迁移（见 migrations/），启动只做 schema 检查，
  不再 create_all；未迁移时快速失败并给出明确指令。
- get_session 以「一次请求一个事务」管理：成功提交、异常回滚。
"""

import logging
from collections.abc import AsyncIterator
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import event, inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from feature_assistant.common.settings import get_settings
from feature_assistant.models import Base

logger = logging.getLogger(__name__)

_SQLITE_PREFIX = "sqlite+aiosqlite:///"
BASE_DIR = Path(__file__).resolve().parents[2]


def _ensure_sqlite_directory(database_url: str) -> None:
    """测试用 SQLite：文件不存在时，先创建其父目录。"""
    if not database_url.startswith(_SQLITE_PREFIX):
        return
    raw_path = database_url[len(_SQLITE_PREFIX):]
    if not raw_path or raw_path == ":memory:" or raw_path.startswith("file:"):
        return
    Path(raw_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


_settings = get_settings()
_ensure_sqlite_directory(_settings.database_url)

engine = create_async_engine(_settings.database_url, echo=_settings.sql_echo)

SessionFactory = async_sessionmaker(engine, expire_on_commit=False)


if engine.dialect.name == "sqlite":

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        """仅测试用 SQLite：开启外键并设置写锁等待。"""
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：请求成功提交，异常回滚。"""
    async with SessionFactory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def _expected_head_revision() -> str | None:
    """读取 migrations 下的最新 revision；失败时返回 None（只做表检查）。"""
    try:
        config = Config(str(BASE_DIR / "alembic.ini"))
        config.set_main_option("script_location", str(BASE_DIR / "migrations"))
        return ScriptDirectory.from_config(config).get_current_head()
    except Exception:  # noqa: BLE001
        logger.warning("读取 Alembic head revision 失败，跳过版本检查", exc_info=True)
        return None


async def init_db() -> None:
    """检查数据库 schema 是否已迁移；启动不再建表。"""
    async with engine.connect() as connection:
        existing = set(
            await connection.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names())
        )
    missing = sorted(set(Base.metadata.tables) - existing)
    if missing:
        raise RuntimeError(
            f"数据库缺少表 {missing}，请先执行迁移：alembic upgrade head"
            f"（DATABASE_URL={engine.url}）"
        )

    expected = _expected_head_revision()
    if expected is not None:
        try:
            async with engine.connect() as connection:
                current = await connection.scalar(
                    text("SELECT version_num FROM alembic_version")
                )
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "数据库缺少 alembic_version 记录，请执行迁移：alembic upgrade head"
                f"（DATABASE_URL={engine.url}）"
            ) from exc
        if current != expected:
            raise RuntimeError(
                f"数据库迁移版本不一致：当前 {current}，期望 {expected}；"
                "请执行 alembic upgrade head"
            )

    logger.info("数据库 schema 检查通过：%s", engine.url)


async def dispose_db() -> None:
    await engine.dispose()
