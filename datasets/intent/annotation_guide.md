# 总体样本标注指南（任务卡 A0b）

> 适用：用 `datasets/scripts/sample_production_turns.py` 从生产只读库抽出的 **总体 turn 样本**。
> 本指南只定义抽样与标注口径；**不得**把失败导出、L3 回放或 R7–R19 回归集当作总体样本。
> 相关指标口径见 `docs/EVAL_SYSTEM.md` 与 `discuss/20261208-task-card-evidence-and-s8-verdict.md`。

## 1. 抽样框与单元

- 抽样框：指定时间窗内**全部入站轮次**，不论结果类型；必须覆盖
  `ANSWER`、`DECLINE`、`CLARIFY`、`DEGRADED`、`HANDOFF`，以及**无 run 终态**的轮次
  （supersede/cancel、worker 失败、用户撤回、问完就走）。
- 抽样单元：`turn`（`merged_question` + `turn_messages` 输入快照），不是单条 message。
- 时间窗：≥2 周，覆盖周内/周末与不同时段；不得只取事故日。
- 主样本：简单随机抽样，无偏、无需加权。
- 稀有层：存在性、域外、多名称、跨轮省略可定向过采样，但样本行必须带
  `oversampled=true`，**不得并入总体率**。

## 2. 样本量与精度

`n = z²p(1−p)/e²`，取 `z=1.96`、`p≈0.3`：

| 目标误差 | 样本量 |
| --- | ---: |
| ±5% | 约 323 条 |
| ±10% | 约 81 条 |

建议先用 ±10%（81 条）跑通流程，再补到 ±5%（323 条）。样本量不足时只能报告
“探索性基线”，不能据此判定 §8 条件 1 的“长期高于阈值”。

## 3. 脱敏边界

必须去除：

- `open_id` / `union_id` / `chat_id` / `user_id` / 姓名 / 手机号 / 邮箱；
- token、API key、Authorization、JWT、内部连接串；
- 内部文档正文、未公开的完整表格或代码段。

可保留：

- 问题结构、特征名/别名、业务域、结果类型、错误码、时间窗与层信息；
- 必要的历史轮次（只保留与指代消解有关的最近 1–3 轮）。

`sample_production_turns.py` 会复用导出器的 `redact_text` 并额外遮盖 `@姓名`；它只做
**机器初筛**，数据持有方仍需人工抽检并承担最终脱敏责任。

## 4. 输出 schema

脚本输出（原始样本，默认写 `qoder/population_sample.jsonl`，不入库）：

```json
{
  "turn_id": "HMAC 假名，稳定且不可逆",
  "merged_question": "脱敏后的问题",
  "inputs": ["本轮输入快照，已脱敏"],
  "turn_status": "COMPLETED",
  "outcome_type": "DEGRADED",
  "error_code": "NO_EVIDENCE",
  "has_run": true,
  "has_next_turn_within_minutes": true,
  "stratum": "existence",
  "oversampled": false,
  "sampled_at": "2026-12-09T00:00:00+00:00"
}
```

人工标注后，整理为 `datasets/intent/intent_cases_population.jsonl`，每行：

```json
{
  "id": "POP-0001",
  "source": "population:2026-11-25..2026-12-09",
  "origin": "real_population",
  "question": "脱敏后的问题",
  "history": [],
  "oversampled": false,
  "expected": {
    "task_intent": "feature_consultation",
    "aspects": ["definition"],
    "forbidden_aspects": ["existence"],
    "feature_ref": "order_pay_amount_1d",
    "needs_clarification": false,
    "clarification_stage": null,
    "out_of_scope": false,
    "history_required": false
  }
}
```

**约束**：`origin` 只能为 `real_population`；不得混入 `synthetic` /
`regression_synthetic` / `claim_safety`；id 不得与既有 71 条重复。

## 5. 标注字段判定

| 字段 | 判定 |
| --- | --- |
| `task_intent` | 只填服务端枚举：`feature_consultation` / `feature_requirement` / `knowledge_qa` / `business_query` / `smalltalk` / `clarification` / `unsupported` |
| `aspects` | 问题真正要求的方面，可多个；只标必须命中的方面 |
| `forbidden_aspects` | 明确不得误判的方面；如“有没有上游表”必须禁止 `existence` |
| `feature_ref` | 用户明确说出的**单一名称原文**；多名称、代词、泛称为 `null` |
| `needs_clarification` | 仅指**查目录/RAG 前**就必须澄清：缺主体、多名称、存在性+属性混合 |
| `clarification_stage` | `after_catalog_candidates` 表示需要目录返回候选后再选，不算意图层立即澄清 |
| `out_of_scope` | 天气、写诗、预算、组织架构等；不得强行标成 `knowledge_qa` |
| `history_required` | 省略主语的“它的单位/来源/状态”，并提供 history |

## 6. 一致性口径

- 建议 LLM 预标注 + 人工复核；**仅 LLM 预标注不复核不可接受**。
- 至少抽取 20% 由第二人独立标注，计算 Cohen's κ；建议 `κ ≥ 0.7`。
- 分歧样本由第三人或甲方裁决，并记录分歧清单。
- 不允许根据分类器当前输出反向修改 `expected`。
- `failures` 必须完整保留，不得删除样本或改期望值换绿。

## 7. 报告要求

用以下命令生成总体报告：

```powershell
.\.venv\Scripts\python.exe datasets\scripts\eval_intent_confusion.py `
  --cases datasets/intent/intent_cases_population.jsonl `
  --output datasets/expected/last_intent_report_population.json
```

报告必须包含：

- 样本来源与时间窗、抽样方法、样本量与精度；
- 总体率 + 95% 置信区间；
- 按结果类型、是否过采样的分层率；
- 过采样样本单列，总体率排除或按抽样前总体计数加权（写明口径）；
- 六类指标：`task_confusion` + `task_macro_f1`、`aspects`、`feature_ref`、
  `clarification`、`out_of_scope`、`existence`（含 `high_risk_miss_rate`）。

## 8. 红线

1. 不得用失败导出器（`export_eval_candidates`）或 L3/回归集计算任何总体率；
2. 不得把失败富集样本的构成比写成“某层失败率”；
3. 不得用构造集的 31.25% 或 A2' 的条件指标顶替总体率；
4. 不得修改 `datasets/intent/intent_cases.jsonl` 与既有报告；
5. 样本含真实标识、token 或内部正文时，整批作废重抽。
