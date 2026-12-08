# 项目协作规范（Agent 必读）

> 本文件是本项目的系统规范，任何 Agent 或开发者在本仓库写代码前必须先读。
> 与 `README.md` 冲突时：文档入口与当前状态以 `README.md` 为准，协作与文档流程以本文件为准。

## 1. 目录边界

| 目录/文件 | 用途 | 是否正式代码 |
| --- | --- | --- |
| `feature_assistant/` | 生产代码：路由、服务、模型、worker、渠道接入、基础设施 | **是** |
| `feature_assistant/routers/` | HTTP 入口，只做参数校验与调用服务 | **是** |
| `feature_assistant/services/` | 业务逻辑：会话、轮次、执行、回答、工单 | **是** |
| `ai_service/` | 独立 Agent 执行服务：意图、Phase Driver、工具、RAG/目录、模型与 claims | **是** |
| `feature_assistant/channels/feishu/` | 飞书事件解析、触发判定、回复投递 | **是** |
| `feature_assistant/models/` | ORM 表与枚举 | **是** |
| `feature_assistant/infrastructure/` | 数据库、模型 provider、检索 provider | **是** |
| `feature_assistant/worker/` | 进程内轮询执行器 | **是** |
| `migrations/` + `alembic.ini` | 数据库迁移 | **是** |
| `tests/` | 单元与集成测试 | 是（测试代码） |
| `docs/` | **当前态**文档：DESIGN、HANDOFF、CODE_GUIDE | 否（必须维护） |
| `discuss/` | **历史态**：变更记录、调研、设计讨论（append-only） | 否 |
| `discuss/reference/` | 外部项目资料，仅参考，不作为本项目口径 | 否 |
| `docker/` | 容器入口脚本 | 否 |
| `Dockerfile`、`docker-compose.yml`、`.env.production.example` | 生产部署 | 否 |
| `data/` | 本地运行数据；SQLite 已废弃，不入库 | 否 |

**硬规则**

1. 依赖方向单向：`routers → services → models / infrastructure`；`channels` 只做渠道适配，业务逻辑必须落在 `services`。
2. 外部调用（模型、检索、飞书 API）不得占用数据库事务；领取与结算用短事务。
3. worker 与 API 同进程、按单实例设计；不要引入 `--workers N`、`--scale app=N` 或自建调度器。
4. `docs/` 是当前态，必须原地改到与代码一致；`discuss/` 是历史，只追加不改写。

## 2. 写代码必须写文档（Definition of Done）

任何对 `feature_assistant/`、`ai_service/`、`migrations/` 的新增或修改，必须在**同一次变更**里完成：

1. 代码；
2. **新增**一份 `discuss/YYYYMMDD_topic.md`，写清：范围、公开接口、输入输出、数据契约、限制、实测状态；
3. 在 [docs/CODE_GUIDE.md](docs/CODE_GUIDE.md) 索引登记一行（索引只放链接，不写功能细节）；
4. 补充或更新 `tests/` 中可单测的逻辑；
5. 至少跑通：

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests
.\.venv\Scripts\python.exe -m pytest
```

**不新增变更文档、或不在索引登记的代码变更，视为未完成，不进入评审。**

### 2.1 开工前必读（按顺序）

1. [docs/DESIGN.md](docs/DESIGN.md) §2–§6：阶段、架构约束、渠道协议、状态机、数据模型；
2. [docs/HANDOFF.md](docs/HANDOFF.md) §1–§2：已定结论、待办与优先级；
3. [docs/CODE_GUIDE.md](docs/CODE_GUIDE.md)：文档索引与历史记录入口；
4. 涉及飞书触发时，读 [discuss/20261126-thread-session-window.md](discuss/20261126-thread-session-window.md)。

### 2.2 改动类型 → 必须更新的文档

| 改动类型 | `docs/` 就地更新 | 其他 |
| --- | --- | --- |
| 新增/修改服务、路由、公开接口 | `DESIGN.md` §3/§5 对应流程 | 新增 `discuss/` 记录；`CODE_GUIDE.md` 登记；补测试 |
| 数据模型、枚举、索引、状态机变化 | `DESIGN.md` §6；`README.md` 数据模型速览 | 新迁移；`discuss/` 记录迁移与不变式；补迁移一致性测试 |
| 飞书触发、投递、权限变化 | `DESIGN.md` §4 | `discuss/` 记录；`README.md` 触发策略同步 |
| 部署方式、端口、依赖变化 | `README.md` 快速开始 | `discuss/` 记录；同步 `Dockerfile` / `docker-compose.yml` |
| 只改文档或索引 | `CODE_GUIDE.md` 登记 | — |
| 只做调研、不改代码 | 不改 `docs/` | 只追加 `discuss/`，标注「设计依据」或「归档」 |

## 3. 文档规范

- 正文用中文；文件名用 ASCII 小写、数字、下划线或连字符。
- 现行文档入口为 `README.md`、`docs/FEATURES.md`、`docs/AI_SERVICE.md`、`docs/DESIGN.md`、`docs/HANDOFF.md`、`docs/CODE_GUIDE.md`；新增当前态专题文档须在 CODE_GUIDE 登记。
- 外部结论必须给来源与核验状态；不得编造 URL、编号或数字。
- 每个关键选择写清：选了什么、为什么、放弃了什么、代价在哪。
- 不确定的写「待确认」或「需讨论」，不要用猜测补全。
- 变更记录不改写历史事实；被取代的文档在顶部标注取代关系。

## 4. 环境规范

- Python 3.12+，只使用项目根目录 `.venv`。
- 依赖变更同时更新 `requirements.txt`（运行时）与 `requirements-dev.txt`（开发）。
- **数据库**：运行时统一 PostgreSQL（`asyncpg`），`DATABASE_URL` 必填并指向实际实例；
  `pytest` 使用临时 SQLite（仅测试依赖 `aiosqlite`），不连接 PostgreSQL。
- **沙箱限制**：本机沙箱内 SQLite 文件 DDL 会报 `no such table`；迁移、启动、pytest 需在沙箱外执行。
- `alembic.ini` 必须保持纯 ASCII：Windows GBK locale 下 configparser 按 locale 读取，含中文会 `UnicodeDecodeError`。
- 基线重建时需清空 PostgreSQL schema 后再 `alembic upgrade head`；旧 SQLite 库 `data/feature_assistant.db` 不再使用。

## 5. 代码风格

- 公开函数与类写清用途；参数、返回值、异常在 docstring 中说明（中文）。
- 使用类型注解；异步路径统一 `async`，不混用同步阻塞调用。
- 一个文件只做一类事；不为未使用功能预建模块、不保留占位实现。
- 优先标准库与现有依赖；新增第三方库必须有明确收益并写入依赖清单。
- 只改与任务相关的代码，不做顺手重构；过时逻辑直接删除，不留兼容壳。
- 时间统一 `common/utils.utcnow()`（naive UTC）；枚举用字符串，不用数据库原生枚举。

## 6. 数据库与迁移

- schema 只由 Alembic 管理；启动只做存在性检查，不 `create_all`。
- 不修改已发布的历史 revision；新变更一律新增 revision（上线前基线重建除外，需在变更文档写明）。
- 部分唯一索引必须同时提供 `sqlite_where` 与 `postgresql_where`。
- 必须维持的不变式（改动前先看 `DESIGN.md` §6.4）：
  1. 入站消息 `(conversation_id, external_message_id)` 唯一；
  2. 提交 `(conversation_id, client_request_id)` 唯一；
  3. 同会话唯一 `COLLECTING` 轮次、唯一 `RUNNING` 轮次；
  4. 单轮次唯一未完结 run；
  5. 同会话唯一未关闭工单；
  6. 群聊 `(channel, external_ref)` 唯一；web `(owner, ACTIVE)` 唯一。
- 失败与租约过期通过新增 `attempt` 表达，不覆盖历史 run。

## 7. 渠道与并发语义

- 群聊：当前为工单群级会话（`chat_id`）与群级 COLLECTING 窗口，跨用户不作废、同会话排队；`thread_ref` 仅用于回复/转人工定位。若未来改为线程级会话，必须同步修改唯一索引、状态机与本文/DESIGN。
- web：单人单活跃会话，latest-wins（旧轮次 `SUPERSEDED`）。
- 同一会话最多一个 `RUNNING` 轮次；`QUEUED` 按 FIFO 领取。
- 渠道入口 3 秒内 ACK，生成一律异步；飞书事件按 `message_id` 幂等。

## 8. 密钥与安全

- `.env`、`.env.production` 不入库；新增配置同步写入 `.env.example` 与 `.env.production.example`。
- 公网暴露时必须配置 `FEISHU_VERIFICATION_TOKEN`；Web 业务接口只接受有效 JWT，不存在开发身份兜底。
- 受控内部服务日志可为排障记录 `chat_id/open_id/union_id`；变更文档、review、公开导出与测试用例中不得出现真实 app secret、API key、token 或真实群/用户 ID。

## 9. 变更记录

- 代码结构、公开接口、行为变化必须新增 `discuss/` 文档并登记索引。
- 本文件变更需在文末记录日期与原因。

| 日期 | 原因 |
| --- | --- |
| 2026-12-08 | 删除 dev_header 身份兜底，明确内部运维 ID 日志范围与公开导出脱敏边界 |
| 2026-12-07 | 补齐 `ai_service/` 目录边界与 DoD：AI-Service 代码变更同样需要变更文档、索引、测试和 ruff 检查 |
| 2026-12-07 | 新增 `docs/FEATURES.md` 功能地图与 `docs/AI_SERVICE.md` 当前态设计，并纳入现行文档入口 |
| 2026-12-07 | 纠正群聊会话口径：当前实现与 DESIGN 均为工单群 `chat_id` 级会话/收集窗口，`thread_ref` 不拆分会话；线程级改造需另行评审 |
| 2026-11-27 | 运行时统一 PostgreSQL：默认连接串、依赖与文档切换到 asyncpg；SQLite 仅保留给 pytest 临时库 |
| 2026-11-26 | 首版：参考 dewu-generative-recall 的 AGENTS 规范，建立目录边界、DoD、文档与环境规范 |
