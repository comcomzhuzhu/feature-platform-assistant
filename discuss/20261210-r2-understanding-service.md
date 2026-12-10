# R2：LLM 结构化理解层

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §5（理解层）、§4.1（Understanding）；
> 实施计划：[discuss/20261210-llm-replaces-rule-intent.md](20261210-llm-replaces-rule-intent.md) 卡 R2。
> 性质：整体重写第二张刀卡。只新增目标态理解层，不接线路由、不改旧 driver。

## 1. 范围

- 新增 `ai_service/understanding/prompt.py`：固定 prompt、prompt 版本、history 截断；
- 新增 `ai_service/understanding/service.py`：一次 Chat Completions 调用，schema/禁止项校验、
  独立超时与 token 上限、网络/超时/5xx 重试 1 次、失败降级；
- 契约只使用 `ai_service/contracts/understanding.py` 与 `contracts/request.py`，
  不 import 旧 `contracts/agent.py` / `contracts/claims.py`；
- 不修改 `runtime/driver.py`，旧链路测试不受影响。

## 2. 公开接口

| 名称 | 说明 |
| --- | --- |
| `UnderstandingService` | 构造参数：base_url / api_key / model / timeout / max_tokens / client / max_attempts |
| `UnderstandingService.from_settings` | 读取 `AGENT_UNDERSTAND_TIMEOUT_SECONDS`、`AGENT_UNDERSTAND_MAX_TOKENS`，独立于回答模型预算 |
| `UnderstandingService.understand(question, history, run_id, turn_id)` | 返回 `UnderstandingResult`，不抛未捕获异常 |
| `UnderstandingResult` | `understanding` / `failure` / `attempts` / `latency_ms` / tokens / model / `prompt_version` |
| `UnderstandingFailure` | `TIMEOUT` / `HTTP_ERROR` / `INVALID_JSON` / `SCHEMA_INVALID` / `FORBIDDEN_CONTENT` |
| `UNDERSTANDING_UNAVAILABLE` | 降级错误码；调用方结算为 DEGRADED |
| `PROMPT_VERSION` / `build_messages` | prompt 版本与 messages 构造；history 只做指代消解 |

## 3. 关键语义

1. **一次调用产出全部字段**：task_intent / aspects / feature_mentions / resolved_query /
   sop_scenario / multi_intent / out_of_scope / needs_clarification / clarification_reason /
   confidence / provenance；不做多轮、不做工具循环。
2. **history 只用于指代消解**：取最近 4 条、单条截断 1000 字符；prompt 明确“不得作为检索词”。
3. **resolved_query 只用于检索**：允许空字符串（下游回退原 question），不覆盖原始 question；
   理解层不因空值报错。
4. **契约边界**：aspects ≤9、feature_mentions ≤10、confidence ∈ [0,1]、provenance 固定 `llm`；
   由 R1 契约在 `model_validate` 阶段强制。
5. **禁止项**：工具名、URL、SQL、权限码、workflow 名、任何存在/不存在结论；命中即
   `FORBIDDEN_CONTENT`，不重试。
6. **重试（D1）**：网络/超时/5xx 重试 1 次；JSON 非法 / schema 失败 / 禁止项不重试；
   4xx 不重试；最终返回 `understanding=None` + `error_code=UNDERSTANDING_UNAVAILABLE`。
7. **独立资源**：超时与 max_tokens 来自理解层配置；请求不占用回答模型调用的预算。

## 4. 测试

`tests/test_understanding_service.py`，19 个用例：

- 成功：完整字段、usage、prompt 版本、请求头与 `max_tokens`；
- 超时：重试 1 次后降级 `TIMEOUT`；
- 5xx：重试后成功；4xx：不重试直接 `HTTP_ERROR`；
- 非法 JSON / 畸形响应信封：不重试 `INVALID_JSON`；
- schema 失败：不重试 `SCHEMA_INVALID`；
- 禁止项 6 条参数：URL / SQL / 工具名 / workflow 名 / 权限码 / 存在性结论，均
  `FORBIDDEN_CONTENT` 且不重试；
- 空 `resolved_query` 允许；未知异常降级不抛出；
- history 截断与“仅用于指代消解”标记；
- `from_settings` 使用独立超时与 token；构造参数边界校验。

## 5. 与旧模块关系

- 新模块只依赖 `contracts/understanding.py`、`contracts/request.py`、`settings.py`；
- 旧 `runtime/understanding.py` 仍服务当前 driver 与 shadow/routing 开关，R7 删除；
- 本卡不接线策略层与 runtime，R6 装配时消费 `UnderstandingResult`。

## 6. 实测状态

- ruff：通过；
- 新增测试 19 passed；全量 pytest 结果见提交记录。

## 7. 未验证项

- 未接线路由/策略/runtime，HTTP 端点仍走旧链路；
- 未跑真实网关；prompt 只声明 JSON 输出，未启用供应商 JSON mode；
- 未做理解质量评测（A2/A2' 改为 LLM 理解的评测在 R7 统一重建）；
- 4xx（含 429）按设计不重试，未做限流退避。
