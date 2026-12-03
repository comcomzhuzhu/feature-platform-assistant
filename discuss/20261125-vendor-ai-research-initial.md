# 厂商 AI 助手实现调研——初期原始结果

> 调研日期：2026-11-25；落盘日期：2026-11-26
> 性质：初期调研的原始产出。调研时仅依据任务描述（「生产者消费者 + 数据靠数据库锁定 + 单库」的轻量后台项目），**未读本项目代码**；涉及本项目的判断均为基于该描述的假设，量级阈值与失效顺序为工程经验判断，不是厂商公布数据。
> 后续核对：2026-11-26 已对照真实代码逐条复核，见 [20261126-vendor-ai-research.md](20261126-vendor-ai-research.md)。两文件冲突处以复核文件为准（例如：本文件假设「长事务跨外部调用」可能最先失效，复核确认本项目领取与结算已是短事务，实际首要缺口是提交幂等）。
> 证据边界：所有结论基于公开资料（官方工程博客 / 文档 / 论文）；查不到的明确写「未找到公开资料」，不以产品营销话术代替实现设计。

## 0. 结论先行

1. **能查到的公开资料，绝大多数只说明了「分层和接口约定」，没有说明「内部实现」。** 九家厂商里没有一家公开自己的队列、调度、锁和上下文截断实现；真正能借鉴并实施的只有三类：飞书的事件推送约定、Salesforce 的 Session/Trace API、以及 Ada/Sierra 公开的评测与监督设计。
2. 厂商真正的工程成本主要投入在四件事上，而不是「调用模型」：**统一检索与权限治理、每轮生成后的校验或监督、会话级串行与可恢复轨迹、离线评测准入门槛**。这四件恰好是「生产者消费者 + 单库」最容易缺的。
3. **单库本身不是问题，把外部调用放进事务才是问题。** 低量级下单库反而有优势：会话状态和队列状态在同一个事务里，天然避开了双写不一致和 outbox 的复杂度。
4. 厂商公开资料里最值得借鉴的是**「快速 ACK + 至少一次投递 + 幂等去重 + 会话内有序」**这组语义（飞书明文写了 3 秒超时、4 次重试、`event_id` 去重、有序事件阻塞），而不是任何架构图。
5. 该轻量方案最先出问题的地方，大概率是两类之一：**外部调用跨事务导致的连接池耗尽**，或**没有幂等键导致的重复回复**。哪个先出问题，取决于 AI 调用是否在事务内。其余问题依次是无中间态、锁热点、无重试语义、单库膨胀、无轨迹与评测。
6. 不建议现在上任何重型组件。只需要加几列（`attempt/locked_until/last_error/seq`）、两张表（去重表、轨迹表）和一个小评测集，就能把上面 80% 的失败模式处理掉。

## 1. 证据分级与边界

- **A 级**：官方工程博客、论文、含行为接口约定的 API 文档；能看出实现取舍。
- **B 级**：产品帮助文档；能确认「行为是什么」，不能确认「怎么实现」。
- **C 级**：产品营销页；只能作为「存在这个能力」的旁证，不作为设计依据。

**明确未找到公开资料的项**（下文不再重复）：Intercom 的队列 / 并发 / 上下文截断内部实现；Zendesk 的会话状态存储与调度；Salesforce 的队列与状态存储实现；Ada 的运行时调度；Sierra 的存储与调度；Forethought 的全部工程细节；飞书 aily 的内部实现。凡涉及这些点，本文件不做推测。

## 2. 分厂商要点

### 2.1 Intercom / Fin（A/B 级）

- **分层**：Fin 被拆成 App 层 / AI 层 / 模型层（[Fin AI Agent explained](https://www.intercom.com/help/en/articles/7120684-fin-ai-agent-explained)）。
- **每轮固定三段流水线**（[The Fin AI Engine](https://www.intercom.com/help/en/articles/9929230-the-fin-ai-engine)）：
  1. Refine query：改写与补全上下文，**同时判定是否命中 Workflow / Custom Answer，并做安全过滤**；
  2. RAG：检索（内容 / 数据 / 集成动作三类源）→ 拼装 → 生成，生成阶段分「要求澄清 / 执行动作 / 直接回答」三条出口；
  3. Validate：对原问题做**置信度、准确性、是否被知识源支撑**三项校验。
- 任一层安全参数不满足，**直接告知无法回答并转人工**；转人工另有四条通道：默认行为、数据驱动规则、Human-in-the-loop 索取输入、自然语言 Escalation Guidance，且「用户明确要人」优先于「不要转人工」的指令（[转人工规则](https://www.intercom.com/help/en/articles/12396892-manage-fin-ai-agent-s-escalation-guidance-and-rules)、[Escalate API](https://developers.intercom.com/docs/references/rest-api/api.intercom.io/fin-agent/escalatefinconversation)）。
- **评测口径值得直接抄**：resolution = confirmed（用户确认 / 点了「有帮助」）或 assumed（用户没再求助，**3 分钟后自动关闭**）（[Fin outcomes](https://www.intercom.com/help/en/articles/8205718-fin-ai-agent-outcomes)、[指标定义](https://www.intercom.com/help/en/articles/7022438-reporting-metrics-attributes)）。这是「没有显式反馈时如何判定成功」的一个可落地定义。

### 2.2 Zendesk（B 级为主）

- **架构上唯一有实质内容的是「统一检索平台」**（[官方博客](https://www.zendesk.com/blog/product-news/unified-retrieval-platform/)）：一个共享检索 API，供 AI agent、Copilot、Help Center Quick answers 共用；请求可带 brand / language / source 等过滤；**访问控制在检索阶段生效**（面向客户的只能取公开内容，坐席助手可取内部指引）；支持关键词 / 向量 / 混合，**混合为默认**；明确声明「统一检索不会自动修正过期或冲突的知识」。
- 多 agent 只有营销描述（「多个专职 agent 协作完成一次解决」，[产品博客](https://www.zendesk.com/blog/zip2-enter-your-resolution-era-with-zendesks-agentic-ai/)），无实现细节，不作为设计依据。
- **接管有明确交接物**：语音场景下 AI 在转接前把**通话转写 + 摘要写进工单**并更新字段，再进队列（[语音 AI agent](https://support.zendesk.com/hc/en-us/articles/10169333291290-Creating-an-AI-agent-for-the-voice-channel-EAP)）；另有 widget escalation webhook，由接入方接管与坐席的连接（[Widget Escalation API](https://developer.zendesk.com/documentation/ai-agents/widget/widget-escalations/)）；升级策略按坐席人数 / 在线时段 / 会话量 / 紧急度选通道（[升级策略](https://support.zendesk.com/hc/en-us/articles/8357756604186-Configuring-escalation-strategies-and-flows-for-AI-agents)）。

### 2.3 Salesforce / Agentforce（A 级）

- **Atlas 用 ReAct 循环（reason→act→observe）替代 CoT 一次性计划**，理由是 CoT 计划错了无法纠偏、动作一多延迟和质量一起退化（[Atlas 博客](https://www.salesforce.com/blog/atlas-reasoning-engine/)）。
- **Topic 是「意图 + 指令 + 业务策略 + 动作集」的打包**，用来收窄解空间，从而把动作扩到上千个还不失控；同时把 LLM 的 reasoning 显式输出到构建器里供人排查。
- **会话是显式资源**：Start Session 拿 `sessionId`，之后 sync 或 **SSE streaming** 发消息，End Session 结束，Submit Feedback 回传评价（[Agent API](https://developer.salesforce.com/docs/ai/agentforce/references/agent-api)）。**并发信号写得很直白：423 Server is busy、429、503**——即同一 session 上是「忙则拒绝」，不是无限排队。这是公开资料里最接近「会话级串行化」的证据。
- 转人工被建模成**一个普通 action**，因此能在任意业务场景里被编排，而不是异常分支。
- **可观测有数据模型**：Session Tracing 基于 Data 360，按 sessionId 聚合逐轮交互、推理引擎执行、动作、prompt / gateway 记录，并支持导出整段 session 的 JSON（[Agent 开发生命周期](https://architect.salesforce.com/docs/architect/fundamentals/guide/agent-development-lifecycle)）。
- **评测框架**覆盖 action 结果、输入输出、规划准确性、topic 分类、planner 状态，指标含准确率 / 延迟 / 服务成本 / 信任度，并发布了 CRM 场景基准（[CRM Benchmark](https://www.salesforceairesearch.com/crm-benchmark)）。

### 2.4 Ada（A 级，评测部分最值得读）

- **架构演进**：原来的 Modular Reasoner 是「每轮串行多次专用 LLM 调用」，新的 Unified Reasoner 收敛为**一个快的每轮推理器 + 按需调用的慢推理器**（[官方研究博客](https://www.ada.cx/labs/research/unified-reasoning-engine-evaluation-science/)）。
- **评测即发布准入门槛**：五类行为集（对抗鲁棒、对话风格、动作选择、知识检索、Playbook 调用），每类单独设阈值；既测端到端「是否解决」，也测单项能力，防止一项退化被另一条路径掩盖；**每个用例至少跑 3 次**以区分真实提升与方差。
- **线上单点控制**：一个 Legitimacy Classifier 每轮判断「这是不是与该客户业务相关的合法咨询」，把「枚举禁止项」换成「判定合法性」，对抗通过率 88%→97%，并由外部审计复核 1,650 条用例。
- 接管：在 Handoff flow 里配 HTTP 触发，由系统判定何时交接并路由到对应团队（[Key concepts](https://docs.ada.cx/generative/docs/welcome/key-concepts)、[Custom handoff](https://docs.ada.cx/reference/conversations/developer-guides/creating-a-custom-handoff)）。

### 2.5 Sierra（A 级）

- **「星座模型」**：单个 agent 由 **15+ 个模型**按任务拼装（低延迟工具调用、高精度分类、长上下文推理、语气），必要时微调；Agent OS 把能力拆成 retrieval / classification / tools / policies / tone 等模块由平台路由；**跨供应商冗余 + 健康度监控（延迟 / 错误率 / 超时）+ 自动 failover**（[Constellation of models](https://sierra.ai/blog/constellation-of-models)）。
- **监督 agent**：每个生产 agent 由多个 supervisor 管，角色不同、模型不同、自治度可单独调；输入侧拦截攻击，输出侧审计每条回复，高风险时从「观察」切到「拦截」，可升级或终止会话；事后还有「快而高召回 + 慢而高精度」的两段式复查（[Enterprise-grade agents](https://sierra.ai/blog/enterprise-grade-agents)）。
- **发布治理**：Agent Checks、Simulations、灰度发布进入 ADLC（[Release governance](https://sierra.ai/blog/release-governance-guardrails-for-agents-at-scale)）。
- **轨迹**：每条 agent 消息都产生一条 trace，覆盖生产、手测、仿真，含指令、工具调用、知识检索、网络请求与逐步耗时（[Agent Traces](https://sierra.ai/blog/agent-traces)）。
- **记忆**：Agent Data Platform 把非结构化会话与结构化业务数据统一，作为跨会话记忆层（[Agent OS 2.0](https://sierra.ai/blog/agent-os-2-0)）。

### 2.6 Forethought（C 级）

- 公开材料只有产品层描述：Autoflows 是「意图理解 → 按业务策略推理 → 调 API → 端到端解决」的推理引擎，不做决策树；Discover 从历史数据找知识缺口并生成 Autoflow；同一套 Autoflow 跨渠道保持上下文；MCP 自动发现能力（[平台页](https://forethought.ai/platform)）。
- **未找到任何队列、状态、检索、评测的工程细节**，因此不计入「可借鉴实现」。

### 2.7 阿里（A 级论文 + B 级平台文档）

- **上一代（AliMe）**：AliMe Chat 把 **IR 检索结果与 Seq2Seq 生成结果联合打分重排**（[ACL 2017](https://aclanthology.org/P17-2079.pdf)）；AliMe Assist 覆盖导购 / 客服 / 闲聊，并用上下文感知的问题匹配做多轮（[CIKM 2017](https://arxiv.org/html/1801.05032v1)、[P18-2034](https://aclanthology.org/P18-2034.pdf)）。这是「检索 + 重排 + 生成」范式，不要当成今天的大模型架构。
- **当前平台（百炼）**给的是清晰的运行时约定：会话用 `session_id` 延续，**最后一次请求后 1 小时失效**（[应用 API](https://docs.agent.bailian.aliyun.com/zh/api/invocation/dashscope-agent)）；知识库在 Agent 2.0 里是**一项技能，由智能体自主决定何时调用，并与 MCP 工具统一调度**（[服务渠道](https://help.aliyun.com/zh/model-studio/rag/channels)）；工作流里另有知识库节点做 RAG（[知识库节点](https://docs.agent.bailian.aliyun.com/zh/flow-agent/applications/workflow/knowledge-base-node)）；跨会话记忆单独做成「记忆库 / 长期记忆」，创建会话时挂载（[长期记忆](https://help.aliyun.com/zh/model-studio/long-term-memory)）。

### 2.8 腾讯云（A 级设计博客 + B 级文档）

- **ADP 的 harness 设计是本轮调研中最贴近「运行时」的公开材料**：Agent = Model + Harness，把 agent loop、memory、sandbox、tools、observability **解耦**；明确列出长任务需要管理 session 日志、任务计划、工具调用历史、**上下文压缩**、失败恢复、wake/resume，并批评「容器即状态」的宠物化部署（[Harness Engineering](https://adp.tencent.com/zh/blog/agent-harness-engineering-adp-practice)）。
- 平台侧三种应用模式（标准 / 单工作流 / Agent），工作流节点有明确异常策略：**输出特定内容 / 走异常流程 / 中断流程**，并带节点级重试（[产品动态](https://cloud.tencent.com/document/product/1759/104191)、[知识问答节点](https://cloud.tencent.com/document/product/1759/112964)）。
- 检索侧已有 Agentic RAG：自主拆解检索任务、多轮调用检索与计算工具（[知识库检索 Agent](https://adp.tencent.com/zh/document/216860846773391360)）。
- 接管：云联络中心任务流里的「转人工」节点，按分配策略给空闲坐席，或转指定分组（[任务流](https://cloud.tencent.com/document/product/679/116597)）。长期记忆 TTL 可配 1–999 天，默认 30 天（[长期记忆](https://cloud.tencent.com/document/product/1759/122458)）。

### 2.9 飞书（A 级契约 + B 级 aily 文档）

- **事件推送契约（可直接照抄的语义）**：必须 **3 秒内返回 HTTP 200**（TCP 连接超时 2 秒）；失败按 **15 秒、5 分钟、1 小时、6 小时重试，最多 4 次**；全链路至少一次投递，**即使成功也可能收到重复**；用 `event_id`（v2）/ `uuid`（v1）去重；**有序事件会阻塞后续事件**（[事件概述](https://open.larkoffice.com/document/server-docs/event-subscription-guide/overview)）。
- 官方给出的工程建议就是「**快速响应 + 异步处理 + 幂等去重**」（[调用服务端 API](https://open.feishu.cn/document/server-side-sdk/nodejs-sdk/invoke-server-api?lang=zh-CN)）。
- 卡片回调同样是 **3 秒硬超时且不可配置**，来不及就先回 `{}`，再用 token 延迟更新（[卡片回传交互](https://open.feishu.cn/document/feishu-cards/card-callback-communication?lang=zh-CN)）。
- aily 侧是知识空间 + 「知识空间问答」节点 + 技能（Skill）+ 工作流编排（[知识空间](https://aily.feishu.cn/hc/1u7kleqg/t8gwpqxg)、[问答节点](https://aily.feishu.cn/hc/1u7kleqg/askknowledgespaceskill)、[技能](https://aily.feishu.cn/hc/1u7kleqg_nto2bybm)）。

## 3. 横向对照

| 维度 | Intercom Fin | Zendesk | Salesforce | Ada | Sierra | 阿里/百炼 | 腾讯/ADP | 飞书 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 会话建模 | 每轮流水线，隐式会话 | 未公开 | **显式 sessionId + Start/End** | 每轮推理器 | 未公开（有跨会话记忆层） | `session_id`，1h TTL | session 日志 + 任务计划 | 事件驱动，无显式会话对象 |
| 并发/调度 | 未公开 | 未公开 | **423/429 忙则拒**，sync 与 SSE 两种 | 未公开 | 未公开 | 未公开 | 解耦 runtime，无队列细节 | **3s 超时 + 4 次重试 + 有序阻塞** |
| 工具/多步 | 检索中判动作 | 未公开 | **ReAct + Topic 收窄** | 动作选择评测 | 星座模型 + 监督 agent | Agent 自主调知识库/MCP | 工作流节点编排 | Skill + 工作流节点 |
| 接管 | 规则/指导/API 四通道 | 策略 + 转写摘要入工单 | **转人工=action** | Handoff flow + HTTP 触发 | supervisor 可升级/终止 | 转人工节点（联络中心） | 转人工节点 + 分组 | 未公开 |
| RAG | 检索→拼装→生成→校验 | **统一检索 + 权限过滤 + 混合默认** | Trust Layer + Data Cloud | 检索类目单独评测 | retrieval 作为模块 | 知识库节点 / Agent 技能 | Agentic RAG | 知识空间 |
| 可观测/评测 | resolution 口径（含 3 分钟推定） | 未公开 | **Session Tracing + 评测框架** | **分类门槛 + 3 次重复** | **全量 trace + 仿真 + 灰度** | 未公开 | trace/metrics/审计（设计原则） | 未公开 |

## 4. 对照轻量方案（基于任务描述的假设，未读代码）

### 4.1 什么量级、什么场景下够用且合理

以下阈值是工程经验判断，不是厂商公布数据：

- **够用**：坐席 < 50、日会话 10³–10⁴、消息 10⁵/日以内、单区域、单租户或少量租户、AI 回复可等 5–15 秒、可接受分钟级故障恢复、人工接管是常态而非例外。
- **这个区间里，单库是优点不是缺点**：会话状态、队列状态、幂等记录在同一个事务里，没有双写不一致，也不需要 outbox；引入 MQ 反而会引入「消息发了、状态没写」的新问题。
- **开始不够的信号**：同一会话出现并发消息；需要流式长连接并支持取消；跨渠道（网页/IM/邮件）共享同一会话；单条生成 > 10 秒；队列表扫描成为慢查询；部署期间出现「卡在 processing」的任务。

### 4.2 失效顺序（先坏 → 后坏）

排序标准是「多快会出现用户可见故障」。第 1、2 名取决于一个事实：**AI 调用是否在事务 / 行锁内**。

| 顺序 | 失效点 | 机制 | 触发信号 | 最小修法 |
| --- | --- | --- | --- | --- |
| 1a | **长事务持锁跨外部调用** | 事务在 LLM 调用期间不提交，行锁与连接被长时间占用，并发上限≈连接池大小 | 并发 20–50、单次生成 >5s 时 p95 抖动、连接池等待 | 事务只覆盖「领取 + 写状态」；调用移到事务外，用 `locked_until` 租约 |
| 1b | **重复消费/双回复** | 至少一次投递 + 超时重试；事务回滚会重投，但已发出的消息/已建的工单不会回滚 | 第一次 worker 重启、LLM 超时、部署 | `unique(message_id)` 去重表；副作用前置判重；「先落库后发送」 |
| 2 | **无中间态、不可恢复** | 只有 pending/done，崩溃后任务既不重跑也不可见 | 每次部署/OOM 后出现僵尸任务 | 状态机加 `processing/leased/failed/dead` + `attempt` + `last_error` |
| 3 | **锁竞争与热点** | 队列表全表扫描加锁、同一会话多消息抢同一行、缺 `SKIP LOCKED` | 会话量上来后 p99 抖动、死锁日志 | 部分索引 `(status, next_attempt_at)` + `FOR UPDATE SKIP LOCKED`；会话内按 `seq` 串行 |
| 4 | **无重试语义/毒消息** | 失败即丢，或立即无限重试打满 worker | 上游 429/503 期间 | 指数退避 + `max_attempt` + 死信字段/表 |
| 5 | **单库膨胀** | 消息、轨迹、大字段、向量同库，无分区无归档 | 6–12 个月后备份/DDL/查询变慢 | 按时间分区或归档；向量单独表/实例 |
| 6 | **无轨迹、无评测** | 只有日志没有步骤级轨迹，没有回归集 | 一次 prompt 或模型升级后质量静默下滑 | 轨迹表 + 50–200 条评测集 |

补充判断：**第 1a 和 1b 往往同时存在**——因为它们同源，都是「把一次长耗时的外部副作用塞进了一个以数据库为唯一协调者的流程里」。

### 4.3 可低成本吸收 vs 必须等真实规模

#### 低成本可吸收（改动量小 → 中）

| 做法 | 参考来源 | 改动量 |
| --- | --- | --- |
| 收到即 ACK，生成异步（把「接收」和「生成」解耦） | 飞书 3 秒规则 | 小 |
| 幂等键 + 去重表（唯一索引） | 飞书 `event_id`、SQS 至少一次投递 | 小 |
| 租约 + `attempt` + 退避 + 死信 | SQS visibility timeout 语义 | 小 |
| 会话级串行 + 消息 `seq`，新消息可 supersede 旧生成 | Salesforce 423 忙则拒 | 小 |
| 状态机补中间态 + 交接摘要（转写/摘要随人走） | Zendesk 语音工单预填、Salesforce 转人工 action | 小–中 |
| 答案带引用（doc_id/chunk_id）+ 检索阶段做权限过滤 | Zendesk 统一检索、Intercom validate | 中 |
| 每轮存一条 trace JSON（步骤/耗时/token/工具） | Sierra Agent Traces、Salesforce STDM | 小 |
| token 预算 + 旧轮摘要压缩，而不是按轮数截断 | 腾讯 ADP 上下文压缩 | 小–中 |
| 分类别离线评测 + 每类独立阈值 + 重复 3 次 | Ada | 中（需持续维护） |

#### 等有真实规模才值得做

- **统一检索平台 / 独立向量库**：单库 + pgvector 到百万级 chunk 之前，拆开只会增加一致性成本。
- **消息队列 / CDC / outbox**：只有当「状态写入方」多于一个服务，或写放大明显时才有收益。
- **多模型路由 + 监督 agent 网络**（Sierra / Ada UR）：没有分类别评测集就做，等于盲改。
- **多 agent 编排 / Topic 化**（Atlas、Zendesk 多 agent）：单 agent + 工具白名单 + 规则路由足够撑很久。
- **长期记忆平台**（Sierra ADP、百炼记忆库）：先做一张「用户偏好/事实」表，别上向量记忆。
- **发布治理与灰度**（Sierra）：有评测集和 A/B 之后才谈得上门禁。

## 5. 如果只做三件事

1. **把 AI 调用移出事务，换成租约领取**（`status/locked_until/attempt/last_error` 四列）。这解决第 1a、2 名问题。
2. **加 `unique(message_id)` 去重 + 幂等副作用**。这解决重复回复。
3. **每轮写一条 trace + 建 50–200 条评测集**。这让你在后面的所有改动里「看得见退化」。

会话表建议的最小形状（够用即可，不必上多 agent）：

```text
conversation(id, tenant_id, channel, status, handoff_state, last_seq)
turn(id, conversation_id, seq, role, content, token_count, created_at)
run(id, turn_id, status, attempt, locked_until, last_error, trace_json)
```

截断策略用 **token 预算 + 旧轮摘要 + 按需检索**，而不是「只保留最近 N 轮」——后者在长对话里会把关键约束丢掉，这正是厂商普遍做摘要 / 记忆层的原因。

## 6. 来源

> 访问日期：2026-11-25。仅引用公开页面，未使用任何非公开资料。

**Intercom**：[Fin AI Engine](https://www.intercom.com/help/en/articles/9929230-the-fin-ai-engine)、[Fin AI Agent explained](https://www.intercom.com/help/en/articles/7120684-fin-ai-agent-explained)、[Fin outcomes](https://www.intercom.com/help/en/articles/8205718-fin-ai-agent-outcomes)、[指标定义](https://www.intercom.com/help/en/articles/7022438-reporting-metrics-attributes)、[转人工规则](https://www.intercom.com/help/en/articles/12396892-manage-fin-ai-agent-s-escalation-guidance-and-rules)、[Escalate API](https://developers.intercom.com/docs/references/rest-api/api.intercom.io/fin-agent/escalatefinconversation)

**Zendesk**：[统一检索平台](https://www.zendesk.com/blog/product-news/unified-retrieval-platform/)、[agentic AI 产品博客](https://www.zendesk.com/blog/zip2-enter-your-resolution-era-with-zendesks-agentic-ai/)、[升级策略](https://support.zendesk.com/hc/en-us/articles/8357756604186-Configuring-escalation-strategies-and-flows-for-AI-agents)、[语音 AI agent](https://support.zendesk.com/hc/en-us/articles/10169333291290-Creating-an-AI-agent-for-the-voice-channel-EAP)、[Widget Escalation API](https://developer.zendesk.com/documentation/ai-agents/widget/widget-escalations/)

**Salesforce**：[Atlas Reasoning Engine](https://www.salesforce.com/blog/atlas-reasoning-engine/)、[Agent API](https://developer.salesforce.com/docs/ai/agentforce/references/agent-api)、[Agent 开发生命周期 / Session Tracing](https://architect.salesforce.com/docs/architect/fundamentals/guide/agent-development-lifecycle)、[CRM Benchmark](https://www.salesforceairesearch.com/crm-benchmark)

**Ada**：[Unified Reasoner 评测科学](https://www.ada.cx/labs/research/unified-reasoning-engine-evaluation-science/)、[Key concepts](https://docs.ada.cx/generative/docs/welcome/key-concepts)、[Custom handoff](https://docs.ada.cx/reference/conversations/developer-guides/creating-a-custom-handoff)

**Sierra**：[Constellation of models](https://sierra.ai/blog/constellation-of-models)、[Enterprise-grade agents](https://sierra.ai/blog/enterprise-grade-agents)、[Agent Traces](https://sierra.ai/blog/agent-traces)、[Release governance](https://sierra.ai/blog/release-governance-guardrails-for-agents-at-scale)、[Agent OS 2.0](https://sierra.ai/blog/agent-os-2-0)

**Forethought**：[平台页](https://forethought.ai/platform)（仅产品层，未找到工程资料）

**阿里**：[AliMe Chat (ACL 2017)](https://aclanthology.org/P17-2079.pdf)、[AliMe Assist (CIKM 2017)](https://arxiv.org/html/1801.05032v1)、[上下文问题匹配 (P18-2034)](https://aclanthology.org/P18-2034.pdf)、[百炼知识库节点](https://docs.agent.bailian.aliyun.com/zh/flow-agent/applications/workflow/knowledge-base-node)、[应用 API / session_id](https://docs.agent.bailian.aliyun.com/zh/api/invocation/dashscope-agent)、[长期记忆](https://help.aliyun.com/zh/model-studio/long-term-memory)、[知识库作为 Agent 技能](https://help.aliyun.com/zh/model-studio/rag/channels)

**腾讯云**：[ADP Harness Engineering](https://adp.tencent.com/zh/blog/agent-harness-engineering-adp-practice)、[应用模式](https://cloud.tencent.com/document/product/1759/104191)、[知识问答节点异常处理](https://cloud.tencent.com/document/product/1759/112964)、[知识库检索 Agent](https://adp.tencent.com/zh/document/216860846773391360)、[转人工节点](https://cloud.tencent.com/document/product/679/116597)、[长期记忆](https://cloud.tencent.com/document/product/1759/122458)

**飞书**：[事件概述](https://open.larkoffice.com/document/server-docs/event-subscription-guide/overview)、[快速响应与去重](https://open.feishu.cn/document/server-side-sdk/nodejs-sdk/invoke-server-api?lang=zh-CN)、[卡片回调](https://open.feishu.cn/document/feishu-cards/card-callback-communication?lang=zh-CN)、[aily 知识空间](https://aily.feishu.cn/hc/1u7kleqg/t8gwpqxg)、[知识空间问答节点](https://aily.feishu.cn/hc/1u7kleqg/askknowledgespaceskill)、[Skill](https://aily.feishu.cn/hc/1u7kleqg_nto2bybm)

**通用语义**：[SQS 至少一次投递](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues-at-least-once-delivery.html)、[PostgreSQL SELECT / SKIP LOCKED](https://www.postgresql.org/docs/current/sql-select.html)
