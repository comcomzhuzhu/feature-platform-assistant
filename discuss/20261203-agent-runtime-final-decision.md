# Agent Runtime 最终架构裁决（交叉核对）

> 状态：最终设计基线（尚未实现）；本文件用于裁决同日 Agent Routing 与 Agent Runtime 提案之间的冲突。
> 日期：2026-12-03
> 适用范围：AI-Service 内部意图识别、路由、Agent Runtime、证据、工具与事件模型。
> 约束：不覆盖既有 Session Service；本文件不冻结 SSO、生产 API、SSE 等接入细节。
> 文档关系：与 `20261203-agent-routing-research.md`、`20261203-agent-runtime-design.md`、`20261203-ai-service-boundary-design.md` 配套阅读。本文件的裁决优先于这三份提案中相互冲突的部分；原文保留为历史讨论，不回写修改。
> 核验口径：本轮通过 GitHub Connector 远程读取仓库文件；没有本机 clone、安装依赖或运行测试。本文件是设计裁决，不代表实现已完成。

## 1. 最终结论

采用：

**分层意图模型 + 确定性 Workflow Router + 类型化 Phase Driver + Evidence Ledger + 有界工具循环 + 规则化 Verifier。**

不采用自由 ReAct 作为全局控制器，不引入 Multi-Agent，不引入通用图编排框架作为 MVP 依赖。

核心原则：

1. **意图决定去哪条业务流程，不决定业务结论。**
2. **路由意图与最终判定分离**；只有完成必要取证后，才允许判定已有、缺口或变更。
3. **事实型回答按 claim 绑定证据**；模型记忆、未验证候选和工具失败都不能充当证据。
4. **Session Service 继续拥有会话与 Run Attempt 生命周期**；AI-Service 只执行单次 attempt。
5. **工具是具名、类型化、受限的能力**；模型不能创建任意 URL、SQL、Python 或函数调用。
6. **所有循环有预算、有次数上限、有终止路径**。
7. **业务副作用留在 Session Service**；AI-Service 只返回结构化结果和事件，不直接建工单、发飞书或投递用户消息。

## 2. 冲突裁决

| 冲突 | 最终决定 | 理由 |
| --- | --- | --- |
| 路由调研的多类任务意图 vs Runtime 的四类 RouteIntent | 采用两层意图模型，见第 3 节 | 任务类型与特征检索倾向是不同维度，不能压成一个枚举 |
| `HANDOFF` 定义了却没有入边 | 修正状态转移表，见第 5 节 | 所有定义的相位都必须可达，异常必须有明确终止路径 |
| AI-Service 自建 `agent_events` vs Session Service 持久化 `run_events` | MVP 统一由 Session Service 持久化完整 Agent 事件及用户可见事件投影 | 避免双重 Run 事实源、双库一致性和重复恢复机制；AI-Service 保持无状态执行 |
| AI-Service `agent_outbox` vs Session Service 负责投递 | MVP 不在 AI-Service 建业务 outbox；工单、渠道消息、转人工由 Session Service 处理 | AI-Service 不拥有工单、消息和渠道副作用 |
| append 后再 enqueue 的原子性 | 不宣称跨存储原子性；Session Service 在同一事务内持久化事件及其待处理业务动作 | 事件与业务动作在同一数据库时才能有事务原子性 |
| 虚拟 `query_feature` 与缺口判定 | 未接真实权威目录前，禁止产生 `FEATURE_GAP` / `FEATURE_CHANGE` 的确定结论 | 未实现、无权限、未覆盖不等于不存在 |
| Chatwoot 本机核验声明 vs 文档顶部未本机运行 | 本项目本轮统一标注为远程源码/文档核对；Chatwoot 本机核验不作为本轮已验证事实 | 核验口径必须一致，不将历史机器缓存等同于当前可复核证据 |

### 2.1 事件持久化的最终边界

MVP 采用单一持久化责任方：

- Session Service 是 Conversation、Message、Turn、Run Attempt 的唯一所有者。
- Session Service 同时持久化 AI-Service 上报的 Agent 事件；用户可见的 `run_events` 是同一事件流的脱敏投影或独立投影，不构成第二套执行事实。
- AI-Service 不建立第二套 `agent_runs` 生命周期表，不维护与 Session Service 竞争的 Run 状态。
- AI-Service 内部 `RunState` 是一次执行期间的内存状态，由事件驱动；进程崩溃后由现有 Run Attempt 重试机制重新执行。
- 如未来确实需要 AI-Service 独立 checkpoint/resume，再单独评估 AI-Service 自有事件存储；届时必须定义唯一事实源、恢复协议和跨服务一致性，不能默认双写。

这意味着 MVP 的事件记录用于审计、诊断、评测与回放分析；不承诺依赖 AI-Service 自有事件库进行进程级无损续跑。

## 3. 最终意图模型

采用三个正交维度，不再用单一枚举同时表达“用户想做什么”和“是否可能缺特征”。

### 3.1 TaskIntent：用户任务类型

| 值 | 含义 | Workflow |
| --- | --- | --- |
| `feature_consultation` | 咨询已有特征定义、单位、来源、版本、用法、血缘 | `feature_consultation` |
| `feature_requirement` | 提出新增、变更或扩展特征需求 | `feature_requirement` |
| `knowledge_qa` | 询问特征平台规则、流程、概念或知识库内容 | `knowledge_qa` |
| `business_query` | 查询业务系统中的状态或记录 | `business_query` |
| `smalltalk` | 闲聊、问候 | 轻量回复 |
| `clarification` | 当前信息不足，无法可靠确定任务 | 澄清 |
| `unsupported` | 超出系统支持范围 | 拒答或由上游转人工 |

### 3.2 FeatureRoute：特征检索倾向

仅当 TaskIntent 与特征有关时使用：

- `existing`：倾向于查询已有特征；
- `potential_gap`：用户表达可能需要新增/变更，但仍须查证；
- `unsure`：意图或实体不明确，扩大检索范围或澄清；
- `out_of_scope`：特征平台职责之外。

它只影响 CapabilityPack 和工具范围，**不产生最终业务结论**。

### 3.3 Aspect 与 Slots

`aspects` 可多选：`definition`、`unit`、`source`、`version`、`lookup`、`usage`、`lineage`、`quality`。

最小 slots：

- `feature_ref`：名称、ID 或别名；
- `scope`：域、表或负责人；
- `as_of`：日期或版本。

不做通用 slot filling；只有缺失信息会实质影响检索或结论时才追问。

### 3.4 IntentResult

实现时用 Pydantic v2 定义结构化模型，至少包含：

- `task_intent`
- `feature_route`（可空）
- `aspects`
- `feature_ref`
- `scope`
- `as_of`
- `confidence`
- `provenance`（rule / dictionary / embedding / llm）
- `signals`
- `needs_clarification`
- `clarification_question`

规则与目录精确命中优先于向量相似，向量相似优先于模型自报 confidence。阈值必须用标注集校准，不将经验阈值当成生产常量。

## 4. Workflow 与证据策略

Router 只从静态 Workflow Registry 选择 Workflow；不得直接返回任意工具名、URL、SQL 或代码。

| Workflow | MVP 行为 | 工具范围 |
| --- | --- | --- |
| `knowledge_qa` | 从统一 RAG 知识库检索并回答 | `search_knowledge` |
| `feature_consultation` | 从 RAG 查定义、单位、用法等；特征目录未接通时明确说明覆盖边界 | `search_knowledge`；真实目录接通后增加 `query_feature` |
| `feature_requirement` | 先检索已有知识/特征证据，再形成需求草案或指出信息缺口 | MVP 只能草拟和澄清；无权威目录时不得确认“缺少该特征” |
| `business_query` | 调用固定的具名 HTTP 工具查询业务状态 | MVP 暂不接真实业务 API；按具体 API 逐个注册 |
| `smalltalk` | 无需外部检索的轻量回复 | 无工具 |
| `clarification` | 提出一个最关键的澄清问题 | 无工具或有限只读检索 |
| `unsupported` | 说明能力边界 | 不调用业务工具 |

### 4.1 RAG 与 HTTP 的边界

- 特征知识库是一个统一 RAG 知识库；通过 metadata filter 区分来源、文档类型、域、版本、可见范围。
- RAG 负责文档语义检索，不等价于权威特征目录、实时业务状态或 MaxCompute 元数据查询。
- 其他外部能力通过具名 HTTP Tool 接入。每个 Tool 固定 endpoint、method、参数模型、超时、输出大小、权限和重试策略。
- 禁止提供万能 HTTP proxy；禁止模型自行拼 URL 或传入任意 SQL。
- RAG chunk 与 HTTP 响应均需归一化为 Evidence；RAG 返回内容视为不可信数据，不能改变系统策略或工具权限。

### 4.2 MVP 工具能力

MVP 先实现：

1. `search_knowledge`：真实 adapter 可先由 Fake adapter 完成 contract tests，接入真实 RAG 后替换。
2. `query_feature`：只定义契约；在权威数据源接通前返回 `NOT_IMPLEMENTED`，不得伪造结果。

只有真实目录工具成功返回、查询覆盖完整且无权限问题时，才允许把“未找到”作为缺口证据。RAG 无命中、HTTP 失败、权限拒绝、未实现都不能推出“没有该特征”。

## 5. 最终 Agent Runtime 状态机

使用 `Phase` 枚举 + 静态转移表 + Handler Registry；MVP 不引入 LangGraph、Temporal 或 Multi-Agent。

### 5.1 相位

主流程：

`RECEIVED → UNDERSTAND → ROUTE → GATHER → DECIDE → VERIFY → FINALIZE → DONE`

有限回路：

`GATHER → GATHER`（最多一轮追加规划，工具总调用受预算限制）；

`VERIFY → REPAIR → VERIFY`（最多修复一次）。

终止分支：

`CLARIFY → DONE`、`HANDOFF → DONE`、`DEGRADED → DONE`、`DECLINE → DONE`。

### 5.2 必须修正的转移表

实现时至少满足以下可达关系：

| 当前相位 | 允许下一相位 |
| --- | --- |
| `RECEIVED` | `UNDERSTAND` |
| `UNDERSTAND` | `ROUTE`、`DEGRADED` |
| `ROUTE` | `GATHER`、`CLARIFY`、`HANDOFF`、`DECLINE` |
| `GATHER` | `GATHER`、`DECIDE`、`CLARIFY`、`HANDOFF`、`DEGRADED` |
| `DECIDE` | `VERIFY`、`CLARIFY`、`HANDOFF`、`DEGRADED`、`DECLINE` |
| `VERIFY` | `FINALIZE`、`REPAIR`、`HANDOFF`、`DEGRADED` |
| `REPAIR` | `VERIFY`、`DEGRADED`、`HANDOFF` |
| `FINALIZE` | `DONE` |
| `CLARIFY` / `HANDOFF` / `DEGRADED` / `DECLINE` | `DONE` |
| `DONE` | 无 |

启动时校验每个非起始相位可达、每条边合法、所有分支最终能到达 DONE。任何未捕获异常都由 Driver 映射到 DEGRADED，并记录内部错误码；不得让 run 卡在非终止相位。

`ReplyType` 应与相位分开。至少包含 `ANSWER`、`CLARIFY`、`FEATURE_GAP`、`FEATURE_CHANGE`、`HANDOFF`、`DEGRADED`、`DECLINE`，避免 DEGRADED 相位没有对应结果类型。

## 6. Evidence Ledger 与最终判定

### 6.1 Evidence

每条 Evidence 至少包含：

- `evidence_id`、`kind`、`source_id`、`source_version`；
- `title`、`snippet`、`url`；
- 结构化 `claim`；
- `trust`、`observed_at`、`tool_call_id`。

Evidence 只追加，不覆盖；同一来源更新版本时生成新证据。工具结果必须区分 `OK`、`EMPTY`、`FAILED`、`NOT_IMPLEMENTED`、`DENIED`。

### 6.2 Claim 级 grounding

- 每条事实性 `AnswerClaim` 绑定一个或多个 `EvidenceId`。
- 最终引用由服务端根据 Evidence 元数据渲染，不让模型自行伪造 URL、来源 ID 或引用编号。
- 澄清问题、纯流程提示、明确标注为观点/建议的非事实内容可不绑定外部证据；事实断言不得以空 evidence_ids 通过校验。
- 不记录或展示隐藏思维链；仅记录意图、工具调用、观察摘要、证据、校验结果和结论。

### 6.3 最终判定规则

| Decision | 必要条件 |
| --- | --- |
| `ANSWER` | 有足够证据回答用户问题；关键事实 claim 全部通过 evidence verifier |
| `CLARIFY` | 缺少影响检索或判定的关键槽位，且一次追问有望解决 |
| `FEATURE_GAP` | 权威特征目录查询成功、覆盖完整、无权限/依赖错误；RAG 与目录证据均不足以满足需求 |
| `FEATURE_CHANGE` | 已有特征被权威证据确认，但用户要求改变定义、粒度、单位、窗口或逻辑 |
| `HANDOFF` | 权限问题、依赖持续失败或需要人工判断 |
| `DEGRADED` | 预算耗尽、部分依赖不可用或校验失败，不能安全给出完整结论 |
| `DECLINE` | 明确超出系统职责或请求不受支持 |

**MVP 的硬限制：** `query_feature` 尚未接入权威目录时，`FEATURE_GAP` 与 `FEATURE_CHANGE` 不可作为确定结论输出；可以给出“当前无法核实”的 DEGRADED 结果，或先澄清。

## 7. 预算、重试与工具执行

保留 reserve-before-call / settle-after-call：

- 调用前预留 token、成本和时间预算；
- 调用后按实际 usage 结算，Spend 单调增加；
- 超时、模型调用、工具调用、修复次数均有硬上限；
- 重试只发生在能力调用级，不重跑整个 Agent；瞬时错误有限重试，权限/参数/schema/未实现错误不重试；
- 工具调用以 `(tool_name, canonical_args)` 去重，并带 run 级幂等键；
- 写工具不进入 MVP；未来写工具须由 Session Service 做审批和副作用执行。

Runtime 文档中的 25 秒、0.05 USD、token 上限只能作为初始配置建议，不应写死为领域常量。预算必须可配置，并与上游 Run lease、模型限额和工具 SLA 联合校准。运行时应支持取消信号；收到上游取消或 attempt 已失效时停止后续调用。

## 8. 事件、结果与副作用边界

- Session Service 是 Run Attempt 与事件持久化的唯一事实源。
- AI-Service Driver 产生有序 Agent Events；上游接收后负责持久化完整执行事件，并投影为用户可见进度事件。
- 事件序号由持久化所有者分配或校验，不能只依赖 AI-Service 进程内计数。
- AI-Service 返回结构化 `AgentResult`：`reply_type`、`answer`、`claims`、`gap_candidate`、`evidence`、`diagnostics`。
- Session Service 对结果再次校验，并负责回答落库、引用持久化、工单创建、飞书/网页投递和转人工。
- MVP 不创建 AI-Service `agent_outbox`，也不让 AI-Service 直接触发工单或渠道动作。若未来出现 AI-Service 自身必须可靠执行的副作用，再单独设计同库事务 outbox。

## 9. 评测与验收

先建立 50–100 条匿名化样本，至少标注：

- `task_intent`、`feature_route`、slots；
- 期望 Workflow、允许工具、禁止工具；
- 期望 Decision；
- 关键证据及引用；
- 是否应澄清、降级或转人工。

分开统计：

- TaskIntent 分类准确率与混淆矩阵；
- Workflow / Tool 选择准确率；
- FeatureRoute 准确率；
- Decision 准确率，重点关注 FEATURE_GAP 误报率；
- claim 引用正确率、证据覆盖率；
- 工具失败后的降级正确率；
- token、成本、延迟与预算耗尽率。

验收重点不是“回答看起来不错”，而是未知意图不误入业务流程、无权威证据不误判缺口、失败不伪装为空结果、每条事实 claim 可追溯、每条状态路径最终终止。

## 10. 最终落地顺序

1. **P0 契约与评测集**：冻结 IntentResult、AgentRequest、AgentResult、Evidence、ToolResult、ReplyType；建立标注集。
2. **P1 纯状态机**：Phase、转移表、Driver、evolve、错误映射与终止保证测试；先用内存 EventStore/Fake Ports。
3. **P2 RAG 工具与证据账本**：search_knowledge、EvidenceLedger、Coverage、claim verifier。
4. **P3 Workflow Router 与判定器**：实现 TaskIntent / FeatureRoute 双层分类、静态 Workflow Registry、Decision Policy。
5. **P4 HTTP Tool Adapter**：按真实业务 API 一个个注册只读具名工具；接通权威特征目录后才开放 FEATURE_GAP 判定。
6. **P5 Session Service 接入与评测门禁**：事件持久化、结果校验、引用映射、现有 Run Attempt 结算；再做端到端测试。

不预先引入 LangGraph、Temporal、向量数据库或 Multi-Agent。只有在真实需求出现并有评测证据时再评估。

## 11. 核验与未决事项

本轮已远程读取并交叉核对：

- 本仓库：`AGENTS.md`、`docs/CODE_GUIDE.md`、`docs/DESIGN.md`、`docs/HANDOFF.md)、三份 AI-Service / Agent 设计提案。
- 外部机制：此前调研文档中记录的 LangBot、Dify、FastGPT、Chatwoot AI Agents、OpenAI Agents SDK、LangGraph 等来源；本轮不重新声称对外部仓库做了本机运行验证。

核验限制：

- 本轮没有本机 clone 本项目或外部仓库，没有安装依赖、运行测试或压测。
- Runtime 文档第 13 节关于 Chatwoot Captain 本机源码核对的说法，与其顶部核验声明不一致；在没有可复核的本机路径、commit 和检查记录前，统一按“本轮未本机核验”处理。
- 本轮只交叉核对设计文本与仓库协作规范，没有逐个检查当前业务代码文件；实施前仍须按 AGENTS.md 开工前清单读取代码并确认实际接入点。

尚需在实现前确认，但不阻塞本设计基线：

1. RAG 服务的真实查询协议、过滤字段、chunk/source/version 标识；
2. 权威特征目录 API 的 owner、查询覆盖语义和权限模型；
3. 首批业务 HTTP API 清单与每个工具的 schema；
4. 用户澄清是否复用现有 Turn 机制，及其渠道交互语义；
5. 预算参数、模型价格表与实际上游租约的联调结果。

---

**最终裁决：以本文作为 Agent Runtime 的实施基线；原三份文档继续保留为设计来源与历史讨论，若有冲突按本文执行。**
