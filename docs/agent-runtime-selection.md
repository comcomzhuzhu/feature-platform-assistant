# Agent 运行时选型规范

> 状态：**现行**（当前态专题文档），但 §1「不选 ReAct / 暂不引入单 Agent」的结论
> **已被 2026-12-08 提案挑战（待确认）**：见
> [20261208-single-agent-runtime-selection.md](../discuss/20261208-single-agent-runtime-selection.md)
> 与 [20261208-intent-routing-review.md](../discuss/20261208-intent-routing-review.md)。
> 两份文档主张“普通问题默认 LLM 理解 + 有界只读单 Agent”，与本文结论方向相反；
> 目前尚未拍板，代码仍为本文描述的确定性 Phase FSM。引入前必须先完成该提案的阶段 0
> 网关 tool calling 实测（探针见 `ai_service/gateway_probe.py`），且不得放松存在性/权限/claims 门禁。
> 适用范围：`ai_service/` 运行时，以及后续任何新增 Agent 能力的选型决策。
> 关联文档：[AI_SERVICE.md](AI_SERVICE.md)（当前态实现）、[DESIGN.md](DESIGN.md) §7、[HANDOFF.md](HANDOFF.md)、[review/qoder/20261208-qoder-ai-service-architecture-review.md](../review/qoder/20261208-qoder-ai-service-architecture-review.md)
> 维护要求见 §10。本文件与代码冲突时，以代码与 `AI_SERVICE.md` 为准，并在本文件标注「待确认」。

---

## 1. 结论

| 项 | 结论 |
| --- | --- |
| 当前选型 | **自研确定性状态机（Phase FSM）+ 直线 Python 控制流**；模型只做「证据 → claims」 |
| 不选 | ReAct（自由循环）、Multi-Agent、模型自选工具/流程 |
| 暂不引入 | LangGraph（显式图）、Temporal（持久化编排）、Plan-and-Execute |
| 换框架条件 | 仅当 §8 的**可观测触发条件**出现时重新评估，不凭直觉更换 |
| 已知的"名义状态机"缺口 | `assert_transition` 对 FINALIZE 放行（`ai_service/runtime/phases.py:42-47`）、GATHER 自环从不发 `PHASE_CHANGED`（`driver.py:588`）、`gather_rounds` 为死字段（`driver.py:127`）——见评审 P1-6 |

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

- **未使用任何 agent 框架**：`ai_service/` 第三方依赖仅 `fastapi / httpx / pydantic / pydantic-settings`；`langchain / langgraph / openai SDK` 等零引用（可 grep 复核）。`model_builder.py` 的「OpenAI 兼容」是自建 httpx 调用。
- **状态机**：`runtime/phases.py:25-35` 冻结转移表；`assert_transition`（`:42-47`）守卫；`validate_phase_graph()`（`:50-81`）启动校验。
- **预算**：`settings.py:23-28`（20s / 模型 2 / 工具 4 / 修复 1）；`driver.py:189-197` 取 `request.deadline_at` 与本地预算的较小值。
- **模型权限**：不做 tool-calling（`model_builder.py:296-306` 请求体仅 system/user/temperature/response_format）；EXISTENCE 禁止模型输出（`:35-45`）。
- **可验证性**：`contracts/claims.py` 校验 + 服务端 renderer（`:251-253`、`:982-992`）；AI 出口与 Session 结算双重 verify（`feature_assistant/services/run_service.py:700-703`）。
- **高风险否定结论**：`catalog.py:114-122` 严格区分 `not_found` 与 `insufficient_coverage`；存在性结论 `allow_repair=False`（`driver.py:1124`）。
- **事件/取消/幂等**：`event_sink.py`（durable ack）、`cancellation.py:84-95`（租约 fail-closed）、`attempt_registry.py`（进程内并发闸门）。

### 7.2 为何不选 ReAct

1. **动作空间不可控**：工具是具名、类型化、受限能力 + 六道权限闸门（`tools.py:110-138`）；模型自选工具会把权限判定从「代码可审计」退化为「模型可绕过」（`discuss/20261203-agent-runtime-final-decision.md:23`、`20261203-agent-routing-research.md:515-517`）。
2. **预算不可预测**：20s / 模型 2 / 工具 4 / 修复 1 的硬预算下，ReAct 只能硬截断 → 半成品答案。
3. **失败不可归因**：ReAct 的失败是「某一步判断错了」，需回放整条自由轨迹；Phase 管线天然给出 Phase + error_code（`app.py:163-236`）。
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
- `review/qoder/20261208-qoder-ai-service-architecture-review.md`（本次评审：架构方向论证、缺口与开卡建议）

**外部（博客/二手资料，仅作选型边界参考，未逐条核验）**

- [Agent 运行时循环与状态机：手写可控执行引擎](https://blog.csdn.net/qq_45657541/article/details/171494305)
- [2026 年 AI Agent 生产级落地指南](https://m.blog.csdn.net/weixin_31499265/article/details/167160191)
- [从 ReAct 循环到 LangGraph 状态机的架构实践](https://blog.csdn.net/yonggeit/article/details/167768388)
- [ReAct Agent 从原理到实现](https://juejin.cn/post/7704984496044228623)
- [结构化输出与 Function Calling 工程化](https://blog.csdn.net/qq_31142761/article/details/167038002)

> 核验状态说明：上述外部链接用于说明范式边界与经验值（如 ReAct 舒适区），**未与官方文档逐条比对**；若要把某条外部结论作为实现依据，需先核验并在本文件更新核验状态。
