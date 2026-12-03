# 2026-11-26 变更：Alembic 迁移 + 自动化测试

> 历史变更记录：当时为旧四表模型、16 个用例；当前模型 v2（6 表）与 41 个用例见
> [DESIGN.md](../docs/DESIGN.md) 与 [20261126-feishu-channel-and-delivery.md](20261126-feishu-channel-and-delivery.md)。

## 背景

HANDOFF 的 P0 第 5 项（数据库迁移）与 P1 第 8 项（测试）此前只有规划，没有落地：

- 启动用 `Base.metadata.create_all` 建表，模型变更无法追踪，也无法安全演进；
- 项目没有自动化测试，插话作废、重试、租约过期等分支只有代码路径，没有实测证据。

本次按 HANDOFF 推进，完成这两项；AI 与检索仍为占位，未改动。

## 变更内容

### 1. 引入 Alembic

- 新增 `alembic.ini`、`migrations/`（异步 `env.py`、`script.py.mako`、`versions/`）。
- 初始 revision `74ad38db1b9a_initial_schema.py` 覆盖四张表与全部索引，与 `models/models.py` 一致。
- `migrations/env.py` 直接读取 `settings.database_url`，迁移与运行时共用同一个 `DATABASE_URL`；
  开启 `render_as_batch` 与 `compare_type`，便于后续 SQLite ALTER。
- `infrastructure/db.init_db` 从 `create_all` 改为 schema 存在性检查：
  缺表时快速失败，错误信息直接给出 `alembic upgrade head` 与当前 `DATABASE_URL`。
- `alembic.ini` 保持纯 ASCII：Windows GBK locale 下 configparser 按 locale 读取，含中文会 UnicodeDecodeError。

启动顺序变为：

```powershell
python -m alembic upgrade head
python -m feature_assistant.main
```

### 2. 自动化测试

新增 `tests/`，依赖 `pytest + pytest-asyncio + httpx`（`requirements-dev.txt` / `pyproject.toml` 的 `dev` extra）。

测试隔离方式：

- conftest 在导入应用前把 `DATABASE_URL` 指向临时目录下的 SQLite 文件，关闭进程内 worker；
- 建表使用真实 Alembic `upgrade head`，同时验证迁移与模型一致；
- 每个用例结束清空全部表并释放连接池，避免跨事件循环复用 aiosqlite 连接。

覆盖用例（16 个）：

| 文件 | 覆盖 |
| --- | --- |
| `test_chat_flow.py` | 健康检查、提问 -> worker -> 轮次完成、中文往返、会话列表/详情、CORS 预检 |
| `test_supersede.py` | PENDING 轮次作废、RUNNING 期间插话结果丢弃、作废轮次过期租约不再被领取 |
| `test_worker_resilience.py` | 失败重试到 max_attempts、重试间隔阻塞领取、租约过期重领并结算 |
| `test_ownership.py` | 轮次/会话/工单跨用户 404、缺省身份 dev-user、越权关联轮次/会话被拒 |
| `test_schema_migration.py` | 迁移后表/列与 ORM 一致、alembic_version 存在、启动 schema 检查通过 |

## 验证结果

- `python -m pytest`：16 passed。
- `alembic upgrade head` -> `downgrade base` -> `upgrade head` 往返成功。
- 未迁移启动：进程快速失败，报错包含缺失表清单与迁移命令。
- 迁移后启动 + `GET /healthz` + 提问 -> worker 结算：`COMPLETED / SUCCEEDED / attempt=1 / citations=[]`。
- 测试与启动产生的数据库文件已清理，`data/` 保持为空。

## 决策与取舍

- 测试建表走真实迁移，而不是 `create_all`：可同时发现迁移与模型的漂移。
- 启动缺表直接失败，而不是自动建表：避免生产环境绕过迁移；本地多执行一条命令即可。
- 未在应用启动时自动执行 `upgrade`：迁移时机应由部署流程控制。
- 未改动 `RunWorker` / `RunService` 语义；测试只驱动既有逻辑。

## 新增已知缺口（已在 HANDOFF 记录）

worker 崩溃后租约过期、且该轮次随后被用户插话作废时，`claim_next` 不会领取已作废轮次的 run，
也没有清理任务，run 会停留在 `RUNNING`（不会写入错误回答）。后续可加过期 run 清理，或允许结算时直接取消。

## 涉及文件

- 新增：`alembic.ini`、`migrations/env.py`、`migrations/script.py.mako`、`migrations/README`、
  `migrations/versions/74ad38db1b9a_initial_schema.py`、`tests/`、`requirements-dev.txt`、`CODE_GUIDE.md`
- 修改：`feature_assistant/infrastructure/db.py`、`pyproject.toml`、`requirements.txt`、
  `.env.example`、`README.md`、`HANDOFF.md`
