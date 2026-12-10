# AI-Service 当前态设计

> 更新：2026-12-07
> 代码入口：[`ai_service/`](../ai_service/)；Session 侧装配：[`feature_assistant/agent/execution.py`](../feature_assistant/agent/execution.py)、[`services/agent_client.py`](../feature_assistant/services/agent_client.py)
> 本文描述**当前代码事实**。历史提案、被取代的 SSE/delegation JWT 设计见文末，不作为实现依据。

## 1. 定位与边界

AI-Service 是独立的 FastAPI 执行单元，负责单次 run attempt 的意图路由、证据检索、
有界 Agent 编排、结构化回答生成、claim 校验和执行事件上报。

| 职责 | AI-Service | Session Service（app + worker） |
| --- | --- | --- |
| 意图/Workflow/工具/模型调用 | 是 | 否 |
| RAG、权威目录 HTTP 适配 | 是 | 只透传配置与 scope |
| `AnswerDraft` / `AgentOutcome` | 生成并校验 | 反序列化、再次使用共享 claims 规则结算 |
| run/turn 状态、租约、attempt 调度 | 只读租约快照，不写业务库 | **唯一状态权威** |
| `run_events` / claims / citations / outbox | 通过内部 HTTP 上报事件 | 在短事务中持久化 |
| 飞书/Web 渠道、消息投递 | 不感知 | 是 |
| 数据库 | **不连接** | PostgreSQL / 测试 SQLite |

硬约束：

1. 不引入自由 ReAct、多 Agent 或模型自选任意 workflow；
2. 单 attempt 串行，工具与模型调用均在数据库事务外；
3. worker 与 app 同进程、单实例；AI-Service 也按单实例设计；
4. 内部接口使用 `INTERNAL_SERVICE_TOKEN`，不向公网暴露 8100；
5. 最终用户文案由服务端确定性渲染，不直接采用模型自由文本。

## 2. 部署与代码结构

同一镜像 `dewu-feature-platform-assistant:0.2.3`，两个启动命令：

```bash
# Session API + worker；entrypoint 先执行 Alembic
uvicorn feature_assistant.main:app ...

# AI-Service；entrypoint 为空，不执行迁移
python -m ai_service.main
```

Compose 中服务名分别为 `app`、`ai-service`；容器内地址：

```text
Session → AI-Service : http://ai-service:8100/v1/agent/execute
AI-Service → Session : http://app:8000/internal/v1/agent/...
```

宿主机默认只绑定 `127.0.0.1:8000`、`127.0.0.1:8100`。

| 模块 | 作用 |
| --- | --- |
| `ai_service/app.py` | lifespan、Bearer 鉴权、execute/health/metrics、attempt 注册与租约预检 |
| `ai_service/settings.py` | 独立配置与生产 fail-closed 校验 |
| `contracts/agent.py` | 请求、意图、scope、工具、证据、claim、outcome、事件契约 |
| `contracts/claims.py` | 纯数据证据矩阵校验与确定性答案渲染；Session 结算共用 |
| `runtime/driver.py` | Phase Driver、预算、澄清、检索/模型/修复编排、降级与最终事件 |
| `runtime/intent.py` | 当前规则分类器与特征名提取 |
| `runtime/workflows.py` | 静态 Workflow Registry 与 MVP 开关 |
| `runtime/phases.py` | Phase 枚举、合法转移与图校验 |
| `runtime/tools.py` | 工具注册、权限/资源策略、超时与错误归一化；RAG/目录适配器；RAG coverage 三态归一化 |
| `retrieval.py` | 外部 Feature RAG HTTP 客户端、响应校验、scope 过滤与 Evidence 转换 |
| `catalog.py` | 权威特征目录 HTTP 契约；`not_found` 与覆盖不足判定；当前后端为伪接口 |
| `http_clients.py` | 进程级共享 httpx 连接池（模型/RAG/目录/内部四类），由 lifespan 创建与关闭 |
| `gateway_probe.py` | 模型网关 tool calling 能力探针；默认离线自检，`--live` 才发真实请求 |
| `runtime/model_builder.py` | 唯一 OpenAI 兼容 Chat Completions 结构化 DraftBuilder；无 placeholder provider |
| `runtime/sop.py` | SOP 固定模板与“未查询到”提醒渲染；**尚未接入 SOP 检索集合** |
| `event_sink.py` | 向 Session 批量上报 NDJSON 事件，durable ack 后才返回，有界重试 |
| `cancellation.py` | 通过 Session 租约端点检查取消/失效；端点不可用时按不可继续执行处理 |
| `attempt_registry.py` | 进程内拒绝同一 `run_id` 并发执行；不是重启后的防重权威 |
| `telemetry.py` | `X-Trace-ID/X-Run-ID/X-Turn-ID/X-Attempt-No` ContextVar 与传播 |
| `metrics.py` | 有界标签的进程内计数器/耗时汇总，`/metrics` 导出 |

目标态重写（R6，已装配新入口）：

- `contracts/request.py`、`understanding.py`、`plan.py`、`evidence.py`、`claim.py`、
  `outcome.py`、`event.py` 定义 Request / Understanding / ExecutionPlan / Evidence /
  Claim / Outcome / Event，是目标态契约唯一真源；
- `understanding/` 已实现 LLM 结构化理解（prompt、schema/禁止项校验、独立超时与
  token 上限、网络/超时/5xx 重试 1 次、失败降级 `UNDERSTANDING_UNAVAILABLE`）；
- `policy/` 已实现确定性 `Understanding → ExecutionPlan`：principal 知识范围
  （空范围 fail-closed）、风险分层、aspects 白名单与 `filtered_aspects`、固定澄清、
  域外专用通道、前置门控与四类 handoff、模板/步骤白名单；
- `tools/` 已实现只读 `catalog`（目录记录/覆盖证据、not_found 与 insufficient_coverage
  分离、快照必填、范围前置）与 `rag`（coverage 三态、空结果≠失败、SOP 占位集合）；
- `execution/` 已实现按计划顺序执行、EXISTENCE 短路、deadline 检查与证据聚合；
  `execution/generation.py` 已实现结构化 claims 生成（EXISTENCE/SOP/无证据跳过、
  evidence_id 与禁止内容校验、非法输出最多 repair 1 次、独立超时/token）；
- `verification/` 已实现 EXISTENCE 目录绑定、存在断言门禁、证据子集/版本/可见性/
  trust/approved sources 校验，校验失败直接 DEGRADED；
- `render/` 已实现 ANSWER claims 拼接与引用上限 5、存在性/SOP/CLARIFY/DECLINE/
  HANDOFF/DEGRADED/SMALLTALK 固定模板与错误码文案；
- `runtime/` 已实现三态薄状态机、理解 1 次 + 生成 1 次预算、工具预算、四处租约检查点、
  六段事件与指标；
- `observability/` 已实现新 Event NDJSON durable ack、有界指标与 histogram；
- `app.py` 已切换为新链路（Bearer、attempt 防重、租约预检、身份四元组、结构化响应）；
  旧 `runtime/*` 与旧 app 仅保留给既有测试，R7 删除。

HTTP 连接复用与网关探针：

- `SharedHttpClients` 在 FastAPI lifespan 启动时创建四个 `httpx.AsyncClient`
  （模型 / RAG / 目录 / 内部 Session），请求依赖注入到各适配器，lifespan 退出时统一关闭；
  模型/RAG/目录分别沿用各自 `*_TRUST_ENV_PROXY`，内部 Session 调用保持原有代理行为；
- 单次请求超时仍按各自 deadline 计算，共享实例只复用连接，不改变超时与重试语义；
- 测试或脚本直接调用 `build_driver/build_event_sink/build_lease_checker` 且无 request 时，
  仍退回组件内部短生命周期 client，避免跨事件循环复用；
- `python -m ai_service.gateway_probe` 默认用 `MockTransport` 做离线协议自检；
  `--live` 才读取 `MODEL_BASE_URL/MODEL_API_KEY/MODEL_NAME` 发起两轮工具调用，
  报告只含状态、延迟、用量与错误类别，不含密钥、问题正文、工具参数值或响应正文。

Session 侧对应代码：

- `feature_assistant/agent/execution.py`：从 `ClaimedRun` 构造可信 `AgentRequest`；
- `services/agent_client.py`：单次 HTTP 执行、超时与 409/4xx/5xx 错误映射；
- `worker/run_worker.py`：dispatch marker、领取、调用、结算；
- `routers/internal_agent.py`：事件接收、租约快照、内部诊断；
- `services/run_service.py`：`finish_attempt`、状态/claims/citations/outbox 事务；
- `services/run_diagnostics.py`：跨 attempt 诊断聚合。

## 3. HTTP 接口

| 方法/路径 | 鉴权 | 用途 |
| --- | --- | --- |
| `POST /v1/agent/execute` | `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>` | 执行一个 attempt，返回 `AgentExecutionResult` |
| `GET /healthz` | 无 | 进程存活；不探测 RAG/Milvus/模型 |
| `GET /metrics` | 同上 Bearer | Prometheus text exposition；禁止把 run/user/question 作为标签 |

`execute` 的处理顺序：

1. 进程内 `AttemptRegistry.acquire(run_id)`；重复进入返回 **409 `ATTEMPT_ALREADY_EXECUTING`**；
2. 请求 Session 租约端点，校验 `available/active` 以及 run/turn/conversation/attempt 归属；
3. 身份不一致返回 **422 `REQUEST_IDENTITY_MISMATCH`**；
4. 租约失效或不可确认时返回结构化 `failure`，不进入 Driver；
5. 执行 `driver.run`，最终 HTTP 200 的响应满足 `outcome` 与 `failure` **恰好一个非空**；
6. `finally` 释放进程内 attempt。

常见 failure：`LEASE_INVALID`、`LEASE_CHECK_UNAVAILABLE`、`EVENT_SINK_UNAVAILABLE`、
`AGENT_EXECUTION_FAILED`、`AGENT_INTERNAL_ERROR`、`AGENT_CANCELLED`/租约返回的具体原因。

注意：**业务降级通常不是 HTTP 错误**。RAG 无证据、模型输出无效、claim 校验失败等会返回
`outcome.outcome_type=DEGRADED`，由 Session 正常结算；因此不能只看 HTTP 200。

## 4. 请求与上下文

`AgentRequest` 关键字段：

- 身份：`request_id == run_id`、`trace_id`、`turn_id`、`run_id`、`attempt_no`、`conversation_id`；
- 问题：`question`、`history`、`inputs`；
- 权限：`principal.permission_codes`；
- 范围：`scope.allowed_source_types/feature_domains/resource_ids/as_of`；
- 候选：`feature_selection`（Session 已验签，AI-Service 不再验证用户 selection token）；
- 预算：`deadline_at`、`cancellation_ref`。

Session 构造规则：

- `question = turn.merged_question`；群聊多条消息可能已按 event time 合并；
- `history` 最多 20 条消息，来自最近已完成/被取代轮次（Session 查询最近 10 轮 Q/A）；
- `inputs` 是本轮输入快照，带 `[M1]` 等编号与摘要；
- `principal` 由服务端生成，不信任模型或客户端直接提交；
- `scope` 来自服务端配置，非空 domain/resource 时检索 fail closed；
- `deadline_at` 由租约剩余时间推导。

**RAG 查询不等于完整对话改写**：当前 `_gather_knowledge` 使用本轮 `question`，
若有 `intent.feature_ref` 则前置拼接；不会自动把 history 全部加入检索 query。
历史主要提供给模型，因此省略式追问可能出现“模型有上下文、检索却缺关键词”。

契约版本：`CONTRACT_VERSION = "2026-12-08"`；所有契约模型 `extra="forbid"`。
2026-12-08 新增 `EvidenceKind.CATALOG_COVERAGE` 与 `Aspect.EXISTENCE`，AI-Service 与
Session 必须同版本发布；不涉及数据库枚举或迁移。
`Evidence.observed_at` 统一归一化为 naive UTC，避免 asyncpg 写 timestamp 列时报时区错误。

## 5. Phase Driver 执行流程

```text
RECEIVED
  → UNDERSTAND：规则意图、feature_ref/aspects/兼容性检查
  → ROUTE：静态 Workflow；禁用业务查询或直接 decline/clarify/smalltalk
  → GATHER：可选 query_feature → search_knowledge；唯一候选可二次精确检索
  → DECIDE：聚合/过滤证据、状态与候选消歧、构造 AnswerDraft
  → VERIFY：claim × evidence 校验
       ├─ 通过 → FINALIZE → DONE
       └─ 可修复且有预算 → REPAIR → VERIFY
  → 任意受控失败分支可 → FINALIZE → DONE（通常是 CLARIFY/DEGRADED/DECLINE）
```

Phase 转移由 `runtime/phases.py` 校验；`GATHER` 自环与 `REPAIR` 次数受预算限制。
终止结果本身不是 Phase，最终统一经过 FINALIZE。

### 5.1 路由与能力边界

| 输入/Workflow | 当前行为 |
| --- | --- |
| 问候 | 使用固定收尾与 `USER_INPUT` claim，不调用 RAG/模型 |
| `business_query` | 禁用，返回 `DECLINE` |
| `unsupported` / 未注册 workflow | `DECLINE` |
| `knowledge_qa` | 受 `AGENT_SEARCH_KNOWLEDGE_ENABLED` 控制；启用后走 RAG |
| `feature_consultation` | 已注册，检索文档/目录证据后生成事实 claim |
| `feature_requirement` | 已注册并检索证据，复用通用结构化事实回答；没有独立“需求草稿”生成器，`FEATURE_GAP/FEATURE_CHANGE` 回复被禁止，也不是自由开发 Agent |
| 需澄清/多特征身份/状态冲突 | 返回 `CLARIFY` 与最多 5 个真实候选 |

当前意图分类是**确定性规则**，不是 LLM function calling，也没有独立 embedding 意图分类器。
已知误判、history 缺口与推荐演进见 [20261208-intent-routing-review.md](../discuss/20261208-intent-routing-review.md)；
跨轮检索继承尚待实现，不能把 `history` 已传入模型理解为分类器已支持多轮。

意图基线可复跑：`datasets/intent/intent_cases.jsonl` +
`datasets/scripts/eval_intent_confusion.py`，分别统计 task macro-F1、aspect 召回、
feature_ref、澄清、域外和存在性高危漏判；R1–R18 绕过陈述句作为独立观察集，
不计入问法准确率。2026-12-08 首轮基线（64 条问法 + 7 条陈述句）：存在性 27 条零漏标、
33 条“不得误判存在性”零误标；definition 召回 0.4643、task macro-F1 0.6818、域外召回 0、
4 条多轮样本缺历史继承。样本以合成与历史回归为主，**不代表真实线上误报率**。

### 5.2 预算与取消

- 总 deadline = `min(request.deadline_at, now + AGENT_RUN_BUDGET_SECONDS)`；
- `AGENT_MAX_MODEL_CALLS=2`、`AGENT_MAX_TOOL_CALLS=4`、`AGENT_MAX_REPAIRS=1`；
- 工具执行前检查 enabled、LOW risk、permission、resource policy、deadline、取消；
- 租约端点不可用时停止后续外部调用，避免失去所有权后继续消耗模型；
- EventSink 持久化失败立即停止执行，不继续“生成后丢事件”。

## 6. 工具与知识层

### 6.1 `search_knowledge`

- 开关：`AGENT_SEARCH_KNOWLEDGE_ENABLED`；
- 权限策略：`kb_read_v1`，要求 `knowledge:read`；
- 实现：`HttpRagRetrieval` → `POST {RAG_BASE_URL}/retrieve`；
- 鉴权：`Bearer RAG_RETRIEVAL_TOKEN`，并传播 trace headers；
- 首轮与唯一候选二次检索均请求 `top_k=20`，先覆盖候选聚合，再按 scope/status/key 过滤；
- RAG 返回的 hit 必须有稳定版本、合法来源类型/可见性/trust，否则拒绝或过滤；
- 记录上游数、返回数、各类过滤数、coverage、候选摘要、耗时与 upstream trace id。

`coverage` 由 `normalize_rag_coverage` 归一化为三态并写入
`ToolResult.coverage.queried_scope.coverage_state` 与诊断事件 `coverage_state`：

| 状态 | 判定 | 空结果归因 |
| --- | --- | --- |
| `COMPLETE` | 明确 `complete=true`、无 `missing_partitions`、无 `partial_failure/degraded_reasons` | `NO_EVIDENCE`，只表示“当前检索范围未找到证据”，**不表示特征不存在** |
| `INCOMPLETE` | `complete=false`、有缺失分区、部分失败或字段类型非法 | `INSUFFICIENT_COVERAGE`，禁止据此推断不存在 |
| `NOT_REPORTED` | 旧适配器完全未提供 coverage | 保留 `NO_EVIDENCE`，但按“未确认覆盖”处理，不冒充已核实 |

唯一候选的精确二次检索若返回 `INSUFFICIENT_COVERAGE`，Driver 直接降级，不再用首轮证据强答。

### 6.2 `query_feature`

- 开关：`AGENT_QUERY_FEATURE_ENABLED`，默认 false；
- 服务身份只读调用，资源策略为 `NONE`；网络与内部 token 负责边界；
- 普通问题仅在识别出明确 `feature_ref` 时调用；存在性问题接受**唯一字段样式**（如 `user_gender`）
  或**有界中文/口语名称**（如 `用户性别`、`搜索结果页点击`，长度 ≤32、不含标点与连接词）；
  代词、泛称、多名称与含连接词的短语仍先澄清，不把整句话当目录查询名；
- 目录返回多条记录（例如同一特征的多个变体 `search_kw_list` / `search_kw_list_1d` /
  `search_kw_list_itemid`）时返回 `CLARIFY`，把全部候选（名称、展示名）交给用户确认，不擅自选一个；
  中文否定的覆盖证据 `source_id` 使用 `catalog-coverage:<摘要>`，保持 ASCII 可审计；
- 目录 scope：Session 下发唯一 `resource_id` 时透传；多个 resource 或 `feature_domains` 无法由该 resolve 契约表达时返回 `CATALOG_SCOPE_UNSUPPORTED` 并降级，不静默忽略；空 scope 才按全局目录服务处理；
- 存在性意图（“有没有 / 是否存在 / 是否有 / 存在吗/么、还在吗 / 找到或查到 X 吗、能否找到 X / X 找到/查到/找着没有（没） / X 是否已登记、录入或列入、未列入…吗 / X 是否在目录中、在不在目录里 / X 有无 / `Is there X` / `Is X present` / `Is/Isn't X in the catalog` / `X is missing from the catalog` / `Did/Have you find/locate/found X`”等明确问法）在目录查询后于 RAG 和模型之前短路；“哪个/哪些/which … exists”等多对象选择问先固定澄清；“有无单位/上游/接入文档”等属性或使用问法不按字段存在性处理，显式连接词、并列标点、“或/或者”或“文档/属性 + 和/及/与 + 第二存在主句”构成复合方面时先固定澄清并清空不可靠的单名称路由：
  - 唯一记录 + 完整 coverage + 快照版本：固定“存在”模板，绑定 `CATALOG_RECORD`；
  - `resolved=[]` + 完整 coverage + 无 missing partitions + 快照版本：固定“不存在”模板，
    绑定新增的 `CATALOG_COVERAGE` 证据，不伪造特征记录；
  - 多条记录：CLARIFY，要求补充完整名称/业务域，不任意选择，也不签发 RAG 选择 token；
  - 未启用、无名称以外的调用失败、超时、覆盖不完整、缺少快照版本：DEGRADED，不调用 RAG/模型补猜；
    其中目录未启用/无工具时使用固定文案 `CATALOG_UNAVAILABLE`（不转人工）；
- 混合口径（2026-12-10）：具体字段名走上述目录核验；类目/中文泛称
  （如“有没有用户点击特征”）转**相似特征发现**——RAG 检索候选并按定义作答，
  以固定 `DISCOVERY_CLOSING` 声明“不代表权威目录存在性结论”；
  目录可用但中文泛称完整覆盖未命中时同样转发现，不判定“不存在”；
- 存在性固定 outcome 走共享 claims 校验与 Session 引用落库，但禁止模型修复；
  真实模型 `_ALLOWED_KINDS` 与 prompt 仍禁止输出 `EXISTENCE`；
- 所有 outcome（含 CLARIFY/DEGRADED/DECLINE/HANDOFF）都先过共享校验：非事实结果禁止隐藏
  draft/evidence；所有 CLARIFY 只能使用服务端固定问题，候选卡片字段必须是有界字符串、
  受控状态且不得夹带未核实存在结论；普通目录未命中提醒的 `message` 必须与 `similar` 摘要
  重建的固定模板逐字一致，渲染端不信任自由 `message`，异常诊断类型返回稳定校验错误而非 500；
- 唯一合法否定：HTTP 200、`resolved=[]`、`coverage.complete=true`、无 missing partitions
  且存在 `snapshot_version`；404、其他非 2xx、超时、`complete=false`、覆盖分区缺失、
  快照缺失均不得解释为“不存在”；
- `CATALOG_COVERAGE` 只允许单独支撑固定否定 `EXISTENCE` claim，不能支撑定义/单位等其他事实。

**当前目录后端是伪接口契约**，路径为 `/api/v1/catalog/features/resolve`，
真实特征平台字段、鉴权与数据完整性尚待对接。

### 6.3 特征消歧与历史状态

- 身份：`feature_key + resource_id`；同一身份还可能按 `ACTIVE/DEPRECATED/UNKNOWN` 区分；
- 多身份、同身份状态冲突或非历史意图下唯一 DEPRECATED，可能在生成前返回候选卡；
- Session 负责签发/校验短时 HMAC selection token；AI-Service 只接收已验证选择；
- 历史问题可过滤 `DEPRECATED` 证据；无历史证据时返回 `NO_HISTORICAL_EVIDENCE`；
- 目录证据不进入 RAG 候选聚合，避免权威 ID 与派生 key 混算。

## 7. 模型、Claims 与最终文案

### 7.1 模型装配

唯一生成链路是 `OpenAICompatibleStructuredDraftBuilder`，不再有 `MODEL_PROVIDER` 或
`NullDraftBuilder`。`MODEL_API_KEY`、`MODEL_BASE_URL`、`MODEL_NAME` 均为必需项；
为空或仍为 `CHANGE_ME` 占位时，AI-Service 校验/构建直接失败。

关键配置：`MODEL_BASE_URL`、`MODEL_NAME`、`AI_MODEL_TIMEOUT_SECONDS`、
`AI_MODEL_MAX_RESPONSE_BYTES`、`AI_MODEL_JSON_MODE_ENABLED`、
`AI_MODEL_TRUST_ENV_PROXY`。

模型只允许输出：

```json
{
  "claims": [
    {"claim_id": "c1", "kind": "DEFINITION", "text": "...", "evidence_ids": ["ev..."]}
  ],
  "closing": null
}
```

不接受未声明字段、伪造 evidence id 或自由 URL/引用标记。

**LLM 理解 shadow（默认关闭）**：`AGENT_UNDERSTAND_SHADOW_ENABLED=false` 时不发起任何额外调用；
开启后由 `ai_service/runtime/understanding.py` 在规则分类后同步调用一次有界
`ConversationUnderstanding`（独立 3 秒超时、`max_tokens=512`，不占 Agent 预算）。
结果只写结构化日志与指标，**不进入** `AgentOutcome`、`AnswerDraft`、claims、citations、
renderer 或 Session 落库 diagnostics；失败原因固定为 `TIMEOUT` / `HTTP_ERROR` /
`INVALID_JSON` / `SCHEMA_INVALID` / `FORBIDDEN_CONTENT`，保留规则结果且不影响主链路。
指标为 `understanding_shadow_calls`、`understanding_shadow_seconds`、
`understanding_shadow_tokens`，仅使用已登记维度（`model` / `result` / `direction`）。

**LLM 理解接线（默认关闭）**：`AGENT_UNDERSTAND_ROUTING_ENABLED=false` 时保持规则分类；
开启后顺序为：规则快路径（问候 / 显式命令 / 候选选择回调 / 存在性句式）→
LLM 结构化理解 → 失败（超时 / 非 200 / JSON / schema / 禁止项）回退规则。
理解结果交由 `PolicyEngine` 做枚举校验、风险分层、aspects 过滤与固定澄清；
`policy.py` 的缺主体问题会映射到 `claims.py` 允许的服务端固定问题，不透传模型文本。
`provenance`（`rule_fastpath` / `llm` / `rule_fallback`）、fallback 原因、耗时与 token
写入结构化日志、路由指标与 `EXECUTION_FINISHED` 事件 payload（开关关闭时不新增字段）；
路由指标为 `understanding_routing_<provenance>_calls/seconds/tokens` 与
`understanding_routing_fallback_<reason>_calls`，仅使用已登记维度（`result` / `direction`）。
不改变 `CONTRACT_VERSION`、`AgentEventType` 或 claims 安全语义。

**ON 修复与 OFF 等价性**：VERSION claim 归一、数据类型 claim 补齐、
`Extra data` 容错与两处 prompt 收紧，仅在 `AGENT_UNDERSTAND_ROUTING_ENABLED=true`
时启用；关闭时使用严格 `json.loads`、不改写 claim、使用改动前 prompt。

### 7.2 校验要点

- 事实回答必须有 draft 和至少一个 claim；
- 每个 evidence id 必须存在，且不能重复；
- `USER_INPUT` 不能证明外部事实；
- `RAG_CHUNK` 为 `unverified` 时不能作为正式事实引用；
- `RESTRICTED` 证据不能进入最终回答；
- 正式证据必须有 `source_version`；
- `EXISTENCE` 只能绑定一条 `CATALOG_RECORD`（肯定）或 `CATALOG_COVERAGE`（否定），
  两者都必须是 `trust=authoritative` 且 `source_type=PLATFORM_API`；不能混入 RAG/用户输入；
- 存在性文本必须与服务端模板逐字一致，coverage 必须完整且快照一致；普通 DEFINITION 等
  非 EXISTENCE claim 不得断言特征是否存在。检查基于移除 `[S1]`/URL、NFKC 与零宽/空白归一化
  后的实际可见文本；所有 Unicode `Cf` 格式字符（含软连字符、零宽、BOM、不可见数学运算符）
  先移除，覆盖中英文肯定/否定谓词及“前缀 + 查询/检索/找到/收录/登记/录入 + 结果补语”的
  保守框架，并覆盖“不在特征目录/没在目录里/未录入/未列入”及 `isn't in/listed in`、
  `not included in`、`missing from the feature catalog`、`can't/couldn't find`、
  `has not been listed` 等否定，以及 `is/listed in the catalog`、中文“在特征目录中/
  在目录里/位于权威特征目录/收录于特征目录”等肯定位置或收录结论；英文常见否定缩约先展开，
  条件式仅豁免无独立主句的纯条件/固定用法，
  “则/并且”后的结论、“确认/回答 + 存在结论”以及“检索后发现”等独立主句单独检查，
  “不存在时间”不命中“时”豁免；能力句必须整体是查询口径/单位等信息的描述，检索过程例外
  仅限引用/核对等安全后续动作；无具体字段的类属描述、明确不可推断说明和抽象工程问题可放行。
  该词法规则不是完备语义分类器，真实知识语料的误报/漏报仍需通过评测集验收；
- 存在性模板的 query_name/snapshot/status 使用安全字符或目录状态枚举；`display_name` 只参与
  审计绑定，不拼接进用户答案，避免目录自由文本注入额外结论；`resolved.version` 非空时必须是
  安全 token；非空版本必须与目录 evidence 的 `source_version` 一致，记录无版本时
  evidence 版本必须等于 coverage 快照（不再接受任意版本）；
  Driver 另存 `catalog_query.feature_ref/resource_id/as_of`，三键必须存在，claims 校验
  查询对象与 as_of 的有界 ISO 时间格式；coverage 若回传 resource_id，则按包含 `null` 的
  精确值与实际唯一 request/intent scope 比较。request as_of 的真实性由 Driver 边界负责，
  不把它与 coverage 快照时间混同；
- `resolved` 的名称/别名/状态与 `coverage.missing_partitions` 等诊断 JSON 有显式类型和长度
  边界，畸形结构返回稳定校验错误，不在 Session 结算中展开不可迭代对象；
- 引用同样是可见输出：普通证据的 title/snippet/source_id/source_version/url 不得夹带未核实存在结论，
  URL 先解码并归一化分隔符；VERSION 的 source_version 必须是安全 token；
  EXISTENCE 目录引用在 renderer 中改为固定标题、空 snippet/URL，Session 按净化后的证据落库；
  肯定记录 source_id 必须等于唯一 resolved.feature_id 且为安全标识，否定使用固定 coverage ID；
- Web `RunDetail` 只公开失败 run 的结构化稳定 `error_code` 与白名单 reason/clarification；
  `diagnostics` 为 `NULL` 或非对象历史/损坏值时先归一为 `{}`，其中的非列表 candidates、
  非字符串 reason/question 也安全降级，不让公开响应序列化变成 500。原始 `last_error`、
  校验异常和内部 diagnostics 仅通过内部 trace/运维接口或导出查看；
- `VERSION` 文本只能陈述所绑定证据版本，不能编造“当前线上版本”；
- claim kind 与 evidence kind 必须兼容。

普通事实回答首次模型输出/校验失败时，按预算最多修复一次；存在性固定模板禁止模型修复。
仍失败则使用稳定错误码降级，Session 结算校验失败按既有失败流程记录，不保存半可信答案/引用。

### 7.3 渲染与结算

`render_outcome` 只输出服务端允许的固定文案和已验证 claims：

- 移除模型自带 `[S#]` 与 URL；
- 引用编号由 renderer 根据实际引用生成；
- 非白名单 `closing` 丢弃；
- DEGRADED/DECLINE/HANDOFF 使用固定模板；
- Session 在 finish 事务中保存 answer message、citations、answer_claims、claim_citations、
  run outcome 与终态事件。

因此 `turn.status=COMPLETED` 只表示轮次正常结束；是否为有效答案要看
`runs[].outcome_type=ANSWER`，不能只看状态。

## 8. 事件、诊断与可观测性

### 8.1 事件类型

```text
PHASE_CHANGED
TOOL_STARTED / TOOL_FINISHED
RAG_RETRIEVAL_FINISHED
MODEL_CALL_FINISHED
VALIDATION_FINISHED
CLAIM_VERIFIED
EXECUTION_FINISHED / EXECUTION_FAILED
```

Session 另写权威终态 `RUN_COMPLETED / RUN_FAILED / RUN_CANCELLED`。
`(turn_id, seq)` 与 `(run_id, client_seq)` 唯一，事件端点支持幂等和部分 ack。

### 8.2 内部诊断

```bash
GET /internal/v1/agent/diagnostics?run_id=<run_id>
GET /internal/v1/agent/diagnostics?trace_id=<trace_id>
Authorization: Bearer <INTERNAL_SERVICE_TOKEN>
```

返回跨 attempt 的 run、turn、diagnostics、validations、events、claims/citations、answer。
普通用户 TurnDetail 在非 CLARIFY 时会清空内部 diagnostics，排障应使用内部接口或日志。

### 8.3 关键日志

| 日志 | 用途 |
| --- | --- |
| `question_accepted` | Session 入队与 turn/run id |
| `ai_service_request_start/http_response/request_error` | Session→AI HTTP 与耗时 |
| `agent_start/agent_end` | attempt、trace、scope、总耗时与 outcome |
| `intent` | 规则意图、feature_ref、aspects、置信度 |
| `feature_resolution` | 候选身份、数量、证据数与选择状态 |
| `rag_http_ok/timeout/transport_error/error` | AI→Windows RAG HTTP 状态与耗时 |
| `rag_call` | 上游数、返回数、错误码、耗时 |
| `model_call` | 模型状态、错误码、call/repair、耗时 |
| `claim_validation` | PASS/FAIL/DEGRADED/REPAIRED、claim/evidence 与错误码 |
| `degraded` | 最终降级码、provider、模型/工具/修复次数 |
| `Agent 结算` | Session 最终 outcome、turn 状态与耗时 |

日志不记录完整问题正文、Authorization、API key 或 RAG token；Windows RAG 的
`retrieve_start/done` 可通过 trace/run header 对齐。

### 8.4 指标与 trace

- AI-Service `/metrics` 为进程内计数与 count/sum 汇总，重启清零；
- 只允许 `model/prompt_version/result/direction` 有界标签；
- 已有可选 Prometheus 叠加层承接长期指标，但真实抓取未验证；当前没有 OTel、告警规则、
  Grafana 看板或跨服务质量看板；
- trace header 向 RAG/模型传播，诊断仍以 PostgreSQL `run_events` 与内部 API 为完整来源。

## 9. 配置速查

完整模板：[`.env.production.example`](../.env.production.example)；独立设置定义：
[`ai_service/settings.py`](../ai_service/settings.py)。

| 配置 | 默认/说明 |
| --- | --- |
| `APP_ENV` | `dev/production`；production 要求真实内部 token 与启用的 RAG token |
| `AI_SERVICE_HOST/PORT` | `0.0.0.0:8100` |
| `SESSION_SERVICE_URL` | 默认 `http://app:8000` |
| `INTERNAL_SERVICE_TOKEN` | 与 Session 必须一致 |
| `AGENT_RUN_BUDGET_SECONDS` | 24；整轮 deadline，推导见 DESIGN §13.7 |
| `AGENT_MAX_MODEL_CALLS/TOOL_CALLS/REPAIRS` | 2 / 4 / 1 |
| `AGENT_SEARCH_KNOWLEDGE_ENABLED` | false；真实检索时设 true |
| `RAG_BASE_URL` | 启用检索时必填；external 指向 Windows RAG，builtin 为 `http://feature-rag:8009` |
| `RAG_RETRIEVAL_TOKEN` | 与 RAG 服务一致；生产必填 |
| `RAG_RETRIEVAL_TIMEOUT_SECONDS` | 5；单次检索超时，必须小于整轮预算 |
| `RAG_RETRIEVAL_CONNECT_TIMEOUT_SECONDS` | 3 |
| `RAG_TRUST_ENV_PROXY` | false；避免公司代理拦截内网请求 |
| `RAG_ENV_FILE`、`RAG_MILVUS_URL`、`RAG_BGE_*` | 仅 Windows external RAG 入口使用；共享部署 env 与 Windows GPU 专用配置，详见部署手册 |
| `AGENT_QUERY_FEATURE_ENABLED` | false；具体字段名存在性核验必须启用并配置真实目录，关闭时固定“无法核验”提示；类目/泛称转相似特征发现 |
| `CATALOG_BASE_URL/CATALOG_READ_TOKEN` | 启用目录时必填；快照版本由 coverage 返回 |
| `MODEL_BASE_URL/MODEL_NAME/MODEL_API_KEY` | 必需的 OpenAI 兼容模型配置 |
| `AI_MODEL_TIMEOUT_SECONDS` | 12；单次回答模型超时，必须小于整轮预算 |
| `AGENT_UNDERSTAND_SHADOW_ENABLED` | false；只记录规则 vs LLM 理解差异，不参与路由 |
| `AGENT_UNDERSTAND_ROUTING_ENABLED` | false；理解层接线开关，开启后规则快路径优先、其余走 LLM，失败回退规则 |
| `AGENT_UNDERSTAND_TIMEOUT_SECONDS` | 3；shadow 独立超时，不占 Agent 预算 |
| `AGENT_UNDERSTAND_MAX_TOKENS` | 512；shadow 单次输出上限 |
| `AGENT_GENERATION_TIMEOUT_SECONDS` | 12；目标态生成层独立超时（R5a，未接线） |
| `AGENT_GENERATION_MAX_TOKENS` | 1024；目标态结构化 claims 输出上限 |
| `LOG_LEVEL` | INFO；app 与 AI-Service 共用 |

Session 侧还配置 `AI_SERVICE_URL`、AI HTTP 超时、默认 permission codes 和
domain/resource/source type scope；修改后需重建/重建容器使 env 生效。

## 10. 已知限制与后续边界

1. 意图为规则分类，暂无多轮 query 改写；合并消息噪声与省略指代可能影响召回；
2. 群聊按 `chat_id` 共享会话/历史，不按 `thread_root` 拆分；是否改线程级待产品决策；
3. 权威目录仍是待联调的 HTTP 契约，真实平台字段、完整 coverage、稳定 snapshot_version
   与用户级 ACL 尚未验证；存在性固定生成已实现，但不能据此宣称线上目录回答已验收；
   中文泛称/类目问法转相似特征发现，不判定存在性；中文名到唯一 ID 的独立解析或多轮改写仍待补。
4. SOP 只有固定模板与未找到提醒，独立 SOP 集合、检索与正式内容尚未接入；
5. `FEATURE_GAP`、`FEATURE_CHANGE` 与自动需求/开发工作流未开放；
6. 不存在“RAG 无命中即特征不存在”的结论，也没有完整知识源登记/增量同步；
7. 无 OTel、告警/看板与自动质量评测调度；Prometheus 仅提供可选部署叠加层，且 RAG/目录调用尚无指标；
8. AI-Service 无业务 DB； attempt 防重以 Session dispatch marker 为权威，进程内 registry 只防并发；
9. 当前生产身份是服务间共享 token + Session 注入的 principal，**不是**对用户 delegation JWT 的端到端验证；
10. 真实飞书基础问答已由用户确认跑通（2026-12-07），但召回率、知识覆盖、复杂卡片和跨线程质量仍需真实样本评测。

## 11. 历史设计与实施记录入口

以下为 `discuss/` 历史材料，只追加、不改写；与本文冲突时以当前代码和本文为准：

| 内容 | 文档 |
| --- | --- |
| 最早服务边界提案（含未实施的 SSE、delegation JWT） | [20261203-ai-service-boundary-design.md](../discuss/20261203-ai-service-boundary-design.md) |
| 冻结契约、Phase、事件、claims、跨服务协议 | [20261203-agent-runtime-implementation-contract.md](../discuss/20261203-agent-runtime-implementation-contract.md) |
| 独立服务实施与迁移 | [20261203-agent-runtime-implementation.md](../discuss/20261203-agent-runtime-implementation.md) |
| 契约/安全/重试评审整改 | [20261204-agent-runtime-review-fixes.md](../discuss/20261204-agent-runtime-review-fixes.md)、[20261204-agent-runtime-review2-fixes.md](../discuss/20261204-agent-runtime-review2-fixes.md) |
| 特征 RAG 与真实模型验证 | [20261204-feature-knowledge-rag.md](../discuss/20261204-feature-knowledge-rag.md) |
| scope 过滤 | [20261204-retrieval-scope-filter.md](../discuss/20261204-retrieval-scope-filter.md) |
| 特征消歧与选择闭环 | [20261205-feature-disambiguation.md](../discuss/20261205-feature-disambiguation.md) |
| 目录伪接口、SOP 模板及边界 | [20261205-catalog-and-sop-implementation.md](../discuss/20261205-catalog-and-sop-implementation.md) |
| 内部诊断与事件观测 | [20261205-run-observability.md](../discuss/20261205-run-observability.md) |
| 真实 PG 时间字段修复 | [20261207-evidence-observed-at-utc.md](../discuss/20261207-evidence-observed-at-utc.md) |
| 飞书验收与“分享视频”案例排查 | [20261207-feishu-e2e-retrieval-triage.md](../discuss/20261207-feishu-e2e-retrieval-triage.md) |

部署、Windows RAG、现有 `.env.production` 更新与日志命令见
[`deploy/DEPLOY.flat.md`](../deploy/DEPLOY.flat.md)；数据库与状态机见
[`DESIGN.md`](DESIGN.md) §5–§7；功能总索引见 [`FEATURES.md`](FEATURES.md)。
