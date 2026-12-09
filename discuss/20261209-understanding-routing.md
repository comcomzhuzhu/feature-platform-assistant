# 任务卡 E 执行记录：理解层接线（默认关闭）与 handoff 运行时信号

> 任务卡：[20261209-task-card-understanding-routing.md](20261209-task-card-understanding-routing.md)
> 执行日期：2026-12-09
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §12.1/§12.4/§12.5；
> 卡 D 执行记录 [20261209-policy-layer-and-handoff.md](20261209-policy-layer-and-handoff.md)
> 口径：样本数字均来自「该窗口 70 条普查 + LLM 预标注经甲方复核」，
> 不是线上误判率、准确率或长期趋势；窗口内 25/70 为 6 个问题重复，另有 12 条问候、4 条噪声。

## 1. 范围与结论

| 项 | 状态 | 结论 |
| --- | --- | --- |
| T1 理解层接线 + 开关 | 完成 | 新增 `AGENT_UNDERSTAND_ROUTING_ENABLED`（默认 false）；规则快路径 → LLM 理解 → 规则 fallback；policy 固定澄清问题 |
| T2 不回归与安全断言 | 完成 | 开关关闭零额外模型调用、事件 payload 不变；开关开启混合路由 70 条指标不劣于规则基线；存在性高危 0 |
| T3 端到端隔离 | 未验证 | 缺真实飞书/Web 部署环境，未编造结果 |
| T4 handoff 运行时信号 | 部分完成 | ③ 连续澄清失败已接线；② 目录/RAG 均不可用受线性状态机阻塞，未接线并记录 |

未改 `policy.py` 语义、`claims.py`、`workflows.py`、`intent.py`、`feature_assistant/**`、
`CONTRACT_VERSION`、`AgentEventType`；未新增依赖；未做灰度放量；未改预算。

## 2. T1：路由顺序与开关

新开关：`AGENT_UNDERSTAND_ROUTING_ENABLED=false`（`settings.py`、三份 env 模板、`AI_SERVICE.md` 已同步）。

开关开启后的顺序（写死在 driver）：

1. **规则快路径**：问候（`signals` 含 `greeting`）、显式命令（转人工等）、
   候选选择回调（`request.feature_selection` 非空）、高精度存在性（aspects 含 `existence`）、
   显式需求（`signals` 含 `requirement`）→ `PolicyEngine.decide(intent=...)`；
2. 其余 → 复用 `UnderstandingShadow.understand()` 调用 LLM 结构化理解 →
   `PolicyEngine.decide(understanding=...)`；
3. LLM 超时/非 200/JSON/schema/禁止项/异常 → 规则分类器 →
   `PolicyEngine.decide(intent=...)`。

LLM 理解转 `IntentResult` 时：

- `task_intent`/`aspects` 用 LLM 原始输出（**不**把策略层过滤后的 aspects 透传给检索，
  保持现状）；`feature_route` 仅 feature 类任务设为 `existing` / `potential_gap`；
- `feature_ref` 取首个 mention 的 `resolved_name`/`text`，并 `normalize_feature_ref`；
- `needs_clarification`/`clarification_question` 取策略层结果，不透传模型文本；
- `provenance="llm"`，`signals=["llm_understanding"]`。

策略层 deny 在 LLM 路径生效：`out_of_scope` / `workflow_disabled` / `business_query_disabled`
→ 固定 `DECLINE`；规则快路径与 fallback 保持卡 D 行为（不改变既有 DECLINE/DEGRADED 分支）。

### 2.1 固定澄清问题适配（跨卡缺陷）

`policy.py` 的 `CLARIFY_MISSING_SUBJECT`（"请提供要查询的特征名或字段名，例如 user_gender。"）
**不在** `claims.py` 的 `_CLARIFICATION_TEXTS` 固定集合中，直接使用会被
`verify_outcome` 以 `CLARIFICATION_NOT_FIXED` 拒绝。本卡不允许修改 policy/claims，因此
driver 做确定性收敛：

- 多名称 / 存在性+属性混合：原样使用策略层固定问题（均在 claims 集合内）；
- 缺主体且存在性意图：映射为
  "请提供唯一、完整的字段名（如 user_click_cnt_1d）；代词、中文泛称或多个名称不能用于判定是否存在。"；
- 缺主体且非存在性意图：映射为"请提供具体特征名。"；
- 未知文本一律退回收敛后的服务端固定问题，**绝不**透传模型文本。

### 2.2 provenance / 指标 / 事件

- `provenance ∈ {rule_fastpath, llm, rule_fallback}`，fallback 原因沿用 `ShadowFallbackReason`
  与 `NO_UNDERSTANDING_CLIENT`/`EXCEPTION`；
- 结构化日志：`understanding_routing_fallback`、`policy ... provenance/fallback`；
- 路由指标（只用已登记维度 `result`/`direction`，provenance 编码进指标名）：
  `understanding_routing_<provenance>_calls/seconds/tokens`、
  `understanding_routing_fallback_<reason>_calls`；
- `EXECUTION_FINISHED` 事件 payload 仅在开关开启时新增
  `intent_provenance` / `understanding_fallback_reason`；开关关闭时与卡 D 逐字节一致；
- 复用 `UnderstandingShadow.record()` 写 shadow 原有日志/指标（routing 与 shadow 同一次调用，
  routing 开启时不再额外跑一次 shadow）。

## 3. T2：不回归与金标指标

### 3.1 开关关闭等价性

- 857 条既有测试全绿（driver、Session 结算、claims、citations、outbox 全部未改）；
- 默认配置（routing 与 shadow 均关闭）不注入 `UnderstandingShadow`，零额外模型调用；
- 开关关闭时 `EXECUTION_FINISHED` payload 不新增字段，不写路由指标。

### 3.2 开关开启：70 条金标混合路由

LLM 理解来自已提交 shadow 报告：分歧行取 `llm` 快照，未分歧行与规则相同；
快路径 16 条、LLM 54 条；策略层对 deny 行按 `unsupported` 计入 task 指标。

| 指标 | 规则基线 | 混合路由（开关开启） |
| --- | --- | --- |
| task 准确率 | 0.6286 | **0.8857** |
| aspects 召回 | 0.6667（32/48） | **1.0000（48/48）** |
| needs_clarification 准确率 | 0.8571（60/70） | **0.8714（61/70）** |
| out_of_scope 召回 | 0.0（0/9） | **0.4444（4/9）** |
| out_of_scope 误报 | 0 | 0 |
| 存在性高危差异 | — | **0** |

结论：开关开启后 task/aspects/澄清/域外均不劣于规则基线，存在性高危 0。

### 3.3 安全与 fallback

- LLM 超时、禁止项命中均回退规则，不抛未捕获异常、不降级主链路；
- 策略层 deny（out_of_scope 等）在 LLM 路径产出固定 DECLINE；
- handoff（显式转人工、连续澄清失败）仍走既有 `finish_attempt`/outbox，无第二套副作用通道；
- 策略层过滤后的 aspects **不**进入检索过滤；driver 使用 LLM 原始 aspects，存在性仍只走
  权威目录分支。

## 4. T3：端到端隔离（未验证）

缺真实飞书/Web 部署环境，以下未验证：

1. 开启开关后 answer / citations / claims 与关闭时逐字段一致；
2. HANDOFF 投递、outbox 恢复与人工接手链路。

所需环境：部署实例、飞书测试群与凭据、真实模型/RAG/目录、可注入故障的网关。

## 5. T4：handoff 运行时信号（部分完成）

- **③ 连续澄清失败已接线**：driver 从 `request.history` 统计 assistant 消息中
  服务端固定澄清问题的次数，routing 开启时传入 `clarification_failures`；
  ≥2 时策略层返回 `HANDOFF_CLARIFY_FAILED`，driver 产出 HANDOFF。开关关闭时不传该信号，
  保持卡 D 行为。
- **② 目录/RAG 均不可用未接线**：当前状态机在目录硬失败时直接 DEGRADED，不会继续调用 RAG；
  RAG 硬失败时目录已成功。单个决策点无法同时得到两个 `False`，除非把“空结果”也视为不可用
  （会改变 DEGRADED 语义）或重构失败处理。本卡按边界不改路由语义，记录为未验证，
  留给卡 F/后续卡裁定。
- `catalog_available` / `retrieval_available` 仍未从 driver 传入，保持策略层默认值。

## 6. 接口/契约变化

- 新配置：`agent_understand_routing_enabled: bool = False`；
- `AgentDriver` 新增路由分支；`_RunState` 增加路由 provenance/fallback 字段；
- 新增路由指标名（见 §2.2）；`EXECUTION_FINISHED` payload 仅在开关开启时新增两个键；
- 未改 `CONTRACT_VERSION`、`AgentEventType`、claims/workflows/intent/policy。

## 7. 限制

1. 70 条窗口重复/噪声与共享 LLM 偏差限制不变；
2. shadow 报告只保留首个 `feature_ref`，多 mention 无法重建；混合路由中澄清指标为近似值；
3. LLM 重跑存在波动（卡 C 已见 `needs_clarification` 0.8429→0.8571）；
4. 卡 C 的 20s 预算风险未处理：P95 叠加 24.029s、全超时 26s；接线会叠加理解层耗时，
   灰度前必须由卡 F 处理；
5. task 指标对策略层 deny 行按 `unsupported` 计；这是混合路由口径，不能与纯规则报告直接混用。

## 8. 哈希与命令

不可改文件复核（sha256 前 12 位，与卡内一致）：

| 文件 | 哈希 |
| --- | --- |
| `ai_service/contracts/claims.py` | `c1095b78fe93` |
| `ai_service/runtime/workflows.py` | `2f01d49aad60` |
| `datasets/intent/intent_cases.jsonl` | `887196a79466` |
| `ai_service/runtime/intent.py` | `acae7034ad30` |
| `ai_service/runtime/policy.py` | `be3387866344`（只调用未改） |

本卡产物：

| 文件 | 哈希 |
| --- | --- |
| `ai_service/runtime/driver.py` | `f8380364a134` |
| `ai_service/settings.py` | `d38aeeb32054` |
| `ai_service/app.py` | `d4e0e5ee518a` |
| `docs/AI_SERVICE.md` | `e9126da2b418` |
| `tests/test_understanding_routing.py` | `260b5b03b868` |
| `tests/test_understanding_routing_population.py` | `d9d39d38ffef` |

收口门禁：`ruff` All checks passed；`pytest -q` **868 passed**（开卡基线 857；
新增 11 条：driver 路由 10 + 70 条金标 1）。

## 9. 给卡 F 的交接

1. **新基线**：868 passed、ruff 全绿；开关 `AGENT_UNDERSTAND_ROUTING_ENABLED` 默认 false，
   回滚只需关闭开关；`CONTRACT_VERSION` 未变。
2. **未验证/未接线**：T3 端到端与 HANDOFF 投递未验证；T4 ②（目录/RAG 均不可用）受线性
   状态机阻塞未接线；20s 预算风险仍在，且接线会叠加理解层 P95 约 1.0s。
3. **指标与冲突**：开关开启混合路由 task 0.8857 / aspects 召回 1.0 / 澄清 0.8714 /
   域外召回 0.4444（0 误报）/ 存在性高危 0；`error_code` UNKNOWN 68.8% 与预算重设仍是
   灰度前置。
