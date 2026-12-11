# 功能地图与文档索引

> 更新：2026-12-07
> 用途：回答“开发了什么、代码在哪里、设计在哪里、哪些还没做”。
> 当前态以本文件、[`DESIGN.md`](DESIGN.md)、[`AI_SERVICE.md`](AI_SERVICE.md) 和代码为准；
> `discuss/` 是历史变更与调研，不保证其中提案仍与实现一致。

## 1. 先读哪份文档

| 想了解 | 入口 |
| --- | --- |
| 项目定位、快速启动、接口与数据模型速览 | [`README.md`](../README.md) |
| 总体架构、渠道协议、状态机、数据表、安全与评测 | [`DESIGN.md`](DESIGN.md) |
| **一条消息的完整链路、Session/渠道/Worker 模块职责、失败恢复** | [`ARCHITECTURE.md`](ARCHITECTURE.md) |
| **AI-Service 模块、接口、运行时、工具、模型、claims、配置** | [`AI_SERVICE.md`](AI_SERVICE.md) |
| 已定结论、当前待办、已知坑、关键文件 | [`HANDOFF.md`](HANDOFF.md) |
| 全部现行/历史文档 | [`CODE_GUIDE.md`](CODE_GUIDE.md) |
| Linux + Windows RAG 部署、验收和日志命令 | [`deploy/DEPLOY.flat.md`](../deploy/DEPLOY.flat.md) |
| 本会话飞书反馈与“分享视频”案例排查 | [`20261207-feishu-e2e-retrieval-triage.md`](../discuss/20261207-feishu-e2e-retrieval-triage.md) |

## 2. 功能总览

### 2.1 飞书接入与工单群

| 功能 | 当前状态 | 主要代码 | 设计/变更记录 |
| --- | --- | --- | --- |
| HTTP 事件回调、URL 校验、签名/加密 | 已实现 | `feature_assistant/routers/channels.py`、`channels/feishu/events.py` | [事件诊断](../discuss/20261127-feishu-event-diagnostics.md)、[生命周期体验](../discuss/20261127-feishu-lifecycle-experience.md) |
| WebSocket 长连接 | 已实现，可配置切换 | `channels/feishu/longconn.py` | [长连接](../discuss/20261127-feishu-long-connection.md) |
| 事件按 `message_id` 幂等、落库后 ACK | 已实现 | `services/conversation_service.py`、`routers/channels.py`、迁移 `52d84575eeb7` | [一致性加固](../discuss/20261126-consistency-hardening.md) |
| 工单群绑定回调、PENDING/BOUND 收敛 | 已实现；基础联调已跑通 | `routers/internal_feishu.py`、`services/ticket_group_service.py` | [工单群绑定](../discuss/20261202-ticket-group-binding-design.md) |
| requester union_id 免 @、其他人 @ 触发 | 已实现；依赖群消息权限 | `channels/feishu/events.py`、`services/ticket_group_service.py` | [union 身份](../discuss/20261205-ticket-requester-union-identity.md) |
| 群生命周期、撤回过滤、Typing 回执 | 已实现 | `channels/feishu/events.py`、`delivery.py` | [体验细化](../discuss/20261127-feishu-experience-refinements.md) |
| 回答 reply 到线程、失败退避、防重复投递 | 已实现 | `services/run_service.py`、`channels/feishu/delivery.py` | [并发加固](../discuss/20261127-concurrency-hardening.md) |
| 候选选择卡、反馈卡、空闲“是否解决”卡 | 已实现；按钮全场景仍需验收 | `channels/feishu/cards.py`、`events.py` | [特征消歧](../discuss/20261205-feature-disambiguation.md)、[关单卡](../discuss/20261202-ticket-group-binding-design.md) |
| 群解散/机器人被移出后关单与取消轮次 | 已实现 | `services/ticket_group_service.py` | [工单群绑定](../discuss/20261202-ticket-group-binding-design.md) |

**当前会话语义**：一个绑定工单群对应一个 `chat_id` 会话，不是按 `thread_root` 拆分；
`thread_ref` 用于回复和转人工定位。详细边界见 [DESIGN §4.2](DESIGN.md)。

### 2.2 Web、会话与转人工

| 功能 | 当前状态 | 主要代码 |
| --- | --- | --- |
| Web 提问、轮次详情、会话列表/详情、trace 查询 | 已实现；完整前端未开始 | `routers/chat.py`、`services/conversation_service.py` |
| Web latest-wins，旧轮次 SUPERSEDED/CANCELLED | 已实现 | `conversation_service.py`、`run_service.py` |
| 群聊 COLLECTING 静默窗口、消息按 event_time 合并 | 已实现，默认 30 秒 | `conversation_service.py`、`run_service.py` |
| 同会话 FIFO、最多一个 RUNNING、租约与 attempt | 已实现；单 worker 设计 | `services/run_service.py`、`worker/run_worker.py` |
| Turn 输入快照与“已综合 N 条消息” | 已实现 | `turn_messages` 表、`run_service.py`、`channels/feishu/cards.py` |
| 转人工暂停、Web↔飞书双向桥接 | 保留 P2 旧链路 | `services/handoff_service.py`、`services/handoff_outbox_service.py` |
| 自动转人工 outbox、重试与 fencing | 已实现，开关控制副作用 | `services/handoff_outbox_service.py`、迁移 `e1a2b3c4d5f6` |
| 会话提醒、满意度、显式 `/收集` | 已实现；工单群 CSAT 默认关闭 | `services/reminder_service.py`、`csat_service.py` |
| JWT HS256 身份、本地签发开关 | 已实现；SSO 未对接 | `services/auth.py`、`routers/auth.py` |

### 2.3 AI-Service 与 Agent Runtime

**完整当前态设计已单独整理到 [`AI_SERVICE.md`](AI_SERVICE.md)。**

| 功能 | 当前状态 | 主要代码 |
| --- | --- | --- |
| 独立 FastAPI、Bearer 内部鉴权、健康检查 | 已实现 | `ai_service/app.py`、`main.py` |
| 冻结的请求/理解/计划/证据/claim/outcome/事件契约 | 已实现；`ai_service/contracts/` 是唯一真源 | `ai_service/contracts/` |
| LLM 结构化理解（唯一意图来源） | 已实现；重试 1 次、失败降级 | `understanding/` |
| 确定性策略 `Understanding → ExecutionPlan` | 已实现；scope fail-closed、模板与步骤白名单 | `policy/` |
| 只读工具与执行层 | 已实现；catalog/rag coverage 三态、EXISTENCE 短路 | `tools/`、`execution/engine.py` |
| 回答生成（结构化 claims） | 已实现；仅 CONSULTATION 调用，repair ≤1，本地拒绝引用标记/Markdown | `execution/generation.py` |
| SOP 本地手册供给 | 已实现；SOP 计划短路到本地手册，不调用 RagTool；真实 KB 未接入 | `execution/sop_source.py`、`policy/sop.py`、`render/renderer.py` |
| Claim×Evidence 校验与确定性渲染 | 已实现；Session 不再二次校验/渲染 | `verification/`、`render/` |
| 特征候选选择闭环 | Session 负责 HMAC token；AI-Service 消费已验签 `feature_selection` | `services/feature_selection.py`、`conversation_service.py`、`channels/feishu/events.py` |
| NDJSON 事件、durable ack | 已实现；失败即终止执行 | `observability/events.py`、`routers/internal_agent.py` |
| 租约预检与执行中取消 | 已实现；不可确认时停止执行 | `ai_service/cancellation.py` |
| 进程内 attempt 防重 | 已实现；重启防重仍靠 Session dispatch marker | `attempt_registry.py` |
| run_events/claims/citations/outbox 落库 | 已实现 | 迁移 `e1a2b3c4d5f6`、`services/run_service.py` |
| 内部 run/trace 诊断 API | 已实现 | `routers/internal_agent.py`、`services/run_diagnostics.py` |
| 有界指标 + histogram、Prometheus `/metrics` | 已实现；内部 token 鉴权；真实抓取未验证 | `observability/metrics.py`、`feature_assistant/common/metrics.py` |
| CI 与 L1/L2/L3 评测工作流 | 保留；L3 回放已切新链路（6/6 通过） | `.github/workflows/*.yml`、`datasets/scripts/check_agent_replay.py`、`tests/test_understanding_eval.py` |
| 失败轨迹脱敏 JSONL 导出 | 已实现只读 CLI；人工标注未规模化 | `feature_assistant/cli/export_eval_candidates.py` |
| SOP 固定模板与未找到提醒 | 模板与本地手册供给已实现（不调用 RagTool）；真实 KB 内容未接入 | `execution/sop_source.py`、`policy/sop.py`、`render/templates.py` |
| 需求草拟 workflow | 无独立需求草稿生成器；`feature_requirement` 走通用事实回答 | `policy/engine.py`、`execution/generation.py` |
| FEATURE_GAP / FEATURE_CHANGE / 自由需求开发 | 未开放/明确禁止 | `contracts/claim.py`、`policy/engine.py` |
| SSE 流式、delegation 用户 JWT、多 Agent | 未实施；仅见于早期提案 | 不要按历史提案当作当前能力 |

### 2.4 特征知识与检索

| 功能 | 当前状态 | 位置/记录 |
| --- | --- | --- |
| 独立 `kb_feature_chunks_*` Milvus 集合、dense+sparse 混合召回 | 已接入；具体生产集合以 env 为准 | 外部 `knowledge_base/com/shizhuang/kb/feature_knowledge/` |
| 名称直查、别名/规范化、feature_ref 增强 | 由 LLM 理解产出 `feature_mentions`；检索侧保留名称直查 | 外部 KB `retrieval.py`、`understanding/` |
| `feature_key+resource_id+status` 身份与候选聚合 | 由 KB 检索候选与 Session 选择闭环承担 | KB `retrieval.py`、`services/feature_selection.py` |
| source_type/domain/resource/visibility/as_of 过滤 | 已实现；非空 domain/resource 时 fail closed | `tools/rag.py`、`tools/catalog.py`、KB `retrieval.py` |
| 稳定 source_version、trust、origin、observed_at | 契约已实现；真实资料登记仍需完善 | `contracts/evidence.py`、`verification/verifier.py` |
| 特征 CSV/数据集与导入脚本 | 已有联调数据；`datasets/feature_csv` 中样例含合成数据，**不能当作生产真实知识覆盖** | `datasets/`、KB `feature_knowledge/import_data.py` |
| 知识源登记、飞书文档/工单增量同步、知识回流 | 未完成/远期 | [HANDOFF](HANDOFF.md) P0/P2 |
| 权威存在性结论 | 已实现固定模板：目录记录/完整覆盖 + 快照；失败、覆盖不足、快照缺失一律降级；RAG 不能推出“不存在” | `tools/catalog.py`、`execution/engine.py`、`verification/verifier.py`、`render/` |

### 2.5 数据、部署与可观测性

| 功能 | 当前状态 | 入口 |
| --- | --- | --- |
| PostgreSQL + Alembic；启动只检查不建表 | 已实现 | `migrations/`、`feature_assistant/infrastructure/db.py` |
| 六张主表 + turn_messages + Agent Runtime 扩展 | 已落库；唯一约束见 DESIGN §6.4 | `models/models.py`、迁移 `e1a2b3c4d5f6` 等 |
| app/ai-service/db Compose 编排 | 已实现，单实例 | `docker-compose.yml` |
| external Windows GPU RAG / builtin Linux CPU RAG | 已实现；默认 external | `deploy.sh`、`docker-compose.rag.yml` |
| `.env.production` / `.env.product(.txt)` 兼容 | 已实现；多文件时显式 `ENV_FILE` | `deploy.sh`、`verify.sh` |
| Windows RAG 共享部署 env、独立 Milvus/BGE 覆盖 | 已实现 | `deploy/knowledge_base/feature_rag_main.py` 的 `RAG_ENV_FILE`、`RAG_*` |
| 平铺部署 zip、SHA256、不含真实 env | 已实现 | `deploy/build_deploy_zip.py`、`dist/` |
| RAG→Web 问答→内部诊断验收脚本 | 已实现；用户请求使用 `VERIFY_BEARER_TOKEN`/token 文件提供的 JWT，内部诊断另用 internal token | `verify.sh` |
| 关键链路文本日志与 trace/run 对齐 | 已实现 | app、`agent_client.py`、AI-Service（understanding/policy/execution/render）、Windows RAG API |
| `Evidence.observed_at` naive UTC 修复 | 已实现 | `ai_service/contracts/evidence.py`、[修复记录](../discuss/20261207-evidence-observed-at-utc.md) |
| Alembic 不再禁用应用 logger | 已实现 | `migrations/env.py`、[修复记录](../discuss/20261207-alembic-logging-fix.md) |

## 3. 本会话新增/整理内容

这里的“本会话”指 2026-12-07 这一轮部署、排障与文档工作，不把此前所有历史功能都算作本次新增。

1. **真实部署配置核对**：以开发机 `deploy/.env.product.txt` 为样本，但不把其中的 placeholder
   模型或 Linux builtin 地址当成线上最终值；线上以实际 `.env.production` 和启动日志为准。
2. **关键节点日志**：补充问题入队、Session→AI HTTP、理解/策略/候选、RAG HTTP、
   claim 校验、降级错误码、Windows RAG 检索起止与启动配置摘要。
3. **部署兼容**：`deploy.sh`/`verify.sh` 支持 `.env.production`、`.env.product`、
   `.env.product.txt`；compose 使用 `APP_ENV_FILE`。
4. **Windows 配置桥接**：RAG 入口可通过 `RAG_ENV_FILE` 共享 token/集合等配置，
   `RAG_MILVUS_URL`/`RAG_BGE_*` 与 Linux builtin 配置分离。
5. **诊断验收增强**：`verify.sh` 读取 run_id、调用内部 diagnostics、输出 error_code 和
   FAIL/DEGRADED validations，并给出 `VERDICT`。
6. **PostgreSQL 结算修复与日志修复**：`observed_at` 归一化、Alembic logger 保留。
7. **飞书初步验收记录**：用户反馈基础联调已跑通；“分享视频”降级案例进入待取证清单。
8. **文档集中整理**：新增本文件与 [`AI_SERVICE.md`](AI_SERVICE.md)，更新 README、DESIGN、
   HANDOFF、CODE_GUIDE、AGENTS 和部署手册。

## 4. 一次请求如何追踪

> 完整时序、入口差异和模块职责见 [ARCHITECTURE.md](ARCHITECTURE.md)。

```text
飞书事件 / Web 提问
  → messages + turns + runs（Session DB）
  → worker 领取，写 dispatch marker
  → HttpAgentServiceClient
  → AI-Service execute
      → 租约预检
      → LLM 理解（resolved_query 只用于检索 query）
      → 确定性策略（scope / 风险 / 模板与步骤白名单）
      → 按计划执行 catalog（可选）/ rag；EXISTENCE 短路
      → 结构化 claims 生成（仅 CONSULTATION，repair ≤1）
      → 校验（证据子集/版本/可见性/trust/存在断言门禁）
      → 确定性 renderer（[S#] 由 renderer 生成）
  → AgentExecutionResult
  → Session finish_attempt 短事务
      → answer message + citations + answer_claims + claim_citations
      → run/turn 终态 + run_events
  → 飞书投递 / Web TurnDetail
```

排障时优先取得 `run_id`，然后：

```bash
# Linux；按实际配置文件调整 ENV_FILE
export ENV_FILE=.env.production
export APP_ENV_FILE="$ENV_FILE"

docker compose --env-file "$ENV_FILE" -f docker-compose.yml logs \
  --tail=5000 app ai-service | grep "<run_id>"
```

再调用：

```bash
TOKEN=$(sed -n 's/^INTERNAL_SERVICE_TOKEN=//p' "$ENV_FILE" | tail -n1)
curl -fsS "http://127.0.0.1:8000/internal/v1/agent/diagnostics?run_id=<run_id>" \
  -H "Authorization: Bearer $TOKEN" | python3 -m json.tool
```

错误码与“消息粘性/召回/无数据”的区分见
[飞书案例排查文档](../discuss/20261207-feishu-e2e-retrieval-triage.md)。

## 5. 测试与验收状态

| 层级 | 当前证据 | 边界 |
| --- | --- | --- |
| 静态检查 | `ruff check feature_assistant ai_service tests` 通过 | 不等于业务正确性 |
| 单元/契约/定向回归 | 2026-12-08 R19 判定 `pass`：意图/claims/目录编排/Session 零落库核心四文件 `290 passed`，claims 单文件 `171 passed`；Ruff 通过 | 冷僻同义措辞与真实语料误报率归入独立评测任务，不再作为本规格阻塞项；详见 20261208 变更记录 |
| 全量 pytest | 2026-12-11 沙箱外完整 `pytest -q`：**581 passed / 0 failed**（临时 SQLite + 真实 Alembic 迁移建表） | 沙箱内仍会报 `no such table`，需沙箱外执行；Windows 打包清理、PostgreSQL 专项与真实外部服务仍单独验证 |
| 真实 RAG/模型/PostgreSQL | 真实链路已跑通；曾修复 observed_at 结算问题 | 知识覆盖和回答质量不是“跑通”即可证明 |
| 飞书 | 用户反馈联调评测已调通、初步体验正常 | 全部按钮、权限异常、群生命周期、复杂多轮/跨线程待覆盖 |
| Docker/部署 | 本机无 Docker，未执行真实镜像构建；脚本/YAML/zip 已检查 | Linux 构建与运行结果以部署机为准 |
| 评测集 | 有样例、smoke/retrieval cases 和失败轨迹导出；LLM 理解评测使用 `datasets/scripts/eval_understanding.py`，存在断言门禁用 `eval_existence_gate.py`，L3 回放用 `check_agent_replay.py` | 意图样本以合成与历史回归为主，不代表真实线上误报率；尚无 50–100 条真实人工标注集与持续 Recall@5/正确率看板 |

## 6. 待办优先级（从功能地图角度）

1. **真实失败样本闭环**：导出 DEGRADED/CLARIFY 轨迹，区分 query、合并噪声、召回、过滤、
   模型、claim 校验与知识缺失；不要凭单个案例改会话设计。
2. **知识治理**：确认生产集合与真实资料范围，补稳定版本、trust、来源登记和增量更新。
3. **多轮/线程语义**：决定是否保持 `chat_id` 级共享，还是改为线程级；后者涉及迁移和状态机。
4. **目录与存在性**：固定 EXISTENCE 答案路径已实现，下一步是对接真实特征平台，验证
   coverage、权限、snapshot version、中文名称/多名称场景与线上回答质量。
5. **模型稳定性与质量**：观察超时、限流、JSON 合格率、修复成功率和引用支持率。
6. **飞书全场景验收**：候选按钮、反馈、关单卡、union_id、权限、群生命周期。
7. **Web/SSO/知识回流**：完整 Web UI、SSO 签发对接、人工确认后的知识回流仍在后续阶段。

## 7. 按主题查历史设计

| 主题 | 历史记录（非当前态首选） |
| --- | --- |
| AI-Service 边界与冻结契约 | [边界提案](../discuss/20261203-ai-service-boundary-design.md)、[实施契约](../discuss/20261203-agent-runtime-implementation-contract.md) |
| Runtime 首版实现 | [20261203-agent-runtime-implementation.md](../discuss/20261203-agent-runtime-implementation.md) |
| 评审与加固 | [review-fixes](../discuss/20261204-agent-runtime-review-fixes.md)、[review2-fixes](../discuss/20261204-agent-runtime-review2-fixes.md)、[Qoder 整改](../discuss/20261205-qoder-review-remediation.md) |
| RAG 与检索范围 | [feature-knowledge-rag](../discuss/20261204-feature-knowledge-rag.md)、[retrieval-scope-filter](../discuss/20261204-retrieval-scope-filter.md) |
| 特征身份与消歧 | [feature-disambiguation](../discuss/20261205-feature-disambiguation.md) |
| 目录与 SOP | [catalog-and-sop](../discuss/20261205-catalog-and-sop-implementation.md)、[分层设计](../discuss/20261205-feature-knowledge-layered-design.md) |
| 可观测与评测导出 | [run-observability](../discuss/20261205-run-observability.md)、[feature-disambiguation](../discuss/20261205-feature-disambiguation.md) |
| 部署包与 Windows RAG | [flat-fullstack-deploy-zip](../discuss/20261207-flat-fullstack-deploy-zip.md)、[fullstack-one-command-package](../discuss/20261205-fullstack-one-command-package.md) |
| 飞书渠道与工单群 | [DESIGN §4](DESIGN.md)、[工单群绑定](../discuss/20261202-ticket-group-binding-design.md) |
