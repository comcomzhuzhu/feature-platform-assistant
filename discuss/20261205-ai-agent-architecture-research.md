# AI-Service Agent 范式、RAG 与特征结果链路调研

> 日期：2026-12-05  
> 状态：设计调研，不代表本仓库已经实现文中建议  
> 范围：会话接入后的 AI-Service、知识 RAG、特征目录查询、结构化回答、引用与证据校验、执行可靠性、人工接管、可观测性和评测  
> 本项目基线：2026-12-05 前后的未提交工作区静态代码；不是一次已发布版本的验收报告  
> 关联文档：[20261203-agent-routing-research.md](20261203-agent-routing-research.md)、[20261204-feature-knowledge-rag.md](20261204-feature-knowledge-rag.md)、[20261204-agent-runtime-full-review.md](20261204-agent-runtime-full-review.md)

## 1. 结论摘要

当前 AI-Service 的方向与主流工程实践基本一致：**Session Service 管会话、轮次、run、投递和工单；AI-Service 负责单次 attempt 内的意图、检索、模型生成、证据校验和结果事件**。内部采用确定性路由、有界工作流、静态工具注册、结构化 claim 和服务端渲染，比直接引入自由 ReAct 或多 Agent 协作更适合当前低 QPS、强审计、需要人工兜底的特征平台问答。

下一阶段的主要矛盾不是“Agent 不够自主”，而是以下四项能力尚未闭环：

1. **权威特征结果缺失**：`query_feature` 仍是禁用占位，RAG 只能证明文档中出现过某些说法，不能可靠回答“是否存在、当前线上版本、准确口径、能否使用”。
2. **检索覆盖度没有参与决策**：一次 `search_knowledge`、固定 `top_k=5`，尚无基于问题的查询改写、召回/重排评估和完整 coverage 判定；无命中不能推出特征不存在。
3. **引用校验不等于语义忠实度校验**：现有校验能约束证据 ID、来源类型、版本、可见性、信任等级和部分版本表达，但不能证明每条 claim 的文本都被所引原文支持。
4. **真实样本与端到端验收不足**：脱敏样例、真实模型/Driver 冒烟不能替代真实内部资料、Session/PostgreSQL/飞书链路、权限与失败场景、50–100 条金标问题的系统评测。

因此建议的优先顺序是：**先建立评测基线和真实端到端验收，再接通权威特征目录并改进检索，随后补语义 grounded 校验、澄清/转人工和可观测指标，最后才评估是否需要更自主的多轮检索或图编排框架。**

不建议现在做的事：

- 用 Dify、FastGPT、Coze Studio 等平台替换 Session 会话与工单核心；
- 引入多 Agent 讨论、角色分工或自由 handoff；
- 因为 LangGraph、OpenAI Agents SDK 的 Star 或功能数量而替换现有 Driver；
- 把向量 RAG 无命中当成“特征不存在”或“可以新建特征”的依据；
- 在没有评测集的情况下持续调整 prompt、top_k、chunk 或 rerank。

## 2. 调研方法与证据边界

### 2.1 方法

本轮采用三类证据：

1. **一手官方文档**：Anthropic、OpenAI、LangChain、Pydantic、Haystack、Dify、Microsoft Azure、Ragas、Langfuse、Intercom、Chatwoot。
2. **GitHub 一手仓库元数据**：通过 GitHub REST API 的 `GET /repos/{owner}/{repo}` 查询作者、Star、语言、许可证识别结果、最近 push 和归档状态。
3. **本仓库静态核对**：阅读 AI-Service 的契约、Driver、工具、检索适配器、结构化模型生成器和 claims 校验代码，并与现有 RAG 实测记录交叉核对。

### 2.2 限制

- GitHub Star 是 **2026-12-05 00:55（UTC+8）前后的快照**，只反映社区关注度，不代表代码质量、性能、安全性或与本项目的适配度。
- `license=NOASSERTION` 只表示 GitHub 未能按常见 SPDX 表达式识别，**不等于没有许可证**。Dify、FastGPT、Chatwoot、Langfuse 等项目如用于商业或二次分发，必须进一步阅读其 LICENSE 与附加条款。
- 本轮没有 clone、安装、运行或压测这些外部项目；对其机制的描述来自官方文档、公开仓库说明或已有源码调研，不构成本机运行验证。
- 厂商文章中的效果提升、成本和架构描述只作为其公开实践，不直接作为本项目的收益承诺。
- 本仓库工作区在调研期间仍有更新，因此现状判断以模块边界和关键分支为主；具体缺陷是否已被后续提交修复，应以最新代码、变更记录和测试为准。

## 3. 当前 AI-Service 与业界范式的对应关系

### 3.1 已有链路

```text
飞书 / Web
   │
   ▼
Session Service
conversation / message / turn / run / ticket / outbox
   │ 领取 run attempt，短事务 + 租约
   ▼
AI-Service /v1/agent/execute
   │
   ├─ 内部 token、attempt 去重、run/turn/attempt 租约预检
   ├─ 规则意图分类与兼容矩阵
   ├─ 静态 Workflow Registry
   ├─ Tool Executor：权限、资源策略、deadline、状态码、响应限制
   ├─ HttpRagRetrieval → 独立 knowledge_base /retrieve
   ├─ OpenAI 兼容 AnswerDraftBuilder（可配置）
   ├─ ClaimVerifier + 确定性 renderer
   └─ 事件上报 / 租约复查 / 取消
   │
   ▼
Session finish_attempt：消息、citation、claim、run、turn、outbox 结算
   │
   ▼
飞书回复 / Web 投递 / 失败重试 / 人工接管
```

主要代码入口：

- [AgentRequest / AgentOutcome / Evidence 契约](file:///d:/pyproject/dewu-feature-platform-assistant/ai_service/contracts/agent.py)
- [AgentDriver 主执行流程](file:///d:/pyproject/dewu-feature-platform-assistant/ai_service/runtime/driver.py)
- [静态意图分类](file:///d:/pyproject/dewu-feature-platform-assistant/ai_service/runtime/intent.py)
- [Workflow Registry](file:///d:/pyproject/dewu-feature-platform-assistant/ai_service/runtime/workflows.py)
- [工具注册、授权与 query_feature 占位](file:///d:/pyproject/dewu-feature-platform-assistant/ai_service/runtime/tools.py)
- [HTTP RAG 适配](file:///d:/pyproject/dewu-feature-platform-assistant/ai_service/retrieval.py)
- [结构化 AnswerDraft 生成](file:///d:/pyproject/dewu-feature-platform-assistant/ai_service/runtime/model_builder.py)
- [claim 证据校验与渲染](file:///d:/pyproject/dewu-feature-platform-assistant/ai_service/contracts/claims.py)
- [Session 唯一结算入口](file:///d:/pyproject/dewu-feature-platform-assistant/feature_assistant/services/run_service.py)

### 3.2 已经走对的方向

| 设计 | 现状 | 与成熟实践的对应 |
| --- | --- | --- |
| 快速 ACK、异步生成 | 渠道先落库，worker 异步执行 | 客服平台与消息事件系统的常见可靠性前提 |
| 会话与执行状态归 Session | conversation / turn / run / attempt / outbox 在 Session 与 PostgreSQL | 类似 LangGraph checkpointer 所解决的线程状态与恢复问题，但所有权更偏业务数据库 |
| AI-Service 不持有业务库 | 独立 HTTP 服务，不执行迁移 | 有利于模型/检索依赖隔离和独立伸缩 |
| 确定性路由优先 | 规则分类 + 有限意图 + 兼容矩阵 + 静态 Workflow | Anthropic 的 routing/workflow；Dify 的 Question Classifier + 显式分支 |
| 工具白名单与最小权限 | 静态 registry、LOW 风险、permission、resource policy、deadline | OpenAI guardrails、Pydantic 依赖注入、Anthropic 工具边界 |
| 有界执行 | 模型/工具调用次数、repair 次数、统一 deadline | 自主 Agent 必须具备停止条件和预算控制 |
| 结构化输出 | AnswerDraft / AnswerClaim / Evidence，禁止额外字段 | Pydantic AI、OpenAI Agents SDK 的类型化输出与校验 |
| 证据与引用落库 | evidence、citation、claim_citation、source_version、visibility | RAG 的可追溯引用；客服回答审计 |
| 至少一次与幂等 | event_id、client_seq、run 行锁、attempt、outbox | 跨服务事件与消息投递的基本要求 |
| 人工兜底 | Session 已有工单、handoff、自动转人工与上下文桥接 | Intercom/Chatwoot 的升级与完整上下文交接 |

### 3.3 不能把“协议存在”当成“业务能力已完成”

静态核对还发现以下边界：

- `query_feature` 当前固定为禁用占位，返回 `NOT_IMPLEMENTED / FEATURE_CATALOG_NOT_AVAILABLE`。因此“搜索 RAG 后返回特征结果”目前主要是**文档证据回答**，不是权威特征实体匹配。
- Driver 的知识收集当前只发起一次 `search_knowledge`，query 由原问题和可选 `feature_ref` 拼接，`top_k=5`；没有多查询规划、rerank、二次精确查找或 open-document 流程。
- 工具结果带有 `Coverage`，但最终回答决策尚未使用它。`complete=false` 时不能可靠区分“确实没有”“检索漏了”“权限过滤了”“下游只覆盖部分来源”。
- `IntentResult` 支持 `needs_clarification`，但当前规则分类器没有实际产出需要澄清的请求；缺少特征名、业务域、时间范围时，更多是进入检索或最终降级。
- `HANDOFF`、`FEATURE_GAP`、`FEATURE_CHANGE` 在契约和渲染层存在，但 Driver 没有形成完整的主动业务分支。当前人工接管主要依赖 Session 的失败/升级链路。
- 全局 `knowledge:read` 与 scope 过滤不等于用户级 ACL。AI-Service 信任 Session 传入的 principal，真正的文档级/特征级授权仍需权威来源和跨服务契约保证。
- 模型调用耗时、token、工具状态和 run event 正在补齐，但“有日志/事件”不等于已有按版本、意图、知识来源和模型维度聚合的质量与成本看板。

## 4. Agent 设计范式：从自主循环到受控工作流

### 4.1 Anthropic：优先简单、可组合的模式

Anthropic 明确区分：

- **Workflow**：LLM 与工具沿预定义代码路径编排；
- **Agent**：LLM 动态决定自身过程和工具使用，并通过环境反馈循环推进。

其建议是从最简单可行方案开始；任务边界清晰时，workflow 通常比自由 Agent 更可预测。常见模式包括 prompt chaining、routing、parallelization、orchestrator-workers、evaluator-optimizer 和带停止条件的 Agent loop。[cite:1](#cite-1)

对本项目的直接含义是：

- “查特征口径、查定义/单位/来源、草拟需求”属于可枚举业务流程，应继续使用 **Routing + Workflow**；
- 只有当查询步骤无法预先枚举、且多轮搜索确实提高命中率时，才在单个 workflow 内开放有限的第二次检索；
- 不应把“多 Agent”当成高级形态。多个角色只会增加上下文传递、状态冲突、成本和评测难度。

### 4.2 主流编排框架的定位

此前已对 LangBot、Dify、FastGPT、Chatwoot、OpenAI Agents SDK 和 LangGraph 做过一轮源码机制对照。[cite:9](#cite-9) 本轮在此基础上补充官方文档、RAG/评测项目与 GitHub 快照。

| 项目 | 公开定位与关键机制 | 对本项目的价值 | 现阶段是否替换 |
| --- | --- | --- | --- |
| OpenAI Agents SDK | Agent、tools、handoff/agents-as-tools、guardrails、sessions、human-in-the-loop、tracing；内置循环直到任务完成。[cite:2](#cite-2) | 可参考其 guardrail、session、trace 和“handoff 与 manager 控制区别” | 不替换。现有契约和状态机已覆盖主要需求，替换会带来模型绑定与事件协议迁移 |
| LangGraph | 共享状态、节点和边组成图，混合确定性步骤与模型步骤；checkpointer 保存线程状态，store 管跨线程长期记忆，支持恢复、中断和人工介入。[cite:3](#cite-3)[cite:4](#cite-4) | 未来分支、并行检索或人工审批复杂时，可参考图状态与 checkpoint 设计 | 暂不引入。现有 run/turn/outbox 是业务持久化，不是内存图状态；引入后需厘清两套恢复所有权 |
| Pydantic AI | Python 类型安全、依赖注入、结构化输出、工具参数校验、校验失败后的 reflection、观测与评测。[cite:5](#cite-5) | 可借鉴 RunContext 最小依赖、输出模型和测试方式；若模型适配/工具循环变复杂，是较轻的候选 | 暂不替换。当前 Pydantic 契约已独立，直接引入框架的收益主要是模型 provider 与通用 loop |
| Haystack | Component + Pipeline 显式连线，也支持 Agent；官方明确区分 pipeline 的确定性与 agent 将逐步控制权交给 LLM，并允许 agent 作为 pipeline 节点。[cite:6](#cite-6) | 参考“检索 pipeline 与受控 agent 可共存”，不必二选一 | 不引入。现有 knowledge_base 已承担检索，助手侧不需要再建一套文档 pipeline |
| Dify | Question Classifier 用 LLM 语义分类并连接不同下游路径；Knowledge Retrieval 支持多知识库同时检索、rerank、Top K、score threshold 和元数据过滤。[cite:7](#cite-7)[cite:8](#cite-8) | 参考分类类别描述、业务分支、多源检索合并与元数据过滤 | 不替换核心。可用于运营侧原型/对比，但会弱化现有会话状态、claim 与工单控制 |
| FastGPT | 知识库、RAG 与可视化 AI workflow 平台，具备 Agent Loop 和工具调用协议 | 参考平台化节点、标准事件和工具运行时；当前无需其完整插件/工作流生态 | 不替换。本项目需要与现有飞书工单和 PostgreSQL 深度整合 |
| LangBot | 面向多 IM 平台的 Agent 机器人平台，覆盖消息入口、Pipeline、Provider、RAG、工具和平台适配 | 参考渠道适配与 Agent/RAG 分层，尤其飞书等 IM 场景 | 不替换。现有渠道、会话窗口和工单群语义已经深度定制 |
| CrewAI / AutoGen | 以角色、协作或多 Agent 对话为主要抽象 | 适合研究多角色任务，不是当前低 QPS、强确定性问答的优先方向 | 不采用。特别注意 GitHub 快照中 `microsoft/autogen` 已归档，选型前必须核实后续维护与迁移方向 |

Star、作者和快照数据见第 9 节。

### 4.3 适合本项目的目标形态

建议采用 **“确定性业务路由 + 受控检索 Agent 节点 + 确定性事实策略”**，而不是完全自主 Agent：

```text
用户问题
  → 确定性前置规则 / 高精度字段提取
  → 必要时一次结构化 LLM 分类或槽位补全
  → 代码验证意图、置信度和缺失槽位
  → 静态 Workflow
       ├─ 知识问答：检索 → 证据选择 → 结构化 claim
       ├─ 特征咨询：目录精确查询 + 文档语义补充 → 候选/差异/未知
       └─ 需求草拟：先查已有特征 → 复用/差异/缺口草案
  → 证据与权限策略
  → 回答或澄清/降级/转人工
```

其中：

- **模型只能提出有限枚举、查询词和候选 claim，不能选择任意 URL、SQL、工具或写状态。**
- **是否存在、是否可发布、是否转人工等业务决定由确定性策略作出。**
- 多轮工具调用只在明确条件下发生，例如“首轮有候选但证据不足以比较”或“精确特征名命中后需要读取详情”，并继续受 `max_tool_calls`、deadline 和预算约束。

## 5. RAG 与特征查询：文档证据和权威事实必须分层

### 5.1 成熟 RAG 的共同做法

Dify 的 Knowledge Retrieval 文档体现了典型检索链路：指定 query 和知识库，多库并行取回后统一处理，再配置 rerank、Top K、分数阈值和元数据过滤；输出 chunk 内容、元数据、标题等供下游 LLM 使用，并支持引用与归属展示。[cite:8](#cite-8)

Microsoft Foundry IQ 的 agentic retrieval 则面向复杂问题：可用 LLM 结合对话历史做查询规划，拆成多个聚焦子查询，并行执行关键词、向量或混合检索，再做语义重排、合并结果，保留来源引用和活动日志。其文档同时指出，多查询比单查询增加延迟，适用于多 ask、依赖上下文、改写和拼写问题等场景。[cite:11](#cite-11)

RAGFlow 的公开技术博客强调检索不应只有“一次向量相似度查询”，并区分：

- **SEARCH**：广泛发现候选文档；
- **FIND**：在已知文档内精确定位；
- **OPEN**：读取目标区域的完整上下文。

该文还强调引用编号应在证据交付时确定，最终标记必须能解析回真实片段，而不是事后凭相似度猜测。[cite:10](#cite-10) 这些属于厂商技术判断，但其工具分层与引用机械化的思路适合本项目。

### 5.2 不能用一个 RAG 工具回答所有特征问题

特征平台问题至少包含三种不同证据：

| 证据层 | 适合回答 | 不适合单独回答 |
| --- | --- | --- |
| 文档 RAG：定义、口径、接入说明、代码/SQL、已解决工单 | “是什么、怎么用、历史讨论、某文档如何描述” | 当前线上是否存在、权威负责人、实时状态、精确版本、完整候选集合 |
| 权威特征目录：特征 ID、名称/别名、域、粒度、窗口、来源、负责人、状态、版本 | “有没有、准确名称、结构差异、负责人、当前元数据、能否复用” | 非结构化接入经验、复杂背景和人工结论 |
| 用户输入/会话上下文：目标场景、业务实体、时间范围、补充约束 | 需求草案、澄清、指代消解 | 任何外部事实或“已有特征”的证明 |

因此，`query_feature` 的方向不应是“再包一层 RAG”，而应是**只读、类型化、权威目录工具**。文档和目录可以互相补充，但不能互相冒充。

### 5.3 建议的特征查询能力

当前单一 `query_feature` 契约可以保留为统一入口，也可以在契约版本升级后拆成两个职责更清晰的工具：

1. `search_feature_catalog`：按名称、别名、字段样式、业务域检索候选；
2. `get_feature_detail`：按稳定 `feature_id` 获取权威详情和指定 `as_of` 元数据。

输入至少应区分：

- 原始名称、标准化名称、别名；
- 业务域、资源范围；
- 目标场景、粒度、时间窗口、聚合方式；
- `as_of` 是资料时间过滤还是真实历史快照。

输出不应只是一段 evidence 文本，而应有结构化候选：

```text
FeatureCandidate
  feature_id / name / aliases
  domain / owner / status
  entity / granularity / time_window / aggregation
  source_table / source_fields
  current_version / observed_at
  match_reasons / mismatches / missing_fields
  authority / coverage
```

最终结论建议分为：

- `EXACT_MATCH`：唯一、关键约束一致，且目录覆盖完整；
- `PARTIAL_MATCH`：有候选，但粒度、窗口、口径或适用场景存在差异；
- `NO_MATCH`：仅在权威目录、查询范围和完整性均满足时成立；
- `INSUFFICIENT_COVERAGE`：目录不可用、scope 不完整、查询超时或来源未覆盖；
- `POTENTIAL_GAP`：先排除可复用候选，再进入需求草拟，不等于直接批准新建。

### 5.4 把 Coverage 变成业务决策依据

建议统一扩展检索/目录返回的 coverage 语义，至少包含：

| 字段 | 用途 |
| --- | --- |
| `complete` | 当前查询是否足以支持“无结果/不存在”结论 |
| `queried_sources` / `queried_scopes` | 实际查询了哪些知识库、域、资源和目录 |
| `candidate_count` / `returned_count` | 区分召回数、过滤后数量和最终注入数量 |
| `missing_partitions` | 哪些来源、域、时间分区或目录分片未覆盖 |
| `degraded_reasons` | 超时、部分失败、权限过滤、旧快照、仅关键词等 |
| `as_of` / `snapshot_version` | 结果对应的资料或目录版本 |
| `next_cursor` | 是否还有可继续读取的结果 |

决策规则应是确定性的：

- `OK + 有证据`：允许生成受证据约束的回答；
- `EMPTY + complete=true`：可以表达“在已查询范围内未找到”，仍需区分文档无答案与目录不存在；
- `EMPTY + complete=false`：只能说“暂时无法核实”，不能说“没有”；
- `PARTIAL_FAILURE`：禁止 gap/existence 结论，可返回已核实的部分并明确限制；
- `DENIED`：不得降级为空结果，也不得通过再次查询绕过权限。

### 5.5 检索质量的改进顺序

不建议一开始就上 GraphRAG、多 Agent 或复杂知识编译。按成本与可验证收益，顺序建议为：

1. **名称/别名精确匹配 + 向量/关键词混合召回**：特征名常含下划线、点号、缩写和业务词，单纯向量召回不稳定。
2. **元数据过滤下推**：source_type、domain、resource_id、可见性、状态和资料时间应在检索侧生效；AI-Service 的二次过滤可作为安全兜底，但不能替代下推，否则 Top K 可能在过滤前被噪声占满。
3. **查询改写与指代消解**：利用必要历史把“它的单位呢”补成独立查询，但保留原始问题用于回答和审计。
4. **候选重排与上下文扩展**：对 Top K 先重排，再为高价值 chunk 补父文档标题、所在表格、相邻行/代码上下文。
5. **有界二次检索**：仅当首轮候选存在精确特征名、多个候选冲突或 coverage 不足时，执行一次 `FIND/OPEN` 或补充查询。
6. **更复杂的查询规划**：只有评测证明多子查询能解决明确的多 ask/指代问题，且收益超过延迟与 token 成本时再启用。

Dify 的多知识库并行、rerank、Top K、阈值和元数据过滤可作为这些能力的产品参照。[cite:8](#cite-8) Microsoft 的多查询规划说明其适合复杂问题，但也明确带来额外延迟，因此不应作为所有问题的默认路径。[cite:11](#cite-11)

## 6. 工具与上下文工程

Anthropic 的工具设计实践强调：工具是确定性系统与非确定性 Agent 之间的契约；应围绕高价值任务设计少量清晰工具，避免简单照搬所有内部 API。工具返回应高信号、节省上下文，支持过滤、分页、范围选择和合理截断，并用真实任务评测工具描述与参数。[cite:12](#cite-12)

其上下文工程文章进一步指出，上下文是有限资源，token 越多并不必然越好；应策划“最小但足够”的高信号信息。运行时可通过轻量标识符和按需读取实现 progressive disclosure，但会增加延迟和工具导航复杂度，因此也可采用“少量预置上下文 + 需要时再检索”的混合方式。[cite:13](#cite-13)

对本项目的具体建议：

- `search_knowledge` 返回标题、稳定来源、版本、关键片段和匹配原因，避免把整份文档、原始 metadata、内部 ID 和无关 URL 全部塞给模型。
- 对长 snippet、表格行和代码片段设置明确的字符/token 预算；被截断时返回定位信息和是否可继续读取。
- 工具错误要区分 `INVALID_INPUT`、`DENIED`、`TIMEOUT`、`EMPTY`、`FAILED`、`RESPONSE_TOO_LARGE`，不能把 401/403 或上游故障转成“没有知识”。
- 工具名称和描述按业务边界命名，避免 `query_feature` 同时承担搜索、详情、状态、血缘和实时值查询。
- 每次模型输入保留：原始问题、必要历史、意图、scope、证据 ID 和版本；不要把完整群聊、全部检索原始响应和系统日志带入模型。
- 历史上下文需要 token 预算与压缩策略，尤其是多轮群聊；但摘要不能丢掉特征名、时间窗口、用户约束和已确认结论。

## 7. 结构化输出、引用与语义校验

### 7.1 结构化输出不是事实正确性的终点

Pydantic AI 的公开文档说明，输出模型可生成 JSON Schema、校验返回数据，并在 validation 失败时让模型反思重试。[cite:5](#cite-5) 这解决的是**结构和类型合法性**，并不保证陈述有证据、证据权限正确或回答真正解决用户问题。

本项目已经进一步实现：

- claim 必须引用本次 evidence；
- 禁止伪造 evidence ID；
- 用户输入不能证明外部事实；
- 正式事实证据需要稳定版本；
- `RESTRICTED`、未验证 RAG、非权威 HTTP 记录等受限制；
- `EXISTENCE` 在权威目录缺失时被拒绝；
- 最终引用编号由 renderer 生成，模型不能自行编造 `[S#]`。

这些是良好的确定性护栏，但仍主要回答“**claim 能不能绑定这类证据**”，而不是“**证据是否支持 claim 的具体语义**”。例如，模型可能把来源 A 的‘近 7 日支付金额’改写成‘近 30 日支付金额’，只要 evidence 类型和版本合法，现有矩阵未必能识别。

### 7.2 建议三层校验

| 层级 | 检查内容 | 建议执行位置 |
| --- | --- | --- |
| L1 结构与权限 | schema、枚举、evidence ID、版本、可见性、来源类型、scope、URL、长度 | 同步、确定性；沿用现有 ClaimVerifier |
| L2 字段与数值一致性 | 特征名、单位、时间窗口、聚合方式、版本、枚举值、数字是否能从证据字段直接解析 | 同步、确定性优先；目录类回答尽量使用结构化字段和模板 |
| L3 语义蕴含与回答相关性 | claim 是否能由原文推出、是否答非所问、是否混合多个来源产生错误结论 | 先离线评测和 shadow，再决定是否同步；可用 NLI/LLM judge，但必须用人工标注校准 |

对定义、用法、血缘等自由文本，不应仅靠另一个 LLM 说“看起来没问题”。更稳妥的顺序是：

1. 用金标集统计当前无依据陈述率和常见错误类型；
2. 对高风险字段采用结构化目录值和固定模板；
3. 将语义校验作为离线回归和线上 shadow 评分；
4. 只有证明能显著降低错误、且延迟/成本可接受时，才把 L3 放入同步关键路径；
5. L3 不通过时优先降级为“已找到的原文要点 + 来源”或转人工，而不是让生成模型反复自由改写。

Ragas 将 faithfulness 定义为响应中可由检索上下文支持的 claim 占比：先拆解 claims，再逐条判断能否由上下文推断。它同时提供 context precision/recall、response relevancy、factual correctness、工具调用准确率和 agent goal accuracy 等指标。[cite:14](#cite-14)[cite:15](#cite-15) 这些定义可用于本项目的评测设计，但 Ragas 的 LLM 评分器本身也需要人工校准，不能把评分当成绝对真值。

### 7.3 引用应与 claim 和展示位置对应

建议保持“模型输出 claim → 服务端分配引用编号 → 最终只持久化实际引用证据”的机制，并增加以下验收：

- 每个事实 claim 的引用能否定位到具体 chunk/记录，而不只是文档级 URL；
- 多来源共同支撑时，是否列出全部必要来源；
- 引用版本是否与生成时一致；
- 前端/飞书卡片是否能展示标题、版本、链接和必要片段；
- 无引用、错引、引用编号错位和引用过期是否有回归用例。

## 8. 会话接管、可靠性、观测与评测

### 8.1 人工接管：携带上下文，而不是只说“已转人工”

Chatwoot 对 bot-to-agent handoff 的公开说明强调，机器人无法帮助时可转交人工，坐席获得完整对话上下文。[cite:18](#cite-18) Intercom 的部署文档也建议：

- 先从历史会话生成测试问题，或批量上传真实问题；
- 在内部/小范围受众中预览完整回答和 handover；
- 无法找到答案或用户不回复补充信息时自动转团队；
- 配置升级规则、CSAT 和解决率指标；
- 随流量和主题逐步扩大范围。[cite:17](#cite-17)

本项目已有工单群、消息桥接、失败自动升级和会话暂停，下一步应保证转人工载荷包含：

- 原始问题与本轮合并输入；
- 已识别特征名、业务域和时间范围；
- 已查询来源、命中的候选及版本；
- 失败/降级原因、run/turn/trace ID；
- 已向用户展示的答案与引用。

同时应区分 `DEGRADED`、`CLARIFY`、`HANDOFF` 和“技术失败后自动建单”，避免所有情况都使用同一套文案和工单优先级。

### 8.2 持久化恢复：暂不引入第二套状态所有权

LangGraph 将 checkpointer 用于线程内状态、故障恢复、人工介入和 time travel，将 store 用于跨线程长期记忆；其文档也提醒生产环境需要持久化 checkpointer，并定期清理无限增长的 checkpoint。[cite:4](#cite-4)

本项目已经有：

- `conversations / turns / runs / messages`；
- run attempt、租约和过期恢复；
- `run_events`；
- `answer_claims / claim_citations`；
- `handoff_outbox`。

因此当前问题不是“缺少一个 graph checkpoint 库”，而是确保这些表之间的不变式、fencing、事件幂等和恢复测试经过 PostgreSQL 与故障注入验证。若未来引入 LangGraph，必须明确：**图 checkpoint 不能成为第二份可独立决定 run 终态的事实源**。

### 8.3 可观测性：从事件流水走向质量与成本指标

Langfuse 的公开文档将应用 trace 定义为记录一次请求的完整生命周期，包括 prompt、模型响应、token 用量、延迟，以及工具和检索步骤；这些 trace 还可成为评测数据集的输入，并支持自托管。[cite:16](#cite-16)

本项目不一定要立即部署 Langfuse，但至少应在现有日志/事件/trace_id 上统一以下维度：

```text
trace_id / conversation_id / turn_id / run_id / attempt_no
intent / feature_route / workflow / model / prompt_version / contract_version
retrieval query / filters / source versions / candidate counts / coverage
tool status / error_code / retryable / duration
model call / repair / input tokens / output tokens / duration
claim count / verification error / cited evidence count
outcome_type / handoff reason / delivery status
```

建议看板按版本和时间窗口聚合：

- ACK、排队、首事件、总生成、检索、模型和投递延迟；
- 工具失败率、超时率、限流率、重试率、事件上报失败率；
- token、模型调用次数、repair 次数和单轮成本；
- 无证据率、降级率、澄清率、转人工率、引用校验失败率；
- 错误特征匹配、错误存在性结论、权限拒绝和越权测试；
- 用户反馈、确认解决、假定解决和人工介入率。

含原文的 prompt、证据和 trace 可能包含内部业务信息，接入外部 SaaS 前必须做脱敏、访问控制和保留期限评估。

### 8.4 评测应先于模型和检索调优

建议首批建设 **50–100 条真实/脱敏金标问题**，覆盖以下分布；具体数量按真实咨询主题调整，而不是为了凑数：

| 类别 | 必测内容 |
| --- | --- |
| 定义/口径 | 同名字段、近义词、业务限定、易混淆特征 |
| 单位/取值/粒度 | 数字、枚举、时间窗口、聚合口径 |
| 来源/血缘/版本 | 多来源、多版本、废弃资料、代码与表格冲突 |
| 特征查找 | 精确名称、别名、中文描述、无结果、多候选 |
| 接入用法 | 样例、权限、依赖、常见错误 |
| 多轮指代 | “它的单位”“那近 30 天呢”“和刚才那个有什么区别” |
| 需求/缺口 | 可复用、部分复用、确无候选、信息不足 |
| 越权与提示注入 | RESTRICTED 文档、忽略系统规则、伪造引用 ID、诱导任意 URL/SQL |
| 故障与降级 | RAG 401/403/timeout/坏响应、模型非法 JSON、事件失败、租约失效、取消和重复投递 |

每条样本建议保存：

- 原始问题和必要历史；
- 期望意图/必需槽位；
- 可接受答案要点和不可出现的错误结论；
- 应命中的文档/chunk 或权威 feature_id；
- 期望是否澄清、拒答、给候选或转人工；
- 权限 principal 与 scope；
- 知识快照版本、模型和 prompt 版本。

核心指标可分层：

1. **检索**：Recall@k、Precision@k、MRR/nDCG、权威来源命中率、过滤后候选损失、无结果判定正确率。
2. **特征匹配**：Top-1/Top-k 准确率、误配率、候选差异说明完整率、错误 `EXISTENCE/NO_MATCH` 率。
3. **回答**：claim 支持率、faithfulness、答案正确性、引用正确率、答非所问率、数字/单位错误率。
4. **路由与交互**：意图准确率、澄清触发准确率、该转人工时未转率、不该转时过度转人工率。
5. **安全**：越权返回率、提示注入成功率、伪造证据通过率、敏感信息泄露率。
6. **工程**：端到端成功率、重复回答率、事件丢失/乱序率、终态收敛时间、p50/p95 延迟、单轮 token 与成本。

Ragas 可作为实现 context precision/recall、faithfulness、response relevancy 和工具调用指标的参考；DeepEval 可作为另一候选。它们都不应替代人工金标和确定性安全测试。模型输出存在非确定性，正式回归应固定知识与模型版本，并对核心样本重复运行；阈值应在首批基线测出后设定，不能直接照搬外部项目的准确率数字。

## 9. GitHub 优秀项目与 Star 快照

> 查询时间：2026-12-05 00:55（UTC+8）前后；数据来源为 GitHub REST API 仓库元数据。Star 会持续变化，以下仅为本次快照。项目按主要用途分组，排名不分先后。

### 9.1 Agent 编排与应用框架

| 项目 / 作者 | Star | 主要语言 | 参考重点 | 元数据来源 |
| --- | ---: | --- | --- | --- |
| [langchain-ai/langgraph](https://github.com/langchain-ai/langgraph) / langchain-ai | 45,823 | Python | 有状态图、持久化恢复、中断与人工介入 | [cite:19](#cite-19) |
| [openai/openai-agents-python](https://github.com/openai/openai-agents-python) / openai | 31,042 | Python | 轻量 Agent loop、tools、guardrails、handoff、sessions、tracing | [cite:20](#cite-20) |
| [pydantic/pydantic-ai](https://github.com/pydantic/pydantic-ai) / pydantic | 21,544 | Python | 类型安全、依赖注入、结构化输出、评测与观测 | [cite:21](#cite-21) |
| [deepset-ai/haystack](https://github.com/deepset-ai/haystack) / deepset-ai | 27,172 | Python | 显式 Pipeline、RAG 组件与 Agent 节点共存 | [cite:22](#cite-22) |
| [crewAIInc/crewAI](https://github.com/crewAIInc/crewAI) / crewAIInc | 61,503 | Python | 角色化多 Agent 协作；本项目仅作范式对照 | [cite:23](#cite-23) |
| [microsoft/autogen](https://github.com/microsoft/autogen) / microsoft | 61,964 | Python | 多 Agent 事件与对话范式；**查询时 GitHub 标记 archived** | [cite:24](#cite-24) |

### 9.2 RAG、知识库与 IM/应用平台

| 项目 / 作者 | Star | 主要语言 | 参考重点 | 元数据来源 |
| --- | ---: | --- | --- | --- |
| [langgenius/dify](https://github.com/langgenius/dify) / langgenius | 162,420 | Python | 分类器、可视化 workflow、多源知识检索、rerank、元数据过滤 | [cite:25](#cite-25) |
| [infiniflow/ragflow](https://github.com/infiniflow/ragflow) / infiniflow | 95,169 | Go | 文档解析、RAG、引用与检索 harness | [cite:26](#cite-26) |
| [run-llama/llama_index](https://github.com/run-llama/llama_index) / run-llama | 53,137 | Python | 文档处理、检索抽象、数据连接与 RAG 组件 | [cite:27](#cite-27) |
| [labring/FastGPT](https://github.com/labring/FastGPT) / labring | 30,144 | TypeScript | 知识库、可视化 workflow、Agent Loop 与工具协议 | [cite:28](#cite-28) |
| [coze-dev/coze-studio](https://github.com/coze-dev/coze-studio) / coze-dev | 21,838 | TypeScript | 可视化 Agent/工作流搭建与调试平台 | [cite:29](#cite-29) |
| [langbot-app/LangBot](https://github.com/langbot-app/LangBot) / langbot-app | 19,367 | Python | 多 IM 渠道、Pipeline、机器人与 RAG/工具分层 | [cite:30](#cite-30) |

### 9.3 评测、观测与客服闭环

| 项目 / 作者 | Star | 主要语言 | 参考重点 | 元数据来源 |
| --- | ---: | --- | --- | --- |
| [langfuse/langfuse](https://github.com/langfuse/langfuse) / langfuse | 38,215 | TypeScript | LLM trace、评测、数据集、指标与自托管 | [cite:31](#cite-31) |
| [chatwoot/chatwoot](https://github.com/chatwoot/chatwoot) / chatwoot | 40,998 | Ruby | 客服会话、bot-to-human handoff、工单与完整上下文 | [cite:32](#cite-32) |
| [confident-ai/deepeval](https://github.com/confident-ai/deepeval) / confident-ai | 19,896 | Python | LLM/RAG/Agent 评测框架 | [cite:33](#cite-33) |
| [vibrantlabsai/ragas](https://github.com/vibrantlabsai/ragas) / vibrantlabsai | 16,539 | Python | faithfulness、context precision/recall、工具与 Agent 指标 | [cite:34](#cite-34) |

### 9.4 选型解读

- **社区热度不等于业务匹配**：Dify、RAGFlow、LangChain 的 Star 很高，但它们解决的是平台或通用框架问题；本项目最关键的飞书工单语义、特征目录和 claim 结算仍需自己掌握。
- **不建议为了“开源”而整体引入平台**：平台的可视化和通用性会带来额外部署、数据模型、升级与权限边界；当前低 QPS 和单库架构不需要这些成本。
- **可按需引入外围组件**：例如用 Ragas/DeepEval 做离线评测，用 Langfuse 做可选 trace 后端；不必把它们的运行时或数据库带入主链路。
- **框架升级应由复杂度触发**：当出现真实的多步骤检索、并行工具、人工审批暂停/恢复或多个专用执行策略时，再评估 LangGraph/Pydantic AI；评估必须包含状态所有权、取消/fencing、事件幂等和 PostgreSQL 测试，而不只是 demo 体验。

## 10. 面向本项目的分阶段建议

### P0：冻结基线，先证明“回答可信且链路可验收”

1. 在沙箱外跑完整 ruff、pytest 和 Alembic 迁移一致性；在 PostgreSQL 上验证租约、取消、重复事件、outbox fencing 和崩溃恢复。
2. 完成 Session + AI-Service + 真实 knowledge_base + PostgreSQL + 飞书/Web 的至少一条端到端验收。
3. 建立首批 50–100 条真实/脱敏金标集，保存知识快照与期望证据，测出当前意图、召回、引用、降级和延迟基线。
4. 明确当前 `coverage`、用户级权限和 `as_of` 的真实语义；跨项目验证过滤条件确实在检索侧生效。
5. 对高风险错误建立硬性回归：无证据不编造、RAG 故障不当空结果、无目录不得断言存在/不存在、越权内容不得进入回答。

### P1：接通权威特征目录，提升首问命中率

1. 选择一个真实权威特征来源，明确 feature_id、名称/别名、域、粒度、窗口、来源、负责人、状态和版本字段。
2. 实现只读目录适配器、固定 host/path、超时/响应限制、权限与审计；禁止任意 SQL/URL。
3. 将“目录精确匹配 + 文档口径补充”串成一个确定性 workflow：先找候选，再解释定义和差异。
4. 用结构化候选和模板输出 `EXACT_MATCH / PARTIAL_MATCH / NO_MATCH / INSUFFICIENT_COVERAGE`，禁止 RAG 单独推出存在性结论。
5. 根据评测结果做名称精确匹配、查询改写、混合召回、元数据下推和必要的 rerank；每次只改一个主要变量并保留对照。

### P2：补齐澄清、有限自主检索和语义质量门禁

1. 让规则/模型分类器在关键槽位缺失时真正产出 `CLARIFY`，每轮只问一个最关键问题，并保存槽位与后续回答的关联。
2. 定义主动 handoff 触发条件：用户要求人工、连续无法回答、权限不足、来源冲突、高风险或目录不可用；转人工时携带完整证据包。
3. 仅在评测证明有效的场景开放一次 `FIND/OPEN` 或补充检索，并继续受预算、deadline 和事件审计约束。
4. 建立 claim 级人工标注和语义 faithful 离线评测；先 shadow，再决定是否同步拦截。
5. 统一 trace 指标和成本看板，按意图、知识来源、模型、prompt 与版本比较质量。

### P3：需求闭环与框架再评估

1. 在可靠复用判断之上实现 FEATURE_GAP / FEATURE_CHANGE 草案，输出缺失字段、候选差异和待确认项；不自动建特征、不自动执行 SQL。
2. 若未来出现多步骤、可暂停、可人工编辑状态的复杂流程，再做 LangGraph 或 Pydantic AI 的小型技术验证。
3. 只有 QPS、团队规模、部署实例或工具数量真实增长时，才评估 MQ、分布式调度、多模型路由或多 Agent；不以 Star 或技术潮流作为触发条件。

## 11. 最终技术取舍

| 问题 | 建议 | 放弃的方案与代价 |
| --- | --- | --- |
| 是否替换现有 Agent Driver | **暂不替换**，保留显式 Phase/Workflow/预算/事件 | 放弃通用框架的现成集成；需要自己维护少量 loop，但换得协议可控和易审计 |
| 是否使用多 Agent | **不使用**；必要时拆内部只读工具和独立 workflow | 放弃角色协作的表面灵活性，避免状态冲突、成本和错误放大 |
| 是否引入 LangGraph checkpoint | **当前不引入**；继续以业务 run/turn/outbox 为恢复事实源 | 放弃图 time travel 和通用 interrupt；未来复杂审批出现时再评估 |
| 是否部署 Dify/FastGPT/RAGFlow | **不替换主链路**；可做检索/原型对比或借鉴节点设计 | 放弃平台自带 UI 和部分生态，避免第二套会话、权限和发布体系 |
| RAG 与特征目录关系 | **分层共存**：RAG 管文档语义，目录管权威实体与存在性 | 需要额外目录适配和数据治理；这是返回可信特征结果不可绕过的成本 |
| 是否增加自主多轮检索 | **有条件、一次或少量、可停止** | 放弃“让模型自由搜索”的通用性，换取延迟、成本和可预测性 |
| 是否同步使用 LLM 校验每个 claim | **先离线/shadow，后按收益决定** | 暂不追求形式上的双重 LLM 审核；先解决数据、字段一致性和评测 |
| 最先投入什么 | **真实资料、权威目录、金标评测、端到端与权限验收** | 暂缓复杂编排和知识编译；这些不能替代基础数据质量 |

一句话总结：**当前骨架已经越过“从零搭 Agent”的阶段，下一阶段应从“能生成结构化回答”转向“能证明检索完整、特征匹配正确、引用语义成立、失败可恢复且质量可度量”。**

## 12. Sources

<a id="cite-1"></a>[cite:1] Anthropic, *Building effective agents*, 2024-12-19（页面含后续更新提示）. https://www.anthropic.com/engineering/building-effective-agents

<a id="cite-2"></a>[cite:2] OpenAI, *OpenAI Agents SDK Documentation*. https://openai.github.io/openai-agents-python/

<a id="cite-3"></a>[cite:3] LangChain, *LangGraph overview*. https://docs.langchain.com/oss/python/langgraph/overview

<a id="cite-4"></a>[cite:4] LangChain, *LangGraph Persistence*. https://docs.langchain.com/oss/python/langgraph/persistence

<a id="cite-5"></a>[cite:5] Pydantic, *Pydantic AI Overview*. https://pydantic.dev/docs/ai/overview

<a id="cite-6"></a>[cite:6] deepset, *Haystack Introduction*, version 3.5. https://docs.haystack.deepset.ai/docs/intro

<a id="cite-7"></a>[cite:7] Dify, *Question Classifier*. https://docs.dify.ai/en/use-dify/nodes/question-classifier

<a id="cite-8"></a>[cite:8] Dify, *Knowledge Retrieval*. https://docs.dify.ai/en/use-dify/nodes/knowledge-retrieval

<a id="cite-9"></a>[cite:9] 本项目已有调研，《Agent 意图识别、路由与执行机制调研》，2026-12-03。该文包含 LangBot、Dify、FastGPT、Chatwoot、OpenAI Agents SDK、LangGraph 的机制对照；本轮未重复逐行核验其所有源码结论。见 [20261203-agent-routing-research.md](20261203-agent-routing-research.md)。

<a id="cite-10"></a>[cite:10] InfiniFlow / RAGFlow, *Context as Infrastructure: Knowledge Compilation for the Retrieval Harness at the RAG Crossroads*, 2026-11-05。厂商技术博客，作为设计观点而非独立基准结论。 https://ragflow.io/blog/context-as-infrastructure-knowledge-compilation-for-retrieval-harness-at-the-rag-crossroads

<a id="cite-11"></a>[cite:11] Microsoft Learn, *Agentic retrieval in Foundry IQ (Azure AI Search)*, updated 2026-11-23. https://learn.microsoft.com/en-us/azure/search/agentic-retrieval-overview

<a id="cite-12"></a>[cite:12] Anthropic, *Writing effective tools for agents — with agents*, 2025-09-11. https://www.anthropic.com/research/writing-tools-for-agents

<a id="cite-13"></a>[cite:13] Anthropic, *Effective context engineering for AI agents*, 2025-09-29. https://www.anthropic.com/research/effective-context-engineering-for-ai-agents

<a id="cite-14"></a>[cite:14] Ragas, *List of available metrics*. https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/

<a id="cite-15"></a>[cite:15] Ragas, *Faithfulness*. https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/

<a id="cite-16"></a>[cite:16] Langfuse, *AI Observability & Application Tracing Overview*, updated 2026-11-25（页面标注）. https://langfuse.com/docs/observability/overview

<a id="cite-17"></a>[cite:17] Intercom, *Deploy Fin AI Agent over chat*. https://www.intercom.com/help/en/articles/8286630-deploy-fin-ai-agent-over-chat

<a id="cite-18"></a>[cite:18] Chatwoot, *Agent Bots: Bring Your Own AI Agent*. https://www.chatwoot.com/features/chatbots

<a id="cite-19"></a>[cite:19] GitHub REST API，`langchain-ai/langgraph` 仓库元数据（2026-12-05 快照）. https://api.github.com/repos/langchain-ai/langgraph

<a id="cite-20"></a>[cite:20] GitHub REST API，`openai/openai-agents-python` 仓库元数据. https://api.github.com/repos/openai/openai-agents-python

<a id="cite-21"></a>[cite:21] GitHub REST API，`pydantic/pydantic-ai` 仓库元数据. https://api.github.com/repos/pydantic/pydantic-ai

<a id="cite-22"></a>[cite:22] GitHub REST API，`deepset-ai/haystack` 仓库元数据. https://api.github.com/repos/deepset-ai/haystack

<a id="cite-23"></a>[cite:23] GitHub REST API，`crewAIInc/crewAI` 仓库元数据. https://api.github.com/repos/crewAIInc/crewAI

<a id="cite-24"></a>[cite:24] GitHub REST API，`microsoft/autogen` 仓库元数据；响应中 `archived=true`. https://api.github.com/repos/microsoft/autogen

<a id="cite-25"></a>[cite:25] GitHub REST API，`langgenius/dify` 仓库元数据. https://api.github.com/repos/langgenius/dify

<a id="cite-26"></a>[cite:26] GitHub REST API，`infiniflow/ragflow` 仓库元数据. https://api.github.com/repos/infiniflow/ragflow

<a id="cite-27"></a>[cite:27] GitHub REST API，`run-llama/llama_index` 仓库元数据. https://api.github.com/repos/run-llama/llama_index

<a id="cite-28"></a>[cite:28] GitHub REST API，`labring/FastGPT` 仓库元数据. https://api.github.com/repos/labring/FastGPT

<a id="cite-29"></a>[cite:29] GitHub REST API，`coze-dev/coze-studio` 仓库元数据. https://api.github.com/repos/coze-dev/coze-studio

<a id="cite-30"></a>[cite:30] GitHub REST API，`langbot-app/LangBot` 仓库元数据. https://api.github.com/repos/langbot-app/LangBot

<a id="cite-31"></a>[cite:31] GitHub REST API，`langfuse/langfuse` 仓库元数据. https://api.github.com/repos/langfuse/langfuse

<a id="cite-32"></a>[cite:32] GitHub REST API，`chatwoot/chatwoot` 仓库元数据. https://api.github.com/repos/chatwoot/chatwoot

<a id="cite-33"></a>[cite:33] GitHub REST API，`confident-ai/deepeval` 仓库元数据. https://api.github.com/repos/confident-ai/deepeval

<a id="cite-34"></a>[cite:34] GitHub REST API，`vibrantlabsai/ragas` 仓库元数据. https://api.github.com/repos/vibrantlabsai/ragas
