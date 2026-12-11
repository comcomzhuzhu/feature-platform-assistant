# dewu 特征平台助手

> **当前状态**：骨架 + 数据模型 v2（6 表）+ 飞书工单群绑定（Phase 1–3）+ 回答投递 + 空闲单卡关单已完成；
> Agent Runtime 已拆为独立 AI-Service，主链路为「LLM 理解 → 确定性策略 → 执行 → 生成 → 校验 → 渲染 → 结算」；
> 权威目录由 `datasets/mock_catalog` 充当权威来源（精确核验口径），生产已配置但**尚未重启生效**；
> 端到端时序、归类点与「算被回答」的判据见 [ARCHITECTURE.md §2](docs/ARCHITECTURE.md)；
> 旧规则意图层、Phase Driver 与 shadow/routing 开关已删除，契约唯一真源为 `ai_service/contracts/`；
> 真实 HTTP RAG + OpenAI 兼容模型 + Windows 外部 RAG + PostgreSQL 的部署链路已在真实环境跑通，用户反馈飞书联调评测初步体验正常（2026-12-07）；
> 知识覆盖、召回/回答正确率与复杂多轮/跨线程语义仍需用真实失败样本持续评测。网页转人工/双向桥接与 CSAT 保留为 P2 旧链路，网页前端未开始。
> **唯一入口**：[功能地图](docs/FEATURES.md) ｜ [AI-Service 设计](docs/AI_SERVICE.md) ｜ [总体设计](docs/DESIGN.md) ｜ [交接说明](docs/HANDOFF.md) ｜ [文档索引](docs/CODE_GUIDE.md) ｜ [协作规范](AGENTS.md) ｜ [历史变更](discuss/)

## 1. 项目定位

| 项 | 内容 |
| --- | --- |
| 业务对象 | 特征平台的使用咨询与工单处理：特征口径、特征查询、接入用法 |
| 使用方 | 算法工程师、运营、产品 |
| 服务形态 | 飞书工单群内 AI 先答（Phase 1）+ 网页聊天窗口（Phase 2），共享同一后端 |
| 交付边界 | 问答会话、轮次、执行记录、引用、工单；不含前端、权威特征目录实时查询与 SSO |
| 不承担 | 全量群消息意图识别、自建向量数据库、多智能体编排、分布式调度 |

知识源规划：飞书文档、历史工单、人工答疑记录、平台代码、特征 SQL。

## 2. 当前状态速览

| 能力 | 状态 |
| --- | --- |
| 分层后端（routers / services / models / worker / infrastructure / channels） | 已完成 |
| 数据模型 v2：conversations / messages / turns / runs / tickets / citations | 已完成（迁移 `52d84575eeb7`） |
| AI-Service：理解 → 策略 → 执行 → 生成 → 校验 → 渲染 + run_events / claims / outbox | 已实现（迁移 `e1a2b3c4d5f6`） |
| 会话-轮次-run attempt 状态机、租约、退避重试 | 已完成 |
| web latest-wins（会话行锁串行）、群聊跨用户不作废、同会话串行 | 已完成 |
| 飞书事件回调：落库后 ACK、`message_id` 幂等（落库失败返回 500 由飞书重试） | 已完成 |
| 工单群绑定：建群回调 / 群事件 / 首条消息按 `chat_id` 收敛；无绑定群不建会话 | 已完成 |
| 群聊触发：requester 按 union_id 全收、值班及其他人仅 @、群级 30 秒窗口 | 已完成 |
| 非文本消息：落库并回复「暂不支持」；群聊按飞书 `event_time` 合并 | 已完成 |
| Turn 输入快照：回答前列出本轮覆盖的消息（多人标注、80 字摘要） | 已完成 |
| 飞书生命周期：撤回过滤、转人工暂停、图片桥接、Typing 回执 | 已完成 |
| 回答卡片与反馈按钮（有帮助 / 没帮助） | 已完成 |
| 进程内指标、`/api/v1/metrics` 与 Prometheus `/metrics` | 已完成；内部 token 鉴权，可选 Prometheus 叠加层，真实抓取待验证 |
| 回答卡片折叠摘要、引用消息编号、发起人优先 reply、通讯录姓名 | 已完成 |
| 消息追溯 `/api/v1/chat/traces/{message_id}` | 已完成 |
| 回答投递：reply 到线程、失败退避重试、作废轮次不再发送、`SENDING` 抢占防重复 | 已完成 |
| 会话生命周期接口（ACTIVE / RESOLVED / CLOSED） | 已完成 |
| 网页转人工 + 飞书线程双向桥接 | 已完成 |
| 模型重试耗尽自动转人工（建工单 / 通知群 / 告知用户） | 已完成 |
| 工单群空闲「是否解决」单卡（每工单一次，点击才关单） | 已完成 |
| 工单群满意度 | 本阶段关闭（开关默认 false） |
| 飞书交互卡片与 `card.action.trigger` 回调 | 已实现；真实租户联调已跑通基础问答，按钮全场景仍需覆盖 |
| 回答生成：唯一 OpenAI 兼容结构化 claims 链路 | 已完成（`ai_service/execution/generation.py`）；真实模型配置为必需项，EXISTENCE/SOP/无证据等路径零模型调用，无 placeholder 兜底 |
| Docker Compose + PostgreSQL 生产部署 | 已完成；真实 Linux + Windows 外部 RAG 部署链路已跑通 |
| 特征提及理解、候选消歧、Web/飞书稳定选择 | 理解层产出 `feature_mentions`；候选 token 由 Session 签发/校验；复杂歧义样本继续评测 |
| 失败轨迹导出脱敏待标注评测 JSONL | 已实现只读 CLI；真实数据导出与人工标注未做 |
| 真实检索与知识源登记表 | RAG 已接入真实 Milvus 集合；知识覆盖、召回质量与知识源登记表待补 |
| 引用强制策略（无引用时拒答/转工单） | 待拍板 |
| 飞书流式更新 | 未开始（事件加密已支持） |
| 网页聊天窗口、SSO/JWT | JWT 已支持；完整 Web UI/SSO 对接未开始 |
| 告警/Grafana、完整评测平台、审计 | 未建设；已有 Prometheus 导出、L1/L2/L3 评测、CI 工作流与诊断/候选导出 |

质量门禁：`ruff` 全绿；2026-12-11 沙箱外全量 `pytest` **581 passed**。
CI 工作流已实跑通过：2026-12-08 Ruff/Pytest/L2 × Python 3.12/3.13 六个矩阵组合全绿，
L1 检索评测在自托管 Milvus runner 上 success；L3 Agent 回放每日定时运行。
真实环境已完成基础飞书问答联调；“有没有用户分享特征 / 分享视频的”降级案例仍待按
`merged_question → 理解 → 策略 → RAG 命中/过滤 → 生成 → claim 校验` 取证，详见
[联调进展与待定位案例](discuss/20261207-feishu-e2e-retrieval-triage.md)。

## 3. 文档地图（按顺序阅读）

| 顺序 | 文档 | 作用 |
| --- | --- | --- |
| 1 | [功能地图](docs/FEATURES.md) | 按渠道、会话、AI、RAG、部署分类的“功能 → 代码 → 设计记录 → 限制”总入口 |
| 2 | [AI-Service 当前态设计](docs/AI_SERVICE.md) | 服务边界、HTTP 接口、契约、LLM 理解、确定性策略、工具执行、生成/校验/渲染、事件、配置与排障 |
| 3 | [总体设计](docs/DESIGN.md) | 阶段范围、架构与硬约束、飞书协议、功能流程、数据表、状态机、可观测与评测 |
| 4 | [交接说明](docs/HANDOFF.md) | 已定结论、待办优先级、后续替换点、已知坑、关键文件索引 |
| 5 | [文档索引](docs/CODE_GUIDE.md) | 全部现行文档与历史变更记录清单 |
| 6 | [协作规范](AGENTS.md) | 目录边界、DoD、文档与环境规范、代码风格、数据库与安全约束 |
| 7 | [部署手册](deploy/DEPLOY.flat.md) | Linux/Windows 分离部署、保留现有 env 的更新、验收与日志命令 |
| 8 | [飞书案例排查](discuss/20261207-feishu-e2e-retrieval-triage.md) | 消息合并/跨线程历史/RAG/模型/校验分层取证 |

<details>
<summary>历史按轮次文档入口（旧清单序号保留，完整记录以 CODE_GUIDE 为准）</summary>

| 顺序 | 文档 | 作用 |
| --- | --- | --- |
| 5 | [飞书触发最终版](discuss/20261126-thread-session-window.md) | 发起人免 @、线程级 session window、`/收集` 与 `/结束` |
| 6 | [渠道方案与工单分类](discuss/20261126-channel-iteration-design.md) | 渠道对比、群聊交互协议、工单分类建议 |
| 7 | [数据模型重设计](discuss/20261126-data-model-redesign.md) | 6 表取舍依据、迁移与不变式 |
| 8 | [厂商实践调研](discuss/20261126-vendor-ai-research.md) | 公开厂商做法与轻量方案复核 |
| 9 | [部署说明](discuss/20261126-docker-deploy.md) | Docker Compose、反向代理、飞书后台配置、备份与排障 |
| 10 | [CSAT/超时/转人工调研](discuss/20261126-csat-handoff-timeout-research.md) | Chatwoot / Zammad / FreeScout 源码结论与落地设计 |
| 11 | [转人工/超时/满意度实现](discuss/20261126-handoff-csat-reminder-implementation.md) | 迁移、接口、状态机、限制与实测 |
| 12 | [一致性加固](discuss/20261126-consistency-hardening.md) | 失败自动转人工、原子封口、落库后 ACK、作废回答拦截 |
| 13 | [并发加固](discuss/20261127-concurrency-hardening.md) | 幂等冲突、CAS 抢占、SENDING 投递、事件时间、非文本消息 |
| 14 | [PostgreSQL 运行时](discuss/20261127-postgresql-only-runtime.md) | 运行时切 PG：配置、依赖、启动迁移与待验证项 |
| 15 | [Turn 输入快照](discuss/20261127-turn-input-snapshot.md) | `turn_messages`、回复覆盖消息摘要与 reply 最后一条 |
| 16 | [飞书体验加固](discuss/20261127-feishu-lifecycle-experience.md) | 撤回、暂停、图片桥接、回执、反馈、指标与 trace |
| 17 | [飞书体验细化](discuss/20261127-feishu-experience-refinements.md) | 👀 回执、折叠摘要、引用编号、发起人 reply、姓名、trace |
| 18 | [虚拟机部署包](discuss/20261127-vm-docker-deployment.md) | Docker Compose 压缩包、版本矩阵与部署步骤 |
| 19 | [移除飞书群白名单](discuss/20261127-remove-feishu-chat-whitelist.md) | 按机器人所在群工作、任意群首条免 @、动态工单群 |
| 20 | [飞书长连接](discuss/20261127-feishu-long-connection.md) | WebSocket 主动外连、无需公网 Request URL、事件还原与限制 |
| 21 | [版本与日志](discuss/20261127-runtime-version-and-logs.md) | 版本号 0.2.0、`/healthz` 字段、启动与事件链路日志 |
| 22 | [精简部署](discuss/20261127-simplify-docker-update.md) | `deploy.sh`、compose 内置构建参数、覆盖式更新 3 步 |
| 23 | [飞书事件诊断日志](discuss/20261127-feishu-event-diagnostics.md) | 事件到达、过滤、触发、入队、生成、投递逐段日志；版本 0.2.1 |
| 24 | [卡片原地更新](discuss/20261127-csat-card-in-place.md) | 点击已解决/评分后原卡片原地更新，不再新发满意度卡片；版本 0.2.2 |
| 25 | [项目临时目录固定](discuss/20261128-project-tempdir.md) | Python 临时目录固定到 `qoder/tmp`，避免沙箱回退到根目录；启动钩子与回归测试 |
| 26 | [db seccomp 配置](discuss/20261128-compose-db-seccomp.md) | Compose db 容器内置 `seccomp:unconfined`，随包发布，免手工修改 |
| 27 | [缺陷审查修复](discuss/20261128-bug-review-fixes.md) | 租约/投递事务/结算竞态/转人工告知/加密事件/Alembic 版本校验 |
| 28 | [飞书回执参数修复](discuss/20261129-feishu-reaction-typing.md) | 回执改用合法 `Typing`，统一客户端默认值并补请求体测试 |
| 29 | [提醒延迟与显式解决](discuss/20261129-reminder-delay-and-resolve-command.md) | 默认 3 小时、最低 2 小时提醒；支持 `/解决` 与 `@机器人 解决` |
| 30 | [工单群绑定实施](discuss/20261202-ticket-group-binding.md) | Phase 1–3：绑定字段与回调鉴权、无绑定群不建会话、空闲单卡关单；删除手工建单与文字关单 |

</details>

`docs/` 只放与当前代码一致的文档；`discuss/` 是历史变更（只追加不改写）；`discuss/reference/` 是外部资料。

## 4. 快速开始

### 4.1 本地运行

要求 Python 3.12+ 与可用的 PostgreSQL：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python qoder\install_tempdir_hook.py
python -m pip install -r requirements.txt

# 复制配置模板，并把 DATABASE_URL 改成实际 PostgreSQL 连接串
Copy-Item .env.example .env

# 首次启动必须先迁移
python -m alembic upgrade head

python -m feature_assistant.main
# 另一个终端启动独立 AI-Service
python -m ai_service.main
```

默认 `http://127.0.0.1:8000`（Session Service）与 `http://127.0.0.1:8100`（AI-Service）；
接口文档 `/docs`，健康检查 `/healthz`。两个进程必须配置相同的 `INTERNAL_SERVICE_TOKEN`。
运行时统一 PostgreSQL（`asyncpg`）；`pytest` 使用临时 SQLite（仅测试，安装 `requirements-dev.txt` 即可），不连接 PostgreSQL。
项目根目录启动 Python 时，已安装的 `qoder` 启动钩子会把 `TMP`、`TEMP` 和 `tempfile` 临时文件固定到 `qoder/tmp`；重建 `.venv` 后需重新运行 `python qoder\install_tempdir_hook.py`。

### 4.2 Docker 部署

推荐使用平铺版全链路包 `dist/feature-assistant-deploy-20261209.zip`（已含 app、AI-Service、
RAG 最小源码、`deploy.sh` 与 `DEPLOY.md`）：

```bash
unzip feature-assistant-deploy-20261209.zip
cd feature-assistant-deploy-20261209
cp .env.production.example .env.production   # 修改密码、内部 token、外部 RAG 地址
bash deploy.sh                               # 默认 external：只构建 app/ai-service
```

日常更新只需三步；目录中已有 `.env.production` 时不会被 zip 覆盖，请显式继续使用它：

```bash
cd /root
unzip -o feature-assistant-deploy-20261209.zip
cd feature-assistant-deploy-20261209
export ENV_FILE=.env.production
bash deploy.sh
```

RAG 默认 `RAG_MODE=external`：Linux 侧只跑 app/ai-service/db，RAG 跑在 Windows GPU
或其它外部服务，通过 `RAG_BASE_URL` + `RAG_RETRIEVAL_TOKEN` 连接，不构建 CPU torch。
没有外部 RAG 时可设 `RAG_MODE=builtin`，由本包在 Linux 本机构建 CPU 版 `feature-rag`。
本仓库直接部署 external 模式不需要 `knowledge_base/`；builtin 模式使用仓库内 vendored
`deploy/knowledge_base/kb_src`（打包后为包内 `knowledge_base/`），不再依赖外部仓库。

```bash
cp .env.production.example .env.production
bash deploy.sh
```

重新打包：`.\deploy\package.ps1`（或 `python deploy\build_deploy_zip.py`）
（默认读取仓库内 `deploy/knowledge_base/kb_src`；`--kb-root` 可指向外部 knowledge_base
兜底，产物为 `dist/feature-assistant-deploy-20261209.zip`）。
本轮候选包 SHA256：`3eea732d7b2cf40a72575908cc3c3ffb95f6b942af7c2d8ded9ec04589cec620`；
zip 不含真实 env，部署前仍需按实际环境填写密钥与目录配置。

> external 模式需要 `RAG_BASE_URL`（如 `http://192.168.91.101:8009`）与
> `RAG_RETRIEVAL_TOKEN`；Milvus、BGE-M3 模型与 CUDA torch 都在外部 RAG 主机上，
> Linux 侧不再需要 `MILVUS_URL`/`BGE_MODEL_HOST_PATH`。
> builtin 模式才需要这些键，并会构建 CPU torch。
>
> `deploy.sh`/`verify.sh` 自动识别 `.env.production`、`.env.product`、`.env.product.txt`，
> 也可显式 `ENV_FILE=<文件名> bash deploy.sh`。关键链路可用 `LOG_LEVEL=INFO` 查看
> `question_accepted`、`agent_start`、`rag_http`、`model_call`、`claim_validation`、
> `degraded` 等日志；详见[部署包说明](deploy/DEPLOY.flat.md)。
>
> 0.2.3 起，飞书群必须先通过绑定回调（`FEISHU_PLATFORM_CALLBACK_SECRET`）绑定；
> 未绑定群只登记 `PENDING` 工单，不创建会话、不回复。已有群升级前需补一次绑定回调。
>
> 生产启动会校验 `INTERNAL_SERVICE_TOKEN`、`JWT_SECRET` 与 `DATABASE_URL`，拒绝空值或
> `CHANGE_ME_*`，且 `JWT_ISSUE_ENABLED=false`；`JWT_SECRET` 在所有环境都不能为空。
> Web 只接受 Bearer JWT，不存在 `X-User-Id`/固定 dev-user 身份兜底。
> AI-Service 启动和构建模型时还强制要求真实 `MODEL_API_KEY`、`MODEL_BASE_URL`、`MODEL_NAME`。

版本：Python 3.13 / PostgreSQL 16 / Compose v2；依赖锁定在 `requirements.lock`。
app 容器启动前自动执行 `alembic upgrade head`；AI-Service 以同一镜像的独立 `ai-service` 容器运行，不执行迁移、不连接数据库。app 的 worker 只能单实例运行。
详见 [部署包说明](discuss/20261127-vm-docker-deployment.md) 与 [部署说明](discuss/20261126-docker-deploy.md)。

可选叠加 Prometheus 承接长期指标（默认部署不变）：

```bash
mkdir -p /opt/feature-assistant/prometheus deploy/prometheus/credentials
printf '%s' "$INTERNAL_SERVICE_TOKEN" > deploy/prometheus/credentials/internal_service_token
docker compose -f docker-compose.yml -f docker-compose.prometheus.yml up -d
```

两个服务各自暴露 `GET /metrics`（Prometheus text exposition，需 `INTERNAL_SERVICE_TOKEN`）；
指标只在进程内聚合、重启清零，不叠加时无长期趋势。详见
[指标对接变更记录](discuss/20261207-metrics-prometheus-integration.md)。

### 4.3 数据库迁移

```powershell
python -m alembic upgrade head                              # 应用迁移
python -m alembic revision --autogenerate -m "描述"          # 模型改动后生成迁移
```

`migrations/env.py` 读取 `settings.database_url`；`alembic.ini` 保持纯 ASCII。未迁移时启动会快速失败并提示。

### 4.4 接入真实特征知识 RAG

当前唯一主链路是 AI-Service 的 Agent Runtime；旧 `AnswerService` 及其 model_client/retrieval 已删除。启用步骤：

1. 在独立的 `knowledge_base` 项目配置 `FEATURE_CHUNKS_COLLECTION`（正式环境不要使用冒烟集合名）、BGE-M3、Milvus 和 `RAG_RETRIEVAL_TOKEN`，用 `feature_knowledge.import_data` 导入表格、代码/SQL 或工单；可先 `--dry-run` 检查列映射与失败行。**本轮新增 `feature_id/display_name/status/feature_key` 字段，必须使用新集合名重建并重导入；旧集合不能原地兼容新代码。**
2. 启动特征 RAG 查询服务（`deploy/knowledge_base/start_rag_windows.py`，`:8009`），确认 `POST /retrieve` 可访问。
3. 在本项目 `.env`/生产环境配置 `AGENT_SEARCH_KNOWLEDGE_ENABLED=true`、`RAG_BASE_URL`、`RAG_RETRIEVAL_TOKEN`。候选选择 token 复用 `INTERNAL_SERVICE_TOKEN` 派生，默认 10 分钟有效，可用 `FEATURE_SELECTION_TTL_SECONDS` 调整。
4. 配置 `MODEL_BASE_URL`、`MODEL_API_KEY`、`MODEL_NAME`，重启 AI-Service。模型只生成结构化 claims，最终引用由服务端校验和渲染；不再有 placeholder 生成兜底。

完整资料格式、列映射、错误码与限制见 [RAG 接入记录](discuss/20261204-feature-knowledge-rag.md)。早期已用独立冒烟集合和脱敏样例验证真实 BGE-M3/Milvus 检索及 qwen-flash 生成；2026-12-07 真实 Session/PostgreSQL/飞书基础问答已由用户确认跑通。真实内部资料覆盖、L1/L2 持续门禁、L3 回放与质量评测仍需补；无证据时安全降级，不会断言特征不存在。

### 4.5 本地联调：mock 权威目录与 SOP 手册

mock 权威目录（S1）从 `datasets/feature_csv/*.csv` 加载，按 token 匹配特征名/别名/ID；
`feature_set` / `qps` 为确定性 SYNTHETIC 字段，**不得当作真实业务口径**：

```powershell
.\.venv\Scripts\python.exe -m datasets.mock_catalog
# 默认 http://127.0.0.1:8010；MOCK_CATALOG_TOKEN 非空时要求 Bearer
```

SOP 手册来源为 `datasets/sop/feature_platform_sop.jsonl`（飞书手册：
`https://my.feishu.cn/wiki/Xdl1wcIeQiPXYnksUI1c8BKZnzd`）。SOP 计划仍是
`[rag] + source_types=[SOP]`，但执行层直接读本地手册，**不发起外部 RAG**；
未命中返回 `EMPTY` → `DEGRADED(SOP_NOT_FOUND)`。真实 SOP KB 尚未接入。

现役配置（不存在 `AGENT_UNDERSTAND_SHADOW_ENABLED` / `AGENT_UNDERSTAND_ROUTING_ENABLED`）：

- `AGENT_UNDERSTAND_TIMEOUT_SECONDS` / `AGENT_UNDERSTAND_MAX_TOKENS`：理解层独立超时与 token；
- `AGENT_GENERATION_TIMEOUT_SECONDS` / `AGENT_GENERATION_MAX_TOKENS`：生成层独立超时与 token；
- `AGENT_ALLOWED_SOURCE_TYPES`：**必须包含 `SOP`**，否则 SOP 计划
  `DECLINE(PERMISSION_DENIED)`；`.env.example` / `.env.production.example` 已包含。

## 5. 目录结构

```text
dewu-feature-platform-assistant/
├── README.md                      # 唯一入口（本文件）
├── AGENTS.md                      # 协作规范（Agent / 开发者必读）
├── docs/                          # 当前态文档
│   ├── ARCHITECTURE.md            # 消息全链路、架构时序与模块手册
│   ├── DESIGN.md                  # 设计文档 v3
│   ├── AI_SERVICE.md              # AI-Service 当前态设计与契约
│   ├── FEATURES.md                # 功能地图与代码入口
│   ├── HANDOFF.md                 # 交接：结论、待办、替换点、已知坑
│   ├── agent-runtime-selection.md # AI-Service 架构唯一设计文档
│   ├── PACKAGING.md               # 打包与部署包自检
│   ├── EVAL_SYSTEM.md             # 接口驱动评测（设计待开发）
│   ├── OBSERVABILITY_FRONTEND.md  # 可观测前端（设计待开发）
│   ├── MODEL_HARDENING.md         # 模型加固（设计待开发）
│   └── CODE_GUIDE.md              # 文档索引
├── discuss/                       # 历史变更与调研（append-only）
│   ├── 2026112x-*.md              # 变更记录
│   └── reference/                 # 外部资料
├── ai_service/                    # 独立 AI-Service（单 attempt 执行与事件上报）
│   ├── main.py                    # uvicorn 入口（8100）
│   ├── app.py                     # /v1/agent/execute、/healthz、/metrics
│   ├── settings.py                # 模型/RAG/目录、超时/token、工具上限与租约配置
│   ├── contracts/                 # 唯一契约真源：Request / Understanding / Plan / Evidence / Claim / Outcome / Event / Response
│   ├── understanding/             # LLM 结构化理解（prompt、schema/禁止项校验、重试、降级）
│   ├── policy/                    # 确定性策略：scope、precondition、SOP 映射、计划模板
│   ├── execution/                 # 按计划执行、EXISTENCE 短路、本地 SOP 供给、claims 生成
│   ├── tools/                     # 只读 catalog / rag
│   ├── verification/              # claims × evidence 判定与存在断言门禁
│   ├── render/                    # 确定性模板与引用
│   ├── runtime/agent_runtime.py   # 三态薄状态机、预算、租约检查点、事件
│   ├── observability/             # NDJSON 事件、有界指标、trace
│   ├── cancellation.py            # 租约有效性检查
│   ├── attempt_registry.py        # 进程内 attempt 防重
│   ├── http_clients.py            # 共享 httpx 连接池
│   ├── gateway_probe.py           # 模型网关能力探针（非运行链路）
│   └── utils.py                   # naive UTC / ID 等基础设施
├── feature_assistant/
│   ├── main.py                    # 启动入口
│   ├── app.py                     # FastAPI 装配、CORS、lifespan、worker
│   ├── dependencies.py            # 依赖注入
│   ├── schemas/                   # Pydantic 数据契约（agent_runtime / diagnostics）
│   ├── common/                    # 配置、错误、工具
│   ├── models/                    # 11 张表（含 turn_messages 与 Agent Runtime 表）与枚举
│   ├── routers/                   # health / chat / tickets / channels / internal_agent
│   ├── services/                  # auth / conversation / run / agent_client / ticket
│   ├── channels/feishu/           # 事件解析、触发判定、客户端、投递
│   ├── worker/                    # 轮询执行器（只调用 AI-Service）
│   └── infrastructure/            # 数据库与外部客户端装配
├── migrations/                    # Alembic revisions
├── tests/                         # 单元、集成与离线评测用例
├── datasets/                      # 只读联调数据与评测资产
│   ├── feature_csv/               # 特征样例 CSV（SYNTHETIC-非真实业务口径）
│   ├── gold/                      # 金标问答与特征清单
│   ├── sop/                       # SOP 手册 JSONL（本地供给）
│   ├── mock_catalog/              # mock 权威目录 FastAPI（联调用）
│   └── scripts/                   # 导入、评测与回放脚本（含 import_sop.py）
├── docker/entrypoint.sh           # 迁移 + 启动
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── .env.production.example
├── alembic.ini
├── pyproject.toml
├── requirements.txt
├── requirements.lock              # 运行时依赖精确版本（Docker 构建约束）
└── requirements-dev.txt
```

## 6. 接口

Web 身份只接受一种方式：`Authorization: Bearer <JWT>`。服务使用 HS256 校验签名与过期时间，
`sub` 作为 user_id；仅传 `X-User-Id` 返回 401，没有 dev/disabled 分支。

本地联调可先调用 `POST /api/v1/auth/token` 用 `user_id` 换 token（需 `JWT_ISSUE_ENABLED=true`）；生产应由 SSO 用同一 `JWT_SECRET` 签发，并保持签发端点关闭。

AI-Service 在 `127.0.0.1:8100` 独立暴露：`POST /v1/agent/execute`（Bearer
`INTERNAL_SERVICE_TOKEN`）、`GET /healthz`（无鉴权）、`GET /metrics`（Bearer）。
Session 侧接口如下：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/healthz` | 健康检查（含数据库连通性） |
| POST | `/api/v1/auth/token` | 本地 JWT 签发：`{"user_id":"algo-a"}` → Bearer token |
| GET | `/api/v1/metrics` | 进程内计数、时延与成功率快照（单实例、重启清零）；需 `INTERNAL_SERVICE_TOKEN` |
| GET | `/metrics` | Prometheus text exposition；需同一内部 token；可选 Prometheus 叠加层抓取 |
| GET | `/api/v1/chat/traces/{message_id}` | 按飞书/内部消息 id 追溯 turn → run（用户归属校验） |
| GET | `/internal/v1/agent/diagnostics?run_id=...` 或 `?trace_id=...` | 内部排障：跨 attempt 事件、校验/repair、模型/RAG 摘要、claims/citations；需 `INTERNAL_SERVICE_TOKEN`，二选一参数 |
| POST | `/api/v1/chat/messages` | 提交提问，返回 202 与 `turn_id` / `run_id` |
| GET | `/api/v1/chat/conversations` | 当前用户的会话列表 |
| GET | `/api/v1/chat/conversations/{id}` | 会话详情（轮次、运行记录、回答、引用） |
| GET | `/api/v1/chat/turns/{id}` | 单轮详情，用于轮询回答 |
| PATCH | `/api/v1/chat/conversations/{id}/status` | 会话状态：ACTIVE / RESOLVED / CLOSED |
| POST | `/api/v1/chat/conversations/{id}/handoff` | 网页转人工：建工单、通知飞书群、暂停 AI |
| POST | `/api/v1/chat/conversations/{id}/messages` | 转人工期间网页消息桥接到飞书线程 |
| POST | `/api/v1/chat/conversations/{id}/resolve` | 发起人确认解决，可一并提交满意度 |
| POST | `/api/v1/chat/conversations/{id}/csat` | 提交满意度 1–5 分 |
| POST | `/api/v1/channels/feishu/events` | 飞书事件回调（URL 校验、触发判定、卡片动作） |
| POST | `/api/v1/internal/feishu/ticket-groups/bind` | 特征平台机器人建群回调，HMAC 签名写入 `chat_id`、requester `union_id/open_id/name`、值班 `union_id` 与建群时间并绑定会话 |
| GET | `/api/v1/tickets` | 当前用户的工单列表（只展示 BOUND） |
| GET | `/api/v1/tickets/{id}` | 工单详情（只展示 BOUND） |

`POST /api/v1/chat/messages` 支持 `channel`（`web` / `feishu_group` / `feishu_p2p`）、`external_ref`、`external_message_id`、`sender_ref`、`sender_union_id`（后两者不超过 64 字符，超长返回 400）；飞书渠道缺少 `external_ref` 会被拒绝。

特征歧义澄清时，`GET /api/v1/chat/turns/{id}` 的 `runs[].diagnostics` 会返回 `selection_required=true` 和最多 5 个真实候选（含 `selection_token`）。Web 应把用户选择作为 `feature_selection` 提交：

```json
{
  "conversation_id": "conv_xxx",
  "question": "继续",
  "feature_selection": {
    "feature_key": "derived:profile:user_gender",
    "resource_id": "table_a",
    "status": "ACTIVE",
    "selection_token": "候选返回的短时 token"
  }
}
```

服务端恢复原问题并校验 token/候选摘要；`question` 不会覆盖原问题，也不需要把展示名拼回文本。重复提交按 token 摘要幂等处理。飞书候选按钮走同一套校验与选择语义。

失败轨迹导出（只读、PENDING 人工标注）：

```powershell
.\.venv\Scripts\python.exe -m feature_assistant.cli.export_eval_candidates `
  --output .\eval-candidates.jsonl --limit 100
```

可用 `--since/--until/--conversation-id` 筛选，`--no-text` 只导出元数据；文件已存在时拒绝覆盖。输出不是标准答案或完整评测平台，详见 [本轮变更记录](discuss/20261205-feature-disambiguation.md)。

```powershell
$token = (Invoke-RestMethod -Uri http://127.0.0.1:8000/api/v1/auth/token `
  -Method Post -ContentType "application/json" `
  -Body (@{ user_id = "algo-a" } | ConvertTo-Json)).access_token
$headers = @{ Authorization = "Bearer $token" }

$body = @{ question = "user_gender 这个特征的定义和单位是什么？" } | ConvertTo-Json
$ask = Invoke-RestMethod -Uri http://127.0.0.1:8000/api/v1/chat/messages `
  -Method Post -ContentType "application/json" -Headers $headers -Body $body

Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/chat/turns/$($ask.turn_id)" `
  -Headers $headers
```

## 7. 数据模型与状态机

完整字段、索引与枚举见 [设计文档](docs/DESIGN.md) 第 6 节。

| 表 | 作用 |
| --- | --- |
| `conversations` | 会话：`channel` / `external_ref` / `owner_user_id` / `owner_union_id` / ACTIVE-RESOLVED-CLOSED / 解决归属 / 转人工 / 提醒 / CSAT |
| `messages` | 逐条消息：`external_message_id` 幂等、`sender_union_id`、`event_time` 事件时间、入站/出站、投递状态、桥接目标 |
| `turns` | 轮次：COLLECTING -> QUEUED -> RUNNING -> 终态；`merged_question` 快照 |
| `turn_messages` | 轮次输入快照：本轮纳入的消息、顺序、发送者与 80 字摘要 |
| `runs` | 执行 attempt：QUEUED / RUNNING / SUCCEEDED / FAILED / CANCELLED / EXPIRED |
| `tickets` | 工单：OPEN / IN_PROGRESS / WAITING_USER / RESOLVED / CLOSED；`chat_id` / requester union_id+name / 值班 union_id 名单 / 建群时间 / PENDING-BOUND |
| `citations` | 引用：关联 run，保留来源、文档版本与命中片段快照；Agent 证据类型/信任/观察时间 |
| `run_events` | Agent 过程事件：turn 内 `seq` 单调、event_id 幂等；不是第二套状态机 |
| `answer_claims` | 最终回答的结构化 claim：`(run_id, claim_id)` 与 `(run_id, position)` 唯一 |
| `claim_citations` | claim 与 citation 多对多；与最终回答同属 finish 事务 |
| `handoff_outbox` | HANDOFF 副作用 outbox：`handoff:{run_id}` 幂等，事务外执行转人工 |

```text
Turn: COLLECTING -> QUEUED -> RUNNING -> COMPLETED
                            \-> FAILED
        QUEUED/RUNNING --(web 新提问)--> SUPERSEDED

Run:  QUEUED -> RUNNING -> SUCCEEDED
                        \-> FAILED / EXPIRED（追加 attempt，达到上限则 Turn FAILED）
                        \-> CANCELLED（轮次作废）

Ticket: OPEN -> IN_PROGRESS -> WAITING_USER -> RESOLVED -> CLOSED

Conversation 解决归属: USER_CONFIRMED / AGENT_CONFIRMED / ASSUMED_TIMEOUT
工单群: 空闲单卡（每工单一次）-> 点击已解决 -> 工单 RESOLVED + 会话 CLOSED

Message(出站): PENDING -> SENDING -> SENT / FAILED
               PENDING / SENDING / FAILED --(轮次作废)--> CANCELLED
               SENDING 租约 2 分钟，超时后可被重新领取（至少一次）
```

关键语义：

1. **工单群**：一个群一个会话（`external_ref=chat_id`）；群内一个 COLLECTING 窗口，静默 30 秒后按 `event_time` 排序打包 `merged_question`；同会话最多一个 `RUNNING`，后续轮次排队。没有绑定工单的群只登记 PENDING，不建会话。
2. **Web**：直接 `QUEUED`；新提问在会话行锁内把旧的非终态轮次置 `SUPERSEDED`，未领取 run 置 `CANCELLED`，执行中的 run 结算时丢弃结果。
3. **重试**：失败/租约过期为 `FAILED` / `EXPIRED`，按 `attempt_no` 新建下一次执行，历史不覆盖；重试耗尽自动转人工。
4. **回答**：成功时写 outbound message（web 直接 `SENT`，飞书先 `PENDING` 由渠道层发送）并写 citations；投递前以 `SENDING` 抢占，轮次已作废则置 `CANCELLED` 不发送；飞书回答前会列出本轮覆盖的消息摘要。
5. **工单**：同一会话最多一个未关闭工单；一个 `chat_id` 一张工单；PENDING 不对外展示，BOUND 后 owner 不可变。
6. **转人工（P2 旧链路）**：网页会话 `handoff_at` 非空时 AI 暂停；消息经 `handoff_ref` 与飞书线程双向桥接；模型失败自动转人工复用同一套工单与通知。
7. **空闲与关单**：工单群最后一条消息后默认 3 小时发一次「问题解决了吗」（配置低于 2 小时按 2 小时执行）；
   新消息重置计时但不重发；无点击不自动关单；点击「已解决」才关工单与会话。工单群 CSAT 本阶段关闭。

## 8. 飞书群聊触发策略

| 项 | 规则 |
| --- | --- |
| 生效范围 | 仅已绑定工单群（`Ticket.bind_status=BOUND`）；无绑定群只登记 PENDING |
| 发起人 | requester 身份来自建群回调，不从群主/首条消息推断；优先按 `union_id` 匹配，ACTIVE 时所有普通消息都接收；历史记录缺 union 时回退 open_id |
| 值班同学及其他人 | 值班 `union_id` 仅按工单记录，不免 @；只有 @机器人 才进入问答链路 |
| 合并窗口 | 群级 session window，最后一条消息后 `GROUP_COLLECT_SECONDS`（默认 30 秒）无新消息即提交 |
| 多人同窗 | `merged_question` 按 `[发送者] 内容` 逐行标注 |
| 重开 | `/收集` 只恢复已有会话，不创建新会话 |
| 关单 | 空闲「问题解决了吗」单卡每工单一次；点击「已解决」才关工单与会话；无文字关单命令 |
| 卡片操作 | 仅 requester 可点「已解决 / 还没解决 / 有帮助 / 没帮助」；操作人优先按 `operator.union_id` 校验，历史会话回退 open_id（工单群满意度关闭） |
| 撤回 | 订阅 `im.message.recalled_v1`；撤回消息不参与未封口 Turn 合并 |
| 转人工 | 群聊 `handoff_at` 非空时 AI 暂停并提示；发送 `/收集` 恢复 |
| 回执 | 收到消息异步加 `Typing` 表情；需表情回复权限，失败静默 |
| 事件入口 | 默认 HTTP 回调（需公网 Request URL）；`FEISHU_LONG_CONNECTION_ENABLED=true` 改用 WebSocket 长连接，无需公网入口 |
| 权限依赖 | `im:message.group_msg` 已具备并实测可用，用于 requester 免 @ 与全群消息判定；发消息、表情回复、姓名读取沿用现有权限；必须配置 `FEISHU_BOT_OPEN_ID`，否则 @ 不触发 |
| 绑定回调 | `POST /api/v1/internal/feishu/ticket-groups/bind`；必填 `chat_id`、`initiator_union_id`、`initiator_open_id`、`group_created_at`，另可传 `requester_name`、`oncall_union_ids`；HMAC-SHA256 服务间签名，默认 300 秒偏差、600 秒 nonce 去重；重复回调只补空值，不覆盖已绑定的群名/摘要/姓名/值班名单/建群时间，冲突保留原发起人 |

注意：机器人只应被拉入工单群；没有绑定回调的群只登记 PENDING 工单，不创建会话、不进入 AI。

详细规则与代价见 [飞书触发最终版](discuss/20261126-thread-session-window.md)。

## 9. 测试

```powershell
python -m pip install -r requirements-dev.txt
python -m ruff check feature_assistant ai_service tests datasets
python -m pytest
```

测试使用临时 SQLite（仅测试，运行时统一 PostgreSQL）+ 真实 Alembic 迁移建表，不污染运行库。用例覆盖消息幂等、并发重复投递、COLLECTING 合并与原子封口、Turn 输入快照与回复摘要、折叠卡片、引用消息编号、发起人优先 reply、事件时间排序、撤回过滤、转人工暂停与恢复、图片桥接、回执/失败提示/反馈按钮、指标与 trace、会话串行、run attempt 重试、租约回收、有效租约覆盖 Agent 预算、租约耗尽自动转人工、web 作废与并发 latest-wins、结算条件抢占、引用校验、`[S#]` 来源筛选、工单状态机、资源归属、飞书触发与投递、投递 `SENDING` 抢占与崩溃回收、事件同步落库与失败 500、HTTP 加密事件验签解密、作废回答不投递、上下文继承、非文本消息提示、CLOSED 提示、会话生命周期、转人工与双向桥接、失败自动转人工、两段式超时、满意度与卡片权限、长连接事件还原与开关、Alembic 版本校验、项目临时目录固定、迁移一致性，以及目标态 AI-Service 的契约、LLM 理解、确定性策略、工具/执行、生成、校验/渲染、预算/租约/事件、渠道门控、SOP 手册、mock 权威目录与 JSON mode 可达性。

## 10. 后续替换点

1. **知识检索**：`ai_service/tools/rag.py` 接入飞书文档 / 历史工单 / 代码 / SQL 混合检索；SOP 当前读本地 `datasets/sop/*.jsonl`，真实 SOP KB 待接入。
2. **模型**：[generation.py](ai_service/execution/generation.py) 是唯一结构化 claims 生成实现，必须配置真实 OpenAI 兼容模型；JSON mode 未启用。
3. **身份**：[auth.py](feature_assistant/services/auth.py) 仅提供 JWT（HS256）encode/decode；公司 SSO、角色与资源 ACL 待接入。
4. **飞书**：流式更新与测试企业联调（HTTP 加密事件已支持，AI 回答已使用卡片）。
5. **知识源与轨迹**：`knowledge_sources` / `knowledge_documents` / `run_steps` 按需迁移新增。
6. **执行器**：轮询 worker -> 消息队列；复用 `RunService.claim_next` 与 Agent `finish_attempt`。

## 11. 已知限制

- worker 内嵌、单实例；多副本前需先切队列并补并发约束。
- Web 身份只有 Bearer JWT；SSO、角色与资源 ACL 尚未实现，所有合法 JWT 用户使用同一默认权限码/来源范围。
- 主链路已接入外部 RAG 与 OpenAI 兼容结构化模型；缺少模型必需配置时 AI-Service 拒绝启动，不提供占位答案兜底。
- 飞书 HTTP 加密事件已支持：配置 `FEISHU_ENCRYPT_KEY` 后校验签名并解密；长连接模式由 SDK 内置加密。流式更新未实现；未配置应用凭据时回答与卡片停留在 `PENDING`。
- 交互卡片与基础问答已完成真实租户初步联调；候选/反馈/关单等按钮全场景、非发起人、过期 token 与异常回调仍需逐项验收。
- 转人工桥接依赖通知卡片发送成功并写入 `handoff_ref`；发送失败时工单已建，但网页消息暂时无法转投。
- 自动转人工后 web 与群聊都暂停 AI；群聊发送 `/收集` 可恢复。未配置 `FEISHU_HANDOFF_CHAT_ID` 时，web 转人工只建工单、不发群卡片；群聊直接在当前群提示。
- 会话 `CLOSED` 为终态且当前不能重开；由于群会话按 `chat_id` 复用，同一工单群即使在新线程发问也仍会被拒绝，需新建工单群或后续调整关单后重开策略。
- web 会话行锁依赖一次 UPDATE 获取写锁；单实例另有会话级 asyncio 锁，SQLite 跨会话高并发仍可能 `database is locked`（已设 5 秒 busy timeout），生产建议 PostgreSQL。
- 非转人工线程里的图片/文件只回复「暂不支持」；转人工线程以 `[图片]/[文件]` 占位桥接，附件本体不在网页展示。
- 飞书未提供公开的“消息编辑”事件，编辑内容不会实时同步；撤回事件已处理。
- 表情回执需要 `im:message.reaction` 类权限，未授权时静默失败。
- 多人摘要优先显示 `sender_name`；飞书事件默认不带姓名，未接通讯录或未授权时显示 open_id。
- 回答卡片为一次性发送，暂不支持流式增量更新；长回答按 ≤2000 字分段渲染。
- 折叠摘要已在基础联调中出现；不同客户端、复杂折叠内容与全部按钮交互仍需覆盖。回执 `Typing` 需表情回复权限。
- 投递 `SENDING` 租约为 2 分钟，发送超过该时长可能被重新领取并重复发送一次（至少一次语义）。
- 回答上下文取同一会话最近 10 轮完整问答，尚未做 token 预算与摘要压缩；RAG query 不自动使用历史改写，省略式追问可能召回不足。
- 值班同学读取会话的权限未实现（当前 API 严格按 owner 校验）。
- 指标为进程内聚合、单实例重启清零；长期趋势需叠加 Prometheus（见 §4.2），无告警与看板。
- 评测覆盖 L1 检索、L2 权威目录与 L3 Agent 回放（录制夹具、每日定时）；L4 SOP 未建。无限流、审计。

### 11.1 未接线 / 未验证（2026-12-11）

以下能力**尚未生效或未验证**，不得按已实现功能宣传：

| 项 | 实际状态 |
| --- | --- |
| 渠道/人群前置门控 | 装配已支持 `StaticSignalProvider.precondition_gate`，但 `ai_service/app.py` **未传规则函数**，默认不拦截；渠道白名单 / 停用人群 / 服务时段规则表待运营提供 |
| JSON mode / structured outputs | **未启用**；仅做离线可达性验证（拒答/降级路径可达），未接真实模型网关 |
| 结构化 SOP 证据字段 | 契约已加并由 `LocalSopSource` 生产（S6）；renderer 结构化优先、`Evidence.title` 优先、缺失回退 snippet；当前数据仍是本地占位手册 |
| 真实权威目录 | **未接入**；当前联调使用 `datasets/mock_catalog`（`feature_set` / `qps` 为 SYNTHETIC） |
| SOP 真实 KB | **未接入**；当前为本地手册供给（`datasets/sop/*.jsonl`），运行链路不调用 RagTool；`datasets/scripts/import_sop.py` 的默认导入集合名仍是占位 `kb_sop_chunks_placeholder` |
| 门控原因码可追溯 | **未写入** `ExecutionPlan` / 事件，仅用于门控函数诊断与测试 |
| `deploy/.env.full.example` | 不含 `AGENT_ALLOWED_SOURCE_TYPES`；部署以 `.env.example` / `.env.production.example` 为准 |
