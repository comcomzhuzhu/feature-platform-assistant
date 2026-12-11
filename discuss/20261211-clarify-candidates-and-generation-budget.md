# 澄清候选覆盖「缺主体」+ 生成预算调大（2026-12-11）

> 触发：G021/G024/G068/G069 第二轮重跑（报告 21:25）——两条恢复 ANSWER，
> G068 从 ANSWER 退回 `MODEL_INVALID_OUTPUT`，G069 仍 `CLARIFY`。
> 依据：`docs/AI_SERVICE.md` §5/§8/§9/§11。

## 1. 本轮结果

| 用例 | 上一轮 | 21:25 重跑 | 变化原因 |
| --- | --- | --- | --- |
| G021 | DEGRADED / INVALID_JSON | ANSWER，14 claims，引用正确率 0.5 | 容错解析 + JSON mode |
| G024 | DEGRADED / UNTRUSTED_EVIDENCE | ANSWER，8 claims，引用正确率 1.0 | `RESTRICTED`/`UNVERIFIED` 证据过滤 |
| G068 | ANSWER，21 claims | DEGRADED / `MODEL_INVALID_OUTPUT`，0 claims | 输出侧不稳定，疑似截断 |
| G069 | CLARIFY | CLARIFY，0.90s | 理解层仍判 `clarification` |

## 2. 真实模型诊断（1 次授权调用）

用生产 `MODEL_*` 配置、当前 `understanding-v3` prompt + JSON mode，对同一合并问题
`"用户搜索词序列是什么？\n按什么排序？"` 调用一次（合成问题，不落库）：

```text
task_intent=feature_consultation
aspects=[definition, usage]
feature_mentions=[{text: 用户搜索词序列, resolved_name: null, source: current}]
needs_clarification=false
confidence=0.95
finish_reason=stop
```

结论：**同一份代码、同一份 prompt，模型这次能正确抽取主体**。生产两次都判澄清，
说明这是模型侧的非确定性，不是 prompt 常量缺失。因此不再做第三次 prompt 盲改，
改为让系统不再依赖单次模型判断。

## 3. 改动

### 3.1 生成预算 1024 → 2048

`ai_service/settings.py` 的 `agent_generation_max_tokens` 默认值改为 `2048`；
`.env.example`、`.env.production.example`、`deploy/.env.full.example` 同步。

依据：G068 上一轮产出 21 条 claims，是本批最长输出；JSON mode 已生效（否则四条会一起
失败），JSON mode 下出现非法 JSON 只剩「被 max_tokens 截断」或「空 content」。
确凿字段 `error_finish_reason=length` 在诊断库里，但重跑时部署机不可达，未取证。

### 3.2 缺主体澄清也列候选

`AgentRuntime._CANDIDATE_CLARIFICATIONS` 增加 `MISSING_SUBJECT`：理解层没抽出主体时，
用 `resolved_query`（或原问题）做一次 RAG 候选召回，verifier 从证据中解析
`特征名/中文名`，renderer 在固定问句后列出最多 5 个候选。

- 仍然只是「列出候选 + 请用户选」，不猜、不替用户选；
- 计划外的这次检索照旧上报 `TOOL_STARTED` / `TOOL_FINISHED`
  （`purpose=clarify_candidates`），计入 `agent_tool_calls` 与 `agent_stage_seconds`；
- RAG 未配置 / 范围为空 → `candidate_sources` 返回 None，不发起调用、不报事件。

### 3.3 澄清原因可观测

`UNDERSTANDING_FINISHED` 事件新增 `clarify_reason`（枚举值或 null）与
`needs_clarification`（bool 或 null）；`understanding_finished` 成功日志同步输出
`clarify_reason`。用于区分「模型判缺主体」「多名称」「指代不明」与「模型根本没澄清」。

## 4. 测试

- `test_missing_subject_clarify_lists_retrieved_candidates`：缺主体澄清时返回
  `candidate_features`、渲染文本含「可能相关的特征：」、候选事件恰好 1 次，
  且理解事件带 `clarify_reason=missing_subject` / `needs_clarification=true`。

## 5. 限制与未验证

1. **G068 截断未取证**：`error_finish_reason` 需要部署机恢复后读取；若为 `stop`，
   说明另有原因（例如 content 为空），需回看 `error_preview`。
2. 2048 tokens 会让长回答的生成耗时上升；`AGENT_GENERATION_TIMEOUT_SECONDS=12` 未改，
   若后续出现生成超时，再评估超时与上限的配比。
3. 缺主体澄清多一次 RAG 调用（约 0.2–1s），仅在 CLARIFY 路径发生。
4. 模型对同一问题仍可能偶发判澄清；本改动保证「偶发澄清也有候选可继续」，
   不消除模型侧非确定性。
