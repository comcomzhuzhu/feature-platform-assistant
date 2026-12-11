# 模型输出 JSON 容错提取与理解层主体识别修正（2026-12-11）

> 触发：4 条失败用例重跑后，G021 / G024 / G068 报
> `MODEL_INVALID_OUTPUT`（`reason=INVALID_JSON detail=json_decode_failed`，attempts=2、
> repairs=1、5.1–5.9s），G069 被理解层判成 `clarification`。
> 依据：`docs/AI_SERVICE.md` §5/§8、`docs/agent-runtime-selection.md` §5/§8。

## 1. 范围

| 模块 | 改动 |
| --- | --- |
| `ai_service/utils.py` | 新增 `load_first_json_object()`：从模型自由文本提取第一个完整**顶层** JSON 对象 |
| `ai_service/execution/generation.py` | `_parse_draft` 改用该 helper；删除 `_strip_fence`；失败日志补 `prompt_tokens` / `completion_tokens` / `preview`，`GenerationResult` 失败时保留用量 |
| `ai_service/understanding/service.py` | 同一 helper 替换 `_strip_fence`；JSON / schema 失败日志补 `preview` |
| `ai_service/understanding/prompt.py` | prompt 升 `understanding-v2`：中文名词短语必须进 `feature_mentions`，`missing_subject` 只在完全省略主体时使用 |

未改：claim schema、禁止项、evidence 校验、repair 次数（仍为 1）、失败码与降级语义、
`AnswerDraft` / `Understanding` 契约。

## 2. 根因

1. **生成层**：旧 `_strip_fence` 只处理「整段文本以三反引号开头」的情况，其余直接
   `json.loads`。模型若在 JSON 前后附带一句说明，或围栏内 JSON 后还有尾随文字，
   解析必然失败；repair 复用同一解析逻辑，第二次仍失败即
   `MODEL_INVALID_OUTPUT`，与「模型不会输出 JSON」无关。
2. **可观测性缺口**：失败路径把 `prompt_tokens` / `completion_tokens` 置空、不记录
   模型原文，无法区分「被 `AGENT_GENERATION_MAX_TOKENS=1024` 截断」与「只是多了
   说明文字」。
3. **理解层**：G069「用户搜索词序列是什么？按什么排序？」没有下划线字段名，
   旧 prompt 未说明中文名词短语也算查询主体，模型输出
   `task_intent=clarification`、`mentions=0`，策略层按 `MISSING_SUBJECT` 走固定澄清。

## 3. 解析契约

```python
load_first_json_object(text: str) -> dict[str, Any] | None
```

- 从文本中找第一个 `{`，按 JSON 字符串/转义/括号配对求平衡右界；
- 只接受**最外层**对象：若首个 `{` 到文本结尾都不闭合，直接返回 `None`
  （截断对象内部的完整残片不会被当成结果）；
- 平衡但 `json.loads` 失败（如占位符 `{"claims": [...]}` 或尾逗号）时，跳过该对象，
  继续找下一个顶层 `{`；
- 顶层为数组/标量时继续向后找对象；找不到返回 `None`。

调用方映射：

| 调用方 | `None` 时行为 |
| --- | --- |
| 生成层 | `GenerationFailure.INVALID_JSON`（detail=`json_object_not_found`），repair 1 次后 `MODEL_INVALID_OUTPUT` |
| 理解层 | `UnderstandingFailure.INVALID_JSON`，不重试，`UNDERSTANDING_UNAVAILABLE` |

## 4. 失败日志字段

```text
generation_finished ... status=degraded attempts=2 repairs=1 reason=INVALID_JSON
detail=json_object_not_found latency_ms=... prompt_tokens=... completion_tokens=... preview=...
```

`preview` 是去掉换行、截断 240 字符的模型原文。判读方式：

- `completion_tokens` 接近 `AGENT_GENERATION_MAX_TOKENS` 且 preview 停在半个对象 → 截断；
- preview 能看到完整 JSON 加说明文字 → 该场景本轮已能解析，不再是失败；
- preview 是其它结构（数组、纯文本）→ prompt/模型问题。

理解层同名字段规则一致。

## 5. 理解层 prompt（`understanding-v2`）

新增第 7 条规则并给出 `feature_mentions` 示例：

- 指代特征/指标的中文名词短语（如“用户搜索词序列”“社区内容点击特征”“搜索词列表”）
  必须提取为 `feature_mentions`，`text` 用原文，`resolved_name` 未知时 `null`；
- 只有完全省略主体（如只说“这个怎么算？”）且历史无法消解时，才
  `needs_clarification=true` + `clarification_reason=missing_subject`。

策略层不需要改：`_feature_ref` 取 `resolved_name or text`，有 mention 即不会触发
`MISSING_SUBJECT`，会走 `CONSULTATION`（含目录探测 + RAG）。

## 6. 测试与实测

新增/更新：

- `tests/test_json_extraction.py`（新）：纯对象、围栏+前后说明、说明中的占位花括号、
  字符串内花括号与转义、嵌套对象、截断/空文本返回 `None`；
- `tests/test_generation_target.py`：围栏或前后说明仍 1 次成功；截断 JSON repair 后降级，
  且失败结果保留 `prompt_tokens` / `completion_tokens`；
- `tests/test_understanding_service.py`：围栏 + 尾随文字仍能解析。

门禁：

```powershell
.\.venv\Scripts\python.exe -m ruff check ai_service tests   # All checks passed
.\.venv\Scripts\python.exe -m pytest                        # 616 passed
```

**未验证**：真实模型复测（G021 / G024 / G068 / G069）需部署后用
`run_eval_suite.py --ids G021,G024,G068,G069` 重跑；`understanding-v2` 的提取效果同样
只能在真实模型上验证。

## 7. 限制

1. 不解顶层数组（`[{...}]` 会取内部对象）；当前 prompt 要求单个对象，未观察到该形态。
2. 文本中先出现未闭合 `{`（截断）时不再向后搜索，避免把残片当结果；代价是
   「说明里含有未闭合花括号 + 后面才是真正 JSON」的病态输入仍会失败。
3. 容错只放宽解析，不放宽 schema、禁止项与 evidence 校验。
4. `understanding-v2` 的已知风险：模型可能把普通名词（如“排序方式”）也当成特征，
   出现候选召回噪声；以真实模型重跑结果再决定是否收紧。

## 8. 追加：真实模型重跑后的三处修复（2026-12-11）

用新代码重跑 G021/G024/G068/G069（报告 20:54:55）：G068 恢复 `ANSWER`（21 claims），
G024 从 `INVALID_JSON` 变成 `CLAIM_VERIFICATION_FAILED`（`UNTRUSTED_EVIDENCE`），
G021 仍 `MODEL_INVALID_OUTPUT`，G069 仍 `CLARIFY`（`mentions=0`）。

1. **证据可信度过滤**（`generation._usable_evidence`）：RAG 会返回 `trust=UNVERIFIED`
   的命中，而模型看不到 trust，是否引用全凭随机；一旦引用，校验层必然
   `UNTRUSTED_EVIDENCE` 降级。改为生成前过滤 `RESTRICTED` / `UNVERIFIED`，过滤后为空则
   `skipped(NO_EVIDENCE)`。校验层规则不变（仍有单测覆盖），只是不再让生成层做无用功。
   代价：只在未验证文档里有答案的问题会更早降级，而不是“碰运气答对”。
2. **失败细节进事件**：`GenerationResult` 增加 `failure_detail` / `failure_preview`，
   `MODEL_CALL_FINISHED` 失败时带 `error_detail` / `error_preview`。此前只有服务端
   日志有预览，诊断端点查不到，G021 的“截断 vs 说明文字”无法远程判断。
3. **理解层 prompt 升 `understanding-v3`**：v2 的规则式约束未生效（重跑仍
   `task_intent=clarification`、`mentions=0`），改为「规则 + 两个 few-shot 示例」，
   并显式写明「不认识该特征不是澄清理由；task_intent=clarification 只用于问题本身
   无法理解或完全缺少主体」。

新增/调整测试：

- `test_unusable_evidence_is_not_passed_to_generation`；
- `test_all_unusable_evidence_skips_without_model`；
- `test_unverified_evidence_only_degrades_without_generation`（runtime：`NO_EVIDENCE`，
  生成零调用）；
- `test_generation_failure_detail_is_emitted_in_model_call_event`；
- 原 `test_verification_failure_metric_carries_error_code` 改用可达的生成失败路径
  （`RESTRICTED`/`UNVERIFIED` 已到不了校验层；`UNTRUSTED_EVIDENCE` 由
  `test_verification_target` 的校验层单测覆盖）。

**未验证**：`understanding-v3` 仍需真实模型复测；G021 是否截断要看新的
`error_detail` / `error_preview`。若 preview 显示停在半个对象，下一步是调大
`AGENT_GENERATION_MAX_TOKENS` 或限制 claim 条数，而不是继续放宽解析。
