# 模型输出格式约束：供应商 JSON mode + finish_reason 采集（2026-12-11）

> 触发：G021 连续两轮 `MODEL_INVALID_OUTPUT`，需要判断是「模型多写说明」还是
> 「被 max_tokens 截断」；同时用户询问能否从协议层约束输出格式。
> 依据：`docs/AI_SERVICE.md` §5/§8。

## 1. 范围

| 项 | 改动 |
| --- | --- |
| 配置 | 新增 `AI_MODEL_JSON_MODE_ENABLED`（默认 `false`），理解层与生成层共用 |
| `ai_service/execution/generation.py` | `ClaimGenerator(json_mode=...)`：开启时请求带 `response_format={"type":"json_object"}`；采集 `choices[0].finish_reason`，失败时写入日志、`GenerationResult.failure_finish_reason` 与 `MODEL_CALL_FINISHED` 事件（`error_finish_reason`） |
| `ai_service/understanding/service.py` | 同一开关；JSON 失败日志补 `finish_reason` |
| `.env.production` / `deploy/.env.production` | 设为 `true`（网关为 `https://api.deepseek.com/v1`，官方支持该参数） |
| `.env.example` / `.env.production.example` | 模板默认 `false`，附「网关不支持会 400」说明 |

未改：claim schema、禁止项、evidence 校验、repair 次数、失败码、降级语义、
`utils.load_first_json_object()` 的容错解析。

> 该键在 S10 曾因「无消费者」被当作死键从生产 env 删除；本次补上真实消费者
> （理解层与生成层请求参数、失败日志与事件字段）后重新引入，不再是死键。

## 2. 为什么做

1. **格式约束分三层**：
   - prompt 约束（已有）：只写「只输出一个 JSON 对象」，模型仍可能加说明；
   - **JSON mode（本次）**：`response_format={"type":"json_object"}` 由供应商保证
     content 是合法 JSON 字符串，但**不保证 schema**，本地 `AnswerDraft` /
     `Understanding` 校验仍是唯一 schema 门禁；
   - structured outputs（`json_schema`，未启用）：DeepSeek Chat Completions 目前只支持
     `json_object`；若未来网关支持，可再加一层 schema 强制。
2. **截断无法靠格式解决**：JSON mode 下 `max_tokens` 不足仍会返回空或半截 JSON。
   此前解析失败只看得到 `json_decode_failed`，无法区分原因；`finish_reason=length`
   是供应商给出的确定性信号。

## 3. 契约

请求（仅开关开启时追加）：

```json
{"model": "...", "messages": [...], "temperature": 0, "max_tokens": 1024,
 "response_format": {"type": "json_object"}}
```

响应采集：

```json
{"choices": [{"message": {"content": "..."}, "finish_reason": "stop"}]}
```

- `finish_reason` 缺失或非字符串 → 记 `null`，不影响解析；
- 失败路径新增可观测字段：

```text
generation_finished ... reason=INVALID_JSON detail=json_object_not_found
finish_reason=length prompt_tokens=... completion_tokens=... preview=...
```

`MODEL_CALL_FINISHED` 失败时 payload 追加 `error_detail` / `error_preview` /
`error_finish_reason`（后者是本次新增），诊断端点可直接判读。

## 4. 判读

| 现象 | 结论 | 处置 |
| --- | --- | --- |
| `error_finish_reason=length` | 被 max_tokens 截断 | 调大 `AGENT_GENERATION_MAX_TOKENS` 或限制 claims 条数，**不要**放宽解析 |
| `finish_reason=stop` + preview 有完整 JSON | 解析已成功或只是包装文字 | 无需处理 |
| `finish_reason=stop` + preview 是纯文本/数组 | 模型未按格式输出 | 查 prompt 与 JSON mode 是否生效 |
| HTTP 400 且开启 JSON mode | 网关不支持 `response_format` | 改回 `false`，无需改代码 |

## 5. 回滚

只改配置：两个生产 env 把 `AI_MODEL_JSON_MODE_ENABLED` 改回 `false` 并重建 ai-service。
代码默认值也是 `false`，删除该行等价于关闭。

## 6. 测试与实测

新增/更新：

- `test_json_mode_sends_response_format_when_enabled`（生成层）；
- `test_json_mode_sends_response_format_when_enabled`（理解层）；
- `test_success_returns_structured_draft_only` / 理解层成功用例补「默认不带
  `response_format`」断言；
- `test_truncated_json_repairs_then_degrades_with_usage` 断言
  `failure_finish_reason == "length"`；
- `test_generation_failure_detail_is_emitted_in_model_call_event` 断言事件里的
  `error_finish_reason`。

门禁：`ruff` 全绿；全量 **622 passed**。

**未验证**：真实 DeepSeek 网关上开启 JSON mode 的端到端表现；需部署后重跑
`--ids G021,G024,G068,G069` 并检查 `error_finish_reason`。若出现 `MODEL_UNAVAILABLE`
且网关返回 400，按 §5 回滚。

## 7. 限制

1. JSON mode 只约束「合法 JSON」，不约束字段与取值；schema 校验、禁止项、
   evidence 绑定全部保留。
2. 供应商可能因 max_tokens 返回空 content；此时 `finish_reason=length`，按 §4 处理。
3. 未启用 `json_schema`（structured outputs）：DeepSeek Chat Completions 不支持，
   接入支持该能力的网关时再评估。
4. 开关是全局的（理解层与生成层共用），不做按调用点区分。
