# 单 Agent 与 LLM 路由选型：AI-Service 缺陷、瓶颈和替换方案

> 日期：2026-12-08  
> 性质：代码 review、GitHub/官方文档调研与选型建议；**本轮未修改 AI-Service 运行时代码、依赖或配置**  
> 修正关系：补充并收敛 [20261208-intent-routing-review.md](20261208-intent-routing-review.md) 中“仅在需要时启用语义分类”的保守表述。本文建议**普通自然语言请求默认使用 LLM 理解，并允许一个有界单 Agent 执行工具循环**。[cite:10]  
> 关联：[系统架构与模块手册](../docs/ARCHITECTURE.md)、[AI-Service 当前态](../docs/AI_SERVICE.md)

## 1. 直接回答

**不需要多 Agent，不等于不应使用单 Agent；保留确定性安全策略，也不等于意图识别必须继续以规则为主。**

当前 AI-Service 更像“静态工作流执行器 + 结构化事实抽取器”，不是完整意义上的 Agent：

- 规则决定意图和方面；
- Workflow 预先决定工具；
- Driver 固定执行首轮检索、候选过滤、可选二次检索和一次回答生成；
- LLM 只在证据齐备后生成 `AnswerDraft.claims`；
- 模型不能进行 query 改写、选择继续检索、读取上下文或决定工具参数。

建议演进为：

```text
命令/选择/问候与高危存在性规则快路径
  + 普通问题默认一次 LLM 理解（意图、指代、实体、域外、检索 query）
  + 一个有界单 Agent（最多 2–3 个模型回合、有限只读工具）
  + 确定性 ToolGuard / OutputGuard / ClaimVerifier
  + 现有 AgentOutcome、事件协议和 Session 唯一结算
```

框架首选验证 **Pydantic AI**：与现有 Python、Pydantic v2、OpenAI 兼容模型和结构化输出最贴合，支持工具参数校验、输出校验重试、依赖注入、模型请求/工具调用上限及事件流。[cite:3][cite:4][cite:5]

**但选型有一个硬前提：真实模型网关必须实测支持 OpenAI 风格 tool calling。** 当前手写客户端只发送 `messages/temperature` 和可选 `response_format={"type":"json_object"}`，没有 `tools`、`tool_choice` 或严格 JSON Schema 调用验证。[cite:12] 若网关不支持工具调用，则采用正式的降级架构：

```text
LLM 结构化理解/路由 → 现有静态 Workflow → 现有工具与 claims
```

这不是退化为纯规则，也能解决大部分自然语言和多轮问题；只是暂不开放自主多步检索。

## 2. GitHub 成熟方案快照

> Star 为 2026-12-08 19:53（UTC+8）前后通过 GitHub REST API 获取的快照，只代表社区关注度。`NOASSERTION` 不等于无许可证，商用或二次分发前必须阅读 LICENSE 与附加条款。

| 项目 / 作者 | Star | 语言 / 许可证识别 | 可借鉴能力 | 对本项目的适配判断 |
| --- | ---: | --- | --- | --- |
| [pydantic-ai](https://github.com/pydantic/pydantic-ai) / pydantic | 21,601 | Python / MIT | 类型化依赖、工具与结构化输出、校验重试、UsageLimits、事件流、OpenAI 兼容 base_url | **优先做小型替换验证**；与现有契约栈最接近 |
| [openai-agents-python](https://github.com/openai/openai-agents-python) / openai | 31,093 | Python / MIT | 单 Agent loop、function tools、guardrails、max_turns、handoff、trace；也支持 Chat Completions 模型 | 可作第二候选；Responses-only 特性与 OpenAI 托管能力对本项目无必要 |
| [langchain](https://github.com/langchain-ai/langchain) / langchain-ai | 150,518 | Python / MIT | `create_agent` 工具循环、response_format、中间件、动态工具选择、上下文摘要和人工中断 | 能力完整，但当前仅两个只读工具，依赖与抽象偏重；暂不优先 |
| [langgraph](https://github.com/langchain-ai/langgraph) / langchain-ai | 45,990 | Python / MIT | 显式图状态、checkpoint、恢复、中断和人工审批 | 未来复杂审批/多步骤流程再评估；不能替代 Session 的 run 结算权威 |
| [semantic-router](https://github.com/aurelio-labs/semantic-router) / aurelio-labs | 4,070 | Python / MIT | 向量语义路由、混合关键词、置信度校准、不确定时转慢速决策模型 | 可作为未来低成本分类组件；**只解决路由，不解决 query 改写、工具循环和证据校验** |
| [dify](https://github.com/langgenius/dify) / langgenius | 162,635 | Python / NOASSERTION | Question Classifier、条件分支、知识检索、rerank、元数据过滤、可视化 workflow | 产品原型/运营配置可借鉴；不替换现有会话、工单、claims 与双服务 |
| [LangBot](https://github.com/langbot-app/LangBot) / langbot-app | 19,999 | Python / Apache-2.0 | 多 IM 渠道、Agent/RAG/插件和机器人运行时 | 渠道层可参考；引入完整平台会与现有飞书工单和 Session 重叠 |
| [instructor](https://github.com/567-labs/instructor) / 567-labs | 14,174 | Python / MIT | 基于 Pydantic 的结构化输出、重试和多 provider 适配 | 若只补“LLM 理解/抽取”而不引入 Agent loop，可作为轻量候选；不是完整 Agent 运行时 |

来源见 [cite:13][cite:14][cite:15][cite:16][cite:17][cite:18][cite:19][cite:20]。本轮未 clone、安装或压测这些项目，机制描述来自官方文档和仓库公开 README；Star 不作为性能或生产适用性的证明。

## 3. 当前实现的真实缺陷与瓶颈

### 3.1 复杂度集中在自研 Driver 和规则，但复杂不等于高 QPS 瓶颈

静态行数（2026-12-08）：

| 文件 | 行数 |
| --- | ---: |
| `ai_service/runtime/driver.py` | 1,791 |
| `ai_service/contracts/claims.py` | 1,209 |
| `ai_service/runtime/intent.py` | 812 |
| `ai_service/runtime/tools.py` | 718 |

Driver 同时承担分类后分支、目录、存在性、RAG、候选聚合、状态过滤、澄清、模型修复、事件、预算和最终 outcome。规则与业务特例持续增加后，修改一个意图可能影响多个分支，测试也越来越依赖构造完整请求与证据。

**判断：这是维护和迭代效率瓶颈，不是已被测量的吞吐量瓶颈。** 当前是单实例、会话串行、低 QPS 设计，没有证据表明需要 MQ、多 worker 或多 Agent。

### 3.2 意图层缺少语义泛化与上下文继承

实测当前规则分类器可复现：

- `order_pay_amount_1d 的统计口径是什么？` → `UNSUPPORTED`，被“统计”业务词误伤；
- `今天北京天气怎么样？`、`帮我写一首关于春天的诗。` → 低置信 `KNOWLEDGE_QA`，而不是明确 `OUT_OF_SCOPE/DECLINE`；
- `它来自哪张表？` → 无 `feature_ref`、无历史继承、无必要澄清；
- `怎么注册一个新特征？` → 普通特征咨询，没有 SOP 场景分流。

代码上，Driver 只调用 `classify(request.question)`；`request.history` 被传给回答 DraftBuilder，但没有用于意图分类或检索 query 改写。[cite:11]

**影响：** 这不是简单增加几个正则就能根治的问题。中文口语、省略、多意图和近义词需要语义模型；但高危存在性句式仍需要严格名称与复合句检查。

### 3.3 固定检索规划导致“检索到了候选，却未必找对证据”

首轮 `_gather_knowledge`：

- query = 当前问题 + 可选 `intent.feature_ref`；
- 固定 `top_k=20`；
- filters 来自 scope、feature_ref、as_of 和选择信息；
- 没有查询分解、指代改写、同义词扩展或根据首轮结果决定是否换 query。[cite:11]

唯一候选且非用户选择时，Driver 还可能以 `feature_key/resource_id` 再执行一次精确检索，然后按状态过滤。这个二次调用是条件触发，不是每轮必然发生，但它是额外串行 RAG 往返。

**单 Agent 的主要价值就在这里：** 根据首轮候选和缺口决定是否改写 query、精确查找详情、读取文档上下文或停止，而不是所有问题都走同一条固定路径。

### 3.4 Coverage 没有形成完整的“不知道/不存在”决策

`SearchKnowledgeAdapter` 在 `ToolResult.output` 中固定构造 `Coverage(complete=False)`，上游 coverage 只进入 diagnostics；Driver 对普通无证据主要返回 `NO_EVIDENCE`，尚未根据 `complete/missing_partitions/partial_failure` 细分“未查到”和“无法核实”。[cite:11]

这意味着即使换了更强的 Agent，也不能让它根据“空结果”自由推断不存在。**Coverage 和目录完整性必须继续由确定性策略解释。**

### 3.5 延迟预算与多步模型调用存在冲突

当前默认值：

- AI-Service 总执行预算：20 秒；
- 回答模型最多 2 次、工具最多 4 次、repair 最多 1 次；
- RAG 超时最多 8 秒，模型超时最多 15 秒；
- Session run 租约默认 60 秒，且有效租约至少为 `agent_run_budget_seconds + 30`；
- Session → AI-Service HTTP 超时默认 30 秒。[cite:11][cite:12]

普通路径通常是一次 RAG + 一次回答模型；唯一候选可能多一次 RAG，非法 Draft 可能多一次模型调用。若再增加 LLM 理解、Agent 工具规划和最终生成，**20 秒总预算可能不足以覆盖正常多步路径**。

因此不能只引入 Agent loop 而不调整预算。应先用真实 p50/p95 分解 Intent/LLM、RAG、目录、回答模型、事件 ack，再设置：

```text
单次模型/工具 timeout
  < 整轮 deadline
  < Session HTTP timeout
  < run lease
```

具体数值需由真实网关和知识库实测确定，本文不编造新的 SLA。

### 3.6 外部 HTTP 连接没有跨调用复用

`model_builder.py`、`retrieval.py`、`catalog.py`、`event_sink.py`、`cancellation.py` 在未注入 client 时都会创建新的 `httpx.AsyncClient`，并在调用结束后关闭。[cite:11][cite:12]

**影响：** 每次调用可能重复建立 TCP/TLS 连接，增加延迟和资源开销；但是否成为主要瓶颈需用连接复用前后的 p95 验证。它不属于“必须换框架才能解决”的问题，应先通过 app 级共享 client 修复。

### 3.7 每个事件同步等待 Session durable ack

Driver 的 `_emit` 直接 `await sink.emit(event)`；HttpEventSink 每条事件单独发送 NDJSON 并等待 ack，失败最多重试 3 次。[cite:11]

这保证事件不丢失，但一次执行会有多次额外 HTTP 往返。未来 Agent loop 每增加 model/tool 事件，延迟和故障点还会增加。

可优化方向：

- 保留关键 Phase/终态事件的同步 ack；
- 合并相邻 TOOL/MODEL 事件为批次；
- 普通诊断事件使用有界队列批量发送，但不能在进程崩溃时假装已持久化；
- 不把“所有 trace 事件都必须同步成功”作为每次模型继续执行的前置条件，除非确实需要强审计。

这需要修改事件契约和失败语义，不能只靠框架回调掩盖。

### 3.8 测试替身没有覆盖真实工具调用协议

当前大量测试通过 Fake DraftBuilder、Static RAG 和直接构造 `IntentResult` 验证 Driver，并未验证真实模型返回：

- `tool_calls` 参数是否合法；
- 模型一次返回多个工具调用；
- 工具名不存在或参数 schema 失败；
- 模型在工具结果后继续调用或提前结束；
- provider 对 JSON Schema strict 的支持差异。

因此框架替换前必须新增“真实网关能力探针 + 录制的模型响应契约测试”，否则单 Agent 单测可能全绿，线上却无法发起工具调用。

## 4. 框架比较与选择

Anthropic 对 workflow 与 agent 的区分也支持这一取舍：固定路径可预测，Agent 则由模型动态决定工具和推进过程；是否增加自主性应由任务复杂度决定，而不是把多 Agent 当作目标。[cite:1]

### 4.1 推荐：Pydantic AI 做单 Agent 执行层替换

匹配点：

1. 现有 `AgentRequest/IntentResult/AnswerDraft/Evidence` 已经是 Pydantic 模型，可复用 schema；
2. `RunContext[Deps]` 可携带 request、principal、scope、budget、cancellation、sink 和工具适配器，不需要让模型接触数据库或密钥；
3. 工具参数由 Pydantic 校验，输出类型可覆盖 AnswerDraft、Clarification、Decline 等有限结果；
4. `ModelRetry` 和 output validator 可承接结构修复；但**业务 claim 校验失败不应简单反复让模型改写**，应由策略决定重试、降级或固定转述；
5. `UsageLimits` 支持限制模型请求、工具调用和 token，适合替代部分手写预算计数；
6. `run(event_stream_handler=...)` / `run_stream_events()` 可映射工具和模型事件到现有 AgentEvent；
7. `OpenAIChatModel + OpenAIProvider(base_url=...)` 明确支持 OpenAI 兼容端点和自定义 HTTP client；
8. 可关闭自带外部 tracing/Logfire 导出，继续使用现有内部 trace，避免把问题和证据发送到第三方。[cite:3][cite:4][cite:5]

它不会自动解决：

- Session run/attempt 租约和唯一结算；
- 飞书会话与工单；
- claim×evidence 业务矩阵；
- RAG 数据质量、覆盖完整度和 ACL；
- 跨进程恢复与 exactly-once 副作用；
- 真实模型网关兼容性。

这些继续保留自研。

### 4.2 备选：OpenAI Agents SDK

优点是 Agent loop、function tool、guardrail、max_turns 和 tracing 抽象清晰，社区活跃，也提供 `OpenAIChatCompletionsModel`。[cite:2]

未作为首选的原因：

- 当前模型网关是 OpenAI 兼容 Chat Completions，而 SDK 的新特性和文档大量围绕 Responses API；
- 内置 hosted tools、handoff、多 Agent 与本项目无关；
- 现有契约是 Pydantic，Pydantic AI 的依赖注入和输出校验更直接。

若 Pydantic AI 对内部网关兼容不佳，可用 OpenAI Agents SDK 做同样的小范围 spike，而不是在文档层面争论优劣。

### 4.3 暂不推荐：LangChain / LangGraph 全套

LangChain v1 的 `create_agent` 和中间件足以实现本项目所需能力，动态工具选择、摘要、guardrail 和人工中断都很完整。[cite:6][cite:7]

但当前只有 `query_feature`、`search_knowledge` 两个主要只读工具，引入 LangChain 会带来更多传递依赖和版本迁移成本。LangGraph 的 checkpoint 也会与 Session 的 run/turn/outbox 形成两套执行状态。

**触发重新评估的条件：** 出现真实的人工审批暂停/恢复、并行多检索节点、复杂条件图或多步骤需求分析，而不是因为 Star 更多。

### 4.4 semantic-router / instructor 的位置

- 如果真实流量证明“绝大多数路由只需快速分类，只有少数需要 Agent”，可在第二阶段引入 semantic-router 做低成本语义路由；目前样本量不足，先不增加 embedding 路由依赖。[cite:8]
- 如果网关不支持 tool calling，但支持结构化 JSON，instructor 或手写一次 `UnderstandRequest` 就足够；不必为了使用 Agent 框架而强行升级。
- Dify 的 Question Classifier 和条件分支适合运营侧语义分类原型，但它与 LangBot 一样是完整产品平台，不是本项目应替换进来的 Python 库。[cite:9]

## 5. 推荐目标架构

### 5.1 保留的安全边界

```text
用户问题 + 必要 history
  │
  ├─ 命令、候选选择、问候：确定性快路径
  ├─ 高精度存在性/复合名称：规则与严格名称校验可直接进入专用 executor
  │
  ▼
LLM Understand / Single Agent
  ├─ 输出有限意图、方面、实体、指代和 resolved_query
  ├─ 只能看到服务端允许的工具和受控证据字段
  ├─ 工具参数由服务端 Pydantic 校验
  ├─ 每次执行前重新检查 scope、deadline、lease/cancellation
  └─ 可选择 search_knowledge / query_feature，不得生成任意 URL、SQL 或写操作
  │
  ▼
确定性 Policy
  ├─ 多候选/状态冲突/缺主体 → CLARIFY
  ├─ 目录覆盖不足/上游故障 → DEGRADED，不得 EMPTY 成“不存在”
  ├─ 存在性 → 只接受目录证据和完整 coverage
  └─ 最终 AnswerDraft → verify_outcome → 固定 renderer
  │
  ▼
AgentOutcome + AgentEvent（沿用现有契约）
```

### 5.2 单 Agent 可以自主决定什么

允许：

- 是否先查目录还是先查知识；
- 是否用改写后的 query 再查一次；
- 是否按已确认的 `feature_key/resource_id/status` 精确过滤；
- 是否需要更多证据；
- 证据不足时停止并返回“无法核实/需要澄清”；
- 输出有限的 `ANSWER_DRAFT / CLARIFY / DECLINE / DEGRADED` 结果类型。

禁止：

- 修改 principal、scope、权限、resource_ids；
- 直接写 message/citation/claim/run/turn；
- 自己决定 run 成功、失败、取消或已转人工；
- 输出最终自由文本并绕过 renderer；
- 根据 RAG 空结果断言特征不存在；
- 任意 URL、SQL、Shell、HTTP 方法或写工具；
- 跨 attempt 复用执行状态或绕过租约。

### 5.3 现有模块的替换/保留清单

| 模块 | 建议 |
| --- | --- |
| `runtime/intent.py` | 保留归一化、存在性严格名称、复合句和兼容校验；普通分类/指代逐步交给 LLM，避免继续扩张词表 |
| `runtime/workflows.py` | 短期保留为 Policy 映射；通用知识问答稳定后可缩小为少量“确定性技能/专用流程” |
| `runtime/driver.py` | **重点替换对象**：通用 gather/model/repair 分支交给 Agent；保留 run 边界、预算、取消、finalize 和专用存在性/澄清流程，拆分后删除旧分支 |
| `runtime/model_builder.py` | 可由 Pydantic AI model/output 替代；保留 usage、敏感日志、deadline 和错误码适配 |
| `runtime/tools.py` | 保留权限、resource policy、响应大小、错误映射和过滤；把函数暴露给 Agent，不重写业务适配器 |
| `retrieval.py` / `catalog.py` | 保留 |
| `contracts/claims.py` | **完整保留并继续强化**；这是框架无关的核心资产 |
| `event_sink.py` / `cancellation.py` / `attempt_registry.py` | 保留，增加框架事件适配和连接复用 |
| Session worker/run_service/outbox | 不因更换 Agent 框架而改动 |

## 6. 实施顺序与验收门禁

### 阶段 0：真实模型网关能力 spike（先于框架承诺）

用最小脚本或独立测试验证：

1. Chat Completions `tools` / `tool_choice`；
2. 工具参数为复杂 Pydantic schema 时的成功率；
3. 工具结果回传后第二次模型调用；
4. 最终结构化输出（tool output、json_schema 或 json_object 各自支持情况）；
5. usage、超时、429/5xx、连接取消和 base_url；
6. 是否支持并行工具调用（不支持则串行，不影响主方案）。

记录实际模型名称、网关、时间、请求形态和结果，不在文档中保存 key。若不支持 tool calling，走“结构化 LLM 路由 + 静态 Workflow”。

### 阶段 1：LLM Understand shadow

新增独立 `UnderstandRequest` 结构化结果：task、aspects、mentions、resolved_query、SOP scenario、out_of_scope、needs_clarification。

- 默认对普通问题调用，而不是只在规则低置信时调用；
- 规则高精度结果可作为对照和快路径；
- 先只记录，不改变线上答案；
- 用金标和真实脱敏样本比较规则、LLM 和二者融合；
- 统计延迟、token、schema 失败率、fallback 率和路由混淆矩阵。

### 阶段 2：Pydantic AI 通用问答竖切

- 新 Agent 只接 `search_knowledge` 和必要的目录只读工具；
- 复用现有 ToolExecutor/权限/Evidence 转换；
- 输出仍为 AnswerDraft 或明确的 Clarify/Decline 结构；
- `verify_outcome` 不通过时沿用固定降级，不允许模型自由补答案；
- 通过 adapter 将 model/tool 事件映射为现有 `AgentEvent`；
- 使用相同 `AgentRequest` 契约和 `finish_attempt`，Session 无感知；
- 配置开关允许回退旧 Driver，但开关和双轨只在迁移期存在。

### 阶段 3：保留并迁移高危专用路径

存在性、目录未找到、状态冲突、用户候选选择等先保留确定性 executor。不要为了“统一由 Agent 处理”而放松以下规则：

- 存在性只能由权威目录和完整 coverage 支持；
- 用户选择不能越过 scope、候选摘要和状态；
- 多候选不能自动选一个继续回答；
- RAG 故障不能变成空结果。

待 Agent 在这些场景有足够回归证据后，再决定是否仅把它作为调用专用流程的入口。

### 阶段 4：删除旧通用分支并优化运行成本

达到质量与延迟门禁后：

- 删除旧规则 fallback、固定二次检索和重复 repair 分支，避免长期双轨；
- 共享 httpx/OpenAI client；
- 合并可批量的诊断事件；
- 按真实 p95 重设总预算、HTTP 超时和租约；
- 补流式输出时优先考虑 AI-Service → Session 的进度/答案更新协议，而不只是 SDK 的本地 stream。

## 7. 验收指标

框架替换不能只看“能 tool call”。至少需要与旧实现做同数据集对照：

| 维度 | 指标 |
| --- | --- |
| 理解 | task/aspect macro-F1、feature_ref 准确率、跨轮继承准确率、域外召回与误拒 |
| 检索 | Recall@k、正确 query 改写率、二次检索收益、无结果/覆盖不足区分准确率 |
| 回答 | claim 支持率、引用正确率、数字/单位错误率、错误存在性结论数 |
| 澄清 | 应澄清未澄清率、不应澄清却澄清率、候选选择后成功率 |
| 安全 | 越权工具调用数、任意参数/URL/SQL 数、伪造 evidence 通过数 |
| 可靠性 | 模型/工具失败率、事件失败收敛、取消生效、租约过期后旧结果不能结算 |
| 成本与延迟 | 模型回合数、工具调用数、token、p50/p95、总执行时长、单轮成本 |

建议上线门槛：

1. 高危存在性、越权、伪造证据和重复结算零回归；
2. 金标端到端成功率不低于旧链路，且主要失败类别有改善；
3. p95 和模型成本在新预算内，不能只报告平均耗时；
4. 真实网关完成连续超时、限流、非法工具参数和断连测试；
5. 全量测试、PostgreSQL 迁移/结算与飞书/Web 基础链路通过。

## 8. 最终建议

**应该上 LLM 意图识别，也值得尝试单 Agent。** 但最佳形态不是“用 Agent 替换整个 AI-Service”，而是：

> **把 LLM 放在理解与检索规划位置，把单 Agent 限制在只读、可停止的工具循环里，把存在性/权限/证据/终态继续交给确定性代码。**

优先顺序为：

1. 真实网关 tool calling 能力验证；
2. LLM Understand + query 改写 shadow；
3. Pydantic AI 通用知识问答竖切；
4. 共享 HTTP client、事件批处理、预算/租约校准；
5. 评测达标后删除旧 Driver 通用分支。

如果网关能力不足，先落地 **LLM 结构化路由 + 静态 Workflow**，同样比继续堆叠正则更符合自然语言咨询的长期方向。

## 9. Sources

<a id="cite-1"></a>[cite:1] Anthropic, *Building effective agents*（workflow 与 agent 的边界、routing、保持简单）. https://www.anthropic.com/engineering/building-effective-agents

<a id="cite-2"></a>[cite:2] OpenAI Agents SDK Docs, *Running agents / Tools / Models*（Agent loop、max_turns、function tools、guardrails、Chat Completions 与非 OpenAI provider）. https://openai.github.io/openai-agents-python/running_agents/ ；https://openai.github.io/openai-agents-python/tools/ ；https://openai.github.io/openai-agents-python/models/

<a id="cite-3"></a>[cite:3] Pydantic AI Docs, *Agents*（工具、结构化输出、依赖、UsageLimits、重试、事件流）. https://ai.pydantic.dev/agents/

<a id="cite-4"></a>[cite:4] Pydantic AI Docs, *Output*（Pydantic 结构化输出、校验与 output validators）. https://ai.pydantic.dev/output/

<a id="cite-5"></a>[cite:5] Pydantic AI Docs, *OpenAI / OpenAI-compatible Models*（base_url、api_key、自定义 AsyncOpenAI client、兼容模型 profile）. https://ai.pydantic.dev/models/openai/

<a id="cite-6"></a>[cite:6] LangChain Docs, *Agents*（`create_agent`、工具循环、structured output、middleware、human-in-the-loop）. https://docs.langchain.com/oss/python/langchain/agents

<a id="cite-7"></a>[cite:7] LangChain Docs, *Middleware / Custom middleware*（动态工具选择、上下文与模型前后钩子）. https://docs.langchain.com/oss/python/langchain/middleware ；https://docs.langchain.com/oss/python/langchain/middleware/custom

<a id="cite-8"></a>[cite:8] semantic-router GitHub README（语义路由、校准、混合 encoder、快慢 router 链）. https://github.com/aurelio-labs/semantic-router

<a id="cite-9"></a>[cite:9] Dify Docs, *Question Classifier*（LLM 分类、类别描述与边界 instructions）. https://docs.dify.ai/en/use-dify/nodes/question-classifier

<a id="cite-10"></a>[cite:10] 本项目，《Agent 意图识别现状 review 与演进方案》，2026-12-08（规则实测、history/SOP 缺口及早期分阶段建议）. [20261208-intent-routing-review.md](20261208-intent-routing-review.md)

<a id="cite-11"></a>[cite:11] 本仓库当前代码：`ai_service/runtime/driver.py`、`intent.py`、`tools.py`、`event_sink.py`、`retrieval.py`、`catalog.py`、`cancellation.py`；具体瓶颈见本文对应行号与模块说明。

<a id="cite-12"></a>[cite:12] 本仓库当前配置与模型客户端：`ai_service/settings.py`、`ai_service/runtime/model_builder.py`、`feature_assistant/common/settings.py`；历史契约也明确记录“模型网关 function calling / JSON schema 能力待确认”，见 `discuss/20261203-agent-runtime-implementation-contract.md` 第 162 行。

<a id="cite-13"></a>[cite:13] GitHub REST API，`pydantic/pydantic-ai` 仓库元数据，2026-12-08 快照. https://api.github.com/repos/pydantic/pydantic-ai

<a id="cite-14"></a>[cite:14] GitHub REST API，`openai/openai-agents-python` 仓库元数据. https://api.github.com/repos/openai/openai-agents-python

<a id="cite-15"></a>[cite:15] GitHub REST API，`langchain-ai/langchain` 仓库元数据. https://api.github.com/repos/langchain-ai/langchain

<a id="cite-16"></a>[cite:16] GitHub REST API，`langchain-ai/langgraph` 仓库元数据. https://api.github.com/repos/langchain-ai/langgraph

<a id="cite-17"></a>[cite:17] GitHub REST API，`aurelio-labs/semantic-router` 仓库元数据. https://api.github.com/repos/aurelio-labs/semantic-router

<a id="cite-18"></a>[cite:18] GitHub REST API，`langgenius/dify` 仓库元数据. https://api.github.com/repos/langgenius/dify

<a id="cite-19"></a>[cite:19] GitHub REST API，`langbot-app/LangBot` 仓库元数据. https://api.github.com/repos/langbot-app/LangBot

<a id="cite-20"></a>[cite:20] GitHub REST API，`567-labs/instructor` 仓库元数据. https://api.github.com/repos/567-labs/instructor
