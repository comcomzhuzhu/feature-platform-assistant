# 系统架构与模块手册

> 更新：2026-12-11  
> 定位：回答“一条消息实际怎么走、每个模块负责什么、失败时由谁收敛”。  
> 本文描述当前代码事实；业务阶段与取舍见 [DESIGN.md](DESIGN.md)，AI-Service 字段级细节见 [AI_SERVICE.md](AI_SERVICE.md)，评测见 [EVAL_SYSTEM.md](EVAL_SYSTEM.md)。  
> 历史提案、评审记录和 `discuss/` 中的流程不自动视为当前实现。
> **DESIGN.md §3.1 / §5.1 的时序图已过期**（仍画 worker 内检索/生成/校验），以本文 §2 为准。

## 1. 系统边界

系统由两个部署单元、一个外部知识检索服务和一个 PostgreSQL 数据库组成：

```text
飞书 / Web / 内部评测
        │
        ▼
┌──────────────────────────────────────────────┐
│ Session Service：feature_assistant            │
│ FastAPI + 同进程单 Worker                     │
│ 渠道适配、身份、会话、轮次、run、工单、投递     │
│ PostgreSQL / Alembic                          │
└───────────────┬──────────────────────────────┘
                │ POST /v1/agent/execute（内部 token）
                ▼
┌──────────────────────────────────────────────┐
│ AI-Service：ai_service                        │
│ LLM 理解、确定性策略、目录/RAG 工具        │
│ 结构化模型、claims、renderer、事件上报          │
│ 不连接业务数据库                               │
└───────┬───────────────────┬───────────────────┘
        │ /retrieve         │ /api/v1/catalog/features/resolve
        ▼                   ▼
外部 Feature RAG        权威特征目录（当前由 mock 目录充当权威来源）
BGE-M3 + Milvus         datasets/mock_catalog，精确核验口径
```

| 事实源 | 所有权 |
| --- | --- |
| conversation / message / turn / run / ticket / citation / claim / outbox | Session Service 与 PostgreSQL |
| run 租约、attempt、终态、是否允许结算 | Session Service |
| 意图、检索 query、候选证据、AnswerDraft、outcome | AI-Service 单次执行过程；最终结果由 Session 持久化 |
| 知识 chunk、向量检索、资料版本 | 外部 knowledge_base / Milvus |
| feature_id、存在性、权威状态、存储与负责人 | 权威特征目录；当前由 `datasets/mock_catalog` 充当，数据来自 `datasets/feature_csv`（21 条） |
| 飞书 message_id、卡片、回复与投递状态 | 飞书与 Session 的 messages 记录 |

## 2. 一条消息的完整时序

### 2.1 正常问答

```text
飞书事件 / Web 提交 / 评测提交
  │
  ├─ 飞书：验签/解密 → message_id 解析 → 工单群 BOUND 闸门
  │        → requester union_id 免 @，其他人 @ 判定
  ├─ Web：JWT 解析 user_id → /api/v1/chat/messages
  └─ 评测：/internal/v1/eval/messages → 预建 eval:<id> 会话
  │
  ├─ 【不进入 AI 的四条分流，Session 侧直接返回】
  │    1. 人工接管线程内的群消息 → 桥接回网页会话，不触发 AI
  │    2. 群未绑定工单 / PENDING 未绑定 → 只登记工单，不建会话、不落消息
  │    3. 非文本消息 → 按触发条件回「暂不支持」，不建轮次
  │    4. 会话已 handoff → ConversationHandedOffError，只写告知
  │    （另有 `/收集` 指令只恢复会话；群内未 @ 且非工单发起人 → 静默忽略）
  │
  ▼
ConversationService.ask
  ├─ 幂等：external_message_id；Web/选择提交使用 client_request_id
  ├─ 会话：群按 chat_id，Web 按 owner+ACTIVE，评测按 eval:<id>
  ├─ 群聊：默认 COLLECTING 静默窗口 30s，逐条挂消息并延长窗口
  ├─ Web / 特征选择 / 关闭收集：立即 QUEUED；Web latest-wins 作废旧轮次
  └─ 同一事务写 inbound message + turn；立即提交时同时写 run(QUEUED)
     （COLLECTING 轮次在窗口关闭后才创建首个 run）
  │
  ▼
RunWorker.run_once（同 app 进程，单实例）
  ├─ 关闭到期 COLLECTING → QUEUED 并创建 run
  ├─ 恢复过期 RUNNING 租约、处理重试与提醒
  ├─ 投递 PENDING 出站消息、处理 handoff outbox
  └─ claim_next：CAS + available_at + 租约；同会话最多一个 RUNNING
  │
  ▼
加载 history/inputs → mark_dispatched → 构造 AgentRequest
  ├─ question = turn.merged_question
  ├─ history = 最近最多 10 个已完成/SUPERSEDED 轮次，最多 20 条 Q/A 消息
  ├─ inputs = turn_messages 输入快照，带 [M1] 等编号
  ├─ principal/scope/deadline/feature_selection 均由服务端生成
  └─ HTTP POST AI-Service
  │
  ▼
AI-Service execute
  ├─ 内部 Bearer 鉴权 + 进程内 attempt 防重 + Session 租约/归属预检
  ├─ LLM 结构化理解（一次调用；resolved_query 只用于检索 query）← 唯一归类点
  ├─ 确定性策略：scope、风险、aspects、模板与步骤白名单 → ExecutionPlan
  │    （PolicySignals 由 app.build_runtime 注入；clarification_failures 按
  │      history 中助手消息命中服务端固定澄清问题计数）
  ├─ 按计划执行只读工具：catalog（有 feature_ref 即前置探测，非阻断）/ rag；
  │    EXISTENCE 只跑 catalog 并短路
  ├─ CONSULTATION 且执行 OK 有证据时生成结构化 claims（repair ≤1）
  ├─ verify：证据子集/版本/可见性/trust/来源范围；EXISTENCE claim 只绑目录证据
  │    （非 EXISTENCE 的存在断言文本门禁默认关闭，见 AI_SERVICE §8）
  ├─ 校验失败/生成失败 → DEGRADED；否则确定性 renderer 生成最终文本（[S#] 由 renderer 生成）
  │
  ├─ 执行中 UNDERSTANDING/PLAN/TOOL/MODEL/VERIFICATION/RENDER 事件经 NDJSON 上报
  │     → /internal/v1/agent/events → run_events；durable ack 后才继续
  └─ 返回 AgentExecuteResponse（outcome 或 failure 恰好一个）
  │
  ▼
RunService.finish_attempt（短事务、Run 行锁、校验 lease/attempt）
  ├─ 写 outbound answer message（飞书 PENDING 待投递；Web 可直接 SENT）
  ├─ 写 citations / answer_claims / claim_citations
  ├─ run SUCCEEDED/FAILED + turn COMPLETED/FAILED
  ├─ 写终态 run_events；必要时登记 handoff outbox
  └─ 提交后由 DeliveryService 发送；飞书 reply/卡片，Web 轮询 TurnDetail
```

### 2.2 什么时候被归类、什么时候算被回答

**归类只发生一次**：AI-Service 的理解层（`understanding/service.py`），在 worker 领取并发起
`/v1/agent/execute` 之后、任何工具调用之前。Session 侧**不做意图分类**，只做「要不要理这条消息」
（触发判定）和工单群闸门。归类失败（网络/超时/5xx 重试 1 次；JSON 非法 / schema 失败 /
禁止项不重试）→ `UNDERSTANDING_UNAVAILABLE` → 整轮 `DEGRADED`，不落半可信答案。

归类产出**不是最终路由**：策略层还会用确定性规则二次裁决（显式转人工 → 门控 → 域外 →
unsupported → business_query → smalltalk → 澄清失败≥2 → scope 空 → 澄清 → 模板）。

**「算被回答了」的判据是 `outcome_type == ANSWER`**，由校验层与渲染层共同决定：

| outcome_type | 触发条件 | 决定层 |
| --- | --- | --- |
| `ANSWER` | EXISTENCE / CONSULTATION / SOP / SMALLTALK 模板产出通过校验的 claims | verifier |
| `CLARIFY` | 策略层选 CLARIFY（4 类服务端固定问题） | policy |
| `DECLINE` | 策略层选 DECLINE（域外 / unsupported / 业务查询 / 权限 / scope 空） | policy |
| `HANDOFF` | 策略层选 HANDOFF（显式请求 / 门控 / 澄清失败 / 高风险不可用） | policy |
| `DEGRADED` | 理解失败、工具失败、生成失败、校验失败、预算 / 租约 / 事件通道 | runtime / verifier |

只有 `ANSWER` 算回答；其余四种都是**确定性固定文案**，不含模型自由文本。

**注意两个容易误读的点**：

1. `Outcome` 由 **verifier、renderer、runtime 三处**构造，不是单一产出层；
2. Session 侧**任何** outcome（含 `DEGRADED`）都写 `run=SUCCEEDED` + `turn=COMPLETED`
   （`run_service.py` 的 `_settle_outcome`）——「run 成功」不等于「回答了」，
   是否回答必须看 `run.outcome_type`。Session 不二次校验也不二次渲染。

### 2.3 与上述简图的差异

1. **评测不是直接复用任意 `chat_id`**：先 `POST /internal/v1/eval/sessions`，或由 `messages` 内部幂等确保 `eval:<eval_session_id>` 会话存在；它复用 `feishu_group` 的收集、串行和历史语义，但绕过工单绑定。评测环境不配置飞书凭据以抑制真实出站。
2. **不是每轮都调用目录**：CONSULTATION 只要理解出 `feature_ref` 就前置一次 catalog 探测
   （**不再要求** `catalog_available` 或 scope 允许）；目录未配置 / 超时 / 未授权时由执行层
   记为 `NOT_CONFIGURED` / `TIMEOUT` / `DENIED`，renderer 输出「无法核验（原因）」，
   **RAG 回答照常返回**。2026-12-11 用户裁定，详见 [AI_SERVICE.md §6](AI_SERVICE.md)。
   EXISTENCE 模板仍只跑 catalog，且策略层仍要求 scope 允许 `PLATFORM_API`。
3. **不是每轮都调用模型**：EXISTENCE 短路、SOP、CLARIFY/DECLINE/HANDOFF/SMALLTALK、执行未就绪或无证据时生成层 `skipped`，模型零调用。
4. **事件不是最终业务结算**：事件只用于轨迹和诊断；最终答案、claim、状态仍由 `finish_attempt` 一次性结算。
5. **AI-Service 不直接投递飞书**：它只返回 outcome 和上报事件；投递属于 Session。
6. **历史不是检索改写**：`history` 只用于理解层指代消解；`resolved_query` 只影响检索 query，不覆盖原始 `question` 与输入快照。
7. **澄清不回到同一轮次**：CLARIFY 轮次照常结算为 `turn=COMPLETED` + 固定澄清文案；
   用户补充后是**新轮次**，靠 `history`（最近 10 个已完成/SUPERSEDED 轮次的 Q/A）带回上下文，
   不存在「澄清后继续同一 run」的续跑机制。策略层按 `history` 中助手消息命中
   `ClarificationQuestion` 的次数累计 `clarification_failures`，≥2 直接 HANDOFF。

## 3. 入口与接口

| 入口 | 鉴权 | 主要代码 | 说明 |
| --- | --- | --- | --- |
| `POST /api/v1/channels/feishu/events` | 飞书签名/加密与 URL 校验 | `routers/channels.py`、`channels/feishu/events.py` | HTTP 回调；长连接复用同一事件处理 |
| `POST /api/v1/chat/messages` | Web JWT | `routers/chat.py`、`services/conversation_service.py` | 202 + turn/message/run 标识 |
| `GET /api/v1/chat/turns/{turn_id}` | 会话 owner | `routers/chat.py` | Web 轮询；公开错误信息经过白名单 |
| `GET /api/v1/chat/traces/{message_id}` | 会话 owner | `routers/chat.py` | 从外部/内部 message 追溯 turn/run |
| `POST /internal/v1/eval/sessions` | internal token | `routers/internal_eval.py` | 幂等创建评测会话 |
| `POST /internal/v1/eval/messages` | internal token | `routers/internal_eval.py` | 复用生产 ask；202 |
| `GET /internal/v1/eval/sessions/{id}` | internal token | `routers/internal_eval.py` | 读 turn/run 快照 |
| `POST /internal/v1/agent/events` | internal token | `routers/internal_agent.py` | NDJSON 事件与 durable ack |
| `GET /internal/v1/agent/runs/{run_id}/lease` | internal token | `routers/internal_agent.py` | AI-Service 租约/归属检查 |
| `GET /internal/v1/agent/diagnostics` | internal token | `routers/internal_agent.py` | 跨 attempt 内部诊断 |
| `GET /healthz` | 无 | `routers/health.py` | 进程/基础状态，不代表外部依赖全可用 |
| Session `GET /api/v1/metrics`；AI-Service `GET /metrics` | internal token | `routers/health.py`、`ai_service/app.py` | Prometheus 文本指标 |

AI-Service 对外仅有内部执行、健康与指标等少量入口，详见 [AI_SERVICE.md §3](AI_SERVICE.md#3-http-接口)。

## 4. Session Service 模块职责

### 4.1 API 与渠道

| 模块 | 职责 | 不应承担 |
| --- | --- | --- |
| `feature_assistant/routers/chat.py` | Web 提问、会话/轮次/trace、handoff、resolve、CSAT 的参数校验与服务调用 | 不写检索/模型逻辑，不直接结算 run |
| `routers/channels.py` | 飞书 webhook 接收、原始请求体限制、验签解密入口 | 不做 Agent 路由 |
| `routers/internal_agent.py` | 事件接收/ack、租约快照、诊断查询 | 不信任 AI 上报的终态来直接改 run |
| `routers/internal_eval.py` | 评测会话与消息的薄适配、快照 | 不复制一套问答执行链 |
| `routers/internal_feishu.py` | 建群绑定等内部回调 | 不处理普通问答 |
| `channels/feishu/events.py` | 消息/卡片/撤回/生命周期解析、触发判定、调用 ConversationService、卡片操作 | 不直接调用 RAG/模型 |
| `channels/feishu/client.py` | 飞书 API 客户端、回复/更新/姓名查询等外部调用 | 不拥有业务状态 |
| `channels/feishu/cards.py` | 回答、引用、候选选择、反馈、关单等卡片 JSON | 不决定候选事实；候选来自已验签 outcome |
| `channels/feishu/delivery.py` | PENDING/FAILED 出站消息领取、发送、租约与退避 | 不重新生成答案 |
| `channels/feishu/longconn.py` | WebSocket 长连接及事件归一化，复用 HTTP 事件处理 | 不维护另一套会话语义 |

### 4.2 会话、执行与工单服务

| 模块 | 公开能力/关键方法 | 数据与边界 |
| --- | --- | --- |
| `services/conversation_service.py` | `ask`、会话解析、COLLECTING 追加/封口配合、Web supersede、特征选择校验、resolve/CSAT | 入站事务与用户可见会话；选择 token 验签后只写受控字段 |
| `services/run_service.py` | `close_collecting_turns`、`expire_stale_runs`、`claim_next`、`load_history`、`load_inputs`、`mark_dispatched`、`finish_attempt` | run/turn 唯一结算权威；外部模型/RAG 不占数据库事务 |
| `services/agent_client.py` | `HttpAgentServiceClient.execute`、超时/409/4xx/5xx 映射 | 不重试同一 attempt 的非幂等执行；不可确认时等租约收敛 |
| `services/run_event_service.py` | 事件幂等、`(run_id, client_seq)` 冲突检测、turn seq 分配、payload 白名单与大小限制 | 外部事件不能绕过 run 所有权和终态约束 |
| `services/run_diagnostics.py` | 聚合 run、attempt、事件和稳定错误码 | 内部诊断与公开 Web 错误投影分离 |
| `services/feature_selection.py` | 候选摘要、HMAC 选择 token 签发/校验、会话/用户/turn/候选绑定 | token 不是用户飞书凭证，也不授予文档 ACL |
| `services/handoff_service.py` | 人工接管、Web↔飞书消息桥接、会话暂停 | 桥接消息不进入 AI 生成 |
| `services/handoff_outbox_service.py` | 自动 handoff 通知的持久化、领取、重试与 fencing | 与最终回答结算解耦，避免通知失败回滚答案 |
| `services/ticket_service.py` | 工单状态与归属 | 不负责群绑定细节 |
| `services/ticket_group_service.py` | `chat_id` 绑定、PENDING/BOUND、群生命周期与关单 | 未绑定群不进入 AI 问答 |
| `services/reminder_service.py` | 空闲解决提醒/单卡扫描 | 条件 UPDATE 防重复 |
| `services/csat_service.py` | 满意度记录与重复提交约束 | 工单群 CSAT 默认关闭 |
| `services/auth.py` | JWT 解码、用户身份；无开发身份兜底 | 当前不等于完整角色/资源 ACL |
| `services/eval_session_service.py` | 评测会话幂等创建、消息提交、run 快照 | 预建会话绕过绑定，只用于内部评测 |
| `services/eval_candidate_export.py` | 失败/澄清轨迹脱敏为待标注 JSONL | 导出不是自动评分 |

### 4.3 Worker 与基础设施

| 模块 | 职责 |
| --- | --- |
| `worker/run_worker.py` | 维护任务、领取 run、加载 history/inputs、dispatch marker、调用 AI-Service、finish；单进程轮询 |
| `agent/execution.py` | 将 `ClaimedRun`、历史、输入快照、服务端 principal/scope 组装成 `AgentRequest` |
| `infrastructure/db.py` | async engine、SessionFactory、schema 存在性检查；运行时 PostgreSQL，测试可用 SQLite |
| `common/settings.py` | Session 配置、租约/重试/收集窗口/权限 scope/模型无关参数 |
| `common/metrics.py` | 有界标签指标与 Prometheus 导出 |
| `models/models.py`、`models/enums.py` | ORM 实体、状态和字符串枚举 |
| `schemas/` | HTTP 与跨服务 Pydantic 契约；`agent_runtime.py` 复用 AI-Service 契约真源 |
| `migrations/` | 唯一 schema 变更入口；启动只检查 Alembic 版本，不 `create_all` |

## 5. AI-Service 模块职责

| 模块 | 职责 | 关键边界 |
| --- | --- | --- |
| `app.py` / `main.py` | execute、health、metrics、lifespan、内部 token、attempt 注册、租约预检、trace | 不连接 Session 数据库 |
| `contracts/` | Request / Understanding / ExecutionPlan / Evidence / Claim / Outcome / Event / Response 唯一真源 | 不含业务逻辑；Session 只重导出 |
| `understanding/` | LLM 结构化理解、schema 与禁止项校验、重试与降级 | 网络/超时/5xx 重试 1 次；JSON/schema/禁止项不重试 |
| `policy/` | Understanding → ExecutionPlan；scope、风险、aspects、澄清/拒绝/handoff、模板白名单 | 纯确定性；模型不参与步骤与工具选择 |
| `policy/precondition.py` | 渠道 / 人群 / 时段前置门控规则与原因码 | 默认空规则不拦截；app 尚未传入规则函数 |
| `policy/sop.py` | 理解层 SOP 场景 ↔ 手册 `scenario` 的显式映射 | 不做相似度匹配；未映射返回 `None` |
| `tools/` | 只读 `catalog` / `rag`；coverage 三态 | 模型不能给任意 URL/SQL；401/403 不等同空结果；RAG 空结果不推出不存在 |
| `execution/engine.py` | 按 plan 顺序执行、deadline、EXISTENCE 短路、证据聚合 | 不改变计划；空范围 fail-closed |
| `execution/sop_source.py` | SOP 本地手册供给（按 scenario 精确读取） | 不发起外部 RAG；未命中 `EMPTY` → `DEGRADED(SOP_NOT_FOUND)` |
| `execution/generation.py` | 回答模型 → AnswerDraft；repair ≤1 | 只产 claims；不写用户文案、不选证据；拒绝引用标记与 Markdown |
| `verification/` | claims × evidence 判定、存在断言文本门禁 | 不触发第二次生成；失败直接 DEGRADED |
| `render/` | 确定性模板、引用上限、错误码文案 | 不引入新事实；`[S#]` 只由 renderer 生成 |
| `runtime/agent_runtime.py` | 三态薄状态机、租约检查点、六段事件 | 事件失败即终止；不是第二套状态机 |
| `observability/` | NDJSON durable ack、有界指标 + histogram、trace | 不把 question/run_id 等作为指标标签 |
| `http_clients.py` | lifespan 级共享 httpx 连接池（模型/RAG/目录/内部） | 只复用连接，不改变各请求超时、鉴权与重试 |
| `gateway_probe.py` | 模型网关能力探针；默认离线自检 | `--live` 才发真实请求；报告不含密钥/正文 |
| `cancellation.py` | 租约快照查询（`HttpLeaseChecker`） | 不可确认/失效按停止执行处理 |
| `attempt_registry.py` | 单进程同 run 并发防护 | 不是跨重启/跨实例的权威 |
| `utils.py` | naive UTC / ID 生成等基础设施 | 无业务逻辑 |

## 6. 数据模型与写入顺序

| 表/实体 | 关键关系或用途 |
| --- | --- |
| `conversations` | 渠道会话；群 `chat_id` 级，Web owner ACTIVE 唯一 |
| `messages` | 入站/出站/人工消息、external_message_id、投递状态与原始事件 |
| `turns` | COLLECTING/QUEUED/RUNNING/COMPLETED/FAILED/SUPERSEDED/CANCELLED；merged_question 与 collect_until |
| `turn_messages` | 本轮输入消息不可变快照与顺序 |
| `runs` | 每次 attempt 一行；QUEUED/RUNNING/终态、lease_token、locked_until、dispatch/result 信息 |
| `citations` | 回答实际引用的证据、来源/版本/片段快照 |
| `answer_claims` / `claim_citations` | 最终 claim 及其证据关联 |
| `run_events` | 服务端事件序号、attempt、类型与诊断 payload |
| `handoff_outbox` | 待执行的人工接管副作用 |
| `tickets` | 工单及群绑定/发起人信息 |

必须维持的不变式见 [DESIGN.md §6.4](DESIGN.md)。其中最关键的是：

1. 入站消息 `(conversation_id, external_message_id)` 唯一；
2. 提交 `(conversation_id, client_request_id)` 唯一；
3. 同会话最多一个 COLLECTING、一个 RUNNING turn；
4. 单 turn 唯一未完结 run；
5. 结算必须匹配 run、attempt 和有效 lease；
6. 回答、引用、claim 和 run/turn 终态在同一结算事务中；
7. 外部 AI/HTTP 调用不得占用该数据库事务。

## 7. 失败、重试与人工接管

| 场景 | 当前收敛方式 |
| --- | --- |
| 飞书事件重复投递 | `message_id` 幂等；重复事件不重复创建问答 |
| 模型超时/AI-Service 不可用/请求结果不明 | worker 不重发同一 dispatched attempt；租约过期后新建 attempt |
| AI-Service 返回可重试 failure | `finish_attempt` 记录失败；按 max attempts 新建 run 或使 turn FAILED |
| 协议错误、非法请求等不可重试 failure | 按 `retryable=false` 结算，不做无意义重试 |
| worker 崩溃、租约过期 | `expire_stale_runs` 将旧 run 置 EXPIRED，并按策略追加 attempt |
| 旧 worker 在新 attempt 后完成 | finish 的 run/attempt/lease 条件阻止覆盖 |
| 事件上报失败 | AI-Service 停止后续执行；由 Session 租约与重试收敛 |
| RAG 401/403/超时/坏响应 | 稳定 ToolStatus/error_code；不等同 EMPTY，不编造无结果 |
| 目录不可用或 coverage 不完整 | DEGRADED/覆盖不足；禁止“不存在”结论 |
| 无证据、claim 校验失败、模型非法输出 | 有限修复；仍失败则固定降级，不保存半可信答案 |
| 最终回答已落库但飞书发送失败 | message 保持 FAILED/PENDING，由投递重试；不重新生成 answer |
| 自动转人工通知失败 | handoff outbox 重试，不回滚已完成 answer/turn |
| 用户插话（Web） | 旧 QUEUED/RUNNING 被 supersede/cancel；迟到结果在结算时丢弃 |
| 群聊新消息 | 同会话排队，不跨用户作废 |

## 8. 可观测、诊断与评测入口

- **实时排障**：以 `trace_id / run_id / turn_id` 串联 app、worker、AI-Service、RAG 和目录日志。
- **run 事件**：`UNDERSTANDING_FINISHED`、`PLAN_CREATED`、`TOOL_STARTED/TOOL_FINISHED`、`MODEL_CALL_FINISHED`、`VERIFICATION_FINISHED`、`RENDER_FINISHED`、`RUN_SETTLED`。
- **内部诊断**：`/internal/v1/agent/diagnostics?run_id=...` 查看完整内部错误、过滤计数、候选与 coverage。
- **公开 Web 投影**：只暴露稳定错误码和允许的澄清字段，不暴露原始异常、内部 ID、token 或完整 diagnostics。
- **指标**：Session 为 `/api/v1/metrics`，AI-Service 为 `/metrics`；Prometheus 可选部署。
- **评测**：L1 检索、L2 目录、L3 确定性 Agent 回放和内部评测通道；真实模型金标评分链路以 [EVAL_SYSTEM.md](EVAL_SYSTEM.md) 和 `datasets/scripts/run_eval_suite.py` 的当前实现为准。
- **候选导出**：只用于人工标注失败/澄清样本，不能替代自动评分。

## 9. 继续阅读

| 主题 | 文档 |
| --- | --- |
| 业务目标、渠道协议、状态机、数据表与安全 | [DESIGN.md](DESIGN.md) |
| AI-Service 契约、字段、claims、目录与配置 | [AI_SERVICE.md](AI_SERVICE.md) |
| 功能完成状态与代码索引 | [FEATURES.md](FEATURES.md) |
| 评测分层、指标、金标与内部通道 | [EVAL_SYSTEM.md](EVAL_SYSTEM.md) |
| 模型 fallback、上下文预算与字段级校验设计 | [MODEL_HARDENING.md](MODEL_HARDENING.md) |
| 可观测页面设计 | [OBSERVABILITY_FRONTEND.md](OBSERVABILITY_FRONTEND.md) |
| 当前待办和已知坑 | [HANDOFF.md](HANDOFF.md) |
| 意图理解与策略层当前实现 | [AI_SERVICE.md](AI_SERVICE.md) §5–§6、[agent-runtime-selection.md](agent-runtime-selection.md) |
| 历史：规则意图现状与演进评审（已被 LLM 理解取代，不作为实现依据） | [20261208-intent-routing-review.md](../discuss/20261208-intent-routing-review.md) |
| 历史：单 Agent/LLM 路由选型与替换边界（已被 agent-runtime-selection 取代） | [20261208-single-agent-runtime-selection.md](../discuss/20261208-single-agent-runtime-selection.md) |
