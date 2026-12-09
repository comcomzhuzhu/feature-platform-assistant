# Agent 运行时选型规范

> 状态：**现行**（当前态专题文档）。§1 结论已于 2026-12-09 裁决并收敛：
> **理解层采用 LLM 结构化命令生成 + 确定性策略层，执行层保留现有 Phase 状态机，不引入 Agent 工具循环**
> （详见 §12）。2026-12-08 提案中「普通问题默认 LLM 理解」的部分已并入 §12，
> 「有界只读单 Agent 工具循环」的部分**未采纳**。
> 阶段 0 网关 tool calling 实测已完成（`deepseek-chat` 两轮 HTTP 200）。
> 代码现状：路由仍由规则分类器决定（`driver.py` 的 `classify(request.question)`）；
> `ai_service/runtime/understanding.py` 已接线但**默认关闭、不进路由**。存在性/权限/claims 门禁不得放松。
> 适用范围：`ai_service/` 运行时，以及后续任何新增 Agent 能力的选型决策。
> 关联文档：[AI_SERVICE.md](AI_SERVICE.md)（当前态实现）、[DESIGN.md](DESIGN.md) §7、[HANDOFF.md](HANDOFF.md)、[review/qoder/20261208-qoder-ai-service-architecture-review.md](../review/qoder/20261208-qoder-ai-service-architecture-review.md)
> 维护要求见 §10。本文件与代码冲突时，以代码与 `AI_SERVICE.md` 为准，并在本文件标注「待确认」。

---

## 1. 结论

| 项 | 结论 |
| --- | --- |
| 当前选型 | **执行层**：自研确定性状态机（Phase FSM）+ 直线 Python 控制流，模型只做「证据 → claims」；**理解层（已裁决、待接线）**：LLM 结构化命令生成 + 确定性策略层，规则分类器保留为快路径与 fallback（§12） |
| 不选 | ReAct（自由循环）、Multi-Agent、模型自选工具/流程、**Agent 工具循环（含「有界只读单 Agent」）** |
| 暂不引入 | LangGraph（显式图）、Temporal（持久化编排）、Plan-and-Execute、Pydantic AI / OpenAI Agents SDK |
| 换框架条件 | 仅当 §8 的**可观测触发条件**出现时重新评估，不凭直觉更换 |
| 已知的"名义状态机"缺口 | `assert_transition` 对 FINALIZE 放行（`ai_service/runtime/phases.py:42-47`）、GATHER 自环不发 `PHASE_CHANGED`（`driver.py` 的 GATHER 切换在 `_drive` 分支，行号已漂移，按符号定位）、`gather_rounds` 为死字段（`driver.py` 的 `_RunState.gather_rounds`）——见评审 P1-6 |

---

## 2. 术语与范式

| 范式 | 控制流归属 | 核心特征 |
| --- | --- | --- |
| **ReAct** | 模型 | `思考 → 行动 → 观察` 循环；模型决定下一步调什么工具，直到不再调用 |
| **Plan-and-Execute** | 模型（规划）+ 代码（执行） | 先一次性产出步骤计划，再逐条执行；规划与执行可用不同模型 |
| **显式状态机 / 确定性管线（FSM）** | 代码 | 冻结的状态转移表 + 直线控制流；预算、权限、结束条件全部由代码决定 |
| **图框架（LangGraph 等）** | 代码 | 在状态机之上提供 checkpoint、interrupt/resume、条件路由、并行分支、子图、time travel |
| **持久化编排（Temporal 等）** | 代码 | 跨进程/跨小时/跨天的持久化工作流，保证最终一致与重试语义 |
| **RAG pipeline** | 代码 | 检索 → 重排 → 生成 → 引用；无 agent 循环 |
| **混合** | 代码为主 | 外层 FSM/图保证结构与预算，内层单节点用**受限** ReAct 处理不确定性 |

---

## 3. 核心原则：模型是策略生成器，Runtime 才是状态机

ReAct 的最小循环可以写成：

```text
decision_t      = LLM(context_t, tool_schemas)   # 模型只产出"下一步决策"
if decision_t is Action:
    observation_t = execute(decision_t)          # 真正执行的是 Runtime
    context_{t+1} = context_t + decision_t + observation_t
else:
    return final_answer
```

- **模型 = 策略生成器（policy）**：给定上下文输出结构化的"下一步意图"（调哪个工具、填什么参数，或给出答案草稿）。它是无状态的条件概率函数，**不持有状态、不保证循环终止、不保证预算、不保证权限**。
- **Runtime = 状态机（state machine）**：持有状态、决定"下一步允许做什么"、执行工具、校验结果、控制步数/超时/权限/结束条件、持久化事件。

**推论**：只要系统要求「控制流可枚举、失败可归因、预算可预测、答案可追责」，控制流就必须放在 Runtime 的显式结构里，而不是放进模型的自由循环。两种范式的差别只是**模型被允许决策的粒度**：

- ReAct：模型决策「下一步做什么」（控制流交给模型）；
- 本项目：模型只决策「从这些证据里能抽出哪些事实」（控制流留给代码）。

---

## 4. 决策清单（按顺序问）

1. **步骤能否预先枚举？** 能 → 状态机/普通代码（不必框架）；不能 → ReAct 或 Plan-and-Execute。
2. **是否需要中断与恢复 / 人工介入？** 是 → 图框架（checkpoint / interrupt / resume）。
3. **是否需要跨进程、跨小时持久化？** 是 → Temporal，或「图框架 + 持久化存储」。
4. **是否要求逐句可验证 / 可审计？** 是 → 确定性管线 + claims/citations（**ReAct 直接出局**）。
5. **工具/步骤规模是否超出 ReAct 舒适区？** 是 → Plan-and-Execute（规划与执行模型分离，成本可控）或显式图。
6. **预算是否硬约束？** 是 → 状态机（预算可预测）；ReAct 只能靠外部硬截断，截断即半成品答案。

---

## 5. 任务 → 选型对照

| 任务类型 | 推荐 | 理由 |
| --- | --- | --- |
| 一次性问答、单轮工具调用 | 轻量 ReAct / 直接调模型 | 无状态、无分支 |
| 探索型排障、开放域调研、代码修复 | ReAct（配步数/预算上限） | 路径取决于中间发现，不可预枚举 |
| 流程可枚举的客服/业务办理 | **确定性状态机** | 可预算、可归因、可验证 |
| 需人工审批、可中断恢复 | **图框架** | interrupt / resume 是其独门价值 |
| 长流程、跨天、需最终一致 | Temporal / 图 + 持久化 | 状态持久化与重试语义 |
| 多源并行采集 + 汇总 | 图框架并行分支 | 串行 ReAct 延迟高 |
| 高风险结论（存在性、合规、金额） | 确定性管线 + 权威数据源 | 否定结论不能由模型生成 |
| 纯检索问答 | RAG pipeline | 不需要 agent 循环 |

---

## 6. 各范式适用边界与失效模式

| 范式 | 适用 | 失效模式 |
| --- | --- | --- |
| ReAct | 探索型、步骤不定、工具调用频繁 | 每轮把完整历史塞回上下文，token 随轮次线性增长；易局部最优或死循环；缺全局计划 |
| Plan-and-Execute | 步骤可预先枚举、需要成本分层 | 计划生成后僵化，环境变化需重规划机制 |
| 显式状态机 | 流程可枚举 + 高风险 + 需审计 + 需确定性归因 | 表达力受限；新增能力必须改代码与契约 |
| 图框架 | 有状态、有分支、需恢复/人工介入/并行 | 引入状态持久化与一致性负担；无中断需求时收益低 |
| Temporal | 跨小时/跨天、需最终一致 | 运维与心智负担重 |

> 经验边界（**外部博客经验值，未逐条核验**）：ReAct 舒适区约 ≤5 步 / ≤10 个工具；超出后应考虑 Plan-and-Execute 或显式状态机。

---

## 7. 本项目现状与选型理由

### 7.1 现状证据

> 行号核对于 2026-12-09；行号会随实现漂移，**符号名优先**，行号只当入口。

- **未使用任何 agent 框架**：`ai_service/` 第三方依赖仅 `fastapi / httpx / pydantic / pydantic-settings`；`langchain / langgraph / openai SDK` 等零引用（可 grep 复核）。`model_builder.py` 的「OpenAI 兼容」是自建 httpx 调用。
- **状态机**：`runtime/phases.py:25-35` 冻结转移表；`assert_transition`（`:42-47`）守卫；`validate_phase_graph()`（`:50-82`）启动校验。
- **预算**：`settings.py:23-28`（20s / 模型 2 / 工具 4 / 修复 1）；`driver.py:193-200` 取 `request.deadline_at` 与本地预算的较小值。
- **模型权限**：不做 tool-calling（`model_builder.py:296-306` 请求体仅 system/user/temperature/response_format）；EXISTENCE 禁止模型输出（`:35-45`）。
- **可验证性**：`contracts/claims.py` 校验 + 服务端 renderer（`render_outcome` 在 `claims.py:1127` 起；字段级校验在 `:960` 与 `:1108-1123`）；AI 出口与 Session 结算双重 verify（`feature_assistant/services/run_service.py:700-703`）。
- **高风险否定结论**：`catalog.py:114-122` 严格区分 `not_found` 与 `insufficient_coverage`；存在性结论 `allow_repair=False`（`driver.py:1155`）。
- **事件/取消/幂等**：`event_sink.py`（durable ack）、`cancellation.py:84-95`（租约 fail-closed）、`attempt_registry.py`（进程内并发闸门）。
- **已接线但默认关闭**：`ai_service/runtime/understanding.py`（LLM 结构化理解 shadow，`app.py` 与 `driver.py` 已接线，开关见 `settings.py` 的 `agent_understand_shadow_enabled`）；`ai_service/gateway_probe.py`（阶段 0 网关能力探针）。两者都不参与路由。

### 7.2 为何不选 ReAct

1. **动作空间不可控**：工具是具名、类型化、受限能力 + 六道权限闸门（`tools.py:110-138`）；模型自选工具会把权限判定从「代码可审计」退化为「模型可绕过」（`discuss/20261203-agent-runtime-final-decision.md:23`、`20261203-agent-routing-research.md:515-517`）。
2. **预算不可预测**：20s / 模型 2 / 工具 4 / 修复 1 的硬预算下，ReAct 只能硬截断 → 半成品答案。
3. **失败不可归因**：ReAct 的失败是「某一步判断错了」，需回放整条自由轨迹；Phase 管线天然给出 Phase + error_code（`app.py:149-171` 与 `:191` 起的 execute 入口与错误映射）。
4. **否定结论不安全**：模型会把「没检索到」说成「不存在」；仓库明确列为不建议（`discuss/20261205-ai-agent-architecture-research.md` §1）。
5. **答案不可逐句追责**：自由文本无法绑定 `evidence(source_id, source_version, trust)`。
6. **成本与错误放大**：每轮把完整历史塞回上下文，token 随轮次线性增长；`final-decision.md:16` 以「不可审计、不可预算、错误放大」否决自由 ReAct 与 Multi-Agent。

### 7.3 为何暂不引入 LangGraph / Temporal

- 一次 attempt 必须在 20s 内终结，重试由 Session 侧调度**新 attempt**（`run_service.py:1181-1195`）；图级 checkpoint / interrupt / time travel 在此场景是负资产（增加状态持久化与一致性负担，却不产生收益）。仓库裁决见 `final-decision.md:142`、`20261205-ai-agent-architecture-research.md` §11（「放弃图 time travel 和通用 interrupt」）。
- Temporal 的价值在跨小时/跨天的持久化编排，本项目当前无此需求。

### 7.4 若将来上图框架的约束

**上图框架 ≠ 上 ReAct。** 若触发 §8 条件而引入 LangGraph，必须：

- 把现有 Phase 表**映射为节点与边**（保留控制流确定性），而不是引入 `create_agent` 式的自由循环；
- 保留：工具权限闸门、预算上限、claims×evidence 校验与 renderer、事件 durable ack、租约 fail-closed；
- 新增能力必须同步更新 `docs/AI_SERVICE.md`、新增 `discuss/` 记录、`CODE_GUIDE.md` 登记、补测试并跑通 ruff/pytest（见 `AGENTS.md` §2）。

---

## 8. 换框架的触发条件（可观测事实）

不要凭感觉更换架构。仅当出现以下事实时重新评估：

1. 意图误判率**长期高于阈值**，且规则修补成本超过模型分类（此时应先升级 intent 到 embedding/LLM + shadow 模式，而不是上 ReAct）；
2. 出现**真正需要多轮自主探索**的业务（如跨多数据源诊断排障），步骤数无法预先枚举；
3. 出现需要**人工审批中断与恢复**的长流程（图级 checkpoint/interrupt 才有价值）；
4. 工具数量增长到必须让模型在**受限集合**里自主选择下一步（仍须保留权限闸门与预算上限）；
5. 出现跨小时/跨天且需最终一致的工作流（评估 Temporal）。

在此之前，**任何「让模型更自主」的改动都应视为风险而非能力**。

---

## 9. 常见反例（两者都不该用）

| 任务 | 更合适的方案 |
| --- | --- |
| 确定性业务流程（审批、履约、计费） | 普通代码 / 工作流引擎；不必 agent 循环 |
| 纯知识问答 | RAG pipeline（检索 + 重排 + 生成 + 引用） |
| 定时批处理 | 调度器 + 普通任务 |
| 需要严格事务一致性的写操作 | 服务端事务 + 幂等键；不要交给模型决策 |

---

## 10. 维护要求

- 本文件属「当前态专题文档」，与代码不一致时**就地修正**并保持 §7.1 证据行号有效。
- 任何选型变更（新增框架、改变模型权限、放宽预算或工具权限）必须：新增 `discuss/YYYYMMDD_topic.md`、在 `docs/CODE_GUIDE.md` 登记、补测试、跑通 `ruff check` 与 `pytest`（`AGENTS.md` §2）。
- 外部结论必须给来源与核验状态（`AGENTS.md` §3）；不确定的写「待确认」。

---

## 11. 参考来源与核验状态

**内部（已核验，仓库内可查）**

- `discuss/20261203-agent-runtime-final-decision.md`（裁决：否决自由 ReAct / Multi-Agent / LangGraph / Temporal；工具为具名类型化受限能力）
- `discuss/20261203-agent-routing-research.md`（路由与 Agent Loop 机制调研；`:65` 未识别类别必须 unknown/clarification；`:515-517` 模型不得生成任意 workflow/URL/SQL）
- `discuss/20261205-ai-agent-architecture-research.md`（Agent 工作流/RAG/目录/引用校验/评测分阶段建议）
- `docs/AI_SERVICE.md`（当前态实现与限制）
- `review/qoder/20261208-qoder-ai-service-architecture-review.md`（架构方向论证、缺口与开卡建议）
  —— **部分过期**：其 P0-1「`tools.py` 硬编码 `Coverage(complete=False)`」已被 coverage 三态归一化取代
  （`tools.py` 的 `normalize_rag_coverage`），已在该文件顶部加更正注记。
- `discuss/20261208-single-agent-runtime-selection.md` —— **部分未采纳**：工具循环部分否决，
  「LLM 理解 + 确定性 Dispatcher」部分并入 §12。
- `discuss/20261208-intent-routing-review.md` —— **已收敛**：「规则前置 + 按需语义理解」
  改为 §12 的「默认 LLM 理解 + 确定性策略层 + 规则快路径/fallback」。
- `discuss/20261209-intent-lookup-fix-and-shadow-followup.md`（任务卡 C 执行记录：B4 门禁解除、aspects 多标 40%、20s 预算超限）

**外部（服务台 / 内部聊天场景的架构对照，2026-12-09 检索；官方文档优先）**

- [Rasa CALM](https://rasa.com/docs/learn/concepts/calm) 与 [Command Generator](https://rasa.com/docs/pro/customize/command-generator/)：
  LLM 只产结构化命令，业务逻辑在确定性 Flows；HumanHandoff 是一等命令。
- [Dialogflow CX data store handler](https://docs.cloud.google.com/dialogflow/cx/docs/concept/data-store/handler)：
  无有效答案返回 fallback 且**不带 snippets**；`grounding_confidences` + 检索前 `filter`。
- [ServiceNow Now Assist Guardian FAQ](https://www.servicenow.com/community/now-assist-articles/now-assist-guardian-faq/tac-p/3190476)
  与 [AI Agents FAQ](https://www.servicenow.com/community/now-assist-articles/ai-agents-faq-and-troubleshooting/tac-p/3207986/highlight/true)：
  防护默认 log-only 再 enforce；recursion limit + kill switch；工具数量驱动计费。
- [Dify Agent node](https://docs.dify.ai/en/guides/workflow/node/agent)：Max Iterations 硬限。
- [AWS — Evaluating AI Agents: A production blueprint](https://aws.amazon.com/blogs/machine-learning/evaluating-ai-agents-a-production-blueprint-with-strands-and-agentcore/)：
  shadow ≥4h / 2% 偏差 → A/B 5% → 100%；告警线 hallucination >5%、cost >2x、P50 >5s；**gate on pass^k**。
- [AI Agent Human Handoff: Patterns, Confidence Thresholds](https://zylos.ai/research/2026-01-30-ai-agent-human-handoff/)：
  按意图风险分层设阈值，不用单一全局置信度。

**外部（博客/二手资料，仅作选型边界参考，未逐条核验）**

- [Agent 运行时循环与状态机：手写可控执行引擎](https://blog.csdn.net/qq_45657541/article/details/171494305)
- [2026 年 AI Agent 生产级落地指南](https://m.blog.csdn.net/weixin_31499265/article/details/167160191)
- [从 ReAct 循环到 LangGraph 状态机的架构实践](https://blog.csdn.net/yonggeit/article/details/167768388)
- [ReAct Agent 从原理到实现](https://juejin.cn/post/7704984496044228623)
- [结构化输出与 Function Calling 工程化](https://blog.csdn.net/qq_31142761/article/details/167038002)

> 核验状态说明：上述外部链接用于说明范式边界与经验值（如 ReAct 舒适区），**未与官方文档逐条比对**；若要把某条外部结论作为实现依据，需先核验并在本文件更新核验状态。

---

## 12. 2026-12-09 架构裁决：理解层换 LLM 结构化命令，执行层不变

### 12.1 裁决

| 层 | 决定 | 约束 |
| --- | --- | --- |
| 理解层 | **LLM 结构化命令生成**（`ConversationUnderstanding` 形态）：只输出服务端枚举与槽位 | **不得**输出工具名、URL、SQL、权限码、workflow 名或任何「存在/不存在」结论 |
| 策略层（待建） | 确定性代码：命令 → 静态 workflow 映射、aspects 白名单过滤、按风险分层阈值、缺主体/多名称澄清 | 不交给模型判定 |
| 执行层 | 保持现有 Phase 状态机 + 目录/RAG 只读工具 + 静态调用顺序 | **不引入 Agent 工具循环** |
| 校验与渲染 | 保持 claims×evidence 校验 + 确定性 renderer + Session 唯一结算 | 不变 |
| 存在性 | 只认权威目录 + 完整 coverage + 快照版本 | 不变；RAG 无命中不能推出不存在 |

规则分类器**保留**为快路径（问候、显式命令、候选选择回调、高精度存在性句式）与 fallback，不做长期双轨。

### 12.2 依据（本项目实测）

口径：以下均为「该窗口 70 条普查 + LLM 预标注经甲方复核」，**不是线上误判率或长期趋势**；
窗口内 25/70 为 6 个问题重复，另有 12 条问候、4 条噪声；金标与 shadow 均由 LLM 产出，存在共享偏差。

- 同一份 70 条金标：规则 any_mismatch 0.4714（T1 修复后 0.4429）、task macro-F1 0.59、域外召回 0/9、
  应澄清未澄清 10/12、`lookup` 召回 0/2；LLM 结构化理解 task 0.829、aspects 召回 1.000、
  forbidden 违规 0、feature_ref 21/21、澄清 0.929、域外 0.929、存在性漏判 0/5。
- A2' 构造集（216 行）：改写一致率 0.8476；25 处偏离中 21 处判为分类器缺陷；
  按改写类型偏离率 `alternate` 47.4%、`scope` 42.3%，`whitespace` / `zero_width` 为 0。
- 规则维护成本：19 轮独立评审落在同一面，`intent.py` 已 831 行仍在漏。
- 网关能力：`deepseek-chat` 两轮 tool calling 通过；shadow P50 682ms / P95 1029ms。

### 12.3 业界对照（服务台 / 内部聊天）与映射

- **理解与执行分离**：Rasa CALM 的 LLM 只产结构化命令，业务逻辑在确定性 Flows；ServiceNow 是 topic
  （确定性）优先、未命中才交 AI Agent。→ 对应本裁决的理解层 + 策略层 + Phase 状态机。
- **「无证据」是独立状态，不是低分答案**：Dialogflow CX data store 在无有效答案时返回 fallback 且
  **不带 snippets**。业界**没有**任何一家做到「权威目录 + 快照版本 + coverage」的存在性语义
  → 我们的存在性设计更强，**必须保留**。
- **防护分层、默认 log-only 再 enforce**：ServiceNow Guardian / Control Tower 的输出扫描是确定性的，
  不额外调 LLM。→ 对应策略层过滤，而不是靠 prompt 收敛。
- **人工接管是一等指令**：Rasa `HumanHandoffCommand`、Dialogflow 自动生成 escalate 意图、
  Chatwoot `@handoff` + Audience/Schedule 门控。→ 见 §12.4 缺口 2。
- **循环与成本硬限 + 门禁化**：Dify Max Iterations；ServiceNow recursion limit + kill switch；
  AWS 给出 shadow ≥4h / 2% 偏差 → A/B 5% → 100% 的门禁与告警线，并强调 **gate on pass^k**。
  → 见 §12.5。

**明确不适合本项目**：ReAct / 自由工具循环作主链路（与「存在性只认目录」冲突，且延迟叠加不可接受）；
用 RAG 相似度阈值判存在性；多 Agent 作默认形态；整体换成 Dify / FastGPT / LangBot
（缺 claims×evidence 校验、确定性 renderer、Session 唯一结算与目录语义）；
只靠工具白名单防越权（应在**检索前**做权限/范围过滤）。

### 12.4 接路由前必须补的三个缺口

1. **策略层 aspects 过滤**：任务卡 C 实测 aspects 精确率 0.6234、多标 40%（`usage` 17 次），
   超过 20% 阈值 → 必须在策略层过滤，不能只靠 prompt。
2. **handoff 一等命令**：当前 `driver.py` 无 HANDOFF 产生分支，转人工不是模型可发出的命令。
3. **预算与门禁**：20s 总预算 vs P95 叠加 24.03s、全超时 26s，存在超限风险；
   且目前没有 shadow / A-B 门禁与告警线。

### 12.5 上线门禁（建议）

shadow ≥4 小时且与现网偏差 ≤2% → A/B 5% → 100%；判据用 **pass^k** 而非单次准确率
（当前 LLM task 单次 0.829，pass³ 约 0.57）；告警线：存在性违规必须为 0、DEGRADED 率、
追问率、澄清率、shadow P95 与成本。回滚条件与开关必须先于灰度具备。

### 12.6 与既有文档的关系

- `discuss/20261208-single-agent-runtime-selection.md`：工具循环部分**未采纳**；
  「LLM 理解 + 确定性 Dispatcher」部分并入本节。
- `discuss/20261208-intent-routing-review.md`：「规则前置 + 按需语义理解」**已收敛**为
  「默认 LLM 理解 + 确定性策略层 + 规则快路径/fallback」。
- `review/qoder/20261208-qoder-ai-service-architecture-review.md`：P0-1 已过期，见 §11 与该文件顶部更正注记。
- 本文件 §1、§7.1、§11 已同步；`docs/AI_SERVICE.md` 仍只描述当前实现（shadow 默认关闭），
  策略层落地后需在该文件补「确定性策略层」小节。
