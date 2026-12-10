# R5a：结构化 claims 生成层

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §3（execution 构建 draft）、§8（校验前生成）；
> 实施计划：[discuss/20261210-llm-replaces-rule-intent.md](20261210-llm-replaces-rule-intent.md) 卡 R5a。
> 性质：整体重写第五张刀卡（生成层）。只生成结构化 claims，不接线 runtime、不实现校验/渲染。

## 1. 范围

- 新增 `ai_service/execution/generation.py`：`ClaimGenerator`、`GenerationResult`、
  `GenerationFailure`、`SkipReason`；
- 输入 `ExecutionResult` + `Request`，输出 `contracts/claim.py` 的 `AnswerDraft`；
- 不 import 旧 `contracts/agent.py` / `contracts/claims.py` / `runtime/model_builder.py`；
- 新增生成层独立配置 `AGENT_GENERATION_TIMEOUT_SECONDS` / `AGENT_GENERATION_MAX_TOKENS`。

## 2. 公开接口

| 名称 | 说明 |
| --- | --- |
| `ClaimGenerator.generate(execution, request)` | 返回 `GenerationResult`；不抛未捕获异常 |
| `ClaimGenerator.from_settings(settings)` | 使用生成层独立超时与 token 上限 |
| `GenerationResult` | `draft` / `skipped` / `skip_reason` / `failure` / `attempts` / `repairs` / tokens / `latency_ms` |
| `GenerationFailure` | `TIMEOUT` / `HTTP_ERROR` / `INVALID_JSON` / `SCHEMA_INVALID` / `FORBIDDEN_CONTENT` / `UNKNOWN_EVIDENCE` |
| `SkipReason` | `EXISTENCE_SHORT_CIRCUIT` / `SOP_TEMPLATE` / `NON_GENERATIVE_TEMPLATE` / `EXECUTION_NOT_READY` / `NO_EVIDENCE` |
| `GENERATION_PROMPT_VERSION` | `generation-claims-v1` |

## 3. 调用与跳过语义

只有 **CONSULTATION + 执行状态 OK + 有证据 + 非短路** 才调用模型：

| 场景 | 行为 |
| --- | --- |
| `short_circuit=True` 或 EXISTENCE 模板 | 不调模型，`EXISTENCE_SHORT_CIRCUIT`，由固定存在性模板处理 |
| SOP 模板 | 不调模型，`SOP_TEMPLATE`，由 SOP 固定模板渲染 |
| CLARIFY / DECLINE / HANDOFF / SMALLTALK | 不调模型，`NON_GENERATIVE_TEMPLATE` |
| 执行状态非 OK（EMPTY/FAILED/DENIED/TIMEOUT） | 不调模型，`EXECUTION_NOT_READY` |
| 无证据 | 不调模型，`NO_EVIDENCE` |

跳过结果 `draft=None`、`attempts=0`、`error_code=None`，由上游按计划模板结算。

## 4. Prompt 与输出约束

- 只输出 `{"claims":[...]}`；claims 1..50，每条 evidence_ids 1..20；
- 只能引用 prompt 中实际提供的 evidence_id（最多 10 条证据，单条截断 2000 字符）；
- kind 不允许 `existence`；不得输出 URL、SQL、工具名、引用标记、Markdown 或用户可见结语；
- 不得断言特征存在/不存在；存在性由目录固定模板处理；
- 只写证据中可核实的事实，不补充证据外信息。

本地校验在模型输出后再次执行：

1. JSON 解析失败 → `INVALID_JSON`；
2. `AnswerDraft` 契约校验失败 → `SCHEMA_INVALID`；
3. claim kind 为 `existence`、文本含 URL/SQL/工具名/存在性结论 → `FORBIDDEN_CONTENT`；
4. claim 引用未提供的 evidence_id → `UNKNOWN_EVIDENCE`。

## 5. 失败与 repair

- 网络/超时/非 2xx/响应信封非法 → 直接失败，不 repair；
- 非法 JSON / schema / 禁止内容 / 未知 evidence_id → **repair 1 次**：
  把上一次输出（截断 4000 字符）作为 assistant 消息，并追加修复指令；
- repair 后仍失败 → `draft=None` + `failure`，`error_code` 为
  `MODEL_INVALID_OUTPUT`（输入问题）或 `MODEL_UNAVAILABLE`（超时/HTTP）；
- 不落半可信答案，校验层（R5b）据此降级。

## 6. 配置

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `AGENT_GENERATION_TIMEOUT_SECONDS` | 12 | 生成层独立超时，不占理解层预算 |
| `AGENT_GENERATION_MAX_TOKENS` | 1024 | 单次 claim 输出上限 |

同步写入 `.env.example`、`.env.production.example`、`deploy/.env.full.example`。

## 7. 测试

`tests/test_generation_target.py`，19 个用例：

- 成功：结构化 draft、usage、prompt 版本、请求头与 `max_tokens`；
- EXISTENCE 短路：零模型调用；
- SOP / 非生成模板 / 非 OK 执行 / 无证据：四类跳过；
- 非法 JSON：repair 1 次后成功；schema 失败：repair 1 次后成功；
- repair 后仍非法：降级且无 draft；
- 未提供 evidence_id：repair 后成功；仍引用未知 id：`UNKNOWN_EVIDENCE` 失败；
- 禁止内容（URL / SQL / 工具名 / 存在性结论 / existence claim）触发 repair；
- 超时 / 500：`MODEL_UNAVAILABLE`，不 repair；
- `from_settings` 使用生成层独立预算；构造参数边界。

## 8. 实测状态

- ruff：通过；
- 新增测试 19 passed；全量 pytest 结果见提交记录。

## 9. 未验证项

- 未接线 runtime/R5b/R6；HTTP 端点仍走旧链路；
- 未跑真实模型网关；prompt 只声明 JSON 输出，未启用供应商 JSON mode；
- 未做生成质量评测（事实性/引用正确率在 R7 统一重建）；
- repair 只做一次单轮修复，不做模型侧自检或多轮；
- 未实现 token 级上下文裁剪，证据按条数与字符数截断。
