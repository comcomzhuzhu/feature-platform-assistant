# 20261208 Qoder 评审：ai-service 架构方向与功能缺口

> **更正注记（2026-12-09，不改写原文）**：本文 P0-1 / §4.1 中「`tools.py` 硬编码 `Coverage(complete=False)`、
> coverage 四态塌缩成 `NO_EVIDENCE`」的结论**已过期**。现 `ai_service/runtime/tools.py` 新增
> `normalize_rag_coverage`（COMPLETE / INCOMPLETE / NOT_REPORTED 三态），真实检索适配器已接入，
> `driver.py` 的 `_empty_coverage_code` 按三态返回 `INSUFFICIENT_COVERAGE` / `NO_EVIDENCE`；
> 残留的 `Coverage(complete=False)` 只在 Fake / Disabled 适配器与 CatalogError 分支，非真实检索路径。
> 另：本文引用的多处行号已漂移（如 `driver.py` 1777→1837、`intent.py` 449→831、`tools.py` 718→809），
> 结论仍成立但**按符号名定位**。架构方向结论（确定性 Phase 管线 + 模型只做「证据 → claims」）已于
> 2026-12-09 裁决扩展为「理解层 LLM 结构化命令 + 确定性策略层」，见 `docs/agent-runtime-selection.md` §12。

> 评审对象：`ai_service/`（23 个 py 文件，约 6966 行）+ 关联的 `docs/AI_SERVICE.md`、`docs/DESIGN.md` §7/§10/§12/§14、`docs/HANDOFF.md`、`discuss/` 调研与裁决、`review/` 既有三篇。
> 方法：**只读评审，未修改任何代码**。所有结论给 `file:line` 证据；外部实践给链接。
> 范围：**只谈代码架构与 AI 功能本身**，不含 CI/部署/安全扫描/监控告警等周边能力。
> 结论性质：架构方向**不改**；需要改的是「让状态机真的约束执行」+「把上游已提供的语义信号接进决策」+ 若干功能缺陷。

---

## 0. 结论摘要

| 项 | 结论 |
| --- | --- |
| 架构方向 | **正确，应保留**。确定性 Phase 管线 + 模型只做「证据 → claims」是本问题域的正解；自由 ReAct / Multi-Agent / 图框架 checkpoint 在此场景是负资产 |
| 最需演进 1 | **把上游 `coverage` / `feature_resolution` 接入决策**（现在被硬编码丢弃，四态塌缩成一句 `NO_EVIDENCE`）——功能性缺陷 |
| 最需演进 2 | **拆分 `AgentDriver`**（1777 行，`_drive` 单函数 443 行），否则工具数量增长线性推高复杂度 |
| 最需演进 3 | **意图层升级**（449 行正则、零评测集、静默 fallback 违反自有裁决、复合意图静默丢 EXISTENCE） |
| 刻意收缩、不要动 | 单模型单链路、工具 LOW-risk 静态注册、EXISTENCE 禁模型输出而由目录模板生成（`allow_repair=False`）、非事实 outcome 禁带 draft/evidence、CLARIFY 固定文案集、EventSink 失败即终止、租约不可确认即停止 |

---

## 1. 为什么当前架构方向是对的（以及为何不选 ReAct）

### 1.1 先解释这句话：「模型是策略生成器，Runtime 才是状态机」

ReAct 循环的最小形式可以写成：

```text
decision_t      = LLM(context_t, tool_schemas)      # 模型只产出"下一步决策"
if decision_t is Action:
    observation_t = execute(decision_t)             # 真正执行的是 Runtime
    context_{t+1} = context_t + decision_t + observation_t
else:
    return final_answer
```

这句话的含义不是"模型不重要"，而是**职责切分**：

- **模型 = 策略生成器（policy）**：给定当前上下文，输出一个**结构化的下一步意图**（调哪个工具、填什么参数 / 或给出答案草稿）。它是无状态的条件概率函数，不持有状态、不保证循环终止、不保证预算、不保证权限。
- **Runtime = 状态机（state machine）**：持有状态、决定"下一步允许做什么"、执行工具、校验结果、控制步数/超时/权限/结束条件、持久化事件。**所有"能不能做、做几次、什么时候停、失败了怎么办"的权力都在 Runtime，不在模型。**

推论：**只要一个系统要求"控制流可枚举、失败可归因、预算可预测、答案可追责"，就必须把控制流放在 Runtime 的显式结构里，而不是放在模型的自由循环里。** 区别只在于"模型被允许决策的粒度"：ReAct 让模型决策"下一步做什么"（控制流交给模型）；dewu 让模型只决策"从这些证据里能抽出哪些事实"（控制流留给代码）。

### 1.2 业界选型边界（外部实践）

| 范式 | 适用 | 失效模式 |
| --- | --- | --- |
| **ReAct**（思考→行动→观察循环） | 探索型、步骤不定、工具调用频繁；经验边界约 **≤5 步 / ≤10 个工具** | 每轮把完整历史塞回上下文，token 随轮次线性增长；易陷入局部最优或死循环；缺全局计划 |
| **Plan-and-Execute**（先规划再执行） | 流程可预先枚举、步骤独立；规划可用强模型、执行用便宜模型，成本可控 | 计划生成后僵化，环境变化需重规划机制 |
| **显式状态机 / 确定性管线（FSM）** | 流程可枚举 + 高风险 + 需审计 + 需确定性归因 | 表达力受限；新增能力必须改代码与契约 |
| **混合** | 外层 Plan/FSM 保证结构，内层单步用受限 ReAct 处理不确定性 | 复杂度叠加，需严格限定内层预算 |

业界共识（见 §11 参考）：**"模型是策略生成器，Runtime 才是状态机"**；任务有状态、有分支、需要恢复/审计时上状态机；ReAct 适合探索型小规模任务。

### 1.3 本项目的问题域特征 → 选型结论

| 维度 | 本项目事实 | 对选型的含义 |
| --- | --- | --- |
| 流程可枚举性 | 意图→workflow 映射是**静态注册表**（`runtime/workflows.py`），工具只有 2 个，Phase 转移表冻结（`runtime/phases.py:25-35`） | 属"流程可枚举"→ Plan/FSM 域，不是探索型 |
| 风险与合规 | 存在性结论只能来自权威目录 `200 + resolved 空 + coverage.complete`（`catalog.py:114-122`）；RAG 无命中**不得**推出"不存在" | 否定结论是**高风险动作**，不能由模型自由生成 |
| 可验证性要求 | claims 必须绑 evidence，用户文案由服务端 renderer 生成，AI 出口与 Session 结算**双重 verify**（`run_service.py:700-703`） | 自由文本答案不可追责 → 必须结构化 + 确定性渲染 |
| 预算硬约束 | `agent_run_budget_seconds=20`、`max_model_calls=2`、`max_tool_calls=4`、`max_repairs=1`（`settings.py:23-28`） | ReAct 的循环次数**不可预算** |
| 审计与追责 | 事件流 durable ack（`event_sink.py`）、租约 fail-closed（`cancellation.py:84-95`）、诊断 API（`run_diagnostics.py`） | 需要"每一步发生了什么、为什么失败"可回放 |
| 安全边界 | 工具是具名、类型化、受限能力；模型不能创建任意 URL/SQL/函数调用（`final-decision.md:23`） | 模型自选工具 = 扩大攻击面 |

**结论：本项目属于「流程可枚举 + 高风险 + 需审计 + 需确定性归因」→ 显式状态机/确定性管线是正解。** 仓库自己的裁决与此一致（`docs/AI_SERVICE.md:24`「不引入自由 ReAct、多 Agent 或模型自选任意 workflow」；`discuss/20261203-agent-runtime-final-decision.md:16,142`）。

### 1.4 为什么不是 ReAct（6 条，均有仓库裁决或代码证据）

1. **动作空间不可控**。ReAct 让模型决定"下一步调什么"。但本项目的工具是"具名、类型化、受限能力"，且存在权限/资源策略校验（`tools.py:110-138` 六道闸门）。模型自选工具会把权限判定从"代码可审计"退化为"模型可绕过"。裁决见 `final-decision.md:23`、`routing-research.md:515-517`。
2. **预算不可预测**。本项目要在 20s、2 次模型、4 次工具、1 次修复内收敛（`settings.py:23-28`、`driver.py:189-197`）。ReAct 的循环次数由模型决定，只能靠外部硬上限截断，截断即"半成品答案"，无法优雅降级。
3. **失败不可归因**。ReAct 的失败是"某一步模型判断错了"，要定位需要回放整条自由轨迹；而 Phase 管线天然给出"失败在哪个 Phase、哪个 error_code"（`app.py:163-236` 三层错误码）。
4. **否定结论不可安全生成**。存在性是本项目最高风险问题，`catalog.py:114-122` 用 `not_found` / `insufficient_coverage` 严格区分"确实没有"与"覆盖不足"，并禁止 RAG 推断。ReAct 会自然地把"没检索到"说成"不存在"——仓库明确列为不建议（`20261205-...research.md:§1`）。
5. **答案不可逐句追责**。claims×citations 要求每句可回溯到 `evidence(source_id, source_version, trust)`，且用户文案由服务端渲染（`claims.py:251-253,982-992`）。ReAct 的自由文本结论无法做这种绑定。
6. **成本与错误放大**。ReAct 每轮把完整历史塞回上下文，token 随轮次线性增长；多轮重试会放大上游错误（`final-decision.md:16` 明确以"不可审计、不可预算、错误放大"否决自由 ReAct 与 Multi-Agent）。

**补充：为什么也不是 LangGraph / Temporal / 通用图编排。** 仓库裁决是"放弃图 time travel 和通用 interrupt；未来复杂审批出现时再评估"（`final-decision.md:142`、`20261205-...research.md:§11`）。理由：一次 attempt 必须在 20s 内终结，重试由 Session 侧调度**新 attempt**（`run_service.py:1181-1195`），图级 checkpoint/interrupt/resume 在此场景是负资产（增加状态持久化与一致性负担，却不带来收益）。

### 1.5 方向对，但要修的两件事（本次评审的核心主张）

**(a) 让状态机真的约束执行。** 现在 Phase 图被两处削弱：
- `assert_transition` 对 `FINALIZE` 直接放行（`phases.py:42-47`），而 `_drive` 有 **14 处** `_finalize` 从任意 Phase 触发 → 转移表实际只约束少数边。
- `GATHER → GATHER` 自环被 `validate_phase_graph` **强制要求存在**（`phases.py:77-79`），driver docstring 承诺"自环最多一次"，但二次检索（`driver.py:588`）**不发 `PHASE_CHANGED`**，`RunBudget.gather_rounds`（`driver.py:127`）**零读写** → 校验的是一张实际不会走完的图。

**(b) 把上游已提供的语义信号接进决策。** RAG 上游已返回 `RetrievalBatch.feature_resolution`（`retrieval.py:95-110`）与 `coverage`，但：
- `tools.py:349-357` 把 `Coverage.complete` **硬编码为 False**，上游 coverage 只进 diagnostics，永不进入 `ToolResult.coverage`；
- Driver 不用上游 `feature_resolution`，改在本地用 citations 重新聚合（`driver.py:1389-1498`，算法还不同）。
结果：目录层严格区分四态（`catalog.py:114-122`），**RAG 层塌缩成一句 `NO_EVIDENCE` 文案**（`driver.py:432-439` + `claims.py:40-43`），用户无法区分「RAG 挂了 / 被 scope 过滤 / 知识库真没有 / 部分分区失败」。

### 1.6 什么情况下才该重新考虑 ReAct / 图框架（触发条件）

不要凭感觉改架构。出现以下**可观测事实**时再评估：
- 真实评测显示"意图分类误判率"长期高于阈值，且规则修补成本超过模型分类（此时应先升级 intent 到 embedding/LLM + shadow 模式，而不是上 ReAct）；
- 出现**真正需要多轮自主探索**的业务（如跨多个数据源的诊断排障），且步骤数无法预先枚举；
- 出现**需要人工审批中断与恢复**的长流程（此时图级 checkpoint/interrupt 才有价值）；
- 工具数量增长到需要"模型在受限集合里自主选择下一步"才可维护（但仍应保留权限闸门与预算上限）。

在此之前，**任何"让模型更自主"的改动都应视为风险而非能力**。

---

## 2. 架构问题：`AgentDriver` 是上帝对象

### 2.1 规模与职责（`ai_service/runtime/driver.py`）

| 分组 | 行号 | 内容 |
| --- | --- | --- |
| 异常与端口 | 71–115 | `EventSinkFailure` / `AgentCancelledError` / `AgentExecutionError` / `DraftBuildError` / `DraftBuilder` 协议 |
| 预算与运行状态 | 118–153 | `RunBudget`、`_RunState` |
| 依赖装配 | 156–180 | classifier / workflows / tools / executor / draft_builder + `validate_phase_graph()` |
| 入口与兜底 | 182–264 | `run()`：预算、trace、异常→降级 |
| **主流程编排** | **268–710（443 行，全仓最长函数）** | 意图→兼容→澄清→workflow→catalog→RAG→状态过滤→消歧→二次检索→draft→verify |
| 校验与修复 | 712–898 | `_verify_and_finalize`（143 行）、`_validation_event` |
| 工具编排 | 902–1291 | `_gather_catalog`(86) + `_resolve_existence`(133) + `_gather_knowledge`(145) |
| 模型调用 | 1293–1372 | `_build_draft` |
| 特征消歧 | 1389–1624 | `_feature_resolution`(109) + 过滤/唯一候选/是否澄清 |
| 结果构造 | 1628–1713 | 寒暄/降级/澄清/终结 |
| Phase/事件/取消 | 1717–1777 | `_change_phase` / `_emit` / `_check_cancelled` / `_budget_digest` |

一个类同时是**流程编排器 + 工具编排器 + 消歧引擎 + 模型调用包装 + 遥测发射器 + 预算守卫 + 澄清生成器 + 降级文案生成器**。`_drive` 内有 **6 处** early-return 澄清分支（302/341/425/485/533/555/572），每处都要重复 `_feature_clarify(...)` 参数块。

### 2.2 可提取组件（均为纯逻辑、无 IO，却嵌在 Driver 里）

| 候选 | 来源（行号） | 理由 |
| --- | --- | --- |
| `FeatureResolver` | 1389–1498、1500–1516、1518–1523、1548–1570 | 纯 static 函数，被 `_drive` 调用 3 次 |
| `ExistenceResolver` | 993–1145（含 `_catalog_not_found_outcome`） | 132 行独立业务分支，与 RAG 路径无交集 |
| `ToolOrchestrator` | 902–987 + 1147–1291 | 同一模板（预算→input→TOOL_STARTED→execute→TOOL_FINISHED），可参数化去重 |
| `DraftPipeline` | 1293–1372 + 857–898 | 模型调用 + 遥测 + 修复计数耦合 |
| `TelemetryEmitter` | 1717–1777 | 可下沉为 `RunContext` 方法，Driver 只调语义 API |
| `OutcomeFactory` | 1572–1713 | 三类 outcome 构造混在编排器 |

### 2.3 隐式耦合与重复

- **取消检查双通道**：`run()` 收 `cancellation`（187）又存进 `state.cancellation`（198），`_check_cancelled` 再 `cancellation or state.cancellation` 兜底（1764）；`_drive` 显式传参（275/941/1156），`_build_draft`/`_change_phase` 走 state（1300/1720）。
- **修复预算被两条路径共享**：`state.budget.repairs` 同时被 DECIDE 内联修复（644-646）与 VERIFY→REPAIR（764-839）使用，一次 DECIDE 修复会静默吃掉 VERIFY 额度。
- **死字段/死状态**：`RunBudget.gather_rounds`（127）零读写；`_RunState.events`（152）只写不读（唯一写入 1755），纯内存增长无上限。
- **重复代码**：`ToolResult(..., error_code="TOOL_BUDGET_EXHAUSTED")` 在 942-948 与 1157-1163 逐字重复；`_degraded_outcome()+_finalize()` 四行块出现 **14 处**；`_validation_event(result="DEGRADED")+_finalize` 出现 **9 处**；`_timeout_for_deadline` / `_read_limited` / `_http_error` 在 `model_builder`、`retrieval`、`catalog` 各写一份；`client = self._client or httpx.AsyncClient()` + close 在 5 处重复。

---

## 3. 功能缺口（AI 能力层面）

| 能力 | 现状（证据） | 仓库是否已规划 |
| --- | --- | --- |
| 多意图/复合问题 | 只识别显式连词，且**静默丢弃 EXISTENCE**（`intent.py:341-367`） | 已规划未落地（`AI_SERVICE.md:377`；`routing-research.md:107-125` 建议 sub_intent） |
| 跨轮记忆 | `history` 只进 prompt，不进检索（`driver.py:1164-1166`） | 已规划未做（`AI_SERVICE.md:124-126`、`HANDOFF.md:680-681`） |
| 澄清后多轮追问 | CLARIFY 直接 FINALIZE→DONE，无 paused/resume | 已规划未做（`routing-research.md:69-81` FastGPT paused 协议） |
| 工具并行 | 全串行（348→393→588），`ToolExecutor.execute` 单工具 | 已规划未做（`routing-research.md:54`） |
| 流式输出 | `stream=True` 仅用于限流读 body，最终一次性返回 | 明确未做（`DESIGN.md:735`） |
| 多模型/路由/回退 | 单端点单模型，`_model_name` 构造后不可变 | 明确推迟（`DESIGN.md:799-801`） |
| prompt 版本灰度 | `PROMPT_VERSION` 是模块常量（`telemetry.py:17`），与 prompt 正文无绑定校验 | 未规划 |
| 缓存 | 全仓无缓存；二次检索与首轮 top_k=20 大量重叠，白烧 `tool_calls` 预算 | 未规划 |
| rerank / query 改写 | 协议无 rerank 参数；只做 `f"{feature_ref} {query}"` 拼接 | 已规划未做（`20261205-...research.md:264-265`） |
| 多轮反思 | 修复只有一次且**不传错误反馈**（见 §4.3） | 已规划未做（`routing-research.md:398-403`） |
| 主动 handoff | `HANDOFF` ReplyType 存在但 **Driver 无任何产生 HANDOFF 的分支** | 已规划未做（`20261205-...research.md:§8.1`、P2-2） |
| 结论分级 | 只有"存在/不存在"两档 + DEGRADED | 已规划 `EXACT/PARTIAL/NO_MATCH/INSUFFICIENT_COVERAGE`（`20261205-...research.md:§5.3`） |

---

## 4. 三个关键功能缺陷（建议优先修）

### 4.1 `coverage` / `feature_resolution` 被丢弃 → 可信度四态塌缩

- `tools.py:349-357` 硬编码：

```python
output = SearchKnowledgeOutput(
    status=status, items=evidence,
    coverage=Coverage(complete=False, queried_scope={...}, missing_partitions=[]),
)
```

上游 `batch.coverage` 只经 `_safe_coverage`（`retrieval.py:436-455`）进 diagnostics，**永不进入 `ToolResult.coverage`**。于是 `AI_SERVICE.md:184`「`coverage.complete=false` 时无命中只能 NO_EVIDENCE」在实现上**恒真**。
- `RetrievalBatch.feature_resolution`（`retrieval.py:95-110`，含 `state: NONE|UNIQUE|AMBIGUOUS|CONFLICT`）完整解析（329-339）但 **Driver 完全不用**，改本地重新聚合（`driver.py:1389-1498`，算法不同）→ 重复计算 + 潜在不一致。
- 结果：目录层四态严格（`catalog.py:114-122`），RAG 层只有 `NO_EVIDENCE`（`driver.py:432-439`），用户看到同一段文案（`claims.py:40-43`）。仓库早已指出该缺口（`20261205-...research.md:3.3`），至今未修。

### 4.2 意图层：静默 fallback 违反自有裁决 + 零评测集

- `intent.py:382` 兜底：

```python
return self._result(TaskIntent.KNOWLEDGE_QA, confidence=0.4, signals=["fallback"])
```

而 `routing-research.md:65` 明确写「本项目不采用这种静默 fallback，未识别类别必须返回 `unknown` / `needs_clarification`」——**代码违反了自己的架构裁决**。
- 子串匹配无词边界（249/329/339/377）：`_FEATURE_WORDS` 含「版本」「来源」→「文档版本怎么定」命中 `feature_consultation`；`_BUSINESS_WORDS` 含「统计」「报表」→「统计口径」命中 `UNSUPPORTED`。
- 复合意图无连词时 `aspects = other_aspects`（`intent.py:341-367`）**静默丢弃 EXISTENCE**：「user_gender 存在吗，它的单位是什么」被当纯 UNIT 问题走 RAG，用户问了存在性却不提示。
- `provenance: Literal["rule","dictionary","embedding","llm"]`（`agent.py:69`）已预留，但全仓写入点仅 `intent.py:411` 恒为 `"rule"`；无 classifier 抽象、无置信度校准、无 shadow 模式。
- **零评测集**：`datasets/` 无 intent 样本；`20261207-eval-system-review-and-spec.md:42`（E-1）自认「意图识别、工具选择、claim 校验、拒答/降级/转人工判定零评测」。

### 4.3 可验证性只到"合规"，不到"语义"；且修复不带反馈

- `claims.py`（1005 行）全部是合规性校验（证据类型/版本/权限/文本形态），**没有一条检查"claim 文本是否被所引证据支持"**；`DESIGN.md` §7.4 自认 grounded/置信度模型未实现。仓库自己的例子（`20261205-...research.md:7.1`）：模型把"近 7 日支付金额"改写成"近 30 日支付金额"，只要 evidence 类型与版本合法，现有矩阵未必能识别。
- 存在性词法门禁是**打补丁而非建模**：`claims.py:133-183` 用 9 个正则豁免分支近似"这不是在下存在结论"，R10/R11 审查连续 6 轮（I-15…I-42）都在补谓词与豁免。
- **修复不带错误反馈**（`driver.py:766-767`）：

```python
await self._change_phase(state, sink, Phase.REPAIR, exc.code)
repaired = await self._build_draft(state, sink, intent, evidence)
```

REPAIR 与首次调用**完全同参**，`ClaimVerificationError.code` 只进事件不进 prompt → 修复成功率接近随机。

---

## 5. 工具系统：刻意收缩，但扩展成本与 `_drive` 线性绑定

- 只有 2 个工具是**刻意收缩**：注册期只允 LOW risk（`tools.py:74-78`），MVP 裁决只做 `search_knowledge` + `query_feature`（`final-decision.md:140-144`）；契约层已预留 `required_permissions/resource_policy_id/allowed_hosts`（`agent.py:227-238`）。
- **新增一个只读工具要改 6 处、约 400–500 行**：契约 input/output → Adapter（`SearchKnowledgeAdapter` 约 240 行）→ `build_default_tool_registry` + `register_policy`（`tools.py:690-718`）→ `ToolExecutor`（多数无需改）→ **driver 新增 `_gather_xxx`（复制 902-987 模板约 90 行）并插入 `_drive`** → claims 矩阵（若新增 `EvidenceKind`）。
- **证据聚合是简单拼接**（`driver.py:401-411`，catalog 在前），无优先级、无冲突检测、无内容级去重（只查 `evidence_id` 唯一，`tools.py:152-159`）。二次检索（588）与首轮（393）top_k 都是 20，重叠 chunk 会生成**两个不同 evidence_id**，模型同时引用即重复引用。
- **信任字段可被上游伪造绕过**：`trust="authoritative"` + `source_type="PLATFORM_API"` 是目录证据的隐式凭证，而 `claims.py:760-773` 只按 `EvidenceKind` 判断——若 RAG 上游误填这两个字段，`RAG_CHUNK` 会绕过目录校验。
- `top_k=20` 在 `driver.py:1169`、`tools.py:221`、`agent.py:195`（`le=20`）三处重复硬编码。

---

## 6. 模型调用：结构化输出保证等级偏低

对照业界四级保证阶梯（prompt < `json_object` < **strict schema** < 应用侧语义校验）：

- 现在 `AI_MODEL_JSON_MODE_ENABLED` **默认 false**（`settings.py:64`），靠 prompt + `_parse_draft` 事后解析（`model_builder.py:363-405`）。markdown 包裹/多余字段/非 null closing 都会走 `MODEL_INVALID_OUTPUT` → 消耗唯一 repair → 失败 DEGRADED。
- 业界 2026 现状：OpenAI `strict`、Anthropic `output_config`、Gemini `response_json_schema` 在**采样阶段**介入；自托管可用 GBNF / XGrammar / Outlines。注意 strict 结构化输出（约束最终响应）与 tool-calling strict（约束调用结构）是**两种不同保证**，arguments 仍需宿主按 schema 校验。
- 不用 tool-calling 是**架构裁决**（`final-decision.md:23`），应保留；代价是模型无法自主决定"证据不足时再检索一次"，只能降级（`driver.py:432-439`）。
- 注入防御只有 prompt 声明（`model_builder.py:265-267`）+ 输出结构约束；**用户问题本身（最长 4000 字符）未清洗**直接进 user message（283）。`trust=unverified` 的 prompt 约束是死规则——verifier 已硬拒（`claims.py:875-878`）。
- `PROMPT_VERSION` 与 prompt 正文**无绑定校验**：改 prompt 忘改常量，指标即失真；metrics 的 `result` 只有 `ok/error`，看不出 `MODEL_TIMEOUT` vs `MODEL_INVALID_OUTPUT` 分布。

---

## 7. 事件 / 取消 / 幂等：架构代价被低估

| 机制 | 代价（证据） |
| --- | --- |
| `event_sink` | `emit` **单事件一次 HTTP**（`driver.py:1757`），`emit_many`（`event_sink.py:34`）**从未被调用**；一次 attempt 8–15 个事件；`client = self._client or httpx.AsyncClient()` **每次新建并 aclose**（无连接池）；失败即终止（`driver.py:1756-1759`），任一事件失败整个 attempt 报废并重跑所有 RAG/模型 |
| 预算挤占 | 事件重试 `0.2s×2` + `session_event_timeout_seconds=10×3` → 最坏 30s+，**远超 `agent_run_budget_seconds=20`**，且事件上报不受 deadline 约束 |
| `cancellation` | 每次 `is_cancelled` = 一次完整 HTTP GET（`cancellation.py:84-95`），调用点 275/941/1156/1300/1720 + `tools.py:135` → 一次 attempt 6–8 次；每次新建 client；fail-closed（查不到=已取消） |
| `attempt_registry` | 14 行进程内集合，**多实例完全失效**（自述 `attempt_registry.py:1-5`） |

**更优取舍（文档亦支持）**：Phase 边界批量 flush 事件（8–15 次 → 2–3 次）；租约检查短 TTL 缓存 + Phase 边界强制刷新；lifespan 建共享 `httpx.AsyncClient`（`app.py:74-83` 现在每请求新建 sink/checker）。

---

## 8. 代码坏味道清单（可机械修复）

- **超长函数**：`_drive` 443、`_verify_claim_details` 348（`claims.py:538-885`）、`_gather_knowledge` 145、`_resolve_existence` 133、`intent.classify` 141。
- **深层嵌套**：`claims.py:611-627`（5 层）、`driver.py:444-471`（5 层 + 集合推导）、`claims.py:802-846`（6 层三元）。
- **魔法数**：`candidate_top_k = 20`（`driver.py:1169`）与 `tools.py:221`、`agent.py:195` 三处重复；`[:5]` 候选上限散落 6 处；`0.25` deadline 预留三处各写一遍；`1.0` 修复门槛（`driver.py:737`）无配置无注释。
- **异常吞掉**：`driver.py:247-262` 的 `logger.warning("Agent 执行异常：%s", exc)` **无 traceback**；`tools.py:147-150` 工具异常转 `TOOL_EXCEPTION` **丢失异常类型**。
- **隐式约定**：`diagnostics["not_found"]/["resolved"]/["similar"]` 跨模块字符串键耦合（tools 写、driver/claims 读，无 schema）；`cancellation_ref` 前缀 `"run:"` 字符串协议（`cancellation.py:85-89`）；`ToolResult.citations` 与 `evidence` 靠 `evidence_id` 平行关联无契约。
- **死代码**：`gather_rounds`、`_RunState.events`、`sop.py`（99 行零调用）、`RetrievalBatch.feature_resolution`（解析未用）、`Coverage.next_cursor`（`agent.py:158` 从未赋值）。

---

## 9. 建议路线（只谈架构与功能）

### P0 — 修功能缺陷（不改架构即可做）
1. **把上游 `coverage` 与 `feature_resolution` 接入决策**：停止 `tools.py:349-357` 的 `complete=False` 硬编码；`NO_EVIDENCE` 拆成 `RAG_UNAVAILABLE / SCOPE_FILTERED / NO_HIT / PARTIAL_COVERAGE`，文案与 diagnostics 分离（对齐目录层四态）。
2. **意图 fallback 改为澄清**（`intent.py:382`），复合意图无连词场景显式澄清而非静默丢 EXISTENCE。
3. **修复带上错误反馈**：REPAIR 时把 `ClaimVerificationError.code` 与具体违规 claim 注入 prompt（而非同参重跑）。
4. **开启 JSON mode**（模型支持时用 strict schema），把结构化保证从第 1 级提到第 3 级。

### P1 — 架构收敛
5. **拆 Driver**：抽 `FeatureResolver` / `ExistenceResolver` / `ToolOrchestrator` / `OutcomeFactory`，让工具扩展不再推高 `_drive`。
6. **让 Phase 图真正生效**：去掉 `assert_transition` 的 FINALIZE 短路（或显式声明"任意 Phase 可 FINALIZE"），GATHER 自环发 `PHASE_CHANGED` 并启用 `gather_rounds` 计数。
7. **事件批量 + 租约缓存 + 共享 httpx client**（三项文档已建议、代码未做）。

### P2 — 能力与评测
8. **补"语义蕴含"校验（先 shadow）**：claim 文本 vs 所引 evidence 做 NLI / LLM-judge，输出 groundedness 与关键错误门禁；标准流程是原子声明 → 蕴含 → supported 比例 → gating。
9. **建 L3 轨迹评测**：工具选择正确性（exact match / recall）、参数正确性、顺序依赖、预算合规、停止时机；可量化部分用 code-based，语义部分用 LLM-as-judge。
10. **缓存与去重**：RAG/目录结果缓存（attempt 内二次检索复用首轮结果做过滤），evidence 内容级去重。
11. **prompt_version 与 prompt 绑定**（hash 或单一来源），并把失败原因细分进 metrics 标签。
12. **SOP 接线**（`sop.py` 零调用）与 `_RAG_SOURCE_TYPES` 补 `SOP`（`retrieval.py:26` 当前不含）。

---

## 10. 刻意收缩、建议保留（不要为"自主性"放松）

| 决策 | 证据 | 为什么保留 |
| --- | --- | --- |
| 单模型单链路 | `settings.py:59-61` | 复杂度换确定性；多模型路由待 QPS/团队/工具量真实增长再评估（`20261205-...research.md:501`） |
| 工具 LOW-risk + 静态注册 | `tools.py:74-78` | 权限判定可审计；扩展点已在契约层预留 |
| EXISTENCE 禁模型输出，目录固定模板 + `allow_repair=False` | `model_builder.py:35-45`、`driver.py:1124` | 否定结论是最高风险动作，必须来自权威目录 + 完整 coverage |
| 非事实 outcome 禁带 draft/evidence | `claims.py:458-485` | 防止"没证据却给结论" |
| CLARIFY 固定文案集 | `claims.py:287-304,478-482` | 堵住"CLARIFY 自由文本夹带存在结论"的绕过面（R6 I-20 整改项） |
| EventSink 失败即终止 | `driver.py:1756-1759` | 宁可失败重试，也不"生成了答案但丢事件" |
| 租约不可确认即停止 | `cancellation.py:60-95` | 所有权不明时不得继续烧模型 |

---

## 11. 参考（外部实践）

- 结构化输出四级保证阶梯：[结构化输出与 schema 约束：让 Agent 输出可解析](https://blog.csdn.net/Flying_Fish_roe/article/details/164190239)；[结构化输出与 Function Calling 工程化](https://blog.csdn.net/qq_31142761/article/details/167038002)；[JSON 输出怎么保证稳定可靠？](https://www.algomooc.com/llm/questions/prompt-io-interface-structured-output)
- claim-level 忠实度与引用验证：[RAG 评估（二）：错误与虚假引用](https://zhuanlan.zhihu.com/p/2052398287517438329)；[RAG 评估：忠实度与相关性指标](https://www.shxcj.com/archives/10645)；[RAG 智能体评测全流程](https://blog.csdn.net/weixin_41645791/article/details/159681615)
- Agent 轨迹评测：[Agent 与 RAG 评测体系实战](https://m.blog.csdn.net/liangjinhu/article/details/171669216)；[Agent 评测到底评什么](https://blog.csdn.net/2501_93406832/article/details/171718450)；[Agent 轨迹评估和结果评估](http://juejin.cn/entry/7697168479081791515)；[TRAJECT-Bench](https://www.aminer.cn/pub/68e475d7163c01c850842c49/traject-bench-a-trajectory-aware-benchmark-for-evaluating-agentic-tool-use)
- 架构范式边界：[Agent 运行时循环与状态机：手写可控执行引擎](https://blog.csdn.net/qq_45657541/article/details/171494305)；[2026 年 AI Agent 生产级落地指南](https://m.blog.csdn.net/weixin_31499265/article/details/167160191)；[从 ReAct 循环到 LangGraph 状态机](https://blog.csdn.net/yonggeit/article/details/167768388)；[ReAct Agent 从原理到实现](https://juejin.cn/post/7704984496044228623)（"模型是策略生成器，Runtime 才是状态机"）
- 评测工具：[deepeval](https://pypi.org/project/deepeval/)（pytest 式 LLM 评测，支持 agent trajectory 与 CI 门禁）

---

## 12. 开卡建议（每卡一窗口，七项写死）

> 用途：直接作为开发卡输入。每卡固定七项：**目标 / 问题与证据 / 范围 / 不做 / 验收标准 / 涉及文件 / 风险与依赖**；规格空白以「待裁决」列出，由负责人裁定后再开工。
> 排序：P0 修功能缺陷 → P1 架构收敛 → P2 能力与评测。P0 之间无依赖，可并行；P1-5（拆 Driver）建议在 P0-1/P0-3 之后，避免改动与缺陷修复互相覆盖。

### P0-1 接入上游 coverage 与 feature_resolution

- **目标**：让 RAG 侧能区分「知识不足 / 确实无命中 / 权限过滤 / 部分覆盖」，与目录层四态对齐。
- **问题与证据**：`tools.py:349-357` 把 `Coverage.complete` 硬编码为 `False`，上游 `batch.coverage` 只进 diagnostics（`retrieval.py:436-455`）；`RetrievalBatch.feature_resolution`（`retrieval.py:95-110`）解析后未被使用，Driver 在 `driver.py:1389-1498` 本地重算；结果 `driver.py:432-439` 只产出 `NO_EVIDENCE`，用户文案统一（`claims.py:40-43`）。
- **范围**：改 `SearchKnowledgeAdapter` 输出真实 coverage；把上游 `feature_resolution` 作为候选来源之一（保留本地聚合作兜底）；`NO_EVIDENCE` 拆分为 `RAG_UNAVAILABLE / SCOPE_FILTERED / NO_HIT / PARTIAL_COVERAGE`，文案与 diagnostics 分离。
- **不做**：不改目录层四态语义；不改 claims 矩阵的权威性规则。
- **验收标准**：① 构造四类 RAG 响应（无命中 / 被 scope 过滤 / 上游 5xx / coverage 不完整），`ToolResult.coverage` 与 outcome `diagnostics.error_code` 各自可区分；② 用户可见文案随场景不同；③ 上游 `feature_resolution=CONFLICT/AMBIGUOUS` 时 Driver 走澄清而非本地重算结果。
- **涉及文件**：`ai_service/runtime/tools.py`、`ai_service/retrieval.py`、`ai_service/runtime/driver.py`、`ai_service/contracts/claims.py`（降级文案）、相关 tests。
- **风险与依赖**：上游 coverage 语义未在契约中强约束（`retrieval.py:145` 仅 `dict[str, Any]`），需先确认字段口径；**待裁决**：四态拆分是否新增 `EvidenceKind`/outcome 字段，还是仅用 diagnostics + 文案映射。

### P0-2 意图兜底改为澄清，复合意图不再静默丢 EXISTENCE

- **目标**：消除"未识别问题被静默当成知识问答"与"复合问题里的存在性被丢弃"。
- **问题与证据**：`intent.py:382` 兜底 `KNOWLEDGE_QA`（违反 `routing-research.md:65` 的自有裁决）；`intent.py:341-367` 无连词时 `aspects = other_aspects` 静默丢 EXISTENCE；子串匹配无词边界（249/329/339/377）。
- **范围**：`classify` 兜底返回 `unknown`/`needs_clarification`；复合意图无连词时显式澄清；给 `_BUSINESS_WORDS`/`_FEATURE_WORDS`/`_REQUIREMENT_WORDS` 加词边界或词表化。
- **不做**：不引入 embedding/LLM 分类器（`provenance` 仍为 `rule`）；不改兼容矩阵。
- **验收标准**：① 「今天天气怎么样」类未识别问题产出 CLARIFY 或 UNSUPPORTED，而非走 RAG；② 「user_gender 存在吗，它的单位是什么」产出澄清（含拆分提示），不再只答单位；③ 词边界修复后，「文档版本怎么定」不再误判为 `feature_consultation`、「统计口径」不再误判 `UNSUPPORTED`（需回归用例）。
- **涉及文件**：`ai_service/runtime/intent.py`、`tests/test_feature_intent_ref.py`（补回归）、`datasets/expected/`（补意图样本）。
- **风险与依赖**：静默 fallback 改澄清会**降低答复率**（更多 CLARIFY），需产品确认；**待裁决**：`unknown` 走 CLARIFY 还是 UNSUPPORTED；澄清文案是否复用 `claims.py:287-304` 固定集（当前固定集是"存在性/服务"两类，未覆盖"未识别"）。

### P0-3 REPAIR 带上错误反馈

- **目标**：让唯一一次修复预算真正用于"改错"，而不是同参重跑。
- **问题与证据**：`driver.py:766-767` REPAIR 与首次调用完全同参；`ClaimVerificationError.code` 只进事件不进 prompt；`state.budget.repairs` 被 DECIDE 内联修复（644-646）与 VERIFY→REPAIR 共享，一次 DECIDE 修复会吃掉 VERIFY 额度。
- **范围**：REPAIR 时把 `code` + 违规 claim/evidence 摘要注入 prompt（`model_builder` 增加 repair 上下文参数）；`repairs` 计数按路径分离或明确共享语义。
- **不做**：不增加修复次数（仍 `max_repairs=1`）；不改 Phase 转移（DECIDE 仍不能进 REPAIR）。
- **验收标准**：① 构造一个"引用了不存在 evidence_id"的输出，修复后成功率显著高于同参重跑（需 A/B 或评测集）；② 事件中可看到 repair 原因；③ DECIDE 内联修复不再静默消耗 VERIFY 额度（或文档明确该语义）。
- **涉及文件**：`ai_service/runtime/driver.py`、`ai_service/runtime/model_builder.py`、`ai_service/contracts/agent.py`（如需新增字段）。
- **风险与依赖**：prompt 变长会挤占 deadline；**待裁决**：`repairs` 计数是"总修复次数"还是"每阶段各一次"。

### P0-4 开启 JSON mode（模型支持时用 strict schema）

- **目标**：把结构化输出保证从"prompt 软约束"提到"协议级保证"，减少 `MODEL_INVALID_OUTPUT` 消耗 repair。
- **问题与证据**：`settings.py:64` `ai_model_json_mode_enabled=False`；`_parse_draft`（`model_builder.py:363-405`）需容忍 fence/多余字段/非 null closing；业界四级阶梯（prompt < json_object < strict schema < 应用侧语义校验）。
- **范围**：默认开启 JSON mode；模型支持时改用 strict schema（OpenAI `strict` / Anthropic `output_config` / Gemini `response_json_schema`）；保留 `_parse_draft` 作为兜底但降低其权重。
- **不做**：不改"不用 tool-calling"的架构裁决；不改 claims 校验。
- **验收标准**：① 200 次调用 `MODEL_INVALID_OUTPUT` 率显著下降（给出基线与目标）；② 关闭开关时行为与现在一致（可回滚）；③ 指标能区分 `MODEL_TIMEOUT` 与 `MODEL_INVALID_OUTPUT`（配合 P2-4）。
- **涉及文件**：`ai_service/settings.py`、`ai_service/runtime/model_builder.py`、`ai_service/metrics.py`。
- **风险与依赖**：strict schema 首次请求有编译延迟、schema 变更会使缓存失效；**待裁决**：是否按模型能力自动降级（strict → json_object → prompt）。

### P1-5 拆分 AgentDriver

- **目标**：让工具扩展与流程复杂度解耦，`_drive` 从 443 行降到可读规模。
- **问题与证据**：`driver.py` 1777 行、`_drive` 268-710（443 行）；`FeatureResolver`（1389-1624）、`ExistenceResolver`（993-1145）、`ToolOrchestrator`（902-1291）、`OutcomeFactory`（1572-1713）均为纯逻辑却内嵌。
- **范围**：按 §2.2 抽出四个组件；Driver 只保留编排与预算守卫；消除 14 处 `_degraded_outcome+_finalize` 重复（改为统一出口函数）。
- **不做**：不改 Phase 语义、不改预算、不改事件类型；不引入新框架。
- **验收标准**：① `_drive` ≤ 150 行；② 新增一个只读工具只需改 Adapter + 注册 + 一处编排调用（不再复制 90 行模板）；③ 现有测试全绿，行为等价（可用事件序列快照对比）。
- **涉及文件**：`ai_service/runtime/driver.py`（拆出 `feature_resolver.py` / `existence_resolver.py` / `tool_orchestrator.py` / `outcome_factory.py`）。
- **风险与依赖**：大重构易引入行为漂移，建议先补"事件序列快照测试"再动；**待裁决**：拆分后是否保留 `_RunState` 作为唯一状态载体，还是下沉到各组件。

### P1-6 让 Phase 图真正约束执行

- **目标**：让"状态机"名副其实，图校验不再是形式。
- **问题与证据**：`phases.py:42-47` 对 FINALIZE 直接放行，`_drive` 有 14 处 `_finalize` 从任意 Phase 触发；`GATHER→GATHER` 自环被 `validate_phase_graph`（`phases.py:77-79`）强制要求存在，但二次检索（`driver.py:588`）不发 `PHASE_CHANGED`；`gather_rounds`（`driver.py:127`）零读写。
- **范围**：① 明确 FINALIZE 策略（见待裁决）；② 二次检索发 `PHASE_CHANGED(GATHER→GATHER)`；③ 启用 `gather_rounds` 计数并在超限时降级。
- **不做**：不改 Phase 集合与既有边（除 FINALIZE 策略）。
- **验收标准**：① 事件序列中能看到 GATHER 自环与计数；② 违反转移表时确实抛 `InvalidPhaseTransition`（除已明确豁免的 FINALIZE）；③ `validate_phase_graph` 校验的图与实际可达路径一致（可用事件回放验证）。
- **涉及文件**：`ai_service/runtime/phases.py`、`ai_service/runtime/driver.py`。
- **风险与依赖**：若严格化 FINALIZE，需把 14 处降级收敛到统一出口（P1-5 的统一出口函数是前置）；**待裁决**：FINALIZE 是"任意 Phase 可达"（显式声明并保留短路）还是"必须经 VERIFY/DECIDE"（严格化）。

### P1-7 事件批量 + 租约缓存 + 共享 HTTP client

- **目标**：降低一次 attempt 内 8–15 次事件 HTTP 与 6–8 次租约 HTTP 的开销与预算挤占。
- **问题与证据**：`emit` 单事件一次 HTTP（`driver.py:1757`），`emit_many`（`event_sink.py:34`）从未被调用；事件重试最坏 30s+ 远超 `agent_run_budget_seconds=20`；`cancellation` 每次 `is_cancelled` 一次 GET（`cancellation.py:84-95`）；5 处 `client = self._client or httpx.AsyncClient()` 每次新建并 close。
- **范围**：Phase 边界批量 flush 事件；租约检查短 TTL 缓存（Phase 边界强制刷新）；lifespan 建共享 `httpx.AsyncClient` 并注入 sink/checker/retrieval/catalog/model。
- **不做**：不改 durable ack 语义与"事件失败即终止"；不改租约 fail-closed。
- **验收标准**：① 单 attempt 事件 HTTP 次数从 8–15 降到 2–3；② 租约 HTTP 次数从 6–8 降到 2–3；③ 事件上报耗时不再挤占 20s 预算（给出前后 P95）；④ 事件丢失率仍为 0（ack 语义不变）。
- **涉及文件**：`ai_service/event_sink.py`、`ai_service/cancellation.py`、`ai_service/app.py`（lifespan 装配）、`runtime/driver.py`。
- **风险与依赖**：批量 flush 会让事件可见性延迟到 Phase 边界（诊断实时性下降）；**待裁决**：租约缓存 TTL 取值（建议 500ms）与"Phase 边界强制刷新"是否足够保证取消及时性。

### P2-8 claim 语义蕴含校验（先 shadow）

- **目标**：补上"claim 文本是否被所引证据支持"的校验（当前只有合规性）。
- **问题与证据**：`claims.py` 全为合规校验，`DESIGN.md` §7.4 自认 grounded 未实现；仓库举例"近 7 日→近 30 日"无法识别（`20261205-...research.md:7.1`）。
- **范围**：离线/shadow 模式跑 NLI 或 LLM-judge，输出 groundedness 与关键错误标记；不阻断主链路。
- **不做**：不同步阻断；不替换现有矩阵。
- **验收标准**：① shadow 报告含 claim 级 supported/unsupported 与原因；② 能捕获"数值/时间窗口被改写"类错误；③ 对现有合规通过的回答，误报率有基线数据。
- **涉及文件**：新增 `ai_service/contracts/grounding.py`（或 `runtime/` 下 shadow 模块）、评测脚本。
- **风险与依赖**：judge 成本与延迟；仓库已裁决"先离线/shadow，后按收益决定"（`20261205-...research.md:§11`）；**待裁决**：judge 用 NLI 模型还是 LLM-as-judge；是否引入第三方库（当前 ai_service 只依赖 httpx+pydantic）。

### P2-9 L3 轨迹评测

- **目标**：给意图/工具/校验/降级建立可回归的评测（当前零评测）。
- **问题与证据**：`20261207-eval-system-review-and-spec.md:42`（E-1）自认意图识别、工具选择、claim 校验、拒答/降级/转人工判定零评测；`datasets/` 无 intent 样本。
- **范围**：轨迹级评测（工具选择 exact match / recall、参数正确性、顺序依赖、预算合规、停止时机）；可量化部分 code-based，语义部分 LLM-as-judge。
- **不做**：不建 L4 SOP 评测（SOP 未接线，见 P2-12）。
- **验收标准**：① 50–100 条脱敏金标集（`eval-system-review-and-spec.md:50` E-9）；② 每次 prompt/模型变更可跑回归并出门禁；③ 报告含 `prompt_version`（`:98`）。
- **涉及文件**：`datasets/`、`tests/test_*_eval.py`、CI workflow。
- **风险与依赖**：金标集构建成本；**待裁决**：judge 模型与阈值；是否纳入 CI 门禁（当前 eval-l2 已在 CI）。

### P2-10 RAG/目录缓存 + evidence 内容级去重

- **目标**：消除二次检索与首轮重叠造成的预算浪费与重复引用。
- **问题与证据**：二次检索（`driver.py:588`）与首轮（393）top_k 都是 20，重叠 chunk 生成**两个不同 evidence_id**；全仓无缓存。
- **范围**：attempt 内 RAG/目录结果缓存（按 query+filters+top_k 键）；evidence 按内容指纹去重。
- **不做**：不引入跨 attempt 缓存（避免与"每次 attempt 独立"语义冲突）。
- **验收标准**：① 二次检索不再重复打 RAG（复用首轮结果做过滤）；② 同一 chunk 不再产生两个 evidence_id；③ `tool_calls` 预算消耗下降（给出基线）。
- **涉及文件**：`ai_service/runtime/tools.py`、`ai_service/runtime/driver.py`、`ai_service/retrieval.py`。
- **风险与依赖**：缓存键需包含 filters/scope，否则可能越权复用；**待裁决**：缓存作用域（attempt 内 / 进程内短 TTL）。

### P2-11 prompt_version 绑定 + 失败原因细分进指标

- **目标**：让指标能解释"改了什么 prompt、失败在哪一类"。
- **问题与证据**：`PROMPT_VERSION`（`telemetry.py:17`）是模块常量，与 `model_builder.py:264-279` 的 prompt 正文无绑定；`metrics.py` 的 `result` 只有 `ok/error`（`_RESULT_VALUES`）。
- **范围**：prompt 文本与版本单一来源（hash 或从同一模块导出）；`result` 细分（如 `timeout/invalid_output/denied/http_error`）。
- **不做**：不做 prompt 灰度分桶（未规划）。
- **验收标准**：① 改 prompt 忘改版本会被测试/CI 捕获；② 指标能看出失败原因分布。
- **涉及文件**：`ai_service/telemetry.py`、`ai_service/runtime/model_builder.py`、`ai_service/metrics.py`。
- **风险与依赖**：新增维度需同步 `docs/DESIGN.md` §13.3（`metrics.py:22-24` 硬约束）；**待裁决**：维度值集合与是否超 64 字符上限。

### P2-12 SOP 接线

- **目标**：把已写好的"流程必须模板化"真正接入执行链路。
- **问题与证据**：`runtime/sop.py`（99 行）零调用；`docs/AI_SERVICE.md:65,382` 自认未接入；`datasets/scripts/build_dataset.py:952` 因 KB 缺 `source_type=SOP` 无法导入；`_RAG_SOURCE_TYPES`（`retrieval.py:26`）不含 `SOP`。
- **范围**：`_RAG_SOURCE_TYPES` 增 `SOP`；SOP 数据导入链路；`render_sop` 接入 driver 的 FINALIZE/结果构造。
- **不做**：不让模型自由生成流程步骤（`sop.py:1-5` 明确禁止）。
- **验收标准**：① SOP 类问题走模板渲染而非模型自由文本；② 缺字段时如实"待确认"（`sop.py:65-97`）；③ 评测集覆盖 SOP 场景。
- **涉及文件**：`ai_service/retrieval.py`、`ai_service/runtime/sop.py`、`ai_service/runtime/driver.py`、`datasets/sop/`。
- **风险与依赖**：依赖 KB 侧补 `source_type=SOP` 数据；**待裁决**：SOP 与 RAG 证据的优先级与引用方式。

---

## 附录 A：证据索引（仓库内）

| 主题 | 位置 |
| --- | --- |
| Phase 转移表 / 图校验 | `ai_service/runtime/phases.py:25-35,42-47,50-81` |
| Driver 编排与预算 | `ai_service/runtime/driver.py:1-8,118-153,189-197,268-710,712-898,902-1291,1293-1372,1389-1624,1628-1713,1717-1777` |
| 意图规则与兼容矩阵 | `ai_service/runtime/intent.py:1-5,227-236,242-382,341-367,411,446-449` |
| 模型构建与解析 | `ai_service/runtime/model_builder.py:35-45,159-176,196,239-246,264-279,283,296-306,308-333,363-405,407-415` |
| 工具注册与执行 | `ai_service/runtime/tools.py:1-7,74-78,83-90,100-179,152-159,199-215,221,233-471,341-347,349-357,391-409,674-687,690-718` |
| claims 校验与渲染 | `ai_service/contracts/claims.py:1-10,33-38,63-96,133-183,193-228,251-253,287-304,317-371,374-392,443-455,458-485,497-511,538-885,611-627,759-885,802-846,888-920,923-1005,982-992` |
| 契约 | `ai_service/contracts/agent.py:19-25,69,116-137,143-151,154-158,170-182,227-238,290-299,327-333,343-353,359-369,383-393` |
| 检索与目录 | `ai_service/retrieval.py:1-5,26,28-38,64,95-110,113-137,140-146,167-175,190-224,259-265,329-339,346-357,368-381,384-417,419-452`；`ai_service/catalog.py:1-11,114-122,156-171,251-253,307-318,320-349,351-384` |
| 事件/取消/幂等 | `ai_service/event_sink.py:14-15,22-23,30-94`；`ai_service/cancellation.py:12-26,53-59,60-95`；`ai_service/attempt_registry.py:1-5,16-29` |
| 遥测与指标 | `ai_service/telemetry.py:17,20-48,87-96,167`；`ai_service/metrics.py:1-7,22-27,62-69,76-78` |
| 应用层与配置 | `ai_service/app.py:44-48,50,74-100,103-112,134-135,138-149,163-199,201-236`；`ai_service/settings.py:18-28,23-28,35,59-64,68-70,73-76,79-113` |
| 仓库裁决与调研 | `docs/AI_SERVICE.md:24,26,65,86,124-126,160,162,169-170,184,200,209-210,218,260,269-270,274,377,381,382,385,386,387`；`docs/DESIGN.md:§7.3,§7.4,§8,606,673-676,735,799-801,§13,§14`；`docs/HANDOFF.md:495,511,577,594,658,678,680-681`；`discuss/20261203-agent-runtime-final-decision.md:16,23,140-144,142,§2.1`；`discuss/20261203-agent-routing-research.md:27,29,31,54,65,69-81,105,107-125,117,280,384,398-403,512-520,514-519`；`discuss/20261205-ai-agent-architecture-research.md:§1,3.3,§5.3,§5.4,§7.1,§7.2,§8.1,§11,264-265,477,493,501`；`discuss/20261207-eval-system-review-and-spec.md:42,44,46,50,62,63,98` |

> 说明：本文为只读评审，未改动代码。按 `AGENTS.md` 的 DoD，若采纳本评审的整改项，建议同步在 `docs/CODE_GUIDE.md` 登记本文件并为每项整改补测试。
