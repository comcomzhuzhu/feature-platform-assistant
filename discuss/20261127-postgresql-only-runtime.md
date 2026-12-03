# 运行时统一切换 PostgreSQL：配置、依赖与文档

> 日期：2026-11-27
> 状态：代码与配置已完成；`ruff` 全绿、`pytest` 70 passed（测试仍用临时 SQLite）。
> **未完成 PostgreSQL 运行时冒烟**：本机 5432 未监听、Docker 不可用，需外部 PG 就绪后补测。

## 1. 范围

用户要求「不再使用 SQLite，全场使用 PostgreSQL」。落地口径：

- **应用运行时**（本地开发、生产）统一 PostgreSQL + `asyncpg`；
- **pytest** 仍使用临时 SQLite（按确认选择「仅应用切 PG」），作为纯测试依赖；
- 迁移历史、部分唯一索引中的 `sqlite_where` 保留，仅为测试库兼容，不改写历史 revision。

## 2. 配置与依赖

| 项 | 变更 |
| --- | --- |
| `Settings.database_url` | 默认值改为 `postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/feature_assistant`，不再回落 SQLite |
| `.env.example` | 顶部改为「运行时统一 PostgreSQL」，给出连接串示例与迁移命令 |
| `requirements.txt` | 移除 `aiosqlite`，新增 `asyncpg>=0.29.0` |
| `requirements-dev.txt` | 新增 `aiosqlite>=0.20.0`（仅测试） |
| `pyproject.toml` | 运行时依赖同上；`dev` 可选依赖加入 `aiosqlite`，删除 `postgres` 可选组 |
| `Dockerfile` | 不再单独安装 `asyncpg`（已由 `requirements.txt` 提供） |
| `docker-compose.yml` / `.env.production.example` | 原本即 PostgreSQL，无需调整 |
| `feature_assistant/infrastructure/db.py` | 注释明确 SQLite 仅测试；SQLite PRAGMA 分支保留 |
| `tests/conftest.py` | 注释明确临时 SQLite 仅测试 |

默认连接串只是占位：外部 PG 的 host / port / user / password / db 必须通过 `.env` 的
`DATABASE_URL` 覆盖；密码含特殊字符时需 URL 编码。

## 3. 启动与迁移

```powershell
Copy-Item .env.example .env
# 编辑 .env：DATABASE_URL=postgresql+asyncpg://<user>:<password>@<host>:5432/<db>
python -m alembic upgrade head
python -m feature_assistant.main
```

- 启动只做 schema 存在性检查，缺表会提示 `alembic upgrade head`。
- 旧的本地 SQLite 库 `data/feature_assistant.db` 不再读写，可手动删除。
- 测试：`python -m pip install -r requirements-dev.txt` 后 `python -m pytest`，
  测试库为临时目录 SQLite，不连接 PostgreSQL。

## 4. 限制与待验证

- 本机没有 PostgreSQL：未执行 PG 下的 `alembic upgrade head`、服务启动与端到端冒烟。
  需要在实际 PG 上补跑：
  `alembic upgrade head` → `alembic check` → 启动 → 提问 / 飞书事件 / worker 结算。
- 部分唯一索引在 PG 下使用 `postgresql_where`；SQLite 分支保留仅用于测试。
- 连接池、锁等待、`FOR UPDATE` 行为以实际 PG 为准；当前条件 UPDATE 语义两者通用。
- 如果外部 PG 需要 SSL / 特殊参数，直接在 `DATABASE_URL` 中追加 query 参数。

## 5. 实测

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant tests
.\.venv\Scripts\python.exe -m pytest
```

- `ruff` 全绿；`pytest` **70 passed**（临时 SQLite）。
- `asyncpg 0.32.0` 已安装到项目 `.venv`。
- PostgreSQL 运行时验证待外部实例就绪后补做。
