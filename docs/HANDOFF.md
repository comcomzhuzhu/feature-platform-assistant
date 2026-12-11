# HANDOFF：dewu 特征平台助手

> 初始交接：2026-11-26（第 2 次交接）；最近更新：2026-12-10
> 项目路径：`D:\pyproject\dewu-feature-platform-assistant`
> 当前状态：骨架 + Alembic + 自动化测试 + 数据模型 v2（6 表）+ 飞书事件接入/回答投递 +
> **工单群绑定（Phase 1–3）+ 空闲单卡关单 + 失败自动转人工 + 一致性/并发加固 +
> Turn 输入快照 + 飞书生命周期/体验 + 独立 AI-Service + 真实 RAG/模型链路**；
> 2026-12-07 用户反馈真实部署的飞书联调评测已跑通、初步体验正常；知识覆盖、召回质量、
> 复杂多轮/跨线程语义与完整卡片/权限场景仍需持续评测。网页转人工/双向桥接与 CSAT 为 P2 旧链路；SSO 尚未对接。
> 2026-12-08：身份收敛为 JWT-only、删除 placeholder/旧 AnswerService，新增权威目录驱动的
> 固定存在性问答（D4）与 E1–E5 发布/验收整改；沙箱外全量 `pytest` 745 passed，
> GitHub Actions 六个 matrix 组合与自托管 L1 检索评测实跑通过。
> 2026-12-10（R7 收口）：ai-service 已整体重写为「LLM 理解 → 确定性策略 → 工具执行 →
> 生成 → 校验 → 渲染」；规则意图/旧 Phase Driver/旧 contracts/event_sink/telemetry 等已删除，
> shadow/routing 开关已移除。Session 只做请求组装、事件持久化与结算，不再二次校验/渲染。
> 评测资产切到 LLM 理解；L3 回放 6/6、存在断言门禁误杀 0/70。
> 沙箱外全量 `pytest`：**472 passed / 0 failed**（2026-12-10）。
> 本文用途：把「已定结论、待办、后续替换点」一次性交接给下一个会话/下一位开发者。代码是最终事实，本文与代码冲突时以代码为准。
> 功能与代码入口总览见 [FEATURES.md](FEATURES.md)；消息全链路与 Session/渠道/Worker 模块见 [ARCHITECTURE.md](ARCHITECTURE.md)；AI-Service 专题见 [AI_SERVICE.md](AI_SERVICE.md)。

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

1. `README.md`：目标、边界、快速开始、文档地图
2. `docs/FEATURES.md`：功能 → 代码 → 设计记录 → 限制总览
3. `docs/AI_SERVICE.md`：独立 AI-Service 当前态设计与配置/排障
4. `docs/DESIGN.md`：总体设计（渠道架构、功能流程、数据模型、状态机、可观测、评测）
5. 本文 `docs/HANDOFF.md`：已定结论、待办、替换点与已知坑
6. `docs/CODE_GUIDE.md`：全部现行与历史文档索引
7. `AGENTS.md`：协作规范（写代码前必读）
8. `feature_assistant/schemas/__init__.py`：Web API 与候选选择契约
9. `feature_assistant/schemas/agent_runtime.py` + `ai_service/contracts/`：Agent 双端契约（唯一真源在 `ai_service/contracts/`）
10. `feature_assistant/models/models.py`：业务表与 Agent Runtime 扩展
11. `feature_assistant/services/run_service.py`：收集窗口 / 租约 / attempt / 结算
12. `feature_assistant/services/agent_client.py` + `ai_service/`：跨服务 Agent 执行
13. `feature_assistant/agent/execution.py`：Session 侧可信 AgentRequest 组装
14. `deploy/DEPLOY.flat.md`：部署、Windows RAG、验收与日志
15. 需要追溯历史取舍时，再按 `CODE_GUIDE.md` 进入对应 `discuss/` 文档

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
- **Session 不做生成后校验**：claims × evidence 判定、存在性绑定与最终文案全部由 AI-Service 的
  校验层与 renderer 完成，Session 只反序列化并持久化（见 §1 开头与 `docs/AI_SERVICE.md` §1）。
  「非法结果转 DEGRADED」发生在 AI-Service 内部，不是 Session 结算时的二次校验。
- **「run SUCCEEDED」不等于「回答了」**：任何 outcome（含 `DEGRADED`）都写 run `SUCCEEDED` +
  turn `COMPLETED`；是否回答必须看 `run.outcome_type`（仅 `ANSWER` 算回答）。
- 早期「模型与检索均为占位、citations 恒空」的结论已过时：当前由独立 AI-Service 调用
  外部 RAG 与唯一 OpenAI 兼容结构化模型，证据经 claim 校验后写入 citations；
  模型必需配置缺失时拒绝启动，placeholder provider 与旧 AnswerService 均已删除。
  详见 §1.9–§1.13 与 `docs/AI_SERVICE.md`。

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
- Web 身份只接受 Bearer JWT（HS256）；`AUTH_MODE`、`DEV_USER_ID`、`dev_header`、`disabled`
  与 `X-User-Id` 身份分支已删除，空 `JWT_SECRET` 时应用拒绝启动；真实 SSO 尚未对接。
- CORS 使用显式 `CORSMiddleware` 导入与配置，已用预检请求验证。

### 1.7 早期参考项目缺陷规避（模型 v2 已不沿用其结构）

- CORS：中间件已正确导入并注册。
- 鉴权：缺失身份返回 401，不存在「无角色要求却恒 403」的逻辑。
- 初始化：建表交给 Alembic，启动只做 schema 检查，不 `drop_all`；缺表时快速失败并提示迁移。
- AI 结果：当前必须经 Agent 契约与 claims/evidence 校验后才落库，不传裸 dict；早期 `AssistantReply` 主链路已删除。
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
- 故障注入中的真实重试/租约过期已由测试覆盖（单进程），但未做多进程并发争抢验证。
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
- 当时可通过 `MODEL_PROVIDER=openai_compatible` 接 OpenAI 兼容接口（需 `MODEL_API_KEY`）；该 provider 开关已在 2026-12-08 删除，当前只保留真实模型唯一链路。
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
- 早期「未做飞书测试企业联调」的结论已被后续进展取代：2026-12-07 用户反馈基础联调评测
  已跑通、初步体验正常；卡片按钮全场景、权限异常与复杂会话仍需补充验收。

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
- 新增 `/api/v1/metrics` 进程内计数；`finish_attempt` 记录 run/turn/attempt/耗时日志。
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
- 当时执行租约改为 `max(RUN_LEASE_SECONDS, MODEL_TIMEOUT_SECONDS + 30)`；2026-12-08 起 Session 旧 `MODEL_TIMEOUT_SECONDS` 已删除，当前公式为 `max(RUN_LEASE_SECONDS, AGENT_RUN_BUDGET_SECONDS + 30)`。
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

### 1.9 Agent Runtime / 独立 AI-Service（2026-12-03）

- 新增独立部署单元 `ai_service/`：`POST /v1/agent/execute`、`/healthz`、Phase Driver、规则意图、静态 Workflow、具名工具、Claim×Evidence 校验（**Phase Driver / 规则意图 / 静态 Workflow 已由 R7 删除；现行实现见 [AI_SERVICE.md](AI_SERVICE.md)**）。
- 契约唯一真源 `ai_service/contracts/`（`request/understanding/plan/evidence/claim/outcome/event/response`）；`feature_assistant/schemas/agent_runtime.py` 只重导出，`Outcome.outcome_type` 与 `runs.outcome_type` 同名。
- 事件跨服务：AI-Service 以 NDJSON `POST /internal/v1/agent/events` 上报，Session Service 逐条落库并在 COMMIT 后返回 ack；`GET /internal/v1/agent/runs/{run_id}/lease` 提供取消/租约检查。
- 内部接口统一 `Authorization: Bearer INTERNAL_SERVICE_TOKEN`；生产环境缺失 token 拒绝启动。
- 新增迁移 `e1a2b3c4d5f6`：`run_events` / `answer_claims` / `claim_citations` / `handoff_outbox`，以及 `runs` / `citations` 扩展。
- `RunService.finish_attempt` 与 `mark_dispatched`：lease fencing、outcome/failure 二选一、终态事件、HANDOFF outbox；旧 `RunService.finish` 已删除。
- Worker 只调用 `HttpAgentServiceClient`，不再 import `AgentDriver`（已删除）、不再直接写 `run_events`；超时/5xx 不重发同一 attempt，等待租约收敛；`200` 但响应不符合契约按 `AgentServiceProtocolError` 不可重试结算。
- AI-Service 不导入任何 `feature_assistant.*` 模块（配置/时间工具/检索端口自有）；事件端点拒绝已终结 attempt 的迟到事件，租约过期由 Session 写 `RUN_FAILED`/`RUN_CANCELLED` 权威终态事件。
- execute 入口先读取租约快照，核对 `run/turn/conversation/attempt` 归属；不一致返回 `422 REQUEST_IDENTITY_MISMATCH`，`active=false`/租约不可用直接按 `LEASE_INVALID`/`LEASE_CHECK_UNAVAILABLE` 失败收敛，不进入 Driver（已删除）。
- 最终文案服务端渲染：ANSWER 只拼接已验证 claims，非白名单 closing 丢弃；DEGRADED/DECLINE/HANDOFF 使用固定模板并忽略模型自由文案；`[S#]`/URL 被移除。finish 前校验 `source_type` 枚举与列宽。
- handoff outbox 用 `PROCESSING + attempts` 做 fencing；旧执行者晚到的成功/失败不会覆盖新执行者。事件端点增加总字节上限与固定 payload 字段校验。
- 生产启动拒绝空值/`CHANGE_ME_*` 的 `INTERNAL_SERVICE_TOKEN`、`JWT_SECRET`、`DATABASE_URL`，并强制 `JWT_ISSUE_ENABLED=false`；`list_events` 仍是内部读取，用户投影白名单待后续。
- 证据门禁：`Evidence` 含 `source_type/visibility`；事实 claim 必须有稳定 `source_version`，`RESTRICTED` 不进入回答；Session 注入 `permission_codes`/`allowed_source_types`，`citations` 按证据元数据落库，不再用 `UNVERSIONED`/固定 `INTERNAL`。
- 开关：`AGENT_HANDOFF_ENABLED=false`、`AGENT_SEARCH_KNOWLEDGE_ENABLED=false`；`search_knowledge` disabled 时 Driver（已删除）稳定返回 DEGRADED。
- 当时未接入真实结构化模型/RAG，也未做生产端到端验证；`EXISTENCE`、`FEATURE_GAP`、`FEATURE_CHANGE` 在 MVP 拒绝。该历史状态已被后续真实 RAG/模型与 2026-12-08 确定性 EXISTENCE 路径取代；`FEATURE_GAP/FEATURE_CHANGE` 仍拒绝。

### 1.10 特征消歧与失败评测候选（2026-12-05）

- knowledge_base 增加名称 NFKC/点号/表前缀规范化、`feature_id/display_name/status/feature_key`、候选聚合和显式 key 硬过滤；旧 Milvus 集合必须换新名称重建，不能原地兼容。
- AI-Service 只对精确名称/别名命中的真实候选消歧：多 key/resource、ACTIVE+DEPRECATED 冲突、非历史意图下的唯一 DEPRECATED 均在事实生成前 CLARIFY；冲突展开为两个状态选项，历史问法只用 DEPRECATED 证据。唯一候选二次严格过滤，选择首轮即严格过滤，status 与资源白名单均不能被绕过。
- Session 用 `INTERNAL_SERVICE_TOKEN` 派生 HMAC 选择 token（默认 600 秒），绑定会话/原 turn/用户/候选摘要；无新迁移。选择恢复原问题，以受控 JSON 存 Message.raw_payload，并经 ClaimedRun/AgentRequest 传给 Driver（已删除）。
- Web 通过 turn 详情获取候选和 token，再提交 `feature_selection`；飞书使用最多 5 个按钮的候选卡。重复选择按 token 摘要幂等，非原提问人/伪造/过期/跨会话被拒绝；Web 只使用认证 user_id，不信任请求体 sender_ref。基础飞书问答与 PostgreSQL 链路后续已跑通，但候选按钮全场景与复杂歧义样本仍需专项验收。
- 新增只读 `feature_assistant.cli.export_eval_candidates`：导出 DEGRADED/CLARIFY/HANDOFF/DOWN 等轨迹，脱敏、规则预分类、JSONL PENDING；不是自动标准答案或完整评测平台。
- 2026-12-05 Qoder 评审整改（详见 `discuss/20261205-qoder-review-remediation.md`）：状态冲突固定顺序展开、导出候选与检索摘要字段对齐、诊断接口掩码选择 token、AI-Service 补 `clean_text` 空值语义、`candidate_count` 纳入事件校验、token 移除 `CONFLICT`、发起人优先排序不再把 NULL 当发起人、`sender_union_id` 长度校验、`tickets.requester_union_id` 索引迁移 `a1c2d3e4f5b6`。
- 当时实测：Ruff 全绿；沙箱外完整 `pytest` **420 passed / 0 failed**；`alembic heads` 单 head。
  此后真实 PostgreSQL / Milvus / 飞书基础问答已在部署环境跑通，但复杂歧义选择与质量评测仍待补。

### 1.11 平铺版全链路部署包（2026-12-07）

- 新增 `deploy/build_deploy_zip.py`：在开发机读取同级 `D:\pyproject\knowledge_base` 的最小特征检索源码，
  生成平铺 zip `dist/feature-assistant-deploy-20261207.zip`；部署机不再需要 knowledge_base 仓库。
- 根 `docker-compose.yml` 新增可选 `feature-rag` 服务（端口 8009，`docker-compose.rag.yml`），
  默认 `RAG_MODE=external`：Linux 只跑 app/ai-service/db，RAG 在 Windows GPU 或其它外部服务；
  只有 `RAG_MODE=builtin` 才构建 CPU 版 feature-rag。
- 根 `deploy.sh` 改为全链路：校验 `.env.production` → external 模式只构建 app/ai-service 并检查
  外部 RAG `/health`；builtin 模式构建 feature-rag 并校验 Milvus/BGE；随后启动并校验版本。
  `PG_DATA_DIR` 默认沿用 `/opt/feature-assistant/pgdata`。
- 当时新增根 `verify.sh`：RAG `/retrieve` → Web 提问 → 轮询回答；按 `RAG_MODE` 选择外部 URL 或本机 8009；当时使用 `X-User-Id`。该身份方式已在 2026-12-08 改为 Bearer JWT，以本文当前 §1.13 和脚本为准。
- `.env.production.example` 新增 `INTERNAL_SERVICE_TOKEN`、`RAG_MODE`、外部 RAG/Milvus/BGE、
  `PG_DATA_DIR`、`KB_LOG_DIR` 等配置；缺项或占位值时 `deploy.sh` 直接失败并列出。
- 打包与 Shell 语法已校验；`ruff` 全绿，当时沙箱外 `pytest` **449 passed**。
  后续用户已在真实 Linux + Windows RAG 环境完成飞书基础联调；本机仍未执行 Docker 构建。

### 1.12 真实链路修复、日志与飞书初步验收（2026-12-07）

- 修复真实 RAG 返回带时区 `observed_at` 写 PostgreSQL timestamp 列导致的 `DataError`，
  契约统一归一化为 naive UTC；沙箱外完整 `pytest` **451 passed**。见
  `discuss/20261207-evidence-observed-at-utc.md`。
- Alembic `fileConfig` 改为 `disable_existing_loggers=False`，避免进程内迁移禁用应用 logger；
  完整 `pytest` **450 passed**。见 `discuss/20261207-alembic-logging-fix.md`。
- 增加 `question_accepted`、Session→AI HTTP、`agent_start/intent/feature_resolution`、
  `rag_http_*`、`claim_validation`、`degraded` 等关键日志；`verify.sh` 改走内部诊断并给出
  `VERDICT`。部署脚本兼容 `.env.production` / `.env.product` / `.env.product.txt`。
- Windows RAG 入口支持 `RAG_ENV_FILE` 共享部署 env 中的集合/token 等配置；
  `RAG_MILVUS_URL` / `RAG_BGE_*` 与 Linux builtin 的 Milvus/BGE 值分离。
- **用户反馈：飞书联调评测已调通，初步体验没有问题。** 该反馈代表基础链路可用，不代表
  检索准确率、知识覆盖率或全部交互场景已验收。
- 待定位样本：“有没有用户分享特征 / 分享视频的”被合并为一轮后返回统一降级文案。
  当前没有该 run 的 RAG/诊断证据，不能归因于消息粘性、召回或无数据。排查步骤见
  `discuss/20261207-feishu-e2e-retrieval-triage.md`。
- 现行群聊会话边界是工单群 `chat_id`，不是 `chat_id:thread_root`；不同线程共享会话与最近
  10 轮历史，但 RAG query 不自动使用历史改写。是否需要线程级隔离待产品确认。

### 1.13 可观测与评测评审（2026-12-07，未改代码）

- 完成可观测与评测两侧现状评审，缺口清单与规范已固化到 `docs/DESIGN.md` §13、§14；
  完整评审见 `discuss/20261207-observability-review-and-spec.md` 与
  `discuss/20261207-eval-system-review-and-spec.md`。本轮**未改代码**。
- 评审当时的可观测结论：事件/诊断 API 已成熟（`agent-run-observability` 规格 R1–R4 评审通过），
  缺口集中在**指标层**——`GET /api/v1/metrics` 无鉴权、指标单实例重启清零、无有界维度、
  AI-Service 侧无指标、无跨 run 聚合。后续已补鉴权/有界维度/Prometheus 与 AI 模型指标，见第 11、12 条。
- 评审当时的评测结论：**只覆盖检索层**（`check_retrieval.py` 26 条 + `smoke_retrieval.py` 25 条），
  Agent 端到端、权威目录、SOP 三层零覆盖；无 CI；数据大部分合成；无相关性阈值；
  质量指标（Recall@k / 引用正确率 / faithfulness）只有文档没有实现；无模型与集合版本锁。
  后续已补 L2 目录用例、版本锁、CI 工作流与 L3 回放，但 L4 与质量指标仍缺。
- 已明确分层：L1 检索（已有，需 KB/BGE/Milvus）/ L2 权威目录（已有，可离线）/
  L3 Agent 回放（已有：录制夹具 + 每日定时，`check_agent_replay.py`）/ L4 SOP（缺失，依赖 KB 支持 `source_type=SOP`）。
  L1/L2 不依赖生成式 LLM；L1 由自托管 runner 执行。

### 1.14 文档一致性校正与 L3 回放门禁（2026-12-08）

- 按 [review/20261208-code-design-consistency-review.md](../review/20261208-code-design-consistency-review.md)
  修复 6 项文档落后：DESIGN §3.2 组件表移除已删除的 `services/answer` 与旧 provider 描述；
  §6.3 补 `PLATFORM_API` 与 `EvidenceKind`；§7.2 补权威目录来源；README/FEATURES/DESIGN
  的 CI 状态统一为实跑通过；`check_retrieval.py` 在 `version_lock` 不可复现时返回退出码 2。
- 新增 L3 回放评测：`datasets/l3/agent_replay_cases.jsonl`（6 条：定义问答、存在性命中、
  完整否定、覆盖不足、多候选澄清、无证据降级）、`datasets/scripts/check_agent_replay.py`、
  `.github/workflows/eval-l3.yml`（每日 03:10 UTC 与手动，归档 `last_l3_report.json`）。
- L3 用录制夹具替代真实模型/RAG/目录，判定确定性；不替代真实模型质量评测，
  也不进 push 阻塞门禁。
- 实测：本地 6/6 PASS；报告版本锁 `model=replay`、`collection/source_version=not_applicable`。
- 变更记录：[20261208-l3-replay-gate-and-doc-sync.md](../discuss/20261208-l3-replay-gate-and-doc-sync.md)。

### 1.15 内部评测通道（2026-12-08）

- 评测统一走 `feishu_group` 通道，与生产同一条 `ConversationService.ask` 链路；
  不复制会话语义，不改绑定闸门与投递链路。
- 新增 `POST /internal/v1/eval/sessions`（幂等预建会话）、`POST /internal/v1/eval/messages`
  （薄适配）、`GET /internal/v1/eval/sessions/{id}`（turn/run 快照），内部 token 鉴权。
- 免工单：预建会话后按 `channel+external_ref` 命中，不触发「群必须先绑定」的 409。
- 抑制出站：评测环境不配置 `FEISHU_APP_ID`/`FEISHU_APP_SECRET`，
  `build_delivery_service` 返回 None，出站保持 PENDING。
- 粘性：`GROUP_COLLECT_SECONDS` 窗口内合并；COLLECTING 期间 `merged_question` 为空，
  封口后生成。评测环境建议把窗口调小（如 2 秒）。
- 实测：ruff 通过；服务层内存 SQLite 验证幂等/合并/封口/快照。本地 pytest 仍受
  Alembic SQLite 环境限制，需在 CI 复核。
- 金标资产已生成：`datasets/gold/feature_inventory.csv|.md`（37 行特征总表，23 行可评测）、
  `gold_qa.candidates.csv|.jsonl`（80 条候选）、`feature_aliases.json`（别名初版）、
  `LABELING.md`（标注说明）；复核后用 `merge_gold_candidates.py` 合并为 `gold_qa.jsonl`。
- 中文/口语名称已可进入权威目录（2026-12-08）：`intent.py`（已删除）提取有界中文名称，
  单条命中走固定「存在」、空结果走否定、多条返回 `CLARIFY` 并列出全部变体候选；
  代词/泛称/多名称仍澄清。中文否定的 `catalog-coverage` 证据使用 ASCII 摘要作为 `source_id`。
- 一键评测 `datasets/scripts/run_eval_suite.py` 已实现：接口驱动提交/轮询/诊断，
  计算 Recall@5、引用合法率/正确率、结构性无依据率与 P50/P95；支持 `--dry-run`。
  本机无服务，仅验证 dry-run（33 条）；实跑需 worker 运行且评测环境不配飞书凭据。
- 设计：`docs/EVAL_SYSTEM.md` §4、§6；变更记录
  [20261208-eval-channel-and-design-updates.md](../discuss/20261208-eval-channel-and-design-updates.md)。

## 2. 待办

### P0（下一轮优先）

1. **知识源盘点与入库规范**
   - 明确每类来源的 `source_type`、稳定 `source_id`、`title`、`doc_version` 取值口径。
   - 飞书文档版本如何定（docx revision / 人工维护版本号）需拍板。
   - 产出：知识源清单 + 引用元数据规范 + 增量更新方式。
2. **提升真实检索质量（接入已完成）**
   - 当前 HttpRagRetrieval 已连接独立 Milvus 特征集合，返回带版本/来源/可见性的证据。
   - 剩余：针对真实失败样本评估 query 构造、同义词/别名、合并消息噪声、scope/status/trust
     过滤和知识覆盖；先补标注集，不以单个“未核实”case 直接判定无数据。
   - 知识源登记、飞书文档/历史工单增量同步与稳定版本口径仍待实现。
3. **真实模型稳定性（provider 已接通）**
   - 已实现 OpenAI 兼容结构化 DraftBuilder，并完成真实模型 + RAG 的飞书基础问答。
   - 剩余：按实际模型服务补超时/限流/错误分类与输出合格率观察；placeholder 不用于事实答案验收。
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
   - 工单群 = 工单 = 会话 1:1；飞书路径由值班群的「特征平台机器人」建群，回调本服务传入 `chat_id` + 提问者 `union_id/open_id/name` + 值班 `union_id` 名单 + 精确建群时间；本服务收到回调即绑定。`union_id` 是跨应用识别依据，`open_id` 仅保留审计/兼容。
   - 先落 `PENDING` 工单；回调、群事件、首条消息按 `chat_id` 收敛到同一工单，不允许各建一个；`summary` 保持非空，PENDING 写占位值。
   - 没有工单绑定的群不建会话；删除任意顶层消息懒创建和群聊 `/收集` 新建会话。
   - 不做兜底绑定：AI 助手只出现在工单群（部署前提），owner 只来自回调，不从群消息推断。
   - 工单群读全群消息：requester 所有消息都接收，值班同学及其他成员必须 @ 才响应；值班 `union_id` 只记录、不免 @；`im:message.group_msg` 已具备并实测可用。
   - 身份贯通：消息与卡片回调解析 `union_id`，`conversations.owner_union_id`、`tickets.requester_union_id/name`、`messages/turn_messages.sender_union_id` 落库；历史 NULL 回退 open_id，不做回填。迁移 `f6b7c8d9e0a1` 仅 DDL；工单只读接口支持按 requester union_id 查询。
   - 关单只保留空闲「是否解决」卡片，点击「已解决」关单；删除 owner 文字命令关单；无点击不自动关单；群解散/被移出仍关单。
   - CSAT 保留代码与字段但默认开关关闭；角色区分留到后续。
   - 迁移仅 DDL，不处理历史工单；网页聊天窗与转人工整体 P2。
   - 详见 `discuss/20261202-ticket-group-binding-design.md`（取代 20261129 多渠道设计稿，旧稿已归档）与 `discuss/20261205-ticket-requester-union-identity.md`（union 身份增量）。
   - 基础飞书问答已在真实环境跑通；仍需覆盖：bot1/bot2 同主体与两侧 `chat_id` 一致性、
     消息/卡片事件的 `union_id`、全部按钮、权限异常、群生命周期和跨线程语义。

10. **信任边界（2026-12-05 Qoder 评审；2026-12-08 已移除 dev_header，其余待决策）**
    - 事件入口 fail-open：明文事件不做签名校验、`FEISHU_VERIFICATION_TOKEN` 为空即跳过校验；生产校验仍不要求飞书 token/encrypt key。是否改为 fail-closed（要求 token 或 encrypt key 至少其一、长连接模式不挂 HTTP 事件路由）需拍板。原“不拒绝 `auth_mode=dev_header`”问题已随该身份分支整体删除。
    - 工单只读接口此前在 `dev_header` 下可按目标 union_id 查询；现在统一受 JWT owner 归属约束，是否允许值班同学跨 owner 读取仍需角色/ACL 决策。
    - `POST /api/v1/chat/messages` 接受 `channel=feishu_group` + 自报 `sender_ref/sender_union_id`，知道 `chat_id` 即可向已绑定工单群会话写消息并触发 run；拒绝非 web 渠道 / 要求 owner / 仅网关限制三选一需拍板（会改接口语义与现有测试）。
    - `is_conversation_owner` 回退不对称：会话有 union 而事件无 union 时静默回退 open_id；是否收紧需确认对旧事件与历史会话的影响。
    - 依据：`review/20261205-qoder-union-identity-and-disambiguation-review.md` 与 `discuss/20261205-qoder-review-remediation.md` §5。

11. **可观测与评测补齐（2026-12-07；P0 已实施，规范见 `docs/DESIGN.md` §13/§14）**
    - **已做（2026-12-07）**：`GET /api/v1/metrics` 加内部 token 鉴权；指标命名与单位归一
      （`feishu_ack_ms` → `feishu_ack_seconds`）；指标 API 改为带**有界维度**
      （`channel` / `outcome_type` / `model` / `prompt_version`，未登记维度键直接报错），
      `snapshot()` 改为序列列表、比率跨维度求和；新增 L2 权威目录评测
      `tests/test_catalog_eval.py`（C01–C10，含 404/5xx/401/超时不得当作「特征不存在」）；
      L1 报告补 `version_lock`（缺 `collection` / `source_version` 即 `reproducible=false`）；
      新增 `.github/workflows/ci.yml`（ruff + pytest + L2）与 `eval-l1.yml`（自托管 L1 门禁）。
      实测：ruff 通过，`pytest -q` **464 passed**。变更记录见
      `discuss/20261207-observability-and-eval-implementation.md`。
    - **破坏性变更**：`metrics.incr/observe` 签名加 `**labels`；`snapshot()` 的
      `counters` / `timings` 由字典改为序列列表。指标端点现在**需要内部 token**，
      原无鉴权调用会返回 401。
    - 可观测剩余 P0：AI-Service 侧补模型调用指标（耗时、token、失败率）——**已于 2026-12-07 完成**，见下一条。
    - 可观测 P1：引入时序库承接指标（进程内仅作导出源）——**导出端点已于第 12 项完成**；
      剩余：配置告警与跨 run 聚合查询、真实 E2E 验证。
    - 评测剩余 P0（2026-12-07 已完成）：自托管 runner（标签 `kb-milvus`，Windows，已注册为服务）
      与仓库变量 `KB_RETRIEVAL_BASE_URL` / `FEATURE_CHUNKS_COLLECTION` / `FEATURE_SOURCE_VERSION` /
      `PYTHON_EXE`、密钥 `RAG_RETRIEVAL_TOKEN` 均已配置，L1 门禁在 `main` 上实跑通过
      （normal：total=23 passed=22 failed=0 errorored=0 observed=1）。
      排障固化的三条 runner 环境约束：① 无 Git Bash，脚本统一用 PowerShell 且 `run` 块必须纯 ASCII
      （Windows PowerShell 5.1 按 ANSI 读临时脚本，中文会破坏引号）；② 内网 RAG 必须绕过代理
      （`check_retrieval.py` 显式禁用 `ProxyHandler`，否则全部 502）；③ 解释器用仓库变量
      `PYTHON_EXE` 指定，避免 `python` 命中 Microsoft Store 占位 stub。
    - 当时评测剩余 P0：`last_smoke_report.json` 仍是旧产物、无 `version_lock`，需用 `smoke_retrieval.py` 重跑；后续是否已补齐以 `docs/DESIGN.md` §14 和最新报告为准。
    - 评测 P1：实现 L1 指标聚合（Recall@k、过滤正确率、歧义正确率）；积累 50–100 条真实脱敏
      样本并人工标注；L3 回放已落地（6 条固定用例），剩余为扩充真实脱敏样本与质量指标；KB 支持 `source_type=SOP` 后建 L4 评测。
    - 依据：`discuss/20261207-observability-review-and-spec.md`、
      `discuss/20261207-eval-system-review-and-spec.md`、
      `discuss/20261207-observability-and-eval-implementation.md`。

12. **指标对接时序库 + AI-Service 模型指标（2026-12-07，已实施）**
    - **已做**：Session 与 AI-Service 各自新增 `GET /metrics`（Prometheus text exposition，
      内部 token 保护，与 `/api/v1/metrics` 同源）；计数器导出为 `<name>_total`，
      数值样本导出为 `<name>_count` / `<name>_sum`，min/max 与派生比率不导出；
      `metrics.incr/observe` 新增指标名校验（非法名抛 `ValueError`）；
      新增 `ai_service/metrics.py` 与模型调用埋点（`model_calls` / `model_call_seconds` /
      `model_tokens`，维度 `model` + `prompt_version` + `result` / `direction`）；
      新增 `deploy/prometheus/prometheus.yml` 与可选叠加层 `docker-compose.prometheus.yml`
      （默认 compose 不变，token 走 `credentials_file`，不入库）。
      实测：ruff 通过，`pytest -q` **473 passed**（新增 9 条）。
    - **未实测**：真实 Prometheus 抓取与叠加层启动，需在部署环境验证。
    - **剩余**：RAG 检索与权威目录调用仍只有事件、无指标；无 histogram bucket（算不了 P95）；
      无告警规则与看板；`ratios` 需在时序库侧重算。
    - **对抗层缺口**：`datasets/adversarial_csv/`（08/09 同身份 ACTIVE+DEPRECATED）尚未导入
      `kb_feature_chunks_adversarial_20261205`，`R07`/`R10`/`R20` 目前无法评测；
      要跑需先 `--kind adversarial` 导入，再把 RAG 的 `FEATURE_CHUNKS_COLLECTION`
      临时切到该集合执行 `--dataset adversarial`。
    - 变更记录：`discuss/20261207-metrics-prometheus-integration.md`；规范见 `docs/DESIGN.md` §13.3.3。

### P1

10. **身份与角色**：JWT（HS256）encode/decode 与本地签发端点已实现；剩余 SSO 签发对接、算法/产品/客服/管理员角色与工单权限、资源级 ACL。
11. **工单闭环**：客服侧列表、领取、回复、关闭；与轮次/回答关联展示；自动建单策略。
12. **测试** —— 已完成基础覆盖
    - `pytest + pytest-asyncio + httpx`，临时 SQLite（仅测试）+ 真实 Alembic 迁移建表，不污染运行库。
    - 已覆盖（281 个，2026-12-04 实测）：消息/事件幂等、COLLECTING 合并、会话串行、attempt 重试/退避、
      租约 EXPIRED、web 作废、引用校验/落库、工单状态机、归属、飞书发起人免@/多人标注/
      结束与 /收集/投递、会话生命周期、迁移一致性、CORS；Agent Runtime 契约/双端 schema、导入边界、
      NDJSON 边界、跨服务 execute/事件/租约、finish 分支、outbox、证据安全门禁与迁移往返。
    - 2026-12-05 新增特征规范化之外的 Driver（已删除）消歧、HMAC token、Web/飞书选择和评测导出定向测试；
      因沙箱限制，新增 DB 流程测试用内存 SQLite 而非 Alembic，完整数量不能与旧 281 直接相加宣称全量通过。
    - 2026-12-05 沙箱外完整 `pytest`：420 passed / 0 failed（含 Qoder 整改新增回归）。
    - 2026-12-07 沙箱外完整 `pytest`：451 passed（`observed_at` 修复记录）。
    - 2026-12-08 沙箱外完整 `pytest`：**745 passed / 0 failed**（真实 Alembic 迁移建表，约 64 秒；
      含 D4 存在性问答、JWT-only 身份与 E1–E5 发布资产回归）。
    - 2026-12-08 追加阶段 0 探针与意图基线：模型网关 tool calling 探针默认离线自检（真实
      `--live` 因无 `MODEL_API_KEY` 未验证）；RAG coverage 改三态（`COMPLETE/INCOMPLETE/
      NOT_REPORTED`），明确不完整归 `INSUFFICIENT_COVERAGE`；AI-Service 改为 lifespan 共享
      httpx 连接池；新增 64 条问法意图混淆基线（存在性 27/27、禁误判 33 条 0 误标，
      definition 召回 0.4643、域外召回 0）。详见
      [20261208-gateway-probe-coverage-and-intent-baseline.md](../discuss/20261208-gateway-probe-coverage-and-intent-baseline.md)。
    - 剩余：多进程并发争抢、飞书卡片全场景和 PostgreSQL 专项回归（含绑定 `FOR UPDATE` 与导出查询计划）。
13. **并发约束**：同一用户 ACTIVE 会话唯一、提交幂等键，随模型 v2 落地。
14. **会话生命周期**：关闭/超时策略随 ConversationStatus ACTIVE/RESOLVED/CLOSED 落地。

### P2

15. worker 从轮询换消息队列；保留领取/结算语义。
16. 可观测性 —— 排障闭环已补基础，聚合监控仍待做
    - 已完成（2026-12-05）：内部 `GET /internal/v1/agent/diagnostics?run_id=...|trace_id=...`；
      校验 FAIL/REPAIRED/DEGRADED、模型 usage/耗时、RAG 过滤/coverage/候选摘要事件；trace header。
    - 剩余：统一结构化日志采集、跨 run 聚合、引用命中率/修复成功率/误拒率/工单转化率指标、
      告警规则与看板；Prometheus 导出端点已就绪（见 P0 第 12 条），OTel 追踪仍待评估；
      如需按模型/时间大规模查询，再评估 `run_steps` 或指标存储，当前不预建表。
    - 诊断接口使用共享内部 token，不是 admin 用户角色；不得暴露公网。真实双服务与飞书基础链路已跑通；
      下一步用内部诊断接口批量导出失败样本，统计 RAG 无命中、过滤、模型与 claim 校验原因。
17. **失败轨迹评测闭环**：只读脱敏 JSONL 导出已实现；下一步在有 PostgreSQL 只读权限的环境导出真实样本，
    人工抽查脱敏并补 `expected_answer/human_labels`，积累 50–100 条后再做 Recall@5/引用正确性回放。
18. 限流、审计、知识源权限继承（不同用户可见文档范围可能不同）。

## 3. 后续替换点（按文件）

| 位置 | 现状 | 替换为 | 约束 |
| --- | --- | --- | --- |
| `ai_service/execution/generation.py` | 当前主生成链路：回答模型 → 结构化 claims | 按实际模型服务调 prompt/超时/错误分类/输出合格率 | 只产 claims；repair ≤1；不写用户文案 |
| `ai_service/tools/rag.py` + 外部 Feature RAG | 当前主检索链路：HTTP RAG、scope/status/version/trust 过滤 | 提升 query 构造、召回与真实知识覆盖 | 证据必须有稳定版本与合法来源；无命中不能推出不存在 |
| `feature_assistant/common/settings.py` 与 `ai_service/settings.py` | 双端共享同名环境变量、各自类型化配置 | 新增配置同步两个模板与部署文档 | 生产密钥 fail-closed；AI-Service 不读数据库 |
| `feature_assistant/services/auth.py`、`routers/auth.py` | 仅 JWT HS256；非生产可开测试签发，生产必须关闭；SSO 未对接 | 公司 SSO/受控签发方，补角色与资源 ACL | 路由层依赖 `CurrentUser`；不存在 X-User-Id/dev 身份回退 |
| `feature_assistant/infrastructure/db.py`（`init_db`） | schema 存在性 + `alembic_version` 与 head 一致性检查，不做建表 | 如需更细的列/索引校验可扩展 | 启动失败信息必须保留迁移指令 |
| `feature_assistant/worker/run_worker.py`（`RunWorker`，约 L20） | 单进程轮询 + 调用独立 AI-Service | 队列消费者 | 复用 `RunService.claim_next` / `finish_attempt` |
| `feature_assistant/models/models.py` | 模型 v2（6 表 + 部分唯一索引）已落库 | run_steps、知识源登记表按需迁移新增 | 不为未使用功能预建表 |
| `feature_assistant/schemas/__init__.py`（`Citation`） | 已含来源/版本/score | 可扩 `section`、`effective_date` | 与 `citations` 快照字段保持一致 |
| `channels/feishu/` | 事件回调（含加密/验签）、长连接、触发判定、回复投递、提醒/满意度卡片与卡片回调已实现 | 流式更新 | 落库后 ACK、`message_id` 去重、reply 到线程 |

## 4. 注意事项与已知坑

- **沙箱与测试**：本机沙箱内，pytest 的临时 SQLite 文件 DDL 会报 `no such table: main.xxx`；
  执行迁移、启动与 pytest 都需要在沙箱外运行。运行时的 PostgreSQL 不受此限制。
- **alembic.ini 编码**：必须保持纯 ASCII。Windows GBK locale 下 Alembic 用 `encoding="locale"` 读取 ini，含中文会 UnicodeDecodeError。
- **环境特定**：Qoder 沙箱拒绝系统 `TEMP` 目录时，Python 曾回退到项目根目录并留下随机 `blat` 文件；现已通过项目 `.venv` 启动钩子固定到 `qoder/tmp`，重建 `.venv` 后需重新运行 `python qoder/install_tempdir_hook.py`。
- **PowerShell 5 中文**：手工测试时请求体需用 UTF-8 字节并声明 `charset=utf-8`，否则中文会变成 `?`；控制台显示乱码不代表库内错误，可用 Python 直接读库核对。
- `.venv/` 已存在并装好依赖，已被 `.gitignore` 忽略；是否随项目保留由负责人决定。
- `data/` 为空目录，迁移与启动会生成数据库；不要提交数据库文件。
- 当前 worker 在 API 进程内，单实例假设；AI-Service 是独立容器但仍单实例。多实例部署前必须先补并发验证与唯一约束。
- 飞书未配置应用凭据时回答与卡片停留在 `PENDING`；HTTP 加密/验签已支持（`FEISHU_ENCRYPT_KEY`），流式更新尚未实现。
- 交互卡片 JSON 与 `card.action.trigger` 已通过真实租户基础联调；不同按钮、过期 token、
  非发起人点击与异常回调仍需逐项覆盖，不能以基础问答成功代替全部卡片验收。
- 转人工桥接依赖通知卡片发送成功并把返回的 message_id 写入 `handoff_ref`；发送失败时工单已建但消息暂不能转投。
- 自动转人工后 web 与群聊都暂停 AI；群聊发送 `/收集` 可恢复。未配置 `FEISHU_HANDOFF_CHAT_ID` 时 web 转人工只建工单、不发群卡片；群聊在当前群提示。
- 工单群绑定回调 nonce 缓存为进程内字典，多实例部署前需换共享缓存或粘性路由；
  未配置 `FEISHU_PLATFORM_CALLBACK_SECRET` 时回调一律 401。
- `FEISHU_BOT_OPEN_ID` 必须配置，否则群聊 @ 不会触发；表情回执使用合法 `Typing`，需要 `im:message.reaction` 权限。
- 飞书没有公开的“消息编辑”事件；基础卡片/问答已初步联调，候选、反馈、关单等按钮全场景与异常回调仍需验收。
- `/api/v1/metrics` 与 `/metrics` 均需内部 token；指标为进程内计数，单实例、重启清零，多实例不聚合。Prometheus 可选叠加层尚未实测，无告警/看板。
- web 会话行锁依赖一次 UPDATE 获取写锁；pytest 的 SQLite 为单写，跨会话高并发仍可能 `database is locked`（已设 5 秒 busy timeout）；运行时 PostgreSQL 不受此项限制。
- 投递 `SENDING` 租约固定 2 分钟；发送超过该时长会被重新领取并可能重复发送一次（至少一次）。
- 非转人工线程里的图片/文件只回复「暂不支持」；转人工线程以 `[图片]/[文件]` 占位桥接。`CLOSED` 为终态不可重开；群会话按 `chat_id` 复用，关单后同一工单群的新线程也不能重新提问，提示新建工单群或联系值班；重开策略待后续产品决策。
- owner 免 @ 依赖敏感权限 `im:message.group_msg`；不再需要群白名单。没有绑定工单的群只登记 PENDING，
  否则会对所有群的首条非 @ 消息创建会话。
- 事件入口二选一：默认 HTTP 回调需公网 Request URL；`FEISHU_LONG_CONNECTION_ENABLED=true`
  改用长连接，无需公网入口。长连接线程为守护线程，随进程退出而断开；飞书后台需把订阅方式切到「长连接」。
- `run_steps`、`knowledge_sources` / `knowledge_documents` 尚未建表；当前排障事件复用 `run_events.payload`，只有需要独立步骤表/聚合查询时才新增迁移。
- 值班同学读取会话的权限未实现：当前按 `owner_user_id` 严格归属。
- 回答上下文取同一会话最近 10 轮完整问答，尚未实现 token 预算与旧轮摘要压缩；
  群聊会话按 `chat_id` 而非 `thread_root` 隔离，不同线程会共享历史与 FIFO 队列。
- RAG 检索 query 只用本轮 `merged_question` 和显式 `feature_ref`，不会自动利用历史改写 query；
  追问中的省略表达可能召回不足。是否增加受控 query 改写需结合真实失败样本评估。
- 无 RAG 命中只代表当前资料未能核实：coverage 明确不完整/部分失败归
  `INSUFFICIENT_COVERAGE`，明确完整归 `NO_EVIDENCE`，旧适配器未上报按未确认覆盖处理；
  三者都不能据此断言特征不存在。存在性结论只走权威目录固定模板：唯一记录或完整空结果 +
  快照版本；多候选澄清，目录失败/覆盖不足/快照缺失/未启用均降级，不调用 RAG 或模型补猜。
  真实后端尚未联调。
- 工单分类为独立枚举；早期占位回答逻辑已被 AI-Service 的确定性降级/claims 渲染取代。
- 已有 `.github/workflows/ci.yml`（ruff + pytest + L2）与 `eval-l1.yml`（自托管 `kb-milvus` runner）；
  2026-12-08 提交 `8272106` 推送后实跑通过：CI 六个 matrix 组合（Ruff/Pytest/L2 × Python 3.12/3.13）
  全绿，L1 检索评测在自托管 runner 上 success，见
  [CI run 48004960145](https://github.com/comcomzhuzhu/feature-platform-assistant/actions/runs/48004960145)、
  [L1 run 48004960188](https://github.com/comcomzhuzhu/feature-platform-assistant/actions/runs/48004960188)。

## 5. 关键文件索引

```text
feature_assistant/app.py                     应用装配、CORS、lifespan、worker 启停
feature_assistant/main.py                    启动入口
feature_assistant/dependencies.py            身份、会话、服务依赖
feature_assistant/schemas/__init__.py        API 与领域数据契约
ai_service/app.py                            独立 AI-Service execute 入口与鉴权
ai_service/runtime/agent_runtime.py          三态状态机 / 预算 / 租约检查点 / 六段事件
ai_service/observability/events.py           NDJSON EventSink + durable ack
ai_service/understanding/                    LLM 结构化理解
ai_service/policy/                           确定性策略 Understanding → ExecutionPlan
ai_service/execution/                        工具编排、EXISTENCE 短路、claims 生成
ai_service/verification/ + render/           claims 校验与确定性渲染
feature_assistant/routers/internal_agent.py  NDJSON 事件接收与租约查询
feature_assistant/services/agent_client.py   Worker → AI-Service HTTP 客户端
feature_assistant/common/settings.py         配置与 provider 开关
feature_assistant/common/errors.py           AppError -> HTTP 状态码
feature_assistant/models/models.py           6 张表（模型 v2）
feature_assistant/models/enums.py            渠道/消息/轮次/执行/工单/知识源枚举
feature_assistant/services/conversation_service.py  入站消息、COLLECTING 合并、web 作废、查询
feature_assistant/services/run_service.py    收集窗口关闭、租约回收、attempt 领取、结算
feature_assistant/agent/execution.py          当前 AgentRequest 组装（history/principal/scope/deadline）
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
ai_service/                                  当前独立执行服务（详见 docs/AI_SERVICE.md）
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
tests/test_ownership.py                      资源归属校验
tests/test_schema_migration.py               迁移与模型一致性 / 启动检查
tests/test_handoff_csat_reminder.py          转人工桥接 / 空闲单卡 / 工单群关单 / 卡片权限
tests/test_consistency.py                    失败转人工 / 原子封口 / 事件落库 / 作废投递 / 上下文继承
tests/test_hardening.py                      并发幂等 / 转人工告知 / 桥接与 CLOSED / 投递抢占 / 事件时间 / 非文本
tests/test_turn_messages.py                  Turn 输入快照 / 多人标注 / 截断 / 回复摘要与 reply 目标
tests/test_feishu_lifecycle.py               撤回 / 转人工暂停 / 图片桥接 / 领取顺序 / 回执提示 / 反馈 / 指标
```

接手后建议先跑一遍「0.2 启动」与 `GET /healthz`，确认环境可用，再按 P0 推进。
