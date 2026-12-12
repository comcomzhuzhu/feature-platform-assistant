# AI-Service 当前态设计

> 更新：2026-12-11
> 设计依据：[`agent-runtime-selection.md`](agent-runtime-selection.md)（唯一架构设计文档）
> 代码入口：[`ai_service/app.py`](../ai_service/app.py)；契约真源：[`ai_service/contracts/`](../ai_service/contracts/)
> 本文描述**当前代码事实**；历史提案与被删除的规则意图层见文末。

## 1. 定位与边界

AI-Service 是独立 FastAPI 执行单元，负责单次 run attempt 的

**理解 → 策略 → 执行 → 生成 → 校验 → 渲染**，并上报执行事件。

| 职责 | AI-Service | Session Service（app + worker） |
| --- | --- | --- |
| LLM 结构化理解、策略、工具、生成、校验、渲染 | 是 | 否 |
| RAG / 权威目录 HTTP 适配 | 是 | 只透传配置与 principal scope |
| Outcome / AnswerDraft / Evidence / Claim | 产出并校验 | 反序列化并持久化，**不再二次校验或渲染** |
| 用户可见文案 | 确定性 renderer 生成 | 原样落库与投递 |
| run/turn 状态、租约、attempt 调度 | 只读租约快照 | **唯一状态权威** |
| `run_events` / claims / citations / outbox | NDJSON 上报并等待 durable ack | 短事务持久化 |
| 数据库 | **不连接** | PostgreSQL / 测试 SQLite |

硬约束：

1. 没有规则意图分类器、shadow 模式、工具循环或自由 ReAct；
2. 存在性/否定结论只认权威目录 + 快照版本 + 完整 coverage；
3. 模型只产出结构化 claims，不写用户可见文本、不产 URL/SQL、不选工具；
4. 控制流、预算、权限与结束条件全部在代码；
5. 单 attempt 串行；外部调用不占用数据库事务。

## 2. 代码结构

| 模块 | 作用 |
| --- | --- |
| `main.py` | uvicorn 启动入口（默认 `:8100`）；生产启动前检查内部 token |
| `app.py` | `POST /v1/agent/execute`、`/healthz`、`/metrics`；Bearer、attempt 防重、租约预检、身份四元组校验、trace 上下文 |
| `settings.py` | 模型/RAG/目录、理解与生成超时/token、工具上限与租约配置；生产 fail-closed |
| `contracts/` | 唯一契约真源：`request` / `understanding` / `plan` / `evidence` / `claim` / `outcome` / `event` / `response` / `common` |
| `understanding/` | LLM 结构化理解：prompt、schema/禁止项校验、独立超时与 token、重试与降级 |
| `policy/` | 确定性 `Understanding → ExecutionPlan`：scope、风险、aspects 过滤、澄清/拒绝/域外/handoff、模板与步骤白名单 |
| `policy/precondition.py` | 渠道 / 人群 / 时段前置门控规则与原因码；默认空规则不拦截，app 尚未传入规则 |
| `policy/sop.py` | 理解层 SOP 场景 → 模板查询词与本地手册 `scenario` 的显式映射 |
| `tools/` | 只读适配器：`catalog`（目录记录/覆盖证据、快照、not_found 严格判定）、`rag`（coverage 三态） |
| `execution/engine.py` | 按 plan 顺序执行、deadline、EXISTENCE 短路、证据聚合 |
| `execution/sop_source.py` | SOP 本地手册供给：按 `scenario` 精确读取，不发起外部 RAG |
| `execution/generation.py` | 回答模型 → `AnswerDraft`；repair ≤1；本地拒绝禁止内容与未知 evidence id |
| `verification/` | claims × evidence 判定；存在断言文本门禁 `existence_gate.py` |
| `render/` | 固定模板与引用上限 5；`templates.py` 收纳全部错误码文案 |
| `runtime/agent_runtime.py` | 三态薄状态机、四处租约检查点、六段事件 |
| `observability/` | `events.py`（NDJSON durable ack）、`metrics.py`（有界维度 + histogram）、`trace.py`（ContextVar） |
| `http_clients.py` | lifespan 级共享 httpx 连接池（模型/RAG/目录/内部） |
| `cancellation.py` | `LeaseSnapshot` 与 `HttpLeaseChecker`；租约不可确认即停止 |
| `attempt_registry.py` | 进程内同 `run_id` 并发防护；不是跨重启权威 |
| `gateway_probe.py` | 模型网关能力探针；默认离线自检，`--live` 才发真实请求 |
| `utils.py` | `utcnow()` / `new_id()` / `load_first_json_object()`（模型 JSON 容错提取） |

## 3. HTTP 接口

| 方法/路径 | 鉴权 | 用途 |
| --- | --- | --- |
| `POST /v1/agent/execute` | `Bearer INTERNAL_SERVICE_TOKEN` | 执行一个 attempt，返回 `AgentExecuteResponse` |
| `GET /healthz` | 无 | 进程存活；不探测模型/RAG/目录 |
| `GET /metrics` | 同上 Bearer | Prometheus text exposition |

`execute` 顺序：

1. 进程内 `AttemptRegistry.acquire(run_id)`；重复进入返回 **409 `ATTEMPT_ALREADY_EXECUTING`**；
2. 查询 Session 租约端点，确认 `available/active` 与 run/turn/conversation/attempt 归属；
3. 身份不一致返回 **422 `REQUEST_IDENTITY_MISMATCH`**；
4. 租约失效/不可确认 → 结构化 `failure`（`LEASE_INVALID` / `LEASE_CHECK_UNAVAILABLE`），不进入链路；
5. 设置 trace 上下文，执行 `AgentRuntime.run`；HTTP 200 响应中 `outcome` 与 `failure` 恰好一个非空；
6. `finally` 释放 attempt、重置 trace。

响应字段：`outcome`、`answer_text`、`citations[]`、`failure`、`diagnostics`。
**业务降级不是 HTTP 错误**：RAG 无证据、生成失败、校验失败返回
`outcome.outcome_type=DEGRADED`，由 Session 正常结算。

## 4. 契约与请求

`Request` 关键字段：

- 身份：`request_id`、`trace_id`、`turn_id`、`run_id`、`attempt_no`、`conversation_id`；
- 问题：`question`、`history`（只用于指代消解，不进入检索 query）；
- 身份与范围：`principal.permission_codes`、`principal.allowed_source_types`、
  `principal.scope{feature_domains, resource_ids, as_of}`；
- 候选：`feature_selection`（Session 已验签，AI-Service 不重复验签）；
- 预算：`deadline_at`、`cancellation_ref`。

契约模型统一 `extra="forbid"`，时间统一 naive UTC。Session 侧
[`schemas/agent_runtime.py`](../feature_assistant/schemas/agent_runtime.py) 只重导出本目录契约。

## 5. 理解层

- 一次模型调用产出全部字段；`history` 只做指代消解；`resolved_query` 只用于检索。
- 失败语义：
  - 网络/超时/5xx → 重试 1 次；
  - 4xx（含 429）、JSON 非法、schema 失败、禁止项命中 → 不重试；
  - 最终失败 → `DEGRADED(UNDERSTANDING_UNAVAILABLE)`，不落半可信答案、不抛未捕获异常。
- 独立超时/token：`AGENT_UNDERSTAND_TIMEOUT_SECONDS=3`、`AGENT_UNDERSTAND_MAX_TOKENS=512`。
- 禁止项命中直接判非法：URL、SQL、工具/Workflow 名、权限码、存在/不存在结论。
- 模型输出用 `utils.load_first_json_object()` 解析：容忍代码围栏与 JSON 前后的说明文字，
  被截断的对象（含内部残片）不解析，仍判 `INVALID_JSON` 且不重试；失败日志带原文
  `preview`。理解层 prompt（`understanding-v3`）用「规则 + 两个示例」明确：中文名词短语
  也要进 `feature_mentions`，且“不认识该特征”不是澄清理由，避免“用户搜索词序列是什么”
  被误判为缺少主体。
- 模型输出约束：`AI_MODEL_JSON_MODE_ENABLED=true` 时向网关发送
  `response_format={"type":"json_object"}`（DeepSeek 官方支持），只保证是合法 JSON，
  不保证 schema，本地 schema/禁止项校验不变；网关不支持该参数会 400，此时改回 `false`。
  未启用 structured outputs（`json_schema`）。
- 已知限制：429 无退避；JSON mode 下 `max_tokens` 不足仍会返回空或半截 JSON，
  以 `finish_reason=length` 判定。

## 6. 策略层

- 纯确定性；入口 `PolicyEngine.decide(understanding, request, *, signals)`。
- `resolve_knowledge_scope(principal)`：授权字段全空即 fail-closed（`SCOPE_EMPTY`）。
- `PolicySignals` 必须由装配方注入真实值：`catalog_available`、`retrieval_available`、
  `clarification_failures`（来自 history）、`precondition_blocked`（渠道/人群门控）。
  **注入点是 `app.build_runtime` 的 `StaticSignalProvider`**：
  `catalog_available = AGENT_QUERY_FEATURE_ENABLED and CATALOG_BASE_URL 非空`，
  `retrieval_available = AGENT_SEARCH_KNOWLEDGE_ENABLED and RAG_BASE_URL 非空`，
  `precondition_gate` 当前**不传**（门控未接线，`precondition_blocked` 恒为 `False`）。
  `clarification_failures` 由 `runtime.count_clarification_failures` 统计：
  `history` 中 `role=assistant` 且内容**整条等于**某个 `ClarificationQuestion` 枚举值的条数，
  ≥2 时策略层直接 HANDOFF（`CLARIFICATION_FAILED`）。
- 模板：`EXISTENCE` / `CONSULTATION` / `SOP` / `CLARIFY` / `DECLINE` / `HANDOFF` / `SMALLTALK`；
  步骤只能由模板生成，工具枚举只有 `catalog` 与 `rag`（SOP 用 `rag + source_types=[SOP]`）。
- 显式转人工按固定短语确定性识别；澄清只能使用服务端固定问题；域外/不支持直接固定拒答。
- **模糊澄清候选**（2026-12-11 用户裁定）：`MULTIPLE_NAMES` / `AMBIGUOUS_REFERENCE` 在澄清前
  由 runtime 做一次 RAG top-5 候选召回，renderer 在固定问题下列出「可能相关的特征」；
  召回失败/未配置时退回固定问句，不阻断澄清。
- 计划契约封闭：EXISTENCE 必须且只能一个 catalog 步骤且 `risk_tier=high`；
  CONSULTATION 只允许 `[rag]` 或 `[catalog, rag]`；SOP 必须且只能一个 rag 步骤。
- **咨询的双证据**：CONSULTATION 只要理解出 `feature_ref` 就加入 catalog 前置步骤（即使目录未配置/
  未授权），执行层把目录结果作为**非阻断证据**保留；目录失败不影响 RAG 回答，
  由 renderer 固定输出「目录核验 / 无法核验」段（2026-12-11 用户裁定）。

## 7. 执行与工具

| 工具 | 语义 |
| --- | --- |
| `catalog` | 返回 `CATALOG_RECORD` / `CATALOG_COVERAGE`；快照版本必填；`not_found` 仅在「200 + resolved 为空 + coverage complete + 无缺失分区 + 有快照」成立；覆盖不足 `FAILED(INSUFFICIENT_COVERAGE)`；快照缺失 `CATALOG_MISSING_SNAPSHOT`；404/401/403/超时一律不解释为不存在 |
| `rag` | coverage 三态；空结果 ≠ 不存在；空结果 + COMPLETE → `EMPTY`；空结果 + INCOMPLETE → `FAILED(INSUFFICIENT_COVERAGE)`；coverage 缺失 → `EMPTY(COVERAGE_NOT_REPORTED)`；范围被拒 → `DENIED(*_SCOPE_DENIED)` |

执行层不改变计划、不自行增删来源；`EXISTENCE` 只跑 catalog 并短路（RAG 零调用）；
无步骤计划不调工具；空范围 `DENIED(SCOPE_EMPTY)` 且零调用；deadline 先于工具调用。
CONSULTATION 的 catalog 前缀失败/未配置/未授权**不阻断 RAG**，结果保存在 `ExecutionResult.catalog_result`，
供 renderer 输出「目录核验」段。

SOP 不走 `rag` 工具：计划仍是 `[rag] + source_types=[SOP]`（契约不变），但执行层短路到
`execution/sop_source.py` 读取 `datasets/sop/feature_platform_sop.jsonl`，**不发起外部 RAG**；
未命中返回 `EMPTY` → `DEGRADED(SOP_NOT_FOUND)`，不伪造流程内容。

## 8. 生成、校验与渲染

**generation**（`execution/generation.py`）

- 只在 `CONSULTATION` + 执行 OK + 有证据时调用；EXISTENCE 短路、SOP、CLARIFY/DECLINE/
  HANDOFF/SMALLTALK、执行未就绪、无证据 → `skipped` 且模型零调用；
- 只产 `claims(kind, text, evidence_ids)`；本地拒绝 `kind=existence`、URL、SQL、工具名、
  存在性结论、引用标记（`[S#]` / `[S\d+]`）、结构性 Markdown（标题/列表/链接/代码围栏）、
  未知 evidence id；
- repair 上限 1 次；失败码 `MODEL_INVALID_OUTPUT` / `MODEL_UNAVAILABLE`；
- 解析同样用 `utils.load_first_json_object()`：容忍围栏与前后说明，不改 schema 与禁止项；
  失败日志记录 `prompt_tokens` / `completion_tokens` / `finish_reason` / `preview`，
  用于区分“被 max_tokens 截断”与“只多了说明文字”；`GenerationResult` 失败时也保留；
- 送入模型的证据先过滤 `RESTRICTED` 与 `UNVERIFIED`：这两类校验层必然拒绝，而模型看不到
  trust，不过滤就等于让结果取决于模型恰好引用哪条。过滤后为空 → `skipped(NO_EVIDENCE)`，
  日志 `generation_evidence_filtered` 记录 total/usable；
- 失败细节 `error_detail` / `error_preview` 随 `MODEL_CALL_FINISHED` 事件落库，
  诊断端点不依赖服务端日志即可判断「截断」还是「多了说明文字」；
- 同一 `AI_MODEL_JSON_MODE_ENABLED` 控制生成请求的 `response_format`；失败日志与
  `MODEL_CALL_FINISHED` 带 `error_finish_reason`（`length` 即被 `max_tokens` 截断，
  此时应调大上限或限制 claim 条数，而不是放宽解析）；
- `AGENT_GENERATION_TIMEOUT_SECONDS=12`、`AGENT_GENERATION_MAX_TOKENS=2048`。

**verification**

- EXISTENCE claim 只能绑 `CATALOG_RECORD`（肯定）/ `CATALOG_COVERAGE`（否定）；
- 非 EXISTENCE claim 的存在断言文本门禁由 `AGENT_EXISTENCE_TEXT_GATE_ENABLED` 控制，
  **按 2026-12-11 用户裁定默认关闭**（`false`）：关闭后不再拦截“存在/不存在”等措辞；
  `EXISTENCE` claim 仍必须绑定 `CATALOG_RECORD` / `CATALOG_COVERAGE`，不受该开关影响；
- 证据子集、`source_version`、visibility（RESTRICTED 拒绝）、trust、approved sources、
  字段级类型/长度；
- 正确区分 R4 状态：`FAILED` 不当空结果、`COVERAGE_NOT_REPORTED` 不当完整覆盖、
  `DENIED` 不当无数据；
- 不触发第二次生成；校验失败直接 `DEGRADED(CLAIM_VERIFICATION_FAILED)`，不保存半可信答案。

**render**

- ANSWER 只拼接已验证 claims，`[S#]` 由 renderer 生成；拼接前兜底剥离模型自造的引用标记
  与结构性 Markdown，保证最终文本里的引用编号只来自 renderer；引用上限 5，超出截断并记录
  `truncated_citations`；引用被截断且 claim 无保留引用的整条丢弃并记录 `dropped_claims`；
- DEGRADED / DECLINE / HANDOFF / CLARIFY 全部固定模板；每个错误码都有固定文案；
- CLARIFY 的候选列表由 renderer 确定性生成（最多 5 条，来源为澄清前 RAG 证据的
  `特征名` / `中文名`），不引入模型自由文案；无候选时只输出固定问句；
- 存在性模板输出查询对象、快照版本、结论范围与下一步；SOP 结构化字段优先（`Evidence.title`
  优先，缺失回退 snippet 标题，再回退 `source_id`），缺失结构化字段时回退 snippet 解析；
  无命中明确「暂无流程记录」，不拼接其他来源；
- CONSULTATION 在 claims 之后追加确定性「目录核验」段（2026-12-11 用户裁定）：
  目录命中 → 「权威目录命中（快照 X）」；完整未命中 → 「本次完整查询范围内未收录」；
  未配置/超时/未授权/覆盖不足 → 「无法核验（原因）」，**不写不存在、不阻断 RAG 回答**；
  目录证据引用单独追加到 citations（claim 引用仍按 5 条截断，目录引用可能使总数 +1）；
  **降级路径同样输出目录核验段**（仅 CONSULTATION）：RAG 降级时目录事实不消失；
  EXISTENCE 的降级文案本身即目录结论，不重复追加。

**template → outcome_type 映射**（`ClaimVerifier.verify` 分发）

| 计划模板 | 成功时 outcome_type | 失败/降级时 |
| --- | --- | --- |
| `EXISTENCE` | `ANSWER`（肯定绑 `CATALOG_RECORD`，否定绑 `CATALOG_COVERAGE`） | `DEGRADED`（覆盖不足/未配置/超时/拒绝/快照缺失等） |
| `CONSULTATION` | `ANSWER`（生成层 claims 通过校验） | `DEGRADED`（生成 skipped/失败、校验失败、工具失败） |
| `SOP` | `ANSWER`（命中本地手册） | `DEGRADED(SOP_NOT_FOUND)` 或工具错误码 |
| `SMALLTALK` | `ANSWER`（固定寒暄文案 + `USER_INPUT` 证据） | — |
| `CLARIFY` | `CLARIFY` | — |
| `DECLINE` | `DECLINE` | — |
| `HANDOFF` | `HANDOFF` | — |

**只有 `ANSWER` 算「回答了」**。`CLARIFY` / `DECLINE` / `HANDOFF` 由策略层直接决定，
不经过工具与生成；`DEGRADED` 由 runtime（理解失败、预算、租约、事件通道）或
verifier（工具失败、生成失败、校验失败）产生。

**`Outcome` 的构造分布在三处**，不是单一产出层：

- `verification/verifier.py`：模板分发与全部 `ANSWER` / `CLARIFY` / `DECLINE` /
  `HANDOFF` / 校验类 `DEGRADED`；
- `runtime/agent_runtime.py`：理解层失败、租约/预算停止、事件通道失败的 `DEGRADED`
  与 `CANCELLED`；
- `render/renderer.py`：只消费 `Outcome`，不构造业务结论（仅在无 draft 时回落
  `NO_EVIDENCE` 文案）。

## 9. Runtime 与事件

- 只有「进行中 / 已结算 / 已取消」三态；阶段语义由 `ExecutionPlan` 表达；
- 模型调用：理解 1 次 + 生成 1 次，各自独立超时；repair ≤1 且只归生成层；
- 工具调用：计划契约封闭 `steps ≤ 2`（`catalog` + `rag`）；`RuntimeBudget.max_tool_calls`
  只声明下限 ≥2，运行时无不覆盖的可达耗尽分支；**若放宽 `ExecutionPlan.steps` 上限或下调
  `max_tool_calls`，必须恢复工具预算检查**；
- **计划外的第 3 次工具调用**：模糊澄清（`MULTIPLE_NAMES` / `AMBIGUOUS_REFERENCE`）在计划
  决定后追加一次 RAG 候选召回（`ExecutionEngine.lookup_candidates`），用于给用户列出候选特征。
  它不在 `plan.steps` 内，因此**单轮工具调用上限实际是 3**（2 计划内 + 1 候选）。
  该调用同样上报 `TOOL_STARTED` / `TOOL_FINISHED`（payload 带 `purpose=clarify_candidates`）、
  计入 `agent_tool_calls` 与 `agent_stage_seconds`；RAG 未配置 / 范围为空 / 无可用来源时
  由 `candidate_sources` 纯判定拦截，**不发起调用也不上报事件**；
- 澄清候选召回的触发条件：`MULTIPLE_NAMES` / `AMBIGUOUS_REFERENCE` / `MISSING_SUBJECT`；
  理解层没抽出主体时也做一次候选检索并列出，避免只回一句“请提供特征名”；
  `UNDERSTANDING_FINISHED` 同时记录 `clarify_reason` / `needs_clarification`；
- 租约检查点：理解前、工具前、生成前、结算前；不可确认即停止；
- 事件：NDJSON + durable ack，失败即终止执行；事件不是第二套状态机；
- 事件类型（`contracts/event.py`）：`UNDERSTANDING_FINISHED`、`PLAN_CREATED`、
  `TOOL_STARTED/TOOL_FINISHED`、`MODEL_CALL_FINISHED`、
  `VERIFICATION_FINISHED`、`RENDER_FINISHED`、`RUN_SETTLED`；
- attempt 防重：进程内 registry + Session 侧 dispatch marker。

## 10. 可观测性

- 指标有界维度：`stage/result/error_code/template/outcome_type/tool/status/sop_found/
  reason/model/prompt_version/direction`；禁止 run/turn/question/用户标识；
- histogram 指标：`agent_stage_seconds`；
  桶上界 ≠ 精确 P95，取数必须同时写明 bucket 配置与进程内限制；
- 关键计数：`agent_tool_calls`、`agent_generation`、`agent_verification`（含
  `error_code=CLAIM_VERIFICATION_FAILED`）、`agent_outcome`、`agent_dropped_claims`、
  `agent_truncated_citations`、`agent_stage_errors`（含 `SOP_NOT_FOUND`）、
  `agent_schema_failures`、`agent_sop_inconsistent`（SOP 结构化字段与 snippet 不一致，
  仅告警不拦截）；
- trace 通过 `X-Trace-ID/X-Run-ID/X-Turn-ID/X-Attempt-No` 传播到模型/RAG/目录，
  不含 principal 或权限信息。

## 11. 配置速查

完整模板：[`.env.production.example`](../.env.production.example)；
独立设置：[`ai_service/settings.py`](../ai_service/settings.py)。

| 配置 | 默认/说明 |
| --- | --- |
| `APP_ENV` | `dev/production`；production 要求真实内部 token 与 RAG token |
| `AI_SERVICE_HOST/PORT` | `0.0.0.0:8100` |
| `SESSION_SERVICE_URL` | 默认 `http://app:8000` |
| `INTERNAL_SERVICE_TOKEN` | 与 Session 必须一致 |
| `AGENT_RUN_BUDGET_SECONDS` | 24；Session 侧整轮预算，AI-Service 不读取（deadline 由 `Request.deadline_at` 传入） |
| `AGENT_MAX_TOOL_CALLS` | AI-Service 读取，代码默认 4，仅用于装配 `RuntimeBudget`（计划契约 `steps ≤ 2`；`self._budget` 当前未参与运行时计数，候选 RAG 为计划外调用）；Session 无同名字段，共享 env 不要按 Session 死键删除；生产 `.env.production` 现值未在本卡核验 |
| `AGENT_UNDERSTAND_TIMEOUT_SECONDS / MAX_TOKENS` | 代码默认 3 / 512；生产 `.env.production` 现配 `8`（公网模型下 3s 会整轮 `UNDERSTANDING_UNAVAILABLE`） |
| `AGENT_GENERATION_TIMEOUT_SECONDS / MAX_TOKENS` | 12 / 2048（1024 会截断 20+ claims 的合并题，2026-12-11 调大） |
| `AGENT_EXISTENCE_TEXT_GATE_ENABLED` | `false`；非 EXISTENCE 的存在断言文本门禁（2026-12-11 用户裁定关闭；EXISTENCE 仍只认目录） |
| `AGENT_SEARCH_KNOWLEDGE_ENABLED` / `RAG_BASE_URL` / `RAG_RETRIEVAL_TOKEN` | RAG 开关与连接；启用时必填 |
| `AGENT_QUERY_FEATURE_ENABLED` / `CATALOG_BASE_URL` / `CATALOG_READ_TOKEN` | 目录开关与连接；启用时必填 |
| `MODEL_BASE_URL / MODEL_NAME / MODEL_API_KEY` | 必需；不可为占位值 |
| `AI_MODEL_TIMEOUT_SECONDS` | 代码默认 12；**只被 `gateway_probe.py` 使用**，主链路不读取（理解/生成各有独立超时）。生产已删除该键 |
| `RAG_*` / `CATALOG_*` | 超时、连接超时、响应大小、代理开关 |
| `LOG_LEVEL` | INFO；app 与 AI-Service 共用 |

不再存在 `AGENT_UNDERSTAND_SHADOW_ENABLED` / `AGENT_UNDERSTAND_ROUTING_ENABLED`
或 `AGENT_MAX_MODEL_CALLS` / `AGENT_MAX_REPAIRS` 运行时开关；理解与生成预算由运行时代码固定。

## 12. 评测与回放

- `datasets/intent/intent_cases.jsonl`（A2，71 条）与
  `intent_cases_population.jsonl + intent_robustness_seeds.jsonl`（A2'，286 条）
  评测 **LLM 理解**，按 task / aspects / feature_ref / 澄清 / 域外 / 存在性高危分别统计；
  口径为「该窗口普查 + 人工复核」，不代表线上误判率；
- `python -m datasets.scripts.eval_understanding --live` 输出分维度报告；
- `python -m datasets.scripts.eval_existence_gate`：用 `gold_qa.key_points`（70 条）
  评测存在断言门禁误杀率，当前 **70/70 通过、误杀 0**；
- `python -m datasets.scripts.check_agent_replay`：L3 确定性回放，
  用例由 `datasets/scripts/build_l3_replay_cases.py` 按规格矩阵生成
  （**期望值取自设计口径，不是实现输出**），手写 `L3-*` 基线 6 条原样保留；
  当前 **65 条（6 legacy + 59 matrix），65/65 通过**；
  harness 覆盖 7 个计划模板、目录 10 态、RAG 8 态与生成层禁止项；
- `run_eval_suite.py` 仍用于服务级 L3 金标评测。

## 13. 已知限制与未验证项

1. 权威目录当前由 `datasets/mock_catalog` 充当权威来源（数据来自 `datasets/feature_csv`，21 条），
   精确核验口径：`include_similar=false` 只认 feature_name / feature_id / 别名全等命中，
   模糊命中需显式 `include_similar=true`。真实平台字段、完整 coverage、稳定 snapshot_version
   与用户级 ACL 仍未验证；`feature_set` / `qps` 为确定性伪造字段，响应内标注 `SYNTHETIC`；
2. SOP 由 `execution/sop_source.py` 读取本地手册供给，**不调用 RagTool / 外部 RAG**；
   真实 SOP KB 未接入，`datasets/scripts/import_sop.py` 的默认导入集合名仍是占位
   `kb_sop_chunks_placeholder`（仅导出脚本使用，不在运行链路）；
3. 429 无退避；未启用 JSON mode / structured outputs；非确定性输出按分布回归；
4. LLM 理解评测需要真实模型网关；本仓库只提供脚本与离线回放，真实模型下的
   分维度指标尚未在本卡执行；
5. 存在断言门禁是词法规则，不是完备语义分类器；新金标 0 误杀不代表开放语料 0 误杀；
6. 无 OTel、告警规则、Grafana 看板；Prometheus 抓取真实链路未验证；
7. 部署包是否包含新增评测资产需按 `docs/PACKAGING.md` 复核；生产不依赖评测脚本；
8. `gateway_probe.py` 保留为模型网关阶段探针，不属于运行链路。

## 14. 历史记录

历史设计、旧规则意图层与阶段性评审只保留在 `discuss/`，不再作为实现依据：

| 内容 | 文档 |
| --- | --- |
| 目标态设计与实施计划 | [agent-runtime-selection.md](agent-runtime-selection.md)、[20261210-llm-replaces-rule-intent.md](../discuss/20261210-llm-replaces-rule-intent.md) |
| R7 收口与删除边界 | [20261210-r7-cleanup.md](../discuss/20261210-r7-cleanup.md) |
| 旧服务边界、契约、Phase 与 claims 记录 | `discuss/20261203-*`、`discuss/20261204-*`、`discuss/20261205-*` |
| 旧意图/shadow 记录 | `discuss/20261208-task-card-*understanding*`、`discuss/20261209-understanding-routing.md` |

部署与 Windows RAG 见 [`deploy/DEPLOY.flat.md`](../deploy/DEPLOY.flat.md)；
打包见 [`PACKAGING.md`](PACKAGING.md)；数据库与状态机见 [`DESIGN.md`](DESIGN.md) §5–§7。
