"""迁移一致性：Alembic 结果必须与 ORM 模型一致，关键部分唯一索引存在。"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from feature_assistant.infrastructure.db import engine, init_db
from feature_assistant.models import Base

PROJECT_ROOT = Path(__file__).resolve().parents[1]

_EXPECTED_TABLES = {
    "answer_claims",
    "citations",
    "claim_citations",
    "conversations",
    "handoff_outbox",
    "messages",
    "run_events",
    "runs",
    "tickets",
    "turn_messages",
    "turns",
}


async def test_migrated_schema_matches_models() -> None:
    async with engine.connect() as connection:

        def _read_schema(sync_connection) -> dict[str, list[str]]:
            inspector = inspect(sync_connection)
            return {
                table_name: [column["name"] for column in inspector.get_columns(table_name)]
                for table_name in inspector.get_table_names()
            }

        schema = await connection.run_sync(_read_schema)

    assert "alembic_version" in schema
    assert set(schema) - {"alembic_version"} == _EXPECTED_TABLES
    for table_name, table in Base.metadata.tables.items():
        assert set(schema[table_name]) == {column.name for column in table.columns}


async def test_partial_unique_indexes_exist() -> None:
    async with engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT name, sql FROM sqlite_master "
                "WHERE type = 'index' AND name IN "
                "('uq_turns_running_per_conversation', 'uq_runs_active_per_turn', "
                "'uq_messages_conversation_external', 'uq_tickets_chat_id')"
            )
        )
        indexes = {name: sql for name, sql in rows}

    assert set(indexes) == {
        "uq_turns_running_per_conversation",
        "uq_runs_active_per_turn",
        "uq_messages_conversation_external",
        "uq_tickets_chat_id",
    }
    for sql in indexes.values():
        assert "WHERE" in sql.upper()


async def test_alembic_version_recorded() -> None:
    async with engine.connect() as connection:
        version = await connection.scalar(text("SELECT version_num FROM alembic_version"))
    assert version


async def test_startup_schema_check_passes() -> None:
    await init_db()


def test_migration_downgrade_upgrade_roundtrip(tmp_path: Path) -> None:
    """独立临时库验证 upgrade → downgrade → upgrade 可重复执行。"""
    db_path = tmp_path / "migration-roundtrip.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    config.set_main_option(
        "sqlalchemy.url", f"sqlite+aiosqlite:///{db_path.as_posix()}"
    )

    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")
