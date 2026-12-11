# 模糊澄清返回候选特征列表（2026-12-11，用户裁定）

> 背景：联调中“社区内容点击特征的口径是什么”被理解层判为 `multiple_names`，策略层只回复
> 固定问句“一次请只查询一个特征”，用户无法选择、无法迭代。用户 2026-12-11 裁定：
> **先做文本候选列表**（不做按钮卡/token），列出所有可能相关特征供用户回复字段名继续。

## 1. 行为

触发条件：`PlanTemplate.CLARIFY` 且固定问题为 `MULTIPLE_NAMES` / `AMBIGUOUS_REFERENCE`。

流程：

1. runtime 在澄清前用理解层 `resolved_query`（缺失时用原始 `question`）做一次 RAG top-5 召回；
2. verifier 从 RAG 证据的 `snippet` 中解析 `特征名` / `中文名`（缺失时回退 `source_id` 末段），
   去重、最多 5 条，写入 `Outcome.diagnostics.candidate_features`；
3. renderer 输出：

```text
一次请只查询一个特征；请提供单个完整字段名，例如 user_gender。

可能相关的特征：
1. user_content_click_cnt_1d（用户内容点击次数）
2. user_content_click_list（用户内容点击列表）
请回复其中一个字段名继续。
```

4. RAG 未配置/失败/无候选 → 退回原固定问句，不降级、不报错。

示例输出（联调候选来自本地手册 RAG 命中）：

- `user_content_click_cnt_1d（用户内容点击次数）`
- `user_content_click_list（用户内容点击列表）`
- `item_ctr_7d` 等

## 2. 实现

- `ai_service/execution/engine.py`
  - 新增 `ExecutionEngine.lookup_candidates(query, request, top_k=5)`：按 principal scope
    选择咨询来源（`FEISHU_DOC/TICKET/CODE/SQL/MANUAL`），调用 `RagTool.retrieve`；
    RAG 未配置、scope 为空或无可用来源时返回 `None`。
- `ai_service/runtime/agent_runtime.py`
  - CLARIFY（`MULTIPLE_NAMES` / `AMBIGUOUS_REFERENCE`）在计划后、生成前执行候选召回；
  - 结果放入 `ExecutionResult(evidence=..., tool_results=...)`，不影响 CLARIFY 的
    `clarification_question` 与最终 Outcome 类型；
  - 候选召回失败不改变主链路。
- `ai_service/verification/verifier.py`
  - `_clarify` 从 RAG 证据提取候选（`特征名`/`中文名`，回退 `source_id`），最多 5 条。
- `ai_service/render/renderer.py`
  - `_clarify` 在固定问句后确定性追加候选列表与“请回复其中一个字段名继续”。
- 未改：`ExecutionPlan` 契约（CLARIFY 仍无步骤）、理解层、`feature_selection` 契约、
  Session 侧卡片与 token。

## 3. 限制

1. 只是文本列表，不是按钮卡；用户需手动回复字段名。
2. 候选名称依赖 RAG 证据 snippet 的 `特征名` / `中文名` 标签；无标签时回退 `source_id` 末段，
   可读性较差。
3. 候选召回增加一次 RAG 调用（仅模糊澄清路径）；RAG 慢/失败时澄清会稍慢或没有候选。
4. 真正的“点选候选 + token + 重试”仍需要 Session 候选卡与跨服务契约，属后续卡。

## 4. 测试

- `tests/test_runtime_acceptance.py` 新增：
  - `test_clarify_multiple_names_lists_rag_candidates`：CLARIFY 文案包含固定问题、
    两条候选与“请回复其中一个字段名继续”，RAG 调用 1 次；
  - `test_clarify_candidate_lookup_failure_keeps_fixed_question`：RAG 500 时无候选、
    仍返回固定问句、不降级。
- 定向：runtime/render/verifier/policy **92 passed**；全量见提交门禁结果。

## 5. 部署

- 无需新增 env；重新构建/重启 ai-service 后生效。
- 候选召回使用现有 RAG 配置（`AGENT_SEARCH_KNOWLEDGE_ENABLED`、`RAG_BASE_URL`）；
  RAG 未启用时仅返回固定问句。
