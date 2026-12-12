# 澄清候选召回纳入事件与指标、删除事件校验死分支（2026-12-11）

> 范围：收口 review 发现的两个缺口。依据 `docs/agent-runtime-selection.md` §13 验收标准 5
> 「事件与指标可支撑按层归因」与 `discuss/20261211-clarify-candidate-list.md`。

## 1. 缺口一：计划外的候选召回对事件、指标、预算不可见

### 问题

`discuss/20261211-clarify-candidate-list.md` 在计划决定之后追加一次 RAG 候选召回
（模糊澄清 `MULTIPLE_NAMES` / `AMBIGUOUS_REFERENCE`）。但该路径只在 `plan.steps` 非空时
才上报 `TOOL_STARTED` / `TOOL_FINISHED` 与 `agent_tool_calls`，而 CLARIFY 计划没有步骤，
代码走 `else` 分支——**一次真实的外部 RAG 调用在事件流、指标和 `agent_stage_seconds` 里
全部不可见**，而 `execution.tool_results` 里确实有这一次调用。

连带后果：

1. 排障时在轨迹里查不到这次调用；
2. 「工具调用由计划结构保证 ≤2」不再成立（实际最多 3 次），而 `AI_SERVICE.md` §9
   仍写着「若下调 `max_tool_calls` 必须恢复工具预算检查」——真按该条执行，候选路径会被误拦。

### 改动

- `ai_service/execution/engine.py`
  - 新增 `candidate_sources(request) -> tuple[SourceType, ...] | None`：**纯判定、不发起调用**，
    覆盖「RAG 未配置 / 范围为空 / 无可用来源」三种不发起条件；
  - `lookup_candidates(query, request, *, sources)` 改为接收已判定的来源，返回 `ToolResult`
    （不再返回 `None`）；发起条件由 `candidate_sources` 单一负责。
- `ai_service/runtime/agent_runtime.py`
  - 候选召回前后上报 `TOOL_STARTED` / `TOOL_FINISHED`，payload 带 `purpose=clarify_candidates`、
    `tool_calls=1`、`steps=0`（CLARIFY 计划无步骤，如实上报）；
  - 计入 `agent_tool_calls`（`tool` / `status`）与 `agent_stage_seconds`（`stage=execution`）；
  - `candidate_sources` 返回 `None` 或 query 为空白时**不发起调用也不上报事件**，
    避免出现「有 TOOL_STARTED 但没有真实调用」的误导轨迹。
- `docs/AI_SERVICE.md` §9：写明单轮工具调用上限实际是 3（2 计划内 + 1 候选）及其上报口径。

### 不变

`TOOL_STARTED` / `TOOL_FINISHED` 的必填字段（`steps` / `template` / `status` / `coverage`）
仍满足 Session 侧 `validate_event_payload` 的类型要求；候选召回失败仍不阻断澄清，
renderer 仍按 `candidate_features` 是否为空决定是否列出候选。

## 2. 缺口二：事件 payload 校验的 3 条死分支

### 问题

`feature_assistant/services/run_event_service.py` 的 `validate_event_payload` 在
`_PAYLOAD_RULES` 之外另有 3 条按事件名分支：`VALIDATION_FINISHED` 两条（`result` 枚举、
`evidence_ids` 长度）、`RAG_RETRIEVAL_FINISHED` 一条（`candidates` 最多 10 条）。

入口 `routers/internal_agent.py` 先用 `AgentEvent.model_validate_json` 把 `event_type`
限制在 `ai_service/contracts/event.py` 的 8 个枚举值内，非法直接返回 400，
因此 `validate_event_payload` 只可能收到这 8 个值——**3 条分支可证不可达**。
S10 收口时按「仍在被引用」保留了 `RAG_RETRIEVAL_FINISHED`，本次确认是死代码。

### 改动

删除这 3 条分支；`_PAYLOAD_RULES` 与现行 8 类事件一一对应，保持不变。

### 不变

`run_events` 表里历史遗留的 `VALIDATION_FINISHED` / `RAG_RETRIEVAL_FINISHED` 行仍可被
`RunDiagnosticsService` 与 `eval_candidate_export` 读取——读取侧不做校验，未受影响。

## 3. 测试

- `tests/test_runtime_acceptance.py` 新增 `test_clarify_candidate_lookup_is_reported_in_events`：
  断言候选召回上报成对的 `TOOL_STARTED` / `TOOL_FINISHED`，且 payload 带
  `purpose=clarify_candidates` 与 `tool_calls=1`。
- 既有 `test_clarify_multiple_names_lists_rag_candidates` 与
  `test_clarify_candidate_lookup_failure_keeps_fixed_question` 保持通过（候选召回失败仍不阻断）。

## 4. 实测状态

- `ruff check ai_service datasets tests feature_assistant`：All checks passed。
- `pytest`：599 passed（本次 +1）。
- 未做：生产重启验证；`agent_tool_calls` 指标在 Prometheus 侧的抓取仍未接线。

## 5. 遗留

澄清候选特征名仍直接由 RAG snippet 的「特征名」/「中文名」字段或 `source_id` 拼进用户可见
文本，**未过生成层那套禁止项清洗**（URL / SQL / 工具名 / 存在性 / 引用标记 / Markdown）。
概率低（字段来自受控知识库），但它是一条新的「外部数据 → 用户可见文本」通道，待另行裁定。
