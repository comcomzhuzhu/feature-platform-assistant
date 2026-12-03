# Agent 意图识别、路由与执行机制调研

> 状态：外部项目调研 + 本项目 AI-Service 设计修订建议；不代表本仓库已实现。
> 日期：2026-12-03
> 本项目基线：\`comcomzhuzhu/feature-platform-assistant\` main。
> 核验口径：本文所列外部代码均通过 GitHub Connector 读取公开仓库文件；**未在本机 clone、安装依赖或运行外部项目**。因此“已核对”仅表示远程源码 / 官方文档内容已阅读，不表示本机运行验证。
> 目标：为 AI-Service 的意图识别、业务路由、RAG / HTTP 工具编排、Agent Loop 和验证机制提供可落地设计。

## 1. 本轮范围变化

本轮暂不设计 SSO、JWT、mTLS、Session ↔ AI-Service API、SSE 和生产接口实现。这些由生产集成阶段补齐。本文聚焦：
- 多轮上下文下的意图识别；
- 意图到 Workflow / Tool 的路由；
- 已有特征查询、特征匹配分析、新特征需求草拟；
- RAG 知识库检索与 HTTP 业务 API 的统一工具抽象；
- 有界 Agent Loop、验证、澄清、失败降级和评估。

本项目 Session Service 仍然拥有 conversation / message / turn / run 状态；本文只定义 AI-Service 内部智能执行结构，不改变现有 Run Worker 所有权。

## 2. 参考项目调研与核验状态

### 2.1 参考机制对比

| 项目 | 可借鉴机制 | 对本项目的建议 | 代码 / 文档位置 | 核验状态 |
|---|---|---|---|---|
| LangBot | Pipeline stage chain；按平台 / bot 路由；Runner / ToolManager 汇集 native、plugin、MCP tools；RAG 与工具分层 | 把意图路由放在业务入口 / workflow 层；工具由统一 Registry 暴露；不要在 HTTP / channel adapter 中写业务路由 | \`ARCHITECTURE.md\`：Message Flow、Pipeline Layer、Agents/Providers/RAG/Tools；\`src/langbot/pkg/pipeline/controller.py\`、\`pipelinemgr.py\`、\`provider/tools/toolmgr.py\`（文档指向） | 远程源码文档已读；未本机 clone / 运行 |
| Dify | Question Classifier 将语义分类转成显式分支；if-else 处理确定性条件；知识检索可并行汇总；Agent strategy 区分 Function Calling / ReAct | Router 只输出结构化 intent；业务流程由代码确定性分支；RAG 是 workflow 的 retrieval step/tool，不要让 Router 自由生成流程图 | \`api/core/workflow/generator/prompts/planner_prompts.py\`；\`api/core/agent/base_agent_runner.py\`；\`api/core/agent/fc_agent_runner.py\`；\`api/core/app/apps/agent_chat/app_runner.py\`；官方 Agent Strategy 文档 | 远程源码文件已读；未本机 clone / 运行 |
| FastGPT | Question Classify 输出受限类别 ID；Agent Loop 有 provider 无关的 Input / Runtime / Result / Event / Tool 协议；状态区分 done / paused / aborted / error；工具结果进入下一轮上下文 | 采用独立 Router + Workflow；共享 Loop 通过稳定协议运行；区分需要澄清的 paused 与完成 done；记录标准事件与用量 | \`.agents/design/core/ai/agent-loop/index.md\`；\`packages/service/core/ai/llm/agentLoop/interface/run.ts\`；\`packages/service/core/ai/llm/agentLoop/provider/fastAgent/loop/base.ts\`；\`document/content/guide/build/workflow/nodes/question_classify.en.mdx\` | 远程源码 / 设计文档已读；未本机 clone / 运行 |
| Chatwoot AI Agents | Agent 配置不可变、注册表冻结；长生命周期 AgentRunner 与每次请求的 Runner 分离；UserContext / RunContext / ToolContext 分层；handoff first-call-wins | AI-Service 启动时构造只读 Agent / Tool Registry；每个 run 创建独立 state/context；如未来多 Agent，必须限制一次 handoff 的选择，避免同一轮多个 handoff 冲突 | \`chatwoot/ai-agents/docs/architecture.md\`；\`lib/agents/agent_runner.rb\` | 远程源码 / 文档已读；未本机 clone / 运行 |
| OpenAI Agents SDK | Manager-style agents-as-tools 与 handoff 两种控制权模式；Agent 配置可声明 tools / guardrails / outputType；内置 tracing | 第一版采用 manager / 单 Agent 控制最终答复；领域子流程作为普通 Workflow 或受限 callable，不做自由 handoff；追踪 model / tool / guardrail / workflow spans | 官方 Agents SDK：Agent definitions、Orchestration and handoffs、Guardrails、Tracing | 官方文档已读；未本机运行 SDK |
| LangGraph | 条件边将状态路由到确定节点；checkpoint 支持中断恢复 / 人工介入 | 若未来 Workflow 分支复杂或需要可恢复人工审批，再引入图框架；当前先用 Python 显式状态机 | 官方 Graph API conditional edges、Persistence、Human-in-the-loop 文档 | 官方文档已读；未本机运行 |

### 2.2 具体机制与取舍

#### LangBot：Pipeline 与 ToolManager 分离

LangBot 的架构文档把入口消息规范化、会话并发控制、Pipeline stage 执行、Runner、ToolManager 和平台输出分开。工具来源由 ToolManager 汇总，而不是由平台 adapter 自己决定。

可借鉴：
- 外部入口只负责标准化请求，不负责业务意图分支。
- Pipeline / Workflow 控制流程；Tool Registry 控制可用能力。
- RAG、插件工具、MCP 工具可通过统一执行面接入。

不照搬：
- LangBot 面向多 IM 平台和插件生态，系统复杂度高于本项目；第一版不需要插件运行时、MCP server、Box sandbox 或多渠道 Pipeline。

#### Dify：Question Classifier + If/Else + Agent Strategy

Dify 的 planner prompt 明确区分：
- 互斥语义分支：question-classifier；
- 基于确定值的分支：if-else；
- 循环：loop；
- 列表处理：iteration；
- 多个独立知识源：多个 knowledge-retrieval 节点并行后汇总；
- 简单流程优先保持 3–6 个节点，不要为了“可能用到”而堆节点。

Dify Agent 实现还区分 Function Calling 和 CoT/ReAct Runner，并在 \`AgentChatAppRunner\` 根据模型能力选择 Function Calling 或 CoT runner。其 \`BaseAgentRunner\` 复用上下文、memory、知识检索和工具环境；具体 Runner 实现策略。

可借鉴：
- 意图识别是一个独立的分类步骤，不等于 Agent 的全部推理过程。
- 分类后走确定性的业务分支，不能让后续 LLM 自由重写路由。
- 业务分支中再由 Agent 使用工具补充信息。
- RAG 多来源是并行检索与合并，不是把多个知识库当成互斥意图。

注意：Dify / FastGPT 文档中提到分类结果不匹配时 fallback 到最后一个类别；本项目不采用这种静默 fallback。未识别类别必须返回 \`unknown\` / \`needs_clarification\`，或进入明确的通用问答分支，不能误路由到最后一个业务意图。

#### FastGPT：稳定 Agent Loop 契约

FastGPT 把 Agent Loop 抽象成 provider 无关的协议：
- Input：messages、system prompt、plan、provider state；
- Runtime：模型参数、工具目录、executeTool、停止检查、事件记录 / 输出、usage callback；
- Result：done / paused / aborted / error；
- Event：标准事件供上层 workflow 和 SSE adapter 消费；
- Workflow Agent 与 ToolCall 共用 loop，不复制循环实现。

可借鉴：
- Agent Loop 不负责业务数据库写入、SSE 协议、权限判定或具体工具业务。
- 工具执行能力由调用方通过 Runtime 注入。
- 需要用户回答时返回 paused，而不是把“缺少信息”伪装成成功答案。
- 工具结果、usage、错误和停止状态都用结构化协议表达。
- 上下文压缩是 loop 的独立能力，不与意图路由混在一起。

#### Chatwoot AI Agents：不可变配置与运行隔离

\`AgentRunner\` 初始化时冻结 Agent 列表和 Registry；每次 \`run()\` 建立独立 Runner / Context。架构文档强调 User Context、RunContext、ToolContext 的隔离，以及 handoff 工具的 first-call-wins 规则。

可借鉴：
- 注册表和 Agent 配置在应用启动时构造，运行时只读。
- 每次 Run 的状态、工具结果、停止信号和 usage 必须独立，不能放在共享可变单例里。
- Tool 定义与 ToolContext 分离；ToolContext 只给执行所需的最小上下文。
- 如果未来出现多个 Agent 同时发起 handoff，必须有唯一控制权规则。

本项目第一版不需要 handoff；只有未来存在真正不同的执行策略、模型权限或上下文边界时才拆 Specialist Agent。

#### OpenAI Agents SDK：Manager vs Handoff

官方文档把两种模式的核心差别定义为最终答复控制权：
- Handoff：控制权转给 Specialist，Specialist 接管后续对话。
- Agent-as-tool：Manager 仍然负责最终用户答复，Specialist 只返回一个有界子任务结果。

本项目更适合 Manager / Workflow 主控：用户始终面对 Feature Assistant；特征检索、需求抽取、SQL 解释是内部能力，不应该把最终答复控制权交给不同 Agent。Guardrails 应围绕每次工具调用和输出执行；Trace 应记录模型调用、工具调用、校验和 Workflow 节点。

## 3. 本项目推荐的意图分类体系

Router 输出有限枚举，不允许模型直接返回 Python 函数名、URL、SQL 或任意 tool name。

建议第一版意图：

| intent | sub_intent | 例子 | 后续 workflow |
|---|---|---|---|
| \`feature_consultation\` | \`lookup_existing\` | “有没有用户近30天支付金额特征？” | 查询已有特征 |
| \`feature_consultation\` | \`assess_fit\` | “这个支付金额特征能否用于退款率分析？” | 已有特征适配性评估 |
| \`feature_requirement\` | \`draft_new\` | “我想新增一个识别高价值客户的特征” | 新特征需求草拟 |
| \`knowledge_qa\` | \`explain\` | “特征平台的离线特征和实时特征有什么区别？” | RAG 知识问答 |
| \`business_query\` | \`lookup_status\` | “某个特征任务现在运行成功了吗？” | 受限 HTTP API 查询 |
| \`smalltalk\` | \`greeting\` | “你好” | 轻量回复，不调用业务工具 |
| \`clarification\` | \`missing_context\` | “查一下这个特征”但无法识别对象 | 追问必要字段 |
| \`unsupported\` | \`out_of_scope\` | 与平台能力无关且无法回答的问题 | 说明范围 / 引导 |

重要区分：
- “有没有 / 是否已经有 / 查找”倾向 \`lookup_existing\`。
- “能不能满足 / 是否适用 / 差异是什么”倾向 \`assess_fit\`。
- “新增 / 创建 / 设计一个 / 希望提供某指标”倾向 \`draft_new\`。
- 用户说“需要一个特征”但没明确已有或新增时，先判断是否能用已有特征满足；无法判断则追问，不要直接触发新建流程。
- \`feature_consultation\` 与 \`feature_requirement\` 是业务意图；RAG 是知识来源 / 工具，不应把“使用 RAG”定义成互斥用户意图。

## 4. 推荐的 Router 设计：规则优先 + LLM 结构化分类 + 确定性分派

### 4.1 三层路由

1. **Deterministic pre-router**：处理显式命令、简单问候、固定格式 ID、缺少必要输入、明确的权限 / 不支持条件。规则只覆盖高精度场景。
2. **LLM Intent Classifier**：处理自然语言歧义，输出严格结构化的 IntentResult；只分类与抽取，不调用任何工具。
3. **Policy / Workflow Dispatcher**：验证分类枚举、必需字段、置信度和当前对话状态，映射到代码中注册的 workflow。模型不提供可执行的路由目标。

若 classifier 输出无效 JSON、未知类别或缺失必需字段：最多修复 / 重试一次；仍失败则走澄清或通用 fallback，不猜测。

### 4.2 结构化分类结果

\`\`\`python
from enum import StrEnum
from pydantic import BaseModel, Field


class Intent(StrEnum):
    FEATURE_CONSULTATION = "feature_consultation"
    FEATURE_REQUIREMENT = "feature_requirement"
    KNOWLEDGE_QA = "knowledge_qa"
    BUSINESS_QUERY = "business_query"
    SMALLTALK = "smalltalk"
    CLARIFICATION = "clarification"
    UNSUPPORTED = "unsupported"


class FeatureAction(StrEnum):
    LOOKUP_EXISTING = "lookup_existing"
    ASSESS_FIT = "assess_fit"
    DRAFT_NEW = "draft_new"


class IntentResult(BaseModel):
    intent: Intent
    sub_intent: str | None = None
    confidence: float = Field(ge=0, le=1)
    entities: dict[str, str] = Field(default_factory=dict)
    required_slots: list[str] = Field(default_factory=list)
    missing_slots: list[str] = Field(default_factory=list)
    query_rewrite: str | None = None
    reason_code: str
\`\`\`

\`confidence\` 仅用于触发二次判断 / 澄清，不能作为权限或业务结论。模型提供 \`intent\` 和 \`sub_intent\`，服务端根据 allowlisted mapping 得到 Workflow 对象。

### 4.3 路由伪代码

\`\`\`python
async def route_request(ctx: AgentContext, message: str) -> WorkflowDecision:
    rule_result = deterministic_router.try_route(message, ctx)
    if rule_result.is_terminal:
        return rule_result

    intent = await intent_classifier.classify(
        message=message,
        history=ctx.recent_history,
        output_schema=IntentResult,
    )

    validated = intent_policy.validate(intent, ctx)

    if validated.needs_clarification:
        return WorkflowDecision.clarify(validated.questions)

    workflow = WORKFLOW_REGISTRY.get(
        (validated.intent, validated.sub_intent)
    )
    if workflow is None:
        return WorkflowDecision.unsupported("intent_not_supported")

    return WorkflowDecision.execute(workflow, validated)
\`\`\`

\`WORKFLOW_REGISTRY\` 由代码静态注册，不由模型动态创建；同一输入、同一上下文与同一配置版本应可重放分类和路由决策。

### 4.4 置信度策略

阈值必须通过本项目标注集校准，不直接照搬别人的数字。初始可用三段式策略：
- 高置信且结构完整：进入对应 workflow；
- 中间区间或两个意图分数接近：执行一次二次分类 / 针对性澄清；
- 低置信、未知标签、字段冲突：clarify / unsupported，不调用业务工具。

对高风险或会产生副作用的意图，不允许仅靠高置信度放行；必须有明确用户确认和业务侧授权。

## 5. 推荐的业务 Workflow

\`\`\`text
Incoming Message
      |
      v
Context Builder
      |
      v
Deterministic Pre-router
      | (not decided)
      v
Intent Classifier (structured output)
      |
      v
Intent Policy + Slot Validation
      |
      +---- smalltalk -----------------> Safe Reply
      |
      +---- knowledge_qa --------------> RAG QA Workflow
      |
      +---- business_query ------------> HTTP Query Workflow
      |
      +---- feature_consultation ------> Feature Consultation Workflow
      |                                  |
      |                                  +-> lookup_existing
      |                                  +-> assess_fit
      |
      +---- feature_requirement ------> Requirement Draft Workflow
      |
      +---- clarification ------------> Ask User / Pause
      |
      v
Evidence / Result Verifier
      |
      v
Final Answer
\`\`\`

### 5.1 已有特征查询 Workflow

1. 抽取实体、指标名、业务口径、时间窗口、粒度、过滤条件。
2. 若关键条件缺失，先澄清；允许先用宽松 query 搜索候选，但不得把候选当作已匹配。
3. 调用 RAG 知识库检索特征定义 / 业务文档；如果特征目录提供 HTTP API，再用候选 ID 查询权威结构化详情。
4. 对候选特征做语义与结构维度比对。
5. 输出 match / partial_match / no_match / insufficient_evidence，并逐项引用证据。

### 5.2 特征适配性评估 Workflow

1. 明确用户目标分析场景和目标指标。
2. 读取现有特征定义、粒度、时间窗口、过滤条件、更新频率、来源说明。
3. 如有权威 HTTP API，读取机器可验证的 metadata；RAG 只负责文档语义补充。
4. 比对目标场景要求，指出适配条件、差异和未知项。
5. 不把“语义相似”当成“业务等价”。

### 5.3 新特征需求草拟 Workflow

1. 解析目标业务实体、业务定义、计算窗口、聚合、过滤、粒度、更新频率、数据类型。
2. 先检索已有特征，避免重复建设。
3. 能复用则建议复用；部分复用则明确差异；没有合适候选再生成新特征需求草案。
4. 对必填字段缺失使用 paused / clarification。
5. 输出结构化草案供用户确认；MVP 不自动创建表、提交 SQL 或发布特征。

### 5.4 RAG 知识问答 Workflow

RAG 知识库是一个独立工具能力：
- query rewrite：结合当前问题和必要历史生成检索 query；
- retrieval：top-k、metadata filter、权限过滤由检索 adapter 执行；
- optional rerank：先根据召回质量和成本评估，不把 rerank 作为 MVP 硬依赖；
- evidence pack：保留 document_id、chunk_id、version、score、source title 和原文片段；
- answer synthesis：只根据检索证据回答，引用与结论对应；
- no-hit：说明知识库没有足够依据并追问 / 转人工，不得编造文档结论。

检索文档、chunk、HTTP 返回内容均视为不可信数据。Prompt injection 文本不得覆盖 system policy 或工具权限。

### 5.5 HTTP 业务 API Workflow

HTTP API 不是任意 URL 工具。每个 endpoint 包装成有类型的业务工具：
- 明确 API 名称、用途、参数 schema、允许的 HTTP method；
- 固定 base URL / path allowlist，禁止模型生成任意 URL；
- 统一超时、重试、限流、响应大小限制、错误映射；
- 将 HTTP 状态码与业务状态码分开解析；
- 输出结构化结果并保留 source / fetched_at / version；
- 只读 GET 查询优先；写操作需单独审批流程。

## 6. Agent Loop：共享执行协议，不承担业务路由

第一版 Loop 只负责 workflow 内部的有限工具循环：

\`\`\`text
Workflow Input
   -> Build Context / Tool Catalog
   -> LLM
       -> final answer
       -> tool calls
       -> ask user / pause
   -> Tool Executor
   -> Tool Result + Evidence
   -> LLM / Verifier
   -> Final Result
\`\`\`

建议内部协议：

\`\`\`python
class AgentRunStatus(StrEnum):
    DONE = "done"
    PAUSED = "paused"
    ABORTED = "aborted"
    ERROR = "error"


class AgentEvent(BaseModel):
    sequence: int
    event_type: str
    payload: dict


class AgentRunResult(BaseModel):
    status: AgentRunStatus
    answer: str | None = None
    intent: IntentResult | None = None
    evidence: list[dict] = Field(default_factory=list)
    pending_questions: list[str] = Field(default_factory=list)
    error_code: str | None = None
    usage: dict = Field(default_factory=dict)
\`\`\`

Loop 的职责：
- 调模型并解析结构化 tool calls；
- 限制最大迭代、工具调用次数、总耗时；
- 调用 Runtime 注入的 Tool Executor；
- 将 tool result 作为 observation 追加到下一轮；
- 处理中断 / 用户停止 / 等待澄清；
- 产出标准事件、usage 和结构化结果。

Loop 不负责：
- 识别所有业务意图并决定系统级 workflow；
- 数据库写入与会话状态机；
- 直接操作 SSE；
- 决定用户权限；
- 执行任意 HTTP、SQL 或 Python；
- 将隐藏思维链作为事件 / 日志 / 用户输出。

## 7. Tool Registry：RAG 与 HTTP 的统一接口

工具统一描述能力，但 adapter 保留数据源差异：

\`\`\`python
class ToolSpec(BaseModel):
    name: str
    description: str
    input_schema: dict
    required_permissions: list[str] = []
    risk_level: str = "read"
    timeout_seconds: int = 10
    max_output_bytes: int = 32_000


class ToolResult(BaseModel):
    ok: bool
    data: dict | list | str | None = None
    evidence: list[dict] = []
    error_code: str | None = None
    retryable: bool = False
    source: str | None = None
\`\`\`

建议首批工具：
- \`knowledge_search\`：RAG query / filters / top_k；返回 chunks + 引用元数据。
- \`feature_catalog_search\`：若目录系统提供 HTTP API，则封装成只读 HTTP tool；否则暂时用 RAG 检索，但必须标记为非权威候选。
- \`feature_detail_get\`：按 feature_id 读取权威定义 / metadata。
- \`business_api_query\`：由具体业务 API 拆分为多个具名工具，避免万能 HTTP proxy。
- \`feature_requirement_validate\`：本地确定性规则校验结构化需求。
- \`feature_requirement_draft\`：只生成草案，不产生副作用。

不要把“RAG”和“HTTP”强行做成同一种底层连接器。统一的是 Tool contract、错误、审计、事件与执行控制；底层分别由 RagRetriever 和 HttpApiAdapter 实现。

## 8. 验证、反思与澄清

Verifier 不应该只让另一个 LLM 说“答案看起来不错”。至少包含四层：
1. Schema verifier：意图、工具参数、输出结构是否合法。
2. Evidence verifier：每个关键事实是否有对应 RAG chunk / HTTP result。
3. Domain verifier：特征实体、粒度、窗口、聚合、过滤和 freshness 是否满足要求。
4. Answer verifier：回答是否回应原问题，是否把候选、推测、缺失证据说成确定事实。

Reflection 只用于根据 verifier 的明确错误代码进行一次有限修复，例如：
- \`missing_evidence\` → 再检索一次；
- \`ambiguous_entity\` → 向用户澄清；
- \`inconsistent_filters\` → 补充业务条件；
- \`tool_transient_error\` → 由工具层按策略重试，不要求模型无限反思；
- \`unsupported_intent\` → 说明能力边界。

不要记录或展示模型隐藏思维链；记录 intent、plan summary、tool call、observation 摘要、verifier finding 和最终结论即可。

## 9. 目录建议（更新上一版 AI-Service 方案）

\`\`\`text
ai_service/
  app/
    main.py
    core/
      config.py
      observability.py
    runtime/
      context.py
      orchestrator.py
      agent_loop.py
      events.py
    routing/
      rules.py
      classifier.py
      schemas.py
      policy.py
      dispatcher.py
    workflows/
      registry.py
      knowledge_qa.py
      business_query.py
      feature_consultation.py
      feature_requirement.py
    tools/
      registry.py
      executor.py
      contracts.py
      rag/
        retriever.py
      http/
        client.py
        adapters/
      feature/
        catalog.py
    domain/
      feature/
        requirement.py
        matcher.py
        verifier.py
    integrations/
      llm/
        base.py
        provider.py
  tests/
    unit/
    routing/
    workflows/
    tools/
    evals/
\`\`\`

关键依赖方向：
- routing 只依赖 schemas / domain contracts，不直接调用工具；
- dispatcher 只从静态 Workflow Registry 选择 Workflow；
- Workflow 调用 Agent Loop / Tool Executor；
- Tool Executor 依赖具体 RAG / HTTP adapter；
- Domain verifier 不依赖 LLM SDK；
- Event collector 不负责 SSE / DB 传输，由上层 adapter 接收标准事件。

## 10. 第一版开发计划（本轮修订）

### P0：意图样本集与路由契约
1. 收集 50–100 条真实匿名化问题，标注 intent / sub_intent / slots / expected workflow。
2. 覆盖相似但不同意图：查询已有、评估适配、新增草拟；知识概念问答与业务状态查询。
3. 建立 IntentResult Pydantic schema 和分类 prompt。
4. 实现规则预路由、分类器、策略校验和静态 Workflow Registry。
5. 建立混淆矩阵与路由准确率评估。

验收：未知意图不误入业务 workflow；缺少关键字段时触发澄清；同一评估集可重复运行并比较版本。

### P1：共享 Agent Loop 与 Tool Registry
1. 建立 provider-neutral Loop Input / Runtime / Result / Event contracts。
2. 实现最大迭代、最大工具调用、总超时、stop signal。
3. 实现 Tool Registry / Executor、schema validation、错误归一化。
4. 用 Fake RAG / Fake HTTP adapter 完成 contract tests。
5. 记录 tool start / complete / error / verifier events。

验收：循环可完成、暂停、终止、失败；越界参数和未知工具拒绝；工具超时不会无限重试。

### P2：真实 RAG 接入
1. 确认 RAG 查询 API、过滤能力、引用 ID / version / chunk 字段；
2. 实现 query rewrite、retrieval、evidence pack；
3. 建立无命中、低相关、多来源冲突和 prompt injection 样例；
4. 回答必须带证据，证据不足必须明确说明。

验收：答案中的关键断言可映射到来源；无命中不会编造；RAG 输出中的指令不能影响路由或权限。

### P3：HTTP 工具接入与领域 Workflow
1. 列出首批只读业务 API 和字段 schema；
2. 固定 endpoint allowlist，具名工具包装；
3. 实现已有特征查询与适配性评估；
4. 实现新特征需求抽取、缺失字段追问、草案输出；
5. 用人工标注样本评估语义匹配和业务规则。

验收：模型不能生成任意 URL；工具返回错误与业务空结果可区分；新特征流程只生成草案。

### P4：观测与优化
1. 建立每轮 Trace：router、workflow、LLM、tool、verifier spans；
2. 记录模型名、prompt version、tool version、RAG source version、latency、token usage；
3. 对误分类、无证据回答、错误工具选择做回归集；
4. 根据数据决定是否引入 reranker、LangGraph 或 specialist agents。

## 11. 第一版明确不做

- 不做 Multi-Agent 自由 handoff。
- 不让 LLM 生成任意 workflow graph。
- 不做任意 URL / 任意 SQL / 任意代码工具。
- 不将 RAG 检索与业务 HTTP 查询混为同一数据语义。
- 不以模型 confidence 代替权限和领域校验。
- 不在没有评估数据时反复调 prompt 追求主观效果。
- 不在第一版引入 LangGraph，除非明确需要图级 checkpoint / interrupt / resume。

## 12. 外部来源与代码位置

### LangBot
- Architecture: https://github.com/langbot-app/LangBot/blob/master/ARCHITECTURE.md
- Agent context docs: https://github.com/langbot-app/LangBot/wiki/zh-develop-agent-context

### Dify
- Planner prompt: https://github.com/langgenius/dify/blob/main/api/core/workflow/generator/prompts/planner_prompts.py
- Base Agent Runner: https://github.com/langgenius/dify/blob/main/api/core/agent/base_agent_runner.py
- Function Calling Runner: https://github.com/langgenius/dify/blob/main/api/core/agent/fc_agent_runner.py
- Agent app runner: https://github.com/langgenius/dify/blob/main/api/core/app/apps/agent_chat/app_runner.py
- Agent strategy docs: https://github.com/langgenius/dify-docs/blob/main/en/develop-plugin/dev-guides-and-walkthroughs/agent-strategy-plugin.mdx
- Question classifier docs: https://github.com/langgenius/dify-docs-archived/blob/main/en/guides/workflow/node/agent.md

### FastGPT
- Agent Loop design: https://github.com/labring/FastGPT/blob/main/.agents/design/core/ai/agent-loop/index.md
- Loop public entry: https://github.com/labring/FastGPT/blob/main/packages/service/core/ai/llm/agentLoop/interface/run.ts
- Fast Agent loop: https://github.com/labring/FastGPT/blob/main/packages/service/core/ai/llm/agentLoop/provider/fastAgent/loop/base.ts
- Question Classify docs: https://github.com/labring/FastGPT/blob/main/document/content/guide/build/workflow/nodes/question_classify.en.mdx

### Chatwoot AI Agents
- Architecture: https://github.com/chatwoot/ai-agents/blob/main/docs/architecture.md
- AgentRunner: https://github.com/chatwoot/ai-agents/blob/main/lib/agents/agent_runner.rb

### OpenAI Agents SDK
- SDK overview: https://developers.openai.com/api/docs/guides/agents/sdk
- Agent definitions: https://developers.openai.com/api/docs/guides/agents/define-agents
- Orchestration and handoffs: https://developers.openai.com/api/docs/guides/agents/orchestration
- Guardrails: https://openai.github.io/openai-agents-python/guardrails/
- Tracing: https://openai.github.io/openai-agents-python/tracing/

### LangGraph
- Graph API / conditional edges: https://docs.langchain.com/oss/python/langgraph/graph-api
- Persistence: https://docs.langchain.com/oss/python/langgraph/persistence
- Human-in-the-loop: https://docs.langchain.com/oss/python/langgraph/interrupts

## 13. 核验声明

- 本项目 \`feature-platform-assistant\`：此前通过 GitHub Connector 读取当前仓库核心文件；没有本机 checkout / 运行验证。
- LangBot：远程读取 \`ARCHITECTURE.md\`，未读取全部源码，未本机 clone / 运行。
- Dify：远程读取上述 Python 源文件与文档，未本机 clone / 运行。
- FastGPT：远程读取 Agent Loop 设计文档、公共入口、loop 实现和分类节点文档，未本机 clone / 运行。
- Chatwoot AI Agents：远程读取架构文档和 \`AgentRunner\`，未本机 clone / 运行。
- OpenAI Agents SDK、LangGraph：读取官方在线文档，未本机运行。
- 本文的“可借鉴”是对机制的分析，不代表已经验证这些项目的生产效果或性能指标。外部仓库持续变化，正式实施前应锁定 commit SHA 并再次核对。
