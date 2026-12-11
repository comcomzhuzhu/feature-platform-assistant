# ai-service 运行时设计（目标态）

> **状态：目标态设计，R1–R7 + S1–S6 已实施**（2026-12-10，门禁 529 passed）。
> 本文是 ai-service 架构的唯一设计文档；**已知遗留与文档漂移见 §11 与任务卡 S7**。
> 实施计划见 [discuss/20261210-llm-replaces-rule-intent.md](../discuss/20261210-llm-replaces-rule-intent.md)。
> 设计依据：2026-12-03 三层路由选型（`discuss/20261203-agent-routing-research.md §4.1`）、
> 2026-12-09 服务台/内部聊天架构调研（附录 B）、本项目实测。

## 1. 设计目标与硬约束

**目标**：飞书工单群里的特征平台问答（口径、查询、接入用法、流程/权限），答案可追责、存在性结论可信、成本与延迟可预测。

**硬约束（不可协商）**

1. 存在性/否定结论**只认权威目录 + 快照版本 + 完整 coverage**；RAG 无命中、检索失败、权限拒绝**都不等于**不存在。
2. 用户可见文本**只能由确定性 renderer 生成**；模型只产出结构化 claims。
3. 每条事实 claim 必须绑定证据（来源、版本、可见性、trust）。
4. 控制流、预算、权限、结束条件**全部在代码**；模型不选工具、不产 URL/SQL、不决定业务结论。
5. Session Service 是 run/turn/事件/工单的唯一事实源；ai-service 无状态、单次 attempt、不产生业务副作用。

## 2. 架构总览

```text
POST /v1/agent/execute
  │  Bearer 鉴权 → attempt 防重 → 租约预检（不可确认即失败）
  ▼
┌─ understanding ───────────────────────────────────────────┐
│ LLM 结构化理解（一次调用，唯一意图来源）                     │
│   成功 → Understanding                                    │
│   失败 → 重试 1 次 → 仍失败 → DEGRADED(UNDERSTANDING_*)   │
└──────────────┬────────────────────────────────────────────┘
               ▼
┌─ policy（确定性）─────────────────────────────────────────┐
│ Understanding → ExecutionPlan                             │
│   风险分层 / aspects 过滤 / 澄清 / 拒绝 / handoff / 步骤模板 │
└──────────────┬────────────────────────────────────────────┘
               ▼
┌─ execution（确定性）──────────────────────────────────────┐
│ 按 plan 调只读工具：catalog / rag（SOP 走 rag 受控查询）        │
│   权限与范围过滤前置；coverage 三态；聚合证据；EXISTENCE 短路   │
└──────────────┬────────────────────────────────────────────┘
               ▼
┌─ generation（确定性编排 + 一次模型调用）───────────────────────┐
│ 回答模型 → AnswerDraft（claims + evidence_ids）；repair ≤1 次   │
└──────────────┬────────────────────────────────────────────┘
               ▼
┌─ verification（只判定）→ render（只渲染）───────────────────┐
│ claims×evidence 校验；EXISTENCE 只绑目录证据；固定模板渲染    │
└──────────────┬────────────────────────────────────────────┘
               ▼
┌─ runtime（薄）────────────────────────────────────────────┐
│ 预算 / 取消 / 租约 / 事件 durable ack / 指标与 trace         │
└───────────────────────────────────────────────────────────┘
```

**一次请求的链路**：理解 → 策略 → 执行 → 校验 → 渲染 → 结算。**没有规则意图分类器，没有 shadow 模式，没有工具循环。**

## 3. 模块与职责

| 模块 | 职责 | 不得承担 |
| --- | --- | --- |
| `contracts/` | 唯一契约真源：Request / Understanding / Plan / Evidence / Claim / Outcome / Event | 业务逻辑 |
| `understanding/` | LLM 结构化理解：prompt、schema、校验、重试、降级 | 选工具、产结论、写用户文本 |
| `policy/` | 确定性策略：Understanding → ExecutionPlan | 调模型、做检索 |
| `execution/` | 按 plan 调工具、聚合证据、**短路判定**；内含 `generation.py`（回答模型 → `AnswerDraft`） | 自行改变计划、选证据、决定业务结论 |
| `generation`（`execution/generation.py`） | 回答模型 → `AnswerDraft`（结构化 claims + evidence_ids）、repair 1 次 | 写用户可见文本、选证据、决定业务结论 |
| `tools/` | 只读适配器：`catalog` / `rag`（SOP 走 `execution/sop_source.py` 本地供给，不调 RagTool） | 写副作用、产任意 URL/SQL |
| `verification/` | claims×evidence 判定 | 生成文案 |
| `render/` | 确定性文案 | 引入新事实 |
| `runtime/` | 预算、取消、租约、attempt 防重、事件 | 业务分支 |
| `observability/` | 事件、有界指标、trace | 把问题正文/用户标识放进指标维度 |
| `execution/sop_source.py` | 本地 SOP 手册供给（按 `scenario` 精确取记录，产出 `SOP_RECORD` 证据） | 发起外部检索、伪造手册内容 |
| `policy/sop.py` | `SopScenario → 手册 scenario` 显式映射与模板查询词 | 靠字符串相似度猜场景 |
| `policy/precondition.py` | 渠道/人群前置门控规则（**当前未启用**，扩展点保留） | 由模型决定是否放行 |
| `render/templates.py` | 各错误码与场景的固定文案模板 | 引入新事实 |
| `contracts/response.py` | HTTP 响应契约（`Citation` / `AgentFailure` / `AgentExecuteResponse`） | 业务逻辑 |

## 4. 契约

### 4.1 `Understanding`（LLM 唯一产出）

```text
task_intent        枚举：feature_consultation / feature_requirement / knowledge_qa /
                        business_query / smalltalk / clarification / unsupported
aspects            枚举多选：definition / unit / source / version / lookup /
                        usage / lineage / quality / existence
feature_mentions[] {text, resolved_name, source ∈ {current, history}}   # 可多个
resolved_query     str   # 仅用于检索；不得覆盖原始 question 与输入快照
sop_scenario       枚举或 null：register_feature / change_definition / request_permission / …
multi_intent       bool   # 当前只记录，不拆分多个计划（一次只执行一个计划）
out_of_scope       bool
needs_clarification bool
clarification_reason 枚举或 null
confidence         float（有界）
provenance         "llm"
```

**禁止项**（命中即校验失败）：工具名、URL、SQL、权限码、workflow 名、任何「存在/不存在」结论。

### 4.2 `ExecutionPlan`（策略层产出，模型不产出步骤）

```text
template           枚举：EXISTENCE / CONSULTATION / SOP / CLARIFY / DECLINE / HANDOFF / SMALLTALK
steps[]            ≤ 2 步，每步 {tool ∈ {catalog, rag}, inputs（按工具类型化）}
risk_tier          high / medium / low
aspects            过滤后的方面
filtered_aspects[] {aspect, reason}        # 可解释
clarification_question  服务端固定问题或 null
deny_reason        枚举或 null
handoff / handoff_reason
```

**关键安全属性：步骤由策略层按模板生成，模型不能决定步骤、顺序或工具。**

**工具枚举只有 `catalog` 与 `rag`**（R1 已按此冻结契约）：SOP 不是独立检索系统，
用 `rag` 步骤 + `source_types=[SOP]` 表达（见 §7）；传入 `tool="sop"` 必须校验失败。

### 4.3 `Evidence` / `Claim` / `Outcome`

- `Evidence`：`evidence_id`、`kind`（`RAG_CHUNK` / `CATALOG_RECORD` / `CATALOG_COVERAGE` / `SOP_RECORD` / `USER_INPUT`）、
  `source_type`、`source_id`、`source_version`、`visibility`、`trust`、`observed_at`（naive UTC）、`snippet`；
  **S3/S6 已加可选结构化 SOP 字段**：`sop_scenario` / `owner_role` / `entry_url` / `required_fields[]` /
  `steps[]` / `prerequisites[]` / `sop_status` / `sop_trust`（仅 `kind=SOP_RECORD` 有意义）。
  **S7 已补 `title`**（可选、≤255）：`execution/sop_source.py` 填充，渲染优先用 `title`、
  缺失时回退 `snippet` 解析。
- `Claim`：`claim_id`、`kind`、`text`、`evidence_ids[]`。
- `Outcome`：`outcome_type`（ANSWER / CLARIFY / DECLINE / HANDOFF / DEGRADED）+ `draft`（可选）+
  `evidence[]` + `handoff_reason` + `diagnostics`。**非事实 outcome 不得携带 draft/evidence。**

## 5. 理解层

- **一次调用产出全部字段**，不做多轮、不做工具循环。
- `history` 只用于指代消解（最近若干轮），**不进入检索 query**。
- `resolved_query` 直接作为检索 query（+ `feature_ref` 前缀）；原 `question` 保留供审计与渲染。
- 失败处理（R2 已实现，设计随之收敛）：
  - 网络 / 超时 / 5xx → **重试 1 次**；
  - **4xx（含 429）、JSON 非法、schema 失败、禁止项命中 → 不重试**；
  - 仍失败 → `DEGRADED(UNDERSTANDING_UNAVAILABLE)`，`understanding=None`，**不落半可信答案**、不抛未捕获异常。
  - **已知限制**：限流（429）当前无退避，限流场景未实测。
- **JSON mode / structured outputs（S3 裁定：不启用）**：当前 prompt 只声明 JSON 输出 +
  本地 schema/禁止项校验；约束解码可能阻断拒答/降级 token。离线可达性已验证
  （`unsupported → DECLINE`、生成 schema 失败 `→ DEGRADED(MODEL_INVALID_OUTPUT)`），
  但未接真实网关；启用前必须补「拒答/降级可达」真实回归。
  **复评触发**：`agent_schema_failures{stage="understanding|generation"}` 占对应调用量
  持续 >5% 且样本 ≥100，或供应商提供 refusal-safe structured outputs。
- **schema 失败率指标（S3）**：理解层 `agent_understanding{result,error_code}` 与
  生成层 `agent_schema_failures{stage,error_code}`；生成调用总量复用 runtime 的
  `agent_generation`。维度不含问题正文、渠道或用户标识。
- 独立超时与 token 上限（复用 `AGENT_UNDERSTAND_TIMEOUT_SECONDS` / `AGENT_UNDERSTAND_MAX_TOKENS`）；不占用回答模型预算。

## 6. 策略层

- 纯确定性代码，`Understanding → ExecutionPlan`。
  R3 已实现入口：`PolicyEngine.decide(understanding, request, *, signals=None)`，
  **不处理理解层降级**（`understanding=None` 由上游降级）。
- **知识范围按 principal 解析**（参考飞书 aily 的「按身份/角色路由到不同技能与知识库」）：
  `resolve_knowledge_scope(request.principal)` → `KnowledgeScope`
  （`permission_codes` / `source_types` / `resource_ids` / `feature_domains` / `as_of`）；
  范围为空即 fail-closed（`deny_reason=SCOPE_EMPTY`），不得放宽为全量。
  **`as_of` 只在 scope 中携带，实际工具过滤由执行层（R4）落地。**
- **运行时信号 `PolicySignals` 默认 fail-safe**：`catalog_available=False`、
  `retrieval_available=False`、`clarification_failures=0`、`precondition_blocked=False`。
  因此**高风险问题在默认信号下会直接 `HANDOFF(HIGH_RISK_UNAVAILABLE)`**——
  **R6 必须注入真实可用性**，否则存在性问题永远转人工。
- **显式转人工**按问题中的固定短语确定性识别（`转人工` / `人工客服` / `human agent` 等），与旧行为一致。
- **风险分层**（R3 已实现 `_risk_tier`）：`existence` 或 `sop_scenario=REQUEST_PERMISSION` = high；
  咨询/需求/知识问答、有 `sop_scenario` 或有 aspects = medium；寒暄/不支持/业务查询 = low。
  **目录 coverage 不参与策略层分层**——coverage 只有执行层才知道，策略层拿不到；
  覆盖不足由执行与校验层处理（`INSUFFICIENT_COVERAGE` / `CATALOG_MISSING_SNAPSHOT`）。
- **aspects 白名单过滤**在策略层完成，并记录 `filtered_aspects`（可解释、可评测）。
- **澄清**：缺主体、多名称、存在性+属性混合、指代不明 → `CLARIFY`；问题只能取服务端固定集合（契约 `ClarificationQuestion`：`MISSING_SUBJECT` / `MULTIPLE_NAMES` / `MIXED_ASPECTS` / `AMBIGUOUS_REFERENCE`），**不得使用模型自由文本**。
- **拒绝与域外专用通道**（参考 Rasa Fallback / CLINC150 OOS）：`unsupported` 与 `out_of_scope`
  是**域外专用通道**，不进入任何业务 workflow，直接固定拒答文案；**不得**降级成 `knowledge_qa`。
  契约 `DenyReason` 取值：`OUT_OF_SCOPE` / `UNSUPPORTED` / `BUSINESS_QUERY_DISABLED` /
  `PERMISSION_DENIED` / `SCOPE_EMPTY`。
- **是否进入 AI 的前置门控**（参考 Chatwoot Audience/Schedule）：除权限与范围外，
  策略层可按人群/时段/渠道判定「本次不进入 AI」，直接转人工或固定提示
  （对应 `HandoffReason.PRECONDITION_BLOCKED`）。
  **当前未启用**（用户裁定 2026-12-10：所有渠道/人群/时段均可使用，无门控需求）：
  `StaticSignalProvider.precondition_gate` 保持 `None` → `precondition_blocked` 恒为 `False`；
  `policy/precondition.py` 与 `HandoffReason.PRECONDITION_BLOCKED` 作为**未启用扩展点保留**，
  不接线、不配规则；未来出现真实门控需求时再另开卡接线。
  **门控优先级最高**（R3 已实现：`precondition_blocked` 在 out_of_scope 与 SOP 之前判定）——
  **门控命中时不返回 SOP 手册**，直接 HANDOFF；若产品要求「门控命中也给手册链接」，
  必须显式改判定顺序并补回归。
  **S3 已落地**：`Request` 新增可选 `channel`（`feishu_group` / `feishu_p2p` / `web` /
  `internal_eval`）、`audience`（≤128）、`channel_context`（≤512，禁止密钥/凭据）；
  `policy/precondition.py` 提供 `PreconditionRules` / `evaluate_precondition` /
  `build_precondition_gate`，规则表由调用方提供（渠道白名单、停用人群、服务时段），
  默认空规则不拦截。门控只产出布尔值与枚举原因码，模型不参与；原因码
  `CHANNEL_NOT_ALLOWED` / `AUDIENCE_BLOCKED` / `OUTSIDE_SERVICE_HOURS` 只用于诊断。
- **人工接管是一等决策**（契约 `HandoffReason` 四值）：显式请求 `EXPLICIT_REQUEST`、
  连续澄清失败 ≥2 `CLARIFICATION_FAILED`、高风险且目录与 RAG 均不可用 `HIGH_RISK_UNAVAILABLE`、
  前置门控拦截 `PRECONDITION_BLOCKED`。
- **计划模板**（模型不参与）：
  - `EXISTENCE` → `[catalog]`，命中即**短路**（不过 RAG、不过模型、禁修复）；
  - `CONSULTATION` → `[rag]`，**有 `feature_ref` 时总是前置 `catalog` 探测**（2026-12-11 用户裁定：
    目录结果作为非阻断证据，由 renderer 输出「目录核验/无法核验」段，不阻断 RAG 回答）;
  - `SOP` → `[rag]`，`source_types` 恰为 `[SOP]`（R1 契约不变）；**该步骤当前由本地手册库供给，不发起外部 RAG**（见 §7）;
  - `CLARIFY` / `DECLINE` / `HANDOFF` / `SMALLTALK` → 无步骤。
  - **契约层已封闭的组合约束（策略层不得绕过）**：`EXISTENCE` 必须且只能一个 `catalog` 步骤且
    `risk_tier=high`；`CONSULTATION` 只允许 `[rag]` 或 `[catalog, rag]`；`SOP` 必须且只能一个 `rag`
    步骤且其 `source_types` 恰为 `[SOP]`；`clarification_question` 只允许且必须出现在 `CLARIFY`；
    `deny_reason` 只允许且必须出现在 `DECLINE`；`handoff` 标记必须与 `HANDOFF` 模板一致；
    `aspects` 与 `filtered_aspects` 各自不重复且互不重叠。

## 7. 执行层与工具

| 工具 | 用途 | 关键语义 |
| --- | --- | --- |
| `catalog` | 权威目录 | 返回 `CATALOG_RECORD` / `CATALOG_COVERAGE`；必须带**快照版本**与 coverage 完整性；权限/范围过滤**前置**。**`not_found` 的判定极严格**（R4 已实现）：只有「HTTP 200 + `resolved` 为空 + coverage `complete` + 无缺失分区 + 有快照版本」才算不存在；覆盖不足返回 `FAILED(INSUFFICIENT_COVERAGE)`；快照缺失返回 `CATALOG_MISSING_SNAPSHOT`；**404 / 401 / 403 / 超时一律不解释为不存在**；范围被拒返回 `DENIED(CATALOG_SCOPE_DENIED)` / `DENIED(CATALOG_DENIED)`；多资源/业务域当前 fail-closed 拒绝（真实接口支持度未验证） |
| `rag` | 证据检索（口径 + SOP） | coverage 三态（COMPLETE / INCOMPLETE / NOT_REPORTED）；**空结果不等于不存在**；401/403/超时 ≠ 空结果；目录证据不混入 RAG 候选聚合；**来源由计划限定**：咨询只检索 `FEISHU_DOC` / `TICKET` / `CODE` / `SQL` / `MANUAL`（契约上限 5），**SOP 只经 SOP 模板以 `[SOP]` 召回、不在咨询中混入**；执行层不得自行增删 `source_types`。**状态映射**（R4 已实现）：空结果 + COMPLETE → `EMPTY`；空结果 + INCOMPLETE → `FAILED(INSUFFICIENT_COVERAGE)`；coverage 缺失 → `EMPTY(COVERAGE_NOT_REPORTED)`；范围被拒 → `DENIED(RAG_SCOPE_DENIED)` / `DENIED(RAG_DENIED)`。**检索融合（混合检索 + RRF + rerank）假定在知识服务内部，ai-service 不实现**；目录来源、未请求来源、RESTRICTED 命中在聚合前过滤 |
| `sop`（**不是独立检索系统**） | 流程/权限 | 计划仍是 `[rag]` 步骤且 `source_types` 恰为 `[SOP]`（R1 契约不变），但**当前数据源是本地手册库 `datasets/sop/feature_platform_sop.jsonl`，不发起外部 RAG**——真实 KB 未接入、集合仍是占位 `kb_sop_chunks_placeholder`，走外部召回必然 `SOP_NOT_FOUND`。本地供给是确定性的：按 `scenario` 精确取记录，返回 `title` / `steps` / `required_fields` / `prerequisites` / `owner_role` / `entry_url`；**无匹配场景返回 `EMPTY`，不伪造 SOP 内容**。**即使真实 KB 接入，SOP 默认仍直接返回、不做检索**——意图明确时场景映射是确定的，检索只会带来「召回不到 / 召回错场景 / 切片破坏流程完整性」的风险；只有出现**多手册或多版本需要选优**时才考虑引入检索（届时另开卡并改契约）。**`sop_mode` 死代码已由 S8 清理**（`tools/rag.py` 不再构造 `collection=kb_sop_chunks_placeholder` 的外部请求；占位常量与连带测试/脚本引用一并处理） |

**目录记录扩展（S1 已实现）**：`CatalogRecord` 新增可选
`description` / `feature_set` / `qps` / `resource_id` / `granularity` / `window` /
`data_type` / `unit` / `doc_url` / `trust` / `visibility`；新增字段缺失时工具按旧契约工作，
不放宽 `not_found` / coverage 判定。联调用 mock 后端见 `datasets/mock_catalog/`
（`python -m datasets.mock_catalog`），`feature_set` / `qps` 由 `feature_id` 哈希确定性生成
并标注 SYNTHETIC，**不得当作真实业务口径对外输出**。

**来源放行与部署配置必须一致**：`PrincipalContext.allowed_source_types` 由 **Session 侧**
`feature_assistant/common/settings.py` 的 `agent_allowed_source_types` 注入（默认已含 `SOP`），
但 `.env.example` / `.env.production.example` 的 `AGENT_ALLOWED_SOURCE_TYPES` 显式列了旧五类
（不含 `SOP`）——**部署 env 显式设置会覆盖默认值，导致 SOP 计划 `DECLINE(PERMISSION_DENIED)`**。
部署前必须同步该变量。

**approved sources（参考 Zendesk）**：只有被允许的 `source_type` 与来源可作为回答证据；
与 `visibility` / `trust` 叠加判断，不允许的来源即使召回也不得进入 claim。

**执行层语义**（R4 已实现）：无步骤计划不调工具；空范围返回 `DENIED(SCOPE_EMPTY)` 且**零调用**；
deadline 检查先于工具调用；`EXISTENCE` 模板只跑 catalog 并短路，**RAG 零调用**；
`ExecutionResult` 是校验（R5）与结算（R6）的输入。

三者均**只读**；工具白名单固定；每步超时与响应大小有上限。

## 8. 生成、校验与渲染

- **generation（`execution/generation.py`，回答模型 → `AnswerDraft`）**（R5a 已实现）
  - **只在 `CONSULTATION` 模板 + 执行状态 OK + 有证据时调用模型**；`EXISTENCE` 短路、`SOP`、
    `CLARIFY` / `DECLINE` / `HANDOFF` / `SMALLTALK`、执行未就绪、无证据 → 返回 `skipped`，**模型零调用**；
  - 只产出结构化 `claims`（`kind` + `text` + `evidence_ids`），**不写用户可见文本**；
  - 本地校验阶段即拒绝：`kind=existence`、URL、SQL、工具名、存在性结论、**模型自造的引用标记
    `[S#]` 与结构性 Markdown**（S7 新增）、以及**未在 prompt 中提供的 `evidence_id`**；
  - **renderer 兜底剥离**（S7 新增）：拼接前剥离 `claim.text` 中的引用标记与 Markdown 结构，
    保证「引用标记只由 renderer 生成」在**最终文本**上成立（不只依赖生成层拒绝）；
  - 非法 JSON / schema 失败 / 禁止内容 / 未知 evidence_id → **repair 1 次**；仍失败返回
    `draft=None` + `MODEL_INVALID_OUTPUT`；超时 / HTTP 错误 → `MODEL_UNAVAILABLE`；
  - 独立超时与 token 上限：`AGENT_GENERATION_TIMEOUT_SECONDS=12`、`AGENT_GENERATION_MAX_TOKENS=2048`；
  - 输入侧证据截断按条数（10）与字符数（2000），**不做 token 级裁剪**（已知限制）。
  - **`skipped` 不是失败**：校验与渲染层必须按模板路径处理，不得降级。

- **verification（只判定）**（R5 已实现：`verification/verifier.py`、`verification/existence_gate.py`）
  - **不持有模型客户端**：校验失败直接 `DEGRADED(CLAIM_VERIFICATION_FAILED)`，
    **不存在第二次生成路径**；
  - `EXISTENCE` 正向绑定 `CATALOG_RECORD`，**完整未命中**绑定 `CATALOG_COVERAGE`；
    `FAILED` / `DENIED` / `TIMEOUT` **全部降级，不当作不存在**；
  - 非 `EXISTENCE` claim 有**存在断言文本门禁**（归一化后检查谓词，含引用标记与 URL 剥离）；
  该门禁可用 `AGENT_EXISTENCE_TEXT_GATE_ENABLED` 关闭（**2026-12-11 用户裁定默认关闭**）；
  `EXISTENCE` claim 的目录绑定校验不受影响；
  - 证据子集、版本、可见性（RESTRICTED 不进回答）、trust、approved sources、字段级类型与长度校验；
  - **必须区分 R4 的状态语义**：`FAILED`（含 `INSUFFICIENT_COVERAGE` / `CATALOG_MISSING_SNAPSHOT`）
    **不得当作空结果**；`COVERAGE_NOT_REPORTED` **不得当作完整覆盖**；`DENIED`（`SCOPE_EMPTY` /
    `*_SCOPE_DENIED` / `*_DENIED`）**不得当作无权限即无数据**；
  - **必须区分生成层结果**：`skipped` **不是失败**（模板路径，不得降级）；
    `draft=None` + `MODEL_INVALID_OUTPUT` / `MODEL_UNAVAILABLE` 才是失败；
  - **repair 预算归属**：生成层已用掉 1 次 repair，**校验层不得再触发第二次生成**，
    校验失败直接 `DEGRADED`，**不保存半可信答案**；
  - 生成层已做的本地校验（未知 `evidence_id`、`kind=existence`、URL/SQL/工具名、存在性结论）
    **不重复实现**，但语义校验仍必须做：`EXISTENCE` claim 只绑目录证据（该路径不经生成层，
    claim 来自固定模板）、非 `EXISTENCE` claim 的存在断言文本门禁（repair 后仍可能漏）、
    证据子集、`source_version`、可见性、trust、approved sources、字段级。
- **render（只渲染）**（R5 已实现：`render/renderer.py`、`render/templates.py`）
  - ANSWER 只拼接已验证 claims；引用标记 `[S#]` 由 renderer 生成；
  - **引用上限**默认 5 条，**按 claim 首次引用顺序截断**；引用全被截断的 claim **丢弃**并记录
    `dropped_claims`（Evidence 目前没有相关性 score，截断顺序是已知限制）；
  - DEGRADED / DECLINE / HANDOFF 用服务端固定模板，**忽略模型自由文案**；
- CLARIFY 使用服务端固定问题；`MULTIPLE_NAMES` / `AMBIGUOUS_REFERENCE` 在澄清前由 runtime
  做一次 RAG top-5 候选召回，renderer 确定性列出候选特征名（失败则只返回固定问句），
  **不改变 CLARIFY 计划无步骤的契约**；
  - **每个错误码都要有固定模板**，并对未知 `*_TIMEOUT` / `*_DENIED` / `*_UNAVAILABLE` 等后缀给出
    **固定兜底**；已覆盖 `INSUFFICIENT_COVERAGE`、`CATALOG_MISSING_SNAPSHOT`、
    `COVERAGE_NOT_REPORTED`、`SCOPE_EMPTY`、`*_SCOPE_DENIED`、`*_DENIED`、
    `CLAIM_VERIFICATION_FAILED`、`SOP_NOT_FOUND`；
  - 存在性用固定模板（含查询对象、快照版本、结论范围、下一步）；
  - SOP 命中时按 SOP 固定模板渲染（步骤化）；**无命中为 `DEGRADED(SOP_NOT_FOUND)`**，
    输出「暂无流程记录」，**不得从其他来源拼凑 SOP 内容**；
  - **skipped 路径不得因生成跳过而降级**：`CLARIFY` / `DECLINE` / `HANDOFF` 直接产出非事实 Outcome；
    `SMALLTALK` 用 `USER_INPUT` 证据 + 固定问候模板；`EXISTENCE` / `SOP` 用确定性 claim。

**R5 遗留的已知限制**（需在后续卡或产品侧解决）：

- `SMALLTALK` 的 `USER_INPUT` 证据用 `MANUAL` 作通用来源占位，真实来源维度待产品确认；
- ~~SOP 证据只有文本 snippet~~ **已由 S6 落地**：结构化 SOP 字段已进 Evidence 契约并由
  `LocalSopSource` 填充，渲染结构化优先、snippet 回退；**`title` 已由 S7 补齐**（可选字段，
  渲染优先用 `title`、缺失回退 snippet）；
- 引用截断按首次引用顺序，Evidence 无相关性 score；
- 存在断言门禁从旧实现迁入，**未用新金标重新评估误杀率**；
- 尚未做「理解 → 策略 → 执行 → 生成 → 校验 → 渲染」的端到端联调（R6 承担）。

## 9. Runtime（R6 已实现：`runtime/agent_runtime.py`）

- **薄状态机**：`RUNNING` / `SETTLED` / `CANCELLED` 三态；阶段语义由 `ExecutionPlan` 表达，
  新增能力不必改编排骨架。
- **预算（每轮两次模型调用）**：整轮 deadline + 工具调用上限 + repair 上限；耗尽即降级。
  **模型调用由结构保证为 2 次**（理解 1 次 + 生成 1 次），`RuntimeBudget` 只持 `max_tool_calls`，
  **没有独立的模型调用计数器**（R6 实现如此；若未来引入重试或多轮生成，必须补计数器）。
  - 模型调用 = **理解 1 次 + 生成 1 次**，各自独立超时（理解 `AGENT_UNDERSTAND_TIMEOUT_SECONDS=3`、
    生成 `AGENT_GENERATION_TIMEOUT_SECONDS=12`）；
  - **repair 上限 1 次且只归属生成层**；校验层不得再触发生成；
  - 工具调用上限 ≥ 2（`catalog` + `rag`）；**不保留 `gather_rounds` 之类的死字段**。
- 取消与租约：每个检查点（**理解前、工具前、生成前、结算前**）复查；**租约不可确认即停止**。
- 事件（R6 已实现）：`UNDERSTANDING_FINISHED` → `PLAN_CREATED` → `TOOL_STARTED` / `TOOL_FINISHED`
  → `MODEL_CALL_FINISHED` → `VERIFICATION_FINISHED` → `RENDER_FINISHED` → `RUN_SETTLED`；
  NDJSON + durable ack，**ack 失败即终止执行**；事件只用于轨迹与诊断，**不是第二套状态机**。
- attempt 防重：进程内 + Session 侧 dispatch marker。
- **门控状态**：`Request` 已有渠道/人群字段（S3）；**按用户裁定未接线**（所有渠道/人群/时段均可用），
  `precondition_gate` 保持 `None` → `precondition_blocked` 恒为 `False`；
  未做真实 Session Service 联调（NDJSON/ack 端点与结算响应按既有协议假设）；
  Session 侧 dispatch marker 与新 app 的配合未实测；
  未在真实模型/RAG/目录网关下实测时延与预算余量。

## 10. 可观测与评测

- 事件（R6 已实现）：见 §9 的六段事件序列。
- 指标（R6 已实现）：`agent_stage_seconds`（histogram）、`agent_verification{error_code}`、
  `agent_dropped_claims_total`、`agent_truncated_citations_total`；
  维度有界（model / prompt_version / result / direction / provenance 等），
  耗时带 histogram bucket；**桶上界 ≠ 精确 P95**，取数必须写明桶配置与「进程内、重启清零」。
  `/metrics` 端点已就绪；**Prometheus 抓取与告警线未建**（S5 的 T3 待授权）。
- 评测分层：L1 检索、L2 目录、L3 端到端回放、L4 SOP；
  指标按 task / aspects / feature_ref / 澄清 / 域外 / 存在性高危**分别**统计，不合并成单一准确率。

## 11. 实施状态（R1–R7 + S1–S6 已交付）

| 维度 | 旧实现（R7 已删除） | 目标态 | 状态 |
| --- | --- | --- | --- |
| 意图来源 | 规则分类器（831 行）+ 默认关闭的 LLM 理解 | **LLM 唯一来源**，规则整体移除 | ✅ R2/R3 |
| 编排 | 八阶段 Phase FSM，driver 2205 行 | 薄状态机 + 显式 `ExecutionPlan` | ✅ R6 |
| 策略产物 | `workflow_id` | 类型化 `ExecutionPlan`（模板 + ≤2 步） | ✅ R3 |
| 检索 query | 本轮 `question` + `feature_ref` | `resolved_query`（+ `feature_ref`） | ✅ R3/R4 |
| 流程类问题 | 无通道 | `rag` 受控查询（`source_types=[SOP]`）+ SOP 证据 | ✅ R4 |
| 模式开关 | shadow / routing / 后处理三层 | 无 shadow；后处理恒生效 | ✅ R2/R5a |
| 失败兜底 | LLM 失败回退规则 | 重试 1 次 → 明确降级码 | ✅ R2 |
| 回滚 | 关开关 | 回退部署版本 | ✅ R6 |

**R7 收口时的删除边界（必须先核实引用）**：

- **可直接删除**（新链路未引用）：`ai_service/runtime/{driver,intent,model_builder,phases,policy,sop,tools,understanding,workflows}.py`、
  `ai_service/contracts/{agent,claims}.py`、`ai_service/{event_sink,metrics,telemetry,retrieval,catalog}.py`、
  `tests/support/legacy_app.py`（R6 复制的旧 app 副本）。
- **仍被新链路引用，必须先迁移或保留**：`ai_service/cancellation.py`
  （`LeaseSnapshot` ← `runtime/agent_runtime.py`、`HttpLeaseChecker` ← `app.py`）、
  `ai_service/attempt_registry.py`（`app.py`）、`ai_service/http_clients.py`（`app.py`）、
  `ai_service/utils.py`（`utcnow` / `new_id`，被 execution / tools / verification / observability 引用）。
- **R7 已裁决**：
  - `ai_service/gateway_probe.py` **保留**——阶段 0 模型网关能力探针 CLI（`--live` 实测
    `tools` / `tool_choice` 与工具结果回传第二轮），与新链路无耦合，属运维/验证工具；
  - `ai_service/feature_identity.py` **已删除**（R7），全仓无引用；特征名规范化逻辑已由
    `ai_service/policy/` 与理解层承担。

## 12. 风险与缓解

| 风险 | 缓解 |
| --- | --- |
| 理解层成为单点依赖（网关挂 = 全链路挂） | 重试 + 明确降级码；降级不落半可信答案；监控理解层失败率 |
| 存在性识别精度下降（19 轮打磨的句式识别被移除） | 安全由后置 claims 门禁保证；质量损失用 `EXISTENCE` 专用澄清与目录短路兜住 |
| 非确定性 | 回归按分布判定；固定 prompt 版本并进指标维度 |
| 成本与延迟（每轮 +1 次 LLM） | 独立超时与 token 上限；不占用回答模型预算 |
| LLM 产出与金标共享偏差 | 金标必须人工复核；结论只报「该窗口普查」口径 |

## 13. 验收标准

1. 存在性违规 **0**；`EXISTENCE` claim 全部绑定目录证据。
2. 理解失败时**不落半可信答案**（重试后 DEGRADED，主链路无未捕获异常）。
3. `resolved_query` 只影响检索 query，**不覆盖**原始 question 与输入快照。
4. 策略层产物可解释：`filtered_aspects`、`deny_reason`、`handoff_reason` 均可追溯。
5. 事件与指标可支撑按层归因；P95 与成本口径写明限制。
6. 回滚路径（回退部署版本）可执行。

---

## 附录 A. 选型判据（为什么是这个架构）

| 判据 | 结论 |
| --- | --- |
| 步骤能否预先枚举 | 能（理解 → 策略 → 工具 → 校验）→ 确定性管线，不上 ReAct |
| 是否需要中断/恢复 | 否（单次 attempt 内终结，重试由 Session 调度新 attempt）→ 不上图框架 checkpoint |
| 是否跨小时持久化 | 否 → 不引入 Temporal |
| 是否要求逐句可验证 | **是** → ReAct 直接出局，必须 claims + citations |
| 预算是否硬约束 | 是 → 状态机可预测；自由循环只能硬截断成半成品 |
| 高风险结论 | 存在性/权限必须走权威数据源与确定性模板 |

**明确不采用**：

- 自由 ReAct 作全局控制器、Multi-Agent、模型自选工具、图框架 checkpoint；
- 用 RAG 相似度阈值判存在性；
- 整体换成 Dify / FastGPT / LangBot（缺 claims 校验、renderer、唯一结算与目录语义）；
- **AnythingLLM / Open WebUI / LobeChat** 一类通用聊天壳：无路由、无人工接管、
  只靠 prompt 层「说不知道」，无法满足存在性、追责与接管要求；
- **Zammad / FreeScout / osTicket / GLPI**：规则引擎、无实质 AI 层，属**工单侧**参考，
  不作为 ai-service 架构参考；
- Slack / Teams 的 **Action Planner / A2A / MCP**（模型编排与工具接入）——本设计不做工具循环。

## 附录 B. 业界对照与来源

**直接塑造本设计的**

- **理解与执行分离**：Rasa CALM 的 LLM 只产结构化命令，业务逻辑在确定性 Flows；
  ServiceNow 是确定性 topic 优先、未命中才交 AI Agent。→ §5 + §6。
  [Rasa CALM](https://rasa.com/docs/learn/concepts/calm) ｜ [Command Generator](https://rasa.com/docs/pro/customize/command-generator/)
- **「无证据」是独立状态**：Dialogflow CX data store 无有效答案返回 fallback 且**不带 snippets**；
  业界没有目录 + 快照 + coverage 的存在性语义 → 我们的设计更强，保留。→ §7。
  [Data store handler](https://docs.cloud.google.com/dialogflow/cx/docs/concept/data-store/handler)
- **按身份/角色路由知识范围**：飞书 aily 用 Workflow 做身份/角色/大区识别，路由到不同技能与知识库，
  知识空间可配「知识范围 + 回复策略」。→ §6 principal → 知识范围（fail-closed）。
  [飞书 aily](https://aily.feishu.cn/universal/landing/) ｜ [AI 智能客服案例](https://open-sg.feishu.cn/solutions/detail/meiyijia)
- **approved sources**：Zendesk 答案限定 approved sources，无匹配走 fallback 系统回复。→ §7 approved sources。
  [Zendesk AI](https://www.zendesk.com/service/ai/) ｜ [Knowledge](https://www.zendesk.com/service/knowledge/)
- **Audience/Schedule 门控 + scenario 脚本化**：Chatwoot Captain 的 scenario 与 Audience 门控
  （不满足条件直接进人工队列）。→ §6 前置门控 + 计划模板。
  [Chatwoot](https://www.chatwoot.com/)
- **检索内部策略与引用上限**：FastGPT 的混合检索 + RRF + rerank + 引用上限。→ §7 / §8。
  [FastGPT 检索体系](https://news.mydrivers.com/1/1148/1148675.htm)
- **域外检测需专门通道**：Rasa Fallback / CLINC150 OOS。→ §6 域外专用通道。
  [Rasa Fallback](https://rasa.com/docs/rasa/fallback-handoff/)
- **防护分层、默认 log-only 再 enforce**：ServiceNow Guardian / Control Tower 输出扫描是确定性的。→ §8。
  [Guardian FAQ](https://www.servicenow.com/community/now-assist-articles/now-assist-guardian-faq/tac-p/3190476)
- **人工接管是一等指令**：Rasa `HumanHandoffCommand`、Dialogflow escalate 意图、Chatwoot `@handoff`。→ §6。
  [Human Handoff Patterns](https://zylos.ai/research/2026-01-30-ai-agent-human-handoff/)
- **循环与成本硬限 + 门禁化**：Dify Max Iterations；ServiceNow recursion limit + kill switch；
  AWS 蓝图给出 shadow ≥4h / 2% 偏差 → A/B 5% → 100%，并强调 **gate on pass^k**。→ §9 / §13。
  [Dify Agent node](https://docs.dify.ai/en/guides/workflow/node/agent) ｜ [AWS 评测蓝图](https://aws.amazon.com/blogs/machine-learning/evaluating-ai-agents-a-production-blueprint-with-strands-and-agentcore/)

**渠道层可参考（不进 ai-service 架构）**：Slack Bolt / Teams AI Library 的 citations 与
`feedback_buttons`（引用呈现与用户反馈）；其 Action Planner / A2A / MCP 不采用。

> 外部来源用于说明范式边界与门禁做法；实现依据以本文 §1–§9 为准。
