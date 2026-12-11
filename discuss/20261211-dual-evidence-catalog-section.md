# 咨询回答追加确定性「目录核验」段（2026-12-11，用户裁定）

> 背景：联调中咨询问题因模型夹带“存在”措辞被文本门禁拦截。用户提出并裁定：
> 权威目录输出不再作为阻断条件，而是作为一份新证据与 RAG 回答一起返回；
> 具体形态选择「renderer 固定目录核验段」，异常时明确「无法核验」且 RAG 照常回答。

## 1. 行为变化

CONSULTATION（有 `feature_ref`）：

```text
【口径】RAG claims + 引用 [S1][S2]
【目录核验】权威目录命中（快照 X） / 本次完整查询范围内未收录（快照 X） / 无法核验（原因）
```

- **命中**：`catalog` 返回 `OK` + CATALOG_RECORD → 固定文案「权威目录命中」+ 目录引用；
- **完整未命中**：`EMPTY` + `not_found=True`（完整覆盖）→「本次完整查询范围内未收录」；
- **无法核验**：未配置 / 超时 / 未授权 / 覆盖不足 / 查询失败 →「无法核验（原因）」，
  **不写“不存在”**，且不阻断 RAG 回答；
- 目录不可用不影响 claims、生成与校验；`CLAIM_VERIFICATION_FAILED` 不再由目录失败触发。

## 2. 实现

- `ai_service/policy/engine.py`
  - `_consultation`：只要理解出 `feature_ref` 就加入 `catalog` 前置步骤（不再要求
    `catalog_available` / `_catalog_allowed`）；目录未配置或范围未授权由执行层记录。
- `ai_service/execution/engine.py`
  - `ExecutionResult` 新增 `catalog_result: ToolResult | None`；
  - CONSULTATION 的 catalog 前缀结果（含 `NOT_CONFIGURED` / `DENIED` / `TIMEOUT`）保留，
    失败不阻断 RAG；`tool_results` 计入该次探测。
- `ai_service/render/renderer.py`
  - `_catalog_check()`：确定性生成「目录核验」段与 `catalog_check` 诊断
    （`hit` / `not_found` / `unverifiable` / `not_applicable`）；
  - 目录证据引用追加到 citations（若 claim 已引用同一证据则复用 marker）；
  - claim 引用仍按 5 条截断，目录引用可能使引用总数 +1。
- 未改：`EXISTENCE` 模板（仍只查目录、固定模板）；生成层禁止项；校验层的证据/目录绑定规则。

## 3. 风险与限制

1. 目录探测为串行前置，命中/失败都会增加一次工具调用；如时延敏感，后续可改为与 RAG 并行。
2. 目录未配置/未授权时用户会看到「无法核验（目录未配置/范围未授权）」，这是预期提示，不是故障。
3. 目录命中需要部署侧：`AGENT_QUERY_FEATURE_ENABLED=true`、`CATALOG_BASE_URL` 非空、
   `AGENT_ALLOWED_SOURCE_TYPES` 含 `PLATFORM_API`；否则稳定显示「无法核验」。
4. 引用总数可能为 6（5 条 claim + 1 条目录）；如需严格 ≤5，需另行调整 claim 截断策略。
5. 回滚：回退本提交即恢复“目录仅可选前缀/不渲染权威段”的行为；无迁移、无新错误码。

## 4. 测试

- `tests/test_policy_target.py`：`catalog_available=False` 时计划仍为 `["catalog", "rag"]`。
- `tests/test_render_target.py` 新增：
  - `test_consultation_renders_deterministic_catalog_hit_section`；
  - `test_consultation_renders_not_found_as_out_of_catalog_scope`；
  - `test_consultation_catalog_unavailable_is_unverifiable_without_blocking`。
- `tests/test_runtime_regressions.py`：最终文本改为 `claims [S1]` + 空行 + 「无法核验（目录未配置）」。
- `datasets/l3/agent_replay_cases.jsonl`：经用户 2026-12-11 授权，L3-01（ANSWER）与 L3-06（DEGRADED）
  的 `catalog_calls` 期望 `0 → 1`，匹配“目录未配置也探测”的新行为；回放 **6/6 passed**。
- 定向：policy/render/execution/runtime **73 passed**；回放受影响用例 63 passed；全量见提交门禁结果。

## 5. 部署

- 无需新增 env；代码部署后即生效。
- 目录未配置时，咨询回答仍返回 RAG 结果 + 「无法核验（目录未配置）」；
  配置目录后同一问题会额外显示「权威目录命中/未收录」。
