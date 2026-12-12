# 刀卡 G2：调用观测与 usage 收口（2026-12-11）

> 前置：G0 usage 数据流与 G2 施工包；建议在 G1 后执行，避免同文件并发修改。
> 上游：[总体方案](20261211-governance-complexity-consistency-plan.md) ·
> [G0](20261211-task-card-g0-call-inventory.md)
> 目标：真实发生的模型/工具调用在事件、指标、诊断中可归因，token 不丢、不重复计算。
> **只改观测载荷与测试；若发现必须改变生成/重试/结算行为，停手另开任务。**

## 0. 启动提示词

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261211-task-card-g2-call-observability.md（G2）
输入：G0 报告的调用矩阵与 usage 字段流。

优先补齐 understanding / MODEL_CALL_FINISHED 的 model、input_tokens、output_tokens，
沿用 RunDiagnosticsService 已读取的键名，不新建表、不新增 EventType。
先核清 GenerationResult 中 token 是最后一次还是累计值；多次调用不得标成 total 后重复累加。
允许小范围调整 diagnostics 聚合，但不得改 outcome、错误码、重试、状态机、预算和引用规则。
每补一个字段都要有 runtime/诊断测试；ruff/pytest 真实通过。
同步直接相关的当前态文档与 env 说明（如有），新增实施记录并登记 CODE_GUIDE；不自动 commit。
```

## 1. 开卡与基线

1. 记录 git status/HEAD，确认 G1 是否已执行及当前差异；
2. 运行 ruff 与全量 pytest，要求无 failed；环境问题按总案处理，不得在未知基线开发；
3. 重读：
   - `ai_service/understanding/service.py` 的 result 数据结构；
   - `ai_service/execution/generation.py` 的 `GenerationResult` 与 `_usage`；
   - `ai_service/runtime/agent_runtime.py` 的 understanding/generation 事件；
   - `feature_assistant/services/run_diagnostics.py` 的 token 汇总；
   - `feature_assistant/services/run_event_service.py` 的 payload 校验；
   - `ai_service/contracts/event.py` 与 `ai_service/contracts/response.py`。

## 2. 必做项（以 G0 证据为准）

### T1 理解层事件补齐

`UNDERSTANDING_FINISHED` 当前已有 status/error/task_intent/aspects/mentions/latency_ms。
若 `UnderstandingResult` 已含 `model/prompt_tokens/completion_tokens`：

- 增加 `model`；
- 增加 `input_tokens`、`output_tokens`；
- token 为 `None` 时省略或显式 null，按现有 payload 校验允许的方式处理；
- 不把 `prompt_tokens` 改名为另一套字段后又在诊断层重复兼容；统一使用
  `input_tokens/output_tokens` 作为事件键（与 `RunDiagnosticsService` 一致）。

若理解层实际没有 result 字段，只有局部变量，则在结果对象中承接，**不改变调用与降级逻辑**。

### T2 生成阶段事件补齐

`MODEL_CALL_FINISHED` 当前已有 status/attempts/repairs/error_code/claims。
补充：

- `model`；
- `input_tokens`、`output_tokens`；
- 如需要，`token_scope="last_call"|"stage_total"`，但仅在确有两种口径时添加，避免无意义字段。

口径要求：

1. 一次 attempt 的生成阶段可能有首次调用 + repair；
2. 如果 `GenerationResult` 当前保存的是最后一次调用值，事件只能如实表示“最后一次”，
   或在本卡改为阶段累计后再表示“合计”；
3. 不得把最后一次值命名为 total，也不得让诊断层把同一阶段的 total 再加到多条记录上；
4. 失败调用没有 usage 时为 null/缺省，不填 0（0 表示真实为零）。

推荐：阶段事件上报**本次 run attempt 内理解、生成各自的累计值**，并保留 attempts/repairs。
若累计需要改动较多生成逻辑，则采用最小方案：事件只报最终一次，新增 `token_scope="last_call"`，
同时在 G3/FOLLOW-UP 记录“阶段累计待后续”。不得为了凑完整成本而扩大改动。

### T3 Session 校验与诊断

- 对新增的可选非负整数字段使用现有 `optional_nonnegative_int` 校验；
- 若需要可选字符串 `model`，先评估是否增加通用 `optional_str`，只做最小实现并补测试；
- `RunDiagnosticsService` 继续以 `MODEL_CALL_FINISHED` 的
  `input_tokens/output_tokens` 汇总；
- 明确 `runs.prompt_tokens/completion_tokens` 与事件回退的优先级：
  run 字段有值时不重复加事件；为空时才使用事件合计（现有逻辑保持）；
- 若 run 字段从未写入，本卡**不强制新增结算写入**；先保证诊断通过事件可见，
  并在交接中明确“run 列未落值”。如 G0 证明已有 response diagnostics 通道且改动很小，
  可在 `finish_attempt` 写入，但必须有独立测试且不得新增迁移。

### T4 工具调用观测边界

不新增事件类型。按现有结构：

- 计划内执行：保留一次 `TOOL_STARTED/TOOL_FINISHED` 聚合事件，
  `tool_calls` 为实际结果数；每工具状态继续进 `agent_tool_calls` 指标；
- 澄清候选：保留 `purpose=clarify_candidates` 与独立事件对；
- 若 G0 发现某条真实外部调用完全无事件，优先用现有 `TOOL_STARTED/TOOL_FINISHED`
  补上报，`purpose` 用于区分；
- 不把 `run_id/message_id/tool 名称之外的高基数 ID` 放入 Prometheus 标签；
- 不给每次 RAG 调用新建 EventType，不把 payload 变成大段检索内容。

### T5 新增调用检查清单落地

把总体方案 §7 的 10 项检查写入 `docs/AI_SERVICE.md` 的可观测/运行章节，
或 `docs/ARCHITECTURE.md` 的对应章节（选一处，另一处放链接，避免两份重复）。

## 3. 明确不做

- 不新增 `EventType`、数据库表/列、迁移或 HTTP 接口；
- 不实现 token 费用、预算告警、模型 fallback；
- 不记录完整 prompt、回答正文、密钥或个人信息到指标；
- 不为了“每个工具一条 started/finished”重构 runtime；
- 不改变模型 temperature、max_tokens、timeout、重试与 repair 次数；
- 不修改评测脚本和 `datasets/expected/**`；
- 不做会话级聚合监控（属于后续阶段 3）。

## 4. 测试要求

至少覆盖：

1. 理解成功：事件带 model/token（有 usage 时），缺 usage 时不报错；
2. 生成成功：事件 token 与 `GenerationResult` 口径一致；
3. 首次 + repair：明确断言是“累计”还是“最后一次”，防止以后误改；
4. 诊断：同一 run 多个模型事件能汇总；run 字段存在时不走重复回退；
5. 非法 token（负数、布尔、字符串）按现有 optional 校验规则被拒绝或忽略，与设计一致；
6. 候选 RAG 与计划内 RAG 的 purpose/tool_calls 不混淆（已有测试可复用）；
7. 全量既有 runtime/diagnostics 测试不回归。

不允许只测“字段出现在 dict”而不测汇总口径。

## 5. 验收命令与证据

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
.\.venv\Scripts\python.exe -m pytest -q
```

实施记录 `discuss/20261211-governance-g2-observability.md` 必须包含：

- 改动前后的字段流；
- 每个事件的字段示例（使用虚构值，不含真实 ID/密钥）；
- token 口径与是否累计；
- 是否写入 run 列；若没有，明确写“诊断回退可见，run 列为空”；
- 测试名称、数量与真实输出末行；
- 未覆盖项和 FOLLOW-UP。

## 6. 白名单 / 黑名单

白名单：

- `ai_service/understanding/service.py`；
- `ai_service/execution/generation.py`；
- `ai_service/runtime/agent_runtime.py`；
- `ai_service/contracts/response.py`（仅确需透传 diagnostics 时）；
- `feature_assistant/services/run_event_service.py`（仅 payload 可选字段校验）；
- `feature_assistant/services/run_diagnostics.py`（仅汇总口径）；
- `feature_assistant/services/run_service.py`（仅 G0 证明可行的 run token 写入）；
- 对应 `tests/test_*runtime*.py`、`test_run_diagnostics*.py`、`test_run_events*.py`；
- 直接相关的 `docs/AI_SERVICE.md`、`docs/ARCHITECTURE.md`；
- 本卡实施记录与 `docs/CODE_GUIDE.md`。

黑名单：

- `ai_service/policy/**`、`verification/**`、`render/**`、`tools/**`（除非补事件必需且 G0 已列）；
- `migrations/**`、`datasets/expected/**`、部署/依赖文件；
- 真实 env、密钥与生产配置；
- 其他未列入的业务模块。

## 7. 停手条件

- 需要改变重试、生成结果或结算状态才能拿到准确 token；
- 需要新增 EventType/迁移才能实现；
- 发现既有 token 数据被重复计入且修复会改变历史报告口径；
- 目标文件有未提交改动且无法安全区分。

命中后记录方案选项并回报，不自行扩大。

## 8. 交接给 G3

- 列出最终事件字段与 token 口径；
- 列出仍缺失的观测项及原因；
- 列出需要 G3 修正的文档段落；
- 提供新的测试基线和未验证项；
- 不自动 commit。
