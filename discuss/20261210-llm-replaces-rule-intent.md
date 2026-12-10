# ai-service 整体重写实施计划

> 目标设计见 [docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md)（唯一架构设计文档）。
> 性质：**整体重写，不是迁移**。当前处于开发阶段：不考虑现网/飞书链路可用性、不设计逐步回滚、
> 不做新旧双实现并存；各刀卡**直接实现目标设计**，完成后一次性替换。
> 现状锚点（要废弃的东西）见 §10。

## 1. 重写原则

1. **按目标设计写，不按现状改**：新代码只实现 `docs/agent-runtime-selection.md` §1–§13，不保留旧结构。
2. **契约先行**：`contracts/` 是唯一真源，所有模块对着它写。
3. **规则意图层整体删除**：不保留、不兜底、不做快路径（命令与候选回调的处理见 D2）。
4. **每张刀卡一窗口**：一张卡只做一个模块，能独立跑通 `ruff` + `pytest` + 契约测试。
5. **不做回滚设计**：开发阶段直接改；发布时整包替换，回退 = 回退部署版本。

## 2. 刀卡划分

| 卡 | 模块 | 交付内容 | 门禁 |
| --- | --- | --- | --- |
| **R1** | `contracts/` + 骨架 | Request / Understanding / ExecutionPlan / Evidence / Claim / Outcome / Event 全部契约；目录骨架 | 契约单测（枚举、必填、禁止项、长度与类型边界） |
| **R2** | `understanding/` | LLM 结构化理解：prompt、schema 校验、禁止项、超时与 token 上限、重试与降级、`resolved_query` 约束 | 成功/超时/非法 JSON/禁止项四类单测；失败必须降级不抛未捕获异常 |
| **R3** | `policy/` | `Understanding → ExecutionPlan`：principal→知识范围（fail-closed）、风险分层、aspects 过滤、澄清/拒绝/域外专用通道/前置门控/handoff、计划模板（≤2 步） | 计划枚举封闭；模板与步骤白名单测试；`filtered_aspects` / `deny_reason` / `handoff_reason` 可追溯 |
| **R4** | `tools/` + `execution/` | `tools/catalog.py`、`tools/rag.py`（含 **SOP 受控查询**与占位）、`execution/` 按 plan 调用、权限与范围过滤前置、coverage 三态、目录证据隔离、EXISTENCE 短路 | 工具只读；范围为空 fail-closed；空结果≠不存在；401/403/超时≠空 |
| **R5a**（已交付） | `execution/generation.py` | 回答模型 → `AnswerDraft`：只在 `CONSULTATION` + 执行 OK + 有证据时调用；其余（EXISTENCE 短路 / SOP / CLARIFY / DECLINE / HANDOFF / SMALLTALK / 未就绪 / 无证据）返回 `skipped` 且零调用；本地拒绝 `kind=existence`、URL、SQL、工具名、存在性结论与未知 `evidence_id`；repair 1 次；失败码 `MODEL_INVALID_OUTPUT` / `MODEL_UNAVAILABLE`；配置 `AGENT_GENERATION_TIMEOUT_SECONDS=12` / `AGENT_GENERATION_MAX_TOKENS=1024` | 成功 / 非法 JSON / schema 失败 / repair 后仍失败 四类单测；不得产出未提供 evidence_id 的 claim |
| **R5** | `verification/` + `render/` | claims×evidence 判定（含 EXISTENCE 只绑目录证据、存在断言文本门禁、approved sources、visibility/trust、字段级、**必须区分 R4 状态语义**、**必须区分生成层 `skipped` 与失败**、**不得再触发第二次生成**）；renderer 固定模板、**引用上限**、SOP 模板、存在性模板、**每个错误码的固定模板** | 伪造 outcome 必须被拒；renderer 不引入新事实；skipped 路径不得降级 |
| **R6** | `runtime/` + `observability/` + `app.py` | 三态状态机、预算/取消/租约、事件 NDJSON + durable ack、attempt 防重、有界指标 + histogram、`/v1/agent/execute` `/healthz` `/metrics` 装配；**必须注入 `PolicySignals` 真实可用性** | 预算耗尽降级；租约不可确认即停；事件失败即终止 |
| **R7** | 收口 | ① 按删除边界清理旧实现（**必须先核实引用**，见 §4）；② 评测资产重建（A2/A2' 改评 LLM 理解 + **重评存在断言门禁误杀率**）；③ 文档同步（`docs/AI_SERVICE.md` 重写、`ARCHITECTURE.md` §5、`FEATURES.md`、`HANDOFF.md`、CODE_GUIDE）；④ 部署配置与打包白名单；⑤ 删除后本地全链路冒烟 | 全量 `ruff` + `pytest` 绿；无死代码、无残留开关；删除后新链路仍能跑通；文档与代码一致 |

**卡间依赖**：R1 → R2/R3 → R4 → **R5a → R5** → R6 → R7（R2 与 R3 可并行）。

## 3. 新建模块清单

```text
ai_service/
  app.py                     装配 + 鉴权 + 租约预检 + 三端点
  settings.py                配置（无 shadow/routing 开关）
  contracts/                 Request / Understanding / ExecutionPlan / Evidence / Claim / Outcome / Event
  understanding/             prompt、schema、校验、重试、降级
  policy/                    Understanding → ExecutionPlan
  execution/                 按 plan 调工具、聚合证据、EXISTENCE 短路；内含 generation.py
  tools/                     catalog.py / rag.py（SOP 走 rag 受控查询）
  verification/              claims×evidence 判定
  render/                    确定性文案
  runtime/                   三态状态机、预算、取消、租约、事件、attempt 防重
  observability/             事件、有界指标、trace
```

## 4. 废弃清单（R7 执行）

**可直接删除**（新链路未引用，已核实）：

- `ai_service/runtime/{driver,intent,model_builder,phases,policy,sop,tools,understanding,workflows}.py`
  （旧编排；`runtime/` 下只保留 `agent_runtime.py`）
- `ai_service/contracts/{agent,claims}.py`（旧契约）
- `ai_service/{event_sink,metrics,telemetry,retrieval,catalog}.py`（被 `observability/` 与 `tools/` 取代）
- `tests/support/legacy_app.py`（R6 复制的旧 app 副本）
- 开关：`AGENT_UNDERSTAND_SHADOW_ENABLED`、`AGENT_UNDERSTAND_ROUTING_ENABLED`、`_routing_fixes_enabled`
- 规则意图相关评测脚本与测试（见 §6）

**仍被新链路引用，必须先迁移或保留**（不可盲删）：

- `ai_service/cancellation.py`：`LeaseSnapshot` ← `runtime/agent_runtime.py`；`HttpLeaseChecker` ← `app.py`
- `ai_service/attempt_registry.py`：`AttemptRegistry` / `AttemptAlreadyExecuting` ← `app.py`
- `ai_service/http_clients.py`：`SharedHttpClients` ← `app.py`
- `ai_service/utils.py`：`utcnow` / `new_id` ← execution / tools / verification / observability / runtime

**由 R7 决定去留**（与新链路无耦合）：`ai_service/gateway_probe.py`（阶段 0 探针 CLI）、
`ai_service/feature_identity.py`；保留需在文档注明用途。

## 5. 必须先裁定的设计问题

| 编号 | 问题 | 建议 |
| --- | --- | --- |
| **D1** | 理解失败重试策略 | 网络/超时/5xx **重试 1 次**；JSON 非法 / schema 失败 / 禁止项 **不重试**；最终 `DEGRADED(UNDERSTANDING_UNAVAILABLE)` |
| **D2** | 候选选择回调与显式转人工命令 | 保留**确定性处理**（回调是签名 token 校验、命令是命令，不是意图理解）；问候交给 LLM |
| **D3** | 是否保留格式校验类正则 | 保留（如字段名格式校验），它们不是意图理解 |
| **D4** | `resolved_query` 接入 | `resolved_query or question`，并记录原 question 供审计与渲染 |
| **D5** | SOP 占位字符串 | 集合名 `kb_sop_chunks_placeholder`；文档 ID `sop:register_feature:placeholder` 等；真实 KB 接入后替换 |
| **D6** | 引用上限 N | 默认 **5** 条，超出按相关性截断并记录被截断数 |
| **D7** | 知识范围为空时 | **fail-closed**：拒绝并固定提示，不得放宽为全量检索 |

## 6. 评测与测试资产

- **保留为回归门禁数据**：A2（70 条总体金标）、A2'（216 条构造集）。
  评测对象从规则分类器改为 **LLM 理解**；指标仍按 task / aspects / feature_ref / 澄清 / 域外 /
  存在性高危**分别**统计，不合并成单一准确率。
- **删除**：只断言规则分类器行为的测试与脚本（`test_feature_intent_ref.py`、`test_intent_lookup_rule.py`、
  `eval_intent_confusion.py`、`eval_intent_robustness.py` 等）。
- **改造**：shadow 相关测试改为理解层主链路测试；`check_agent_replay.py` 改为新链路回放。
- 金标口径不变：**该窗口普查 + 人工复核**，不得表述为线上误判率。

## 7. 配置与部署

- 配置只保留：理解层超时与 token 上限、重试次数、模型/RAG/目录连接与超时、预算与租约、指标开关。
- 同步 `.env.example` / `.env.production.example` / `deploy/.env.full.example`。
- 发布 = 整包替换；**回退 = 回退部署版本**（目标态没有"关开关回到规则"）。

## 8. 风险

| 风险 | 缓解 |
| --- | --- |
| 理解层单点依赖（网关挂 = 全链路挂） | 重试 + 明确降级码 + 失败率监控 |
| 存在性识别精度下降 | EXISTENCE 专用澄清 + 目录短路 + 后置 claims 门禁兜底 |
| 整体重写期间无可用服务 | 开发阶段接受；发布前一次性替换 |
| 非确定性 | 固定 prompt 版本进指标维度；回归按分布判定 |
| SOP 无真实内容 | 占位字符串先跑通链路；KB 接入后替换 |

## 9. 验收

1. 存在性违规 0；`EXISTENCE` claim 全部绑定目录证据。
2. 理解失败不落半可信答案（重试后 DEGRADED，无未捕获异常）。
3. `resolved_query` 只影响检索 query，不覆盖原始 question 与输入快照。
4. 策略层产物可解释：`filtered_aspects` / `deny_reason` / `handoff_reason` 可追溯。
5. 生成层不产出未提供 `evidence_id` 的 claim；`short_circuit=True` 时零模型调用。
6. 校验层正确区分工具状态语义：`FAILED` 不当空结果、`COVERAGE_NOT_REPORTED` 不当完整覆盖、`DENIED` 不当无数据。
7. 规则意图层与旧编排**完全移除**，无死代码、无残留开关。
8. 全量 `ruff` + `pytest` 绿；文档与代码一致。

## 10. 现状锚点（要废弃的东西，2026-12-10 实测）

- `ai_service/` 9707 行；`driver.py` 2205 行 / 45 方法；`intent.py` 831 行（`provenance="rule"`）；
  `claims.py` 1225 行；`tools.py` 809 行；`understanding.py` 470 行；`policy.py` 459 行；
  `model_builder.py` 572 行；`catalog.py` 434 行；`sop.py` 97 行。
- `driver.py` 永远先跑规则分类器；`_is_rule_fastpath` 五类短路；`_route_intent` 规则 → LLM → 规则 fallback。
- `policy.py` / `driver.py` 依赖 `intent.py` 的 `validate_compatibility`；`model_builder.py` 从 `intent.py` 导入 `IntentResult`。
- 检索 query 只用本轮 `question` + `feature_ref`；`resolved_query` / `multi_intent` 无人消费。
- `sop.py` 无生产调用方。
- 开关：`agent_understand_routing_enabled` / `agent_understand_shadow_enabled` 默认 false。
- 门禁基线：`pytest` 890 passed；`ruff` 全绿。
