# HANDOFF：dewu 特征平台助手

> 交接时间：2026-11-26（第 2 次交接）
> 项目路径：`D:\pyproject\dewu-feature-platform-assistant`
> 当前状态：骨架 + Alembic + 自动化测试 + 数据模型 v2（6 表）+ 飞书事件接入/回答投递 +
> **工单群绑定（Phase 1–3）+ 空闲单卡关单 + 失败自动转人工 + 一致性/并发加固 +
> Turn 输入快照 + 飞书生命周期/体验**；
> 网页转人工/双向桥接与 CSAT 为 P2 旧链路；真实检索、SSO 尚未接入。
> 本文用途：把「已定结论、待办、后续替换点」一次性交接给下一个会话/下一位开发者。代码是最终事实，本文与代码冲突时以代码为准。

## 0. 如何接手

### 0.1 把项目作为工作区

上一轮会话的工作目录在项目之外，仅通过绝对路径读写本项目。新会话建议直接在 Trae 中打开：

```text
D:\pyproject\dewu-feature-platform-assistant
```

这样 cwd、文件索引、终端都落在项目内，不再依赖绝对路径。

### 0.2 启动（依赖已安装在项目内 .venv）

```powershell
cd D:\pyproject\dewu-feature-platform-assistant
.\.venv\Scripts\Activate.ps1
python qoder\install_tempdir_hook.py
Copy-Item .env.example .env
# 编辑 .env：把 DATABASE_URL 指向可用的 PostgreSQL
python -m alembic upgrade head
python -m feature_assistant.main
```

默认 `http://127.0.0.1:8000`；运行时统一 PostgreSQL（不再使用 SQLite）。
启动只做 schema 检查，**不再 create_all**；未执行迁移会快速失败并提示 `alembic upgrade head`。
验证：`GET /healthz` 返回 `{"status":"ok",...}`；接口文档 `/docs`。
测试：`python -m pip install -r requirements-dev.txt` 后执行 `python -m pytest`
（pytest 使用临时 SQLite，不连接 PostgreSQL）。
旧版本地库 `data/feature_assistant.db` 不再使用，可自行删除。
生产部署：见 `20261126-docker-deploy.md`（Docker Compose + PostgreSQL，单实例，迁移随容器启动执行）。

### 0.3 建议阅读顺序

1. `docs/DESIGN.md`：设计文档 v3（数据模型 v2、渠道架构、功能流程、状态机、参考实现）
2. `discuss/20261126-data-model-redesign.md`：模型重设计依据、取舍、迁移与不变式
3. `discuss/20261126-data-model-v2-implementation.md`：本次落库记录（迁移、代码、测试结果）
4. `discuss/20261126-vendor-ai-research.md`：厂商公开实践调研与轻量方案复核
5. `discuss/20261126-channel-iteration-design.md`：渠道方案与飞书交互协议细节
6. `discuss/20261126-thread-session-window.md`：飞书触发最终口径
7. `discuss/20261126-csat-handoff-timeout-research.md` + `20261126-handoff-csat-reminder-implementation.md`：
   转人工、两段式超时与满意度的调研与实现记录
8. `README.md`：目标、边界、接口示例、文档地图
9. 本文 `docs/HANDOFF.md`：已定结论、待办、替换点
10. `AGENTS.md`：协作规范（写代码前必读）
11. `feature_assistant/schemas.py`：数据契约（含 Citation / AssistantReply）
12. `feature_assistant/models/models.py`：6 张表（DESIGN §6 已落库）
13. `feature_assistant/services/run_service.py`：收集窗口 / 租约 / attempt / 结算
14. `feature_assistant/services/answer_service.py` + `infrastructure/`：AI 接入点

## 1. 已定结论

### 1.1 范围与边界

- 本轮只做**项目骨架**，不做 AI 集成、不接真实知识源、不造假数据。
- 服务对象：算法、产品同学；问题分三类：特征口径、特征查询、接入用法。
- 后续知识源：飞书文档、历史工单、人工答疑记录、代码实现、接口文档，统一进 RAG。
- 不初始化 git 仓库、不提交（下一轮是否初始化由项目负责人决定）。

### 1.2 技术选型

- Python 3.12+、FastAPI、SQLAlchemy 2.0 async、Pydantic v2、pydantic-settings。
- 分层沿用参考项目习惯：`routers / services / models / worker / infrastructure / common`，入口为 `feature_assistant/main.py`。
- 运行时统一 PostgreSQL（asyncpg）；`pytest` 使用临时 SQLite（aiosqlite，仅测试依赖）。
- 时间统一为 **naive UTC**（`common/utils.utcnow()`），避免 aware/naive 混用报错。
- 建表与变更由 **Alembic** 管理（`migrations/`），启动只检查表是否存在，不做 `create_all` / `drop_all`。
- `alembic.ini` 必须保持纯 ASCII：Windows GBK locale 下 configparser 按 locale 读取，含中文会直接报 UnicodeDecodeError。

### 1.3 数据模型（v2，6 张表）

完整字段、索引与枚举见 `DESIGN.md` 第 6 节；初始迁移 `52d84575eeb7`，
解决/提醒/满意度字段迁移 `9a3c7f1b2d4e`。

| 表 | 作用 | 关键字段 |
| --- | --- | --- |
| `conversations` | 会话 | `channel`、`external_ref`、`owner_user_id`、ACTIVE/RESOLVED/CLOSED、`resolution`、`handoff_ref`、`next_reminder_at`、`csat_score` |
| `messages` | 逐条消息 | `direction`、`sender_type`、`external_message_id`(幂等)、`status`、`reply_external_message_id`、`delivery_chat_id` |
| `turns` | 轮次 | `status`、`merged_question`、`collect_until`、`client_request_id`、`superseded_by_turn_id` |
| `runs` | 执行 attempt | `attempt_no`、`status`、`available_at`、`locked_until`、`answer_message_id` |
| `tickets` | 工单 | `category`、`priority`、`status`、`resolved_at`、可关联 conversation/turn/message |
| `citations` | 引用 | `run_id`、来源/版本/片段快照、`rank` |

已定取舍：

- 建 `messages` 表：群聊碎片、多参与方、人工插话、知识回流需要逐条留痕。
- 参与者从 messages 派生（sender_type/sender_ref），不单独建表。
- 群聊静默窗口落库为 `turns.status=COLLECTING` + `collect_until`，重启不丢。
- `runs` 1:N attempt：失败/租约过期新建下一次执行，历史不覆盖。
- 回答是 outbound message（`runs.answer_message_id`），引用拆 `citations` 表。
- `run_steps`、`knowledge_sources`/`knowledge_documents` 暂不建表，功能落地时迁移新增。

### 1.4 状态机与串行语义

```text
Turn: COLLECTING -> QUEUED -> RUNNING -> COMPLETED
                            \-> FAILED
      QUEUED/RUNNING --(web 新提问)--> SUPERSEDED

Run:  QUEUED -> RUNNING -> SUCCEEDED
                        \-> FAILED / EXPIRED（追加下一次 attempt；达到上限则 Turn FAILED）
                        \-> CANCELLED（轮次作废，结算丢弃结果）

Ticket: OPEN -> IN_PROGRESS -> WAITING_USER -> RESOLVED -> CLOSED
```

同一会话的限制：

1. 最多一个 `COLLECTING` 轮次、一个 `RUNNING` 轮次（部分唯一索引）；
2. 群聊新轮次在 `QUEUED` 排队，不跨用户作废；
3. web 新提问把旧的非终态轮次置 `SUPERSEDED`，未领取 run 置 `CANCELLED`；
4. 执行中的 run 结算时发现轮次已作废，结果整体丢弃。

### 1.5 执行 worker

- 单进程轮询，启动于 FastAPI lifespan；`WORKER_ENABLED=false` 可关闭。
- `run_once` 依次执行：关闭到期 COLLECTING → 回收过期 RUNNING（`EXPIRED` + 下一次 attempt）
  → 工单群空闲单卡扫描（`ReminderService`）→ 领取 QUEUED attempt（CAS + 租约；同会话已有 RUNNING 则跳过）。
- 成功：写回答消息（web `SENT`，飞书 `PENDING` 待渠道发送）+ citations，run `SUCCEEDED`，turn `COMPLETED`。
- 失败：run `FAILED`；`attempt_no < max_attempts` 时新建下一次 run（`available_at` 退避），否则 turn `FAILED`。
- 生成后校验：空回答、引用不在本次检索结果中 → 抛错，按失败流程处理。
- 当前模型与检索都是占位：回答固定为「【占位回答】...」，`citations` 恒为 `[]`。

### 1.6 API 与安全边界

- `POST /api/v1/chat/messages` 返回 202 + `turn_id` / `message_id`，回答异步生成，轮询 `GET /api/v1/chat/turns/{id}`。
- `PATCH /api/v1/chat/conversations/{id}/status`：ACTIVE / RESOLVED / CLOSED；关闭时取消未执行轮次。
- `POST /api/v1/chat/conversations/{id}/handoff`：网页转人工，建工单 + 通知群 + 暂停 AI。
- `POST /api/v1/chat/conversations/{id}/messages`：转人工期间网页消息桥接到飞书线程。
- `POST /api/v1/chat/conversations/{id}/resolve`、`/csat`：确认解决与满意度 1–5 分。
- `POST /api/v1/channels/feishu/events`：飞书事件回调，校验后同步落库再 ACK；落库失败返回 500 由飞书重试；`CLOSED` 会话返回 200 并落提示。
- 另提供会话列表/详情、轮次详情、工单列表/详情（只读、只展示 BOUND）；全部校验资源归属（跨用户 404）。
- `POST /api/v1/internal/feishu/ticket-groups/bind`：特征平台机器人建群回调，服务间 HMAC 签名
  （`X-Service-Name/Timestamp/Nonce/Signature`，默认 300 秒偏差、600 秒 nonce 去重）。
- 鉴权为本地占位：`X-User-Id` 请求头，缺省 `dev-user`；`AUTH_MODE=disabled` 时固定 `dev-user`。
- **任何传入的 X-User-Id 都会被信任，仅限本地开发**，上线前必须替换。
- CORS 使用显式 `CORSMiddleware` 导入与配置，已用预检请求验证。

### 1.7 早期参考项目缺陷规避（模型 v2 已不沿用其结构）

- CORS：中间件已正确导入并注册。
- 鉴权：缺失身份返回 401，不存在「无角色要求却恒 403」的逻辑。
- 初始化：建表交给 Alembic，启动只做 schema 检查，不 `drop_all`；缺表时快速失败并提示迁移。
- AI 结果：必须经 `schemas.AssistantReply` 校验后才落库，不传裸 dict。
- 数据模型：v2 已完全重做，不再参考该项目的会话/轮次表结构。

### 1.8 已做过的验证（2026-11-26）

实际启动两个实例验证，验证用数据库已清理：

- `GET /healthz` 200，数据库连通正常。
- 提问 202 → worker 约 0.5s 内完成：turn `COMPLETED`、run `SUCCEEDED`、`attempt=1`、`citations=[]`。
- 同会话连续提问：首轮 `SUPERSEDED`，其 run `CANCELLED`；次轮正常。
- 工单创建/列表/改状态 201/200；跨用户访问轮次、工单均 404。
- CORS 预检 200，返回正确 `Access-Control-Allow-Origin`。
- 连续两次初始化建表后原会话/工单仍在（确认未清库）。
- 中文内容在 SQLite 中为正确 UTF-8。
- **未做**故障注入验证：真实失败重试、租约过期重领、worker 崩溃恢复目前只有代码路径，没有实测记录。

**2026-11-26 第 2 轮补充验证：**

- `python -m pytest`：16 个用例全部通过，覆盖问答主链路与 CORS、插话作废（PENDING / RUNNING）、
  失败重试与重试间隔、租约过期重领、资源归属校验、迁移与模型一致性、启动 schema 检查。
- `alembic upgrade head` -> `downgrade base` -> `upgrade head` 往返成功。
- 未迁移启动会快速失败并明确提示 `alembic upgrade head`；迁移后启动、提问、worker 结算正常。
- 故障注入中的真实重试/租约过期已由测试覆盖（进程内），但未做多进程并发争抢验证。
- 沙箱内 SQLite 文件 DDL 会报 `no such table`（标准库 `sqlite3` 最小用例可复现），属沙箱文件系统限制；
  启动服务与跑测试需在沙箱外执行。

**2026-11-26 第 3 轮（数据模型 v2 落库）：**

- Alembic 基线重建为 `52d84575eeb7`（6 张表 + 部分唯一索引）；`downgrade base` -> `upgrade head` 往返与 `alembic check` 通过。
- `python -m pytest`：22 个用例全部通过，覆盖消息幂等、COLLECTING 合并、会话串行、
  run attempt 重试与退避、租约 EXPIRED 追加、web 作废、引用校验与落库、工单状态机、归属、迁移一致性。
- 启动冒烟：web 提问 -> `COMPLETED`（2 条消息、1 个 run）；飞书入参 -> `COLLECTING`，
  窗口到期后 -> `COMPLETED`。
- 飞书渠道接入层**在第 3 轮时**未实现（回答停留 PENDING）；第 4 轮已补事件与投递，见下。

**2026-11-26 第 4 轮（飞书接入与投递）：**

- 新增 `channels/feishu`：事件回调（URL 校验、@ 触发、追问窗口、`message_id` 幂等）、
  `FeishuClient` 回复、`DeliveryService` 投递与退避重试。
- 新增会话生命周期接口（ACTIVE/RESOLVED/CLOSED）与关闭时取消未执行轮次。
- `MODEL_PROVIDER=openai_compatible` 可接 OpenAI 兼容接口（需 `MODEL_API_KEY`）。
- `python -m pytest`：**35 passed**；迁移 `upgrade -> downgrade base -> upgrade` 与 `alembic check` 通过。

**2026-11-26 第 5 轮（混合触发）：**

- 追问判定改为「同线程 + 同提问者 + 会话 ACTIVE + 机器人最近回答在 10 分钟内」，
  修复连续追问被丢弃的问题；其他参与者仍需 @。
- 新增「结束 / 结束会话 / 不用了 / 停止」：置会话 RESOLVED、取消未执行轮次；再次 @ 重新开启。
- `python -m pytest`：**38 passed**；`ruff` 全绿。

**2026-11-26 第 6 轮（线程级 session window）：**

- 工单群白名单 `FEISHU_WORK_ORDER_CHAT_IDS` 内的发起人免 @（含首条消息）；
  其他人仅 @；线程级 session window（默认 30 秒静默）关闭窗口。
- 新增 `/收集` 开启/重开、`/结束` 关闭；多人同窗按 `[发送者] 内容` 标注。
- 取消 10 分钟/3 轮窗口，窗口由静默间隔与 `/结束` 控制。
- `python -m pytest`：**41 passed**；`ruff` 全绿。

**2026-11-26 第 7 轮（转人工 / 超时 / 满意度）：**

- 参考 Chatwoot（CSAT 时机与模型）、Zammad（pending reminder / pending close）、FreeScout（关闭归属），
  实现网页转人工 + 飞书线程双向桥接、两段式超时、满意度与卡片回调。
- 新增迁移 `9a3c7f1b2d4e`：会话解决/提醒/CSAT 字段，消息桥接目标字段。
- 新增 `services/handoff_service.py`、`csat_service.py`、`reminder_service.py`、`channels/feishu/cards.py`。
- `python -m pytest`：**53 passed**；`ruff` 全绿；`upgrade -> downgrade base -> upgrade` 与 `alembic check` 通过。
- 未做：飞书测试企业联调，卡片 JSON 与 `card.action.trigger` 的真实字段仍需核验。

**2026-11-26 第 8 轮（一致性加固）：**

- 失败自动转人工：`run_service.finish` 重试耗尽时复用 `HandoffService.escalate` 建工单、置
  `handoff_at`、通知工单群并给用户发告知消息；群聊已在通知群时不重复发卡片。
- 收集窗口原子封口：关闭与追加都改为同行条件 UPDATE，只有一方成功；冲突方新建轮次，
  消除“消息挂上但未合并”。
- 飞书事件改为同步落库后再 ACK，失败返回 500 交给飞书重试；`message_id` 幂等不变。
- 投递前 join turn，`SUPERSEDED` / `CANCELLED` 轮次的出站消息置 `CANCELLED` 不再发送；
  `load_history` 把 `SUPERSEDED` 的问题作为纯 `Q:` 带入下一轮上下文。
- `python -m pytest`：**60 passed**；`ruff` 全绿；无新增迁移（仅新增字符串枚举值）。

**2026-11-27 第 9 轮（并发加固）：**

- 幂等：会话/消息插入捕获 `IntegrityError`，回退查询已创建结果；并发重复事件只落一条。
- 转人工：取消排队轮次时逐条发告知；`relay_group_message` 放宽到 `RESOLVED`；
  `CLOSED` 拒绝时落库原消息 + BOT 提示并把渠道入口改为 200。
- CAS 抢占：`expire_stale_runs`、`ReminderService` 改条件 UPDATE；投递新增 `SENDING`
  状态 + 2 分钟租约；web `ask` 用会话行锁 + 进程内 asyncio 锁串行化 latest-wins；
  SQLite 连接设置 `busy_timeout=5000`。
- 事件语义：新增迁移 `c4a8e1f9d2b7`（`messages.event_time`），合并按事件时间排序；
  非文本消息落库并回复「暂不支持」，不再静默丢弃。
- `python -m pytest`：**70 passed**；`ruff` 全绿；迁移往返与 `alembic check` 通过。

**2026-11-27 第 10 轮（运行时切 PostgreSQL）：**

- `Settings.database_url` 默认改为 PostgreSQL（`asyncpg`），不再回落 SQLite；
  `requirements.txt` / `pyproject.toml` 运行时依赖同步，`aiosqlite` 仅保留在 dev 依赖。
- `pytest` 仍使用临时 SQLite（仅测试），70 passed；`.env.example`、README、DESIGN、AGENTS 同步。
- **待验证**：本机无 PG 实例，未跑 PG 下的迁移、启动与端到端冒烟；需按实际
  `DATABASE_URL` 补跑 `alembic upgrade head`、`alembic check` 与一次问答/投递链路。

**2026-11-27 第 11 轮（Turn 输入快照）：**

- 新增 `turn_messages`（迁移 `d8f2a4c6b1e9`）：封口时与 `merged_question` 用同一份
  非空入站消息列表写入，记录 position / sender / 80 字 excerpt。
- `TurnDetail` 增加 `input_messages`；封口、快照与 Turn 状态更新在同一事务。
- 飞书回答前展示「回复你的消息 / 已综合你的 N 条消息」摘要，多人带发送者；
  最多 5 条；reply 目标改为该 Turn 最后一条入站消息。
- `python -m pytest`：**74 passed**；`ruff` 全绿；迁移往返与 `alembic check` 通过。

**2026-11-27 第 12 轮（飞书生命周期与体验）：**

- `FEISHU_BOT_OPEN_ID` 未配置时不再把任何 @ 当成 @ 机器人，避免误触发。
- 新增撤回事件 `im.message.recalled_v1`：消息置 `RECALLED`，未封口 Turn 合并时跳过；
  飞书无公开编辑事件，编辑暂不同步。
- 转人工线程的图片/文件以 `[图片]/[文件]` 占位桥接到网页。
- 自动转人工后群聊也暂停 AI，提示“发送 /收集 可恢复 AI”；`/收集` 清 `handoff_at`。
- 多 Turn 领取按 `coalesce(first_message_at, created_at)`，乱序事件保持真实顺序。
- 收到消息异步加 `OK` 表情回执；第一次失败且还会重试时发“正在重试”提示。
- AI 回答改为卡片（摘要 + 正文 + 引用 + 有帮助/没帮助）；新增 `messages.feedback`
  （迁移 `f1a3b5c7d9e2`），卡片回调仅发起人可写。
- 新增 `/api/v1/metrics` 进程内计数；`finish` 记录 run/turn/attempt/耗时日志。
- `python -m pytest`：**83 passed**；`ruff` 全绿；迁移往返与 `alembic check` 通过。

**2026-11-27 第 13 轮（飞书体验细化）：**

- 回执从 `OK` 改为 `EYES`（👀）；重试文案改为“第一次生成失败，正在重试”。
- AI 回答卡片用折叠面板展示“已综合 N 条消息”；单条不展示摘要。
- 输入消息按 `1. 发送者：摘要` 传给模型，prompt 要求用 `[序号]` 标注依据。
- 多人线程优先 reply 发起人最后一条；无发起人消息时回退全局最后一条。
- 新增通讯录姓名查询（`contact/v3/users` + 缓存），失败回退 open_id。
- 长回答按 ≤2000 字分段；引用渲染为可点击链接；流式更新仍未实现。
- 指标扩展：ACK/窗口/排队/生成/CSAT 时延与成功率；新增 trace 接口
  `GET /api/v1/chat/traces/{message_id}`。
- `python -m pytest`：**87 passed**；`ruff` 全绿；无新增迁移。

**2026-11-27 第 14 轮（移除飞书群白名单）：**

- 背景：工单群由机器人在大群 @ 后动态创建（群名 `工单-XXX`，每天大量），无法维护固定群 ID。
- 删除 `FEISHU_WORK_ORDER_CHAT_IDS` 配置与代码判断；触发范围改为机器人所在的所有群。
- 任意群线程首条消息免 @；发起人 ACTIVE 期间续聊免 @；其他人仍仅 @。
- 群聊转人工在当前群提示；`FEISHU_HANDOFF_CHAT_ID` 仅作为 web 会话通知群兜底。
- 测试 **88 passed**；`ruff` 全绿；无迁移。

**2026-11-27 第 15 轮（飞书长连接事件入口）：**

- 新增 `FEISHU_LONG_CONNECTION_ENABLED`（默认 false）与 `channels/feishu/longconn.py`：
  开启后应用主动连飞书 WebSocket 网关，不再依赖公网 Request URL 与临时隧道域名。
- SDK 消息接收、撤回、卡片回调三类事件还原为 webhook 事件字典，复用 `process_feishu_event`；
  处理完成（落库）后才 ACK，失败向上抛出由飞书重试。
- 新增依赖 `lark-oapi==1.9.0`（要求 `websockets<16`，锁文件同步降到 15.0.1）。
- 官方约束：仅企业自建应用；事件 3 秒内处理完（等待上限 2.5 秒）；后台须先有客户端在线
  才能保存长连接订阅方式；事件配置与回调配置需分别切换。
- 测试 **92 passed**；`ruff` 全绿；无迁移。

**2026-11-27 第 16 轮（版本与关键日志）：**

- 版本号升到 **0.2.0**；`/healthz` 返回 `version`、`feishu_event_mode`、`feishu_long_connection`。
- 启动日志 `[启动] 版本=... 飞书事件入口=...`；长连接线程、事件注册、握手等待、处理耗时均有日志。
- 事件入口与触发判定增加 `message_id / chat_id / mentioned / thread_start` 日志，便于核对链路。
- 测试 **92 passed**；`ruff` 全绿；无迁移。

**2026-11-27 第 17 轮（精简 Docker 部署）：**

- 新增 `deploy.sh`：`docker compose build` → `up -d --force-recreate app` → 轮询 `/healthz`
  校验版本；失败打印日志并非 0 退出。
- compose 构造参数内置默认 PyPI 镜像；PostgreSQL 数据改为宿主机目录
  `/opt/feature-assistant/pgdata`（与虚拟机 SELinux 修复一致），不再依赖手工改 compose。
- 更新流程统一为「覆盖解压 + `bash deploy.sh`」，不再手工拷贝子目录。
- 测试 **92 passed**；`ruff` 全绿；无迁移。

**2026-11-27 第 18 轮（飞书事件诊断日志）：**

- 版本号升到 **0.2.1**；镜像 tag 同步为 `dewu-feature-platform-assistant:0.2.1`。
- 长连接入口记录每个到达的事件（type/event_id/message_id）；解析过滤、@ 不匹配、
  触发拒绝、指令、提问入队、worker 领取与生成、飞书投递均补日志。
- 只加日志，不改行为；无迁移。
- 测试 **92 passed**；`ruff` 全绿。

**2026-11-27 第 19 轮（卡片原地更新）：**

- 版本号升到 **0.2.2**；镜像 tag 同步为 `dewu-feature-platform-assistant:0.2.2`。
- 飞书卡片回调返回 `card` 更新：点「已解决」原卡片变成满意度评分卡，点分数后
  变成「感谢评价」静态卡；不再新建满意度卡片消息。
- `resolve(csat_in_place=True)` 只记录 `csat_requested_at`，网页/API 解决路径不变。
- 长连接与 HTTP 回调两条路径共用同一卡片更新响应。
- 测试 **93 passed**；`ruff` 全绿；无迁移。

**2026-11-28 第 20 轮（db seccomp 配置随包）：**

- `docker-compose.yml` 的 `db` 服务内置 `security_opt: seccomp:unconfined`，
  修复 CentOS 7 旧内核下 PostgreSQL 容器无法启动的问题。
- 根目录与部署包同步，`DEPLOY.md` 补充说明，覆盖解压后不再需要手工修改。
- 仅 db 生效，app 保留默认 seccomp；无代码与迁移变更，版本仍为 0.2.2。

**2026-11-28 第 21 轮（项目临时目录固定）：**

- 新增根目录 `sitecustomize.py`，在项目根目录启动 Python 时把 `TMP`、`TEMP`、`TMPDIR`
  和 `tempfile.tempdir` 固定到 `qoder/tmp`，避免 Qoder 沙箱拒绝系统临时目录后回退到根目录。
- 新增 `qoder/install_tempdir_hook.py`，把启动加载器安装到项目 `.venv/Lib/site-packages`；
  重建虚拟环境后需重新执行一次。已同步 `.gitignore` 与 `.dockerignore`。
- 新增 `tests/test_tempdir_config.py`；测试 **95 passed**，`ruff` 全绿；无迁移。

**2026-11-28 第 22 轮（缺陷审查修复）：**

- 版本号升到 **0.2.3**；镜像 tag 同步为 `dewu-feature-platform-assistant:0.2.3`。
- 执行租约改为 `max(RUN_LEASE_SECONDS, MODEL_TIMEOUT_SECONDS + 30)`，模型超时内不会被误回收。
- 投递重构：抢占与状态回写用短事务，飞书 HTTP 调用不占用数据库连接；`SENDING` 最后一次崩溃
  在租约到期后置 `FAILED`。
- web latest-wins：`finish` 与 `supersede/cancel` 都用条件 UPDATE 抢占 `RUNNING`，旧执行不再覆盖已作废轮次。
- 租约耗尽与普通模型失败一致：自动建工单、置转人工并告知用户。
- 转人工取消轮次的告知消息不再绑定已取消 turn，投递层不会将其作废。
- 姓名查询限时 1 秒；生成回答只保留实际标注 `[S序号]` 的引用，输入消息统一标注 `[M序号]`。
- HTTP 飞书事件支持 Encrypt Key：校验 `X-Lark-Signature` 并 AES-256-CBC 解密；启动告警 dev_header / 空 token。
- 启动校验 `alembic_version` 与迁移 head 一致。
- 测试 **104 passed**；`ruff` 全绿；无迁移。

**2026-11-29 第 23 轮（飞书回执参数修复）：**

- 虚拟机生产数据库与飞书链路已联通；本次修复不需要额外日志，错误信息已直接定位到非法 `emoji_type`。
- 回执从 `EYES` 改为飞书合法的 `Typing`；`FeishuClient.add_reaction` 默认值同步改为 `Typing`。
- 新增回归测试，分别锁定事件调度参数与 reaction 请求体；无数据库迁移。
- 测试 **106 passed**；`ruff` 全绿。
- 已生成发布包 `dist/feature-assistant-deploy-20261129.zip`：61 个文件、101,615 字节，zip 完整性通过；不含真实配置、测试或缓存。

**2026-11-29 第 24 轮（提醒延迟与显式解决）：**

- 生产日志确认 `resolve_confirm` 与 `csat_submit` 回调正常；重复提醒源于回答后 30 分钟自动提醒口径过早。
- 首次提醒默认改为 **180 分钟（3 小时）**，并增加 **120 分钟（2 小时）下限**；旧环境配置 30 分钟也会按 120 分钟执行。
- 新增 `/解决` 与 `@机器人 解决`（兼容「已解决」）命令：仅发起人可执行，立即确认解决、取消未执行轮次并发起满意度，不产生新问题轮次。
- 新增回归测试覆盖提醒下限与显式解决命令；测试 **108 passed**，`ruff` 全绿；无数据库迁移。
- 既有 `20261129` 发布包未包含本轮改动，生产部署前需重新打包。

**2026-12-02 第 25 轮（工单群绑定 Phase 1–3）：**

- 迁移 `b3e7d1c9a5f2`：`tickets` 增加 `chat_id/group_name/bind_status/bind_source/bound_at`，
  `owner_user_id` 改可空，新增部分唯一 `uq_tickets_chat_id`；历史工单不迁移。
- 新增 `TicketGroupService`：三路信号按 `chat_id` 收敛到 PENDING；建群回调绑定 owner 并创建会话；
  owner 不可变、重复绑定幂等；群解散/助手被移出关闭工单与会话。
- 新增服务间回调接口与 HMAC 鉴权（时间戳偏差 + nonce 去重）；未配置密钥直接 401。
- 飞书群聊改为「无绑定不建会话」；`external_ref=chat_id`；owner 全收、其他人 @；删除文字关单命令。
- 关单改为空闲「是否解决」单卡：每工单一次、新消息不重发、无点击不自动关单；工单群 CSAT 关闭。
- 删除 `POST /api/v1/tickets` 与 `PATCH /api/v1/tickets/{id}/status`；工单列表/详情只读且只展示 BOUND。
- 测试 **111 passed**；`ruff` 全绿。未在真实租户联调回调签名与卡片渲染。

## 2. 待办

### P0（下一轮优先）

1. **知识源盘点与入库规范**
   - 明确每类来源的 `source_type`、稳定 `source_id`、`title`、`doc_version` 取值口径。
   - 飞书文档版本如何定（docx revision / 人工维护版本号）需拍板。
   - 产出：知识源清单 + 引用元数据规范 + 增量更新方式。
2. **接入真实检索**
   - 实现 `RetrievalProvider`，返回 `list[Citation]`，每条必须有 `doc_version`。
   - 建议先做「飞书文档 + 历史工单」两类，再扩答疑记录/代码/接口文档。
3. **接入真实模型** —— 已完成 provider 装配
   - 已实现 `OpenAICompatibleChatModel`；配置 `MODEL_PROVIDER=openai_compatible` + `MODEL_API_KEY` 即可。
   - 剩余：按实际模型服务补超时/错误分类压测；真实检索仍需接入。
4. **引用强制策略（需拍板）**
   - 口径类回答是否必须至少一条 citation；无引用时是拒答、降级提示，还是自动建工单。
   - 建议：无引用时明确提示「无法确认」，并允许一键转工单。
5. **数据库迁移** —— 已完成
   - Alembic 基线已重建为模型 v2（6 张表与部分唯一索引）；启动只做 schema 检查。
   - 剩余：PostgreSQL 下验证 JSON / 部分唯一索引 / 时间字段；后续变更统一新增 revision。

6. **轻量方案加固（2026-11-26 设计复核结论）**
   - 依据：`20261126-vendor-ai-research.md`（厂商公开实践对照）。
   - 消息幂等：入站 `UNIQUE(conversation_id, external_message_id)`；提交幂等 `UNIQUE(owner_user_id, client_request_id)`。
   - 生成后校验：引用必须来自本次检索、回答非空且不过短，可选 grounded / 置信度；失败策略待拍板。
   - 过期 `RUNNING` 清理：由新模型统一为 run `EXPIRED`，按 attempt 生成下一次执行。
   - P1：指标与离线评测集、信任层基础能力（PII / 注入 / 毒性 / 审计）、异步渠道会话 FIFO。
7. **渠道迭代方案（2026-11-26 草案，待拍板）**
   - 方案 A（Phase 1）：飞书工单群内 AI 先答、人工兜底（Moveworks Channel Handoff / JSM Virtual Agent / 飞书 aily 同型）；
   - 方案 B（Phase 2）：网页聊天窗口（引用展示、一键转工单、反馈 UI）。
   - 群聊：工单群白名单内发起人免 @（含首条），其他人仅 @；线程级 session window
     （默认 30 秒静默）、多人消息按发送者标注、`/收集` / `/结束`、跨用户不作废、一问一线程。
   - 权限依赖：收 @ 消息（`im:message.group_at_msg`）与发消息（`im:message:send_as_bot`）为常规权限；
     发起人免 @ 与工单群会话沉淀依赖**敏感权限 `im:message.group_msg`**。
     ~~还需配置工单群白名单 `FEISHU_WORK_ORDER_CHAT_IDS`~~（已由第 14 轮取代：去掉白名单，
     按机器人所在群触发；动态工单群无法维护固定 ID）。
   - 工单分类建议扩展 `DEV_REQUEST / ONBOARDING / ACCESS_REQUEST / DATA_ISSUE`，先用历史工单验证 60% 咨询占比再定终版。
   - 详见 `20261126-channel-iteration-design.md`（含六项待拍板）。
   - 已实现：事件回调、发起人免 @ / 其他人 @ 触发、回复投递与重试、会话生命周期、
     提醒/满意度交互卡片、网页转人工桥接；剩余事件加密/签名、回答正文卡片、流式更新。
8. **数据模型 v2 落库 —— 已完成（精简版 6 表）**
   - 迁移 `52d84575eeb7`：conversations / messages / turns / runs / tickets / citations。
   - 已实现：消息幂等、COLLECTING 窗口、会话串行、run 1:N attempt、租约 EXPIRED、引用拆表、工单状态机。
   - 精简决定：参与者从 messages 派生；run_steps 与知识源表暂不建，功能落地时迁移新增。
   - 剩余：飞书渠道接入层、真实检索/模型、PostgreSQL 验证。

9. **飞书工单群模型改造（2026-12-02 Phase 1–3 已实施；P0）**
   - 工单群 = 工单 = 会话 1:1；飞书路径由值班群的「特征平台机器人」建群，回调本服务传入 `chat_id` + 提问者 `open_id`；本服务收到回调即绑定。
   - 先落 `PENDING` 工单；回调、群事件、首条消息按 `chat_id` 收敛到同一工单，不允许各建一个；`summary` 保持非空，PENDING 写占位值。
   - 没有工单绑定的群不建会话；删除任意顶层消息懒创建和群聊 `/收集` 新建会话。
   - 不做兜底绑定：AI 助手只出现在工单群（部署前提），owner 只来自回调，不从群消息推断。
   - 工单群读全群消息：绑定 owner 所有消息都接收，其他成员必须 @ 才响应；`im:message.group_msg` 已具备并实测可用。
   - 关单只保留空闲「是否解决」卡片，点击「已解决」关单；删除 owner 文字命令关单；无点击不自动关单；群解散/被移出仍关单。
   - CSAT 保留代码与字段但默认开关关闭；角色区分留到后续。
   - 迁移仅 DDL，不处理历史工单；网页聊天窗与转人工整体 P2。
   - 详见 `discuss/20261202-ticket-group-binding-design.md`（取代 20261129 多渠道设计稿，旧稿已归档）。

### P1

10. **身份与角色**：SSO/JWT 替换 dev header；补算法/产品/客服/管理员角色与工单权限。
11. **工单闭环**：客服侧列表、领取、回复、关闭；与轮次/回答关联展示；自动建单策略。
12. **测试** —— 已完成基础覆盖
    - `pytest + pytest-asyncio + httpx`，临时 SQLite（仅测试）+ 真实 Alembic 迁移建表，不污染运行库。
    - 已覆盖（41 个）：消息/事件幂等、COLLECTING 合并、会话串行、attempt 重试/退避、
      租约 EXPIRED、web 作废、引用校验/落库、工单状态机、归属、飞书发起人免@/多人标注/
      结束与 /收集/投递、会话生命周期、迁移一致性、CORS。
    - 剩余：多进程并发争抢、飞书加密事件与卡片、PostgreSQL 回归。
13. **并发约束**：同一用户 ACTIVE 会话唯一、提交幂等键，随模型 v2 落地。
14. **会话生命周期**：关闭/超时策略随 ConversationStatus ACTIVE/RESOLVED/CLOSED 落地。

### P2

15. worker 从轮询换消息队列；保留领取/结算语义。
16. 可观测性：结构化日志、步骤级轨迹（按需新增 run_steps）、失败率、引用命中率、工单转化率。
17. 限流、审计、知识源权限继承（不同用户可见文档范围可能不同）。

## 3. 后续替换点（按文件）

| 位置 | 现状 | 替换为 | 约束 |
| --- | --- | --- | --- |
| `feature_assistant/infrastructure/model_client.py` | placeholder + `OpenAICompatibleChatModel` | 按实际模型服务调 prompt/超时/错误分类 | 必须返回 `AssistantReply`，引用只来自检索 |
| `feature_assistant/infrastructure/retrieval.py`（`PlaceholderRetrieval`） | 返回空引用 | 混合检索（飞书/工单/代码/SQL） | 返回 `list[Citation]`，每条带 `doc_version` |
| `feature_assistant/services/answer_service.py`（`build_answer_service`，约 L33） | 只允许 placeholder | 按 provider 配置装配实现 | 保持 `AnswerService.answer` 签名不变 |
| `feature_assistant/common/settings.py`（`model_provider` / `retrieval_provider`，约 L47-48） | 仅 `placeholder` 字面量 | 扩展枚举与配置 | 新配置项同步写入 `.env.example` |
| `feature_assistant/services/auth.py`（`resolve_current_user`，约 L15）、`dependencies.py`（`get_current_user`，约 L18） | dev header | 公司 SSO/JWT/网关身份，补角色 | 路由层依赖 `CurrentUser`，尽量不改路由 |
| `feature_assistant/infrastructure/db.py`（`init_db`） | schema 存在性 + `alembic_version` 与 head 一致性检查，不做建表 | 如需更细的列/索引校验可扩展 | 启动失败信息必须保留迁移指令 |
| `feature_assistant/worker/run_worker.py`（`RunWorker`，约 L20） | 进程内轮询 | 队列消费者 | 复用 `RunService.claim_next` / `finish` |
| `feature_assistant/models/models.py` | 模型 v2（6 表 + 部分唯一索引）已落库 | run_steps、知识源登记表按需迁移新增 | 不为未使用功能预建表 |
| `feature_assistant/schemas.py`（`Citation`） | 已含来源/版本/score | 可扩 `section`、`effective_date` | 与 `citations` 快照字段保持一致 |
| `channels/feishu/` | 事件回调（含加密/验签）、长连接、触发判定、回复投递、提醒/满意度卡片与卡片回调已实现 | 流式更新 | 落库后 ACK、`message_id` 去重、reply 到线程 |

## 4. 注意事项与已知坑

- **沙箱与测试**：本机沙箱内，pytest 的临时 SQLite 文件 DDL 会报 `no such table: main.xxx`；
  执行迁移、启动与 pytest 都需要在沙箱外运行。运行时的 PostgreSQL 不受此限制。
- **alembic.ini 编码**：必须保持纯 ASCII。Windows GBK locale 下 Alembic 用 `encoding="locale"` 读取 ini，含中文会 UnicodeDecodeError。
- **环境特定**：Qoder 沙箱拒绝系统 `TEMP` 目录时，Python 曾回退到项目根目录并留下随机 `blat` 文件；现已通过项目 `.venv` 启动钩子固定到 `qoder/tmp`，重建 `.venv` 后需重新运行 `python qoder/install_tempdir_hook.py`。
- **PowerShell 5 中文**：手工测试时请求体需用 UTF-8 字节并声明 `charset=utf-8`，否则中文会变成 `?`；控制台显示乱码不代表库内错误，可用 Python 直接读库核对。
- `.venv/` 已存在并装好依赖，已被 `.gitignore` 忽略；是否随项目保留由负责人决定。
- `data/` 为空目录，迁移与启动会生成数据库；不要提交数据库文件。
- 当前 worker 在 API 进程内，单实例假设；多实例部署前必须先补 CAS 之外的并发验证与唯一约束。
- 飞书未配置应用凭据时回答与卡片停留在 `PENDING`；HTTP 加密/验签已支持（`FEISHU_ENCRYPT_KEY`），流式更新尚未实现。
- 交互卡片 JSON 与 `card.action.trigger` 结构按开放平台文档实现，**尚未在测试企业联调核验**。
- 转人工桥接依赖通知卡片发送成功并把返回的 message_id 写入 `handoff_ref`；发送失败时工单已建但消息暂不能转投。
- 自动转人工后 web 与群聊都暂停 AI；群聊发送 `/收集` 可恢复。未配置 `FEISHU_HANDOFF_CHAT_ID` 时 web 转人工只建工单、不发群卡片；群聊在当前群提示。
- 工单群绑定回调 nonce 缓存为进程内字典，多实例部署前需换共享缓存或粘性路由；
  未配置 `FEISHU_PLATFORM_CALLBACK_SECRET` 时回调一律 401。
- `FEISHU_BOT_OPEN_ID` 必须配置，否则群聊 @ 不会触发；表情回执使用合法 `Typing`，需要 `im:message.reaction` 权限。
- 飞书没有公开的“消息编辑”事件；卡片反馈/回执需在测试企业联调确认权限与真实字段。
- `/api/v1/metrics` 为进程内计数，单实例、重启清零，多实例不聚合。
- web 会话行锁依赖一次 UPDATE 获取写锁；pytest 的 SQLite 为单写，跨会话高并发仍可能 `database is locked`（已设 5 秒 busy timeout）；运行时 PostgreSQL 不受此项限制。
- 投递 `SENDING` 租约固定 2 分钟；发送超过该时长会被重新领取并可能重复发送一次（至少一次）。
- 非转人工线程里的图片/文件只回复「暂不支持」；转人工线程以 `[图片]/[文件]` 占位桥接。`CLOSED` 为终态不可重开。
- owner 免 @ 依赖敏感权限 `im:message.group_msg`；不再需要群白名单。没有绑定工单的群只登记 PENDING，
  否则会对所有群的首条非 @ 消息创建会话。
- 事件入口二选一：默认 HTTP 回调需公网 Request URL；`FEISHU_LONG_CONNECTION_ENABLED=true`
  改用长连接，无需公网入口。长连接线程为守护线程，随进程退出而断开；飞书后台需把订阅方式切到「长连接」。
- `run_steps`、`knowledge_sources` / `knowledge_documents` 尚未建表；接轨迹观测/真实检索时迁移新增。
- 值班同学读取会话的权限未实现：当前按 `owner_user_id` 严格归属。
- 回答上下文取最近 10 轮完整问答，尚未实现 token 预算与旧轮摘要压缩。
- 占位回答不区分问题类型；工单分类为独立枚举。
- 项目无 CI 配置。

## 5. 关键文件索引

```text
feature_assistant/app.py                     应用装配、CORS、lifespan、worker 启停
feature_assistant/main.py                    启动入口
feature_assistant/dependencies.py            身份、会话、服务依赖
feature_assistant/schemas.py                 API 与领域数据契约
feature_assistant/common/settings.py         配置与 provider 开关
feature_assistant/common/errors.py           AppError -> HTTP 状态码
feature_assistant/models/models.py           6 张表（模型 v2）
feature_assistant/models/enums.py            渠道/消息/轮次/执行/工单/知识源枚举
feature_assistant/services/conversation_service.py  入站消息、COLLECTING 合并、web 作废、查询
feature_assistant/services/run_service.py    收集窗口关闭、租约回收、attempt 领取、结算
feature_assistant/services/answer_service.py 检索 + 模型编排 + 生成后校验
feature_assistant/services/ticket_service.py 工单只读查询（只展示 BOUND）
feature_assistant/services/ticket_group_service.py 工单群 PENDING 收敛、回调绑定、关单
feature_assistant/services/handoff_service.py 网页转人工与飞书线程双向桥接（P2 旧链路）
feature_assistant/services/csat_service.py   满意度发起与提交
feature_assistant/services/reminder_service.py 工单群空闲单卡扫描（每工单一次）
feature_assistant/worker/run_worker.py       维护（收集/租约/提醒/投递）+ 轮询执行器
feature_assistant/channels/feishu/events.py  飞书事件解析、触发判定、卡片动作
feature_assistant/channels/feishu/longconn.py 长连接事件入口（WebSocket，复用事件处理）
feature_assistant/channels/feishu/client.py  飞书 tenant token、回复文本/卡片、主动发卡片
feature_assistant/channels/feishu/cards.py   提醒/关闭/满意度/转人工卡片 JSON
feature_assistant/channels/feishu/delivery.py 出站投递与退避重试
feature_assistant/routers/channels.py        飞书事件回调入口
feature_assistant/routers/internal_feishu.py 工单群绑定回调（服务间 HMAC）
feature_assistant/infrastructure/db.py       引擎、会话、启动 schema 检查
feature_assistant/infrastructure/model_client.py  模型占位（替换点）
feature_assistant/infrastructure/retrieval.py     检索占位（替换点）
alembic.ini                                  迁移配置（保持 ASCII）
migrations/env.py                            迁移环境（读取 settings.database_url）
migrations/versions/52d84575eeb7_initial_schema_v2_six_tables.py  模型 v2 初始 revision
migrations/versions/cd2bb5bb5ef4_add_message_delivery_fields.py   出站投递字段
migrations/versions/9a3c7f1b2d4e_conversation_resolution_csat_reminder.py  解决/提醒/满意度字段
migrations/versions/c4a8e1f9d2b7_add_message_event_time.py  消息事件时间（合并排序）
migrations/versions/d8f2a4c6b1e9_add_turn_messages_input_snapshot.py  Turn 输入消息快照
migrations/versions/f1a3b5c7d9e2_add_message_feedback.py  回答反馈字段
migrations/versions/b3e7d1c9a5f2_ticket_group_binding.py  工单群绑定字段与 chat_id 部分唯一
tests/conftest.py                            测试夹具（临时库 + 真实迁移 + 逐用例清理）
tests/test_chat_flow.py                      问答主链路 / 消息落库 / CORS
tests/test_feishu_collect.py                 COLLECTING 合并 / 幂等 / 会话串行
tests/test_supersede.py                      web last-wins 作废语义
tests/test_run_attempts.py                   失败重试 / 退避 / 租约 EXPIRED
tests/test_citations.py                      生成后校验 / 引用落库
tests/test_tickets.py                        工单只读 / PENDING 隐藏 / 手工入口删除
tests/test_ticket_group_binding.py           待绑定收敛 / 回调鉴权 / 群生命周期关单
tests/test_feishu_events.py                  飞书事件 / 无绑定闸门 / owner 免 @ / 幂等
tests/test_delivery.py                       出站投递成功 / 失败退避
tests/test_conversation_lifecycle.py         会话状态流转 / 关闭取消
tests/test_model_provider.py                 模型 provider 装配
tests/test_ownership.py                      资源归属校验
tests/test_schema_migration.py               迁移与模型一致性 / 启动检查
tests/test_handoff_csat_reminder.py          转人工桥接 / 空闲单卡 / 工单群关单 / 卡片权限
tests/test_consistency.py                    失败转人工 / 原子封口 / 事件落库 / 作废投递 / 上下文继承
tests/test_hardening.py                      并发幂等 / 转人工告知 / 桥接与 CLOSED / 投递抢占 / 事件时间 / 非文本
tests/test_turn_messages.py                  Turn 输入快照 / 多人标注 / 截断 / 回复摘要与 reply 目标
tests/test_feishu_lifecycle.py               撤回 / 转人工暂停 / 图片桥接 / 领取顺序 / 回执提示 / 反馈 / 指标
```

接手后建议先跑一遍「0.2 启动」与 `GET /healthz`，确认环境可用，再按 P0 推进。
