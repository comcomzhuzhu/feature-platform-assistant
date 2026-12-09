# 任务卡 A 收口：总体聚合/抽样脚本、A2' 鲁棒性、A3 口径与 §8 判定（2026-12-09）

> 任务来源：[20261208-task-card-evidence-and-s8-verdict.md](20261208-task-card-evidence-and-s8-verdict.md)
> 性质：只新增只读脚本/评测产物/测试/文档；**未改 `ai_service/**`、`feature_assistant/**`、迁移、选型结论或既有构造集**。
> 口径红线：A0a/A0b 不按结果过滤；A2' 三项一律是**构造集条件指标**，不汇总成误判率/准确率，不与阈值比较；
> A3 只报失败条件构成比，不报层失败率；A2 未取得总体样本，标记未完成。

## 1. 开卡检查与基线

- `git status --porcelain`：空。
- `git rev-parse HEAD`：`03b1debc4352fd79f35347fa892fc0520d61866f`；用户指定按此新 HEAD 执行。
- Ruff：`All checks passed!`
- 开卡全量 pytest：**783 passed, 2 warnings in 42.90s**（高于卡内 778 下限且无 failed）。
- 交付前最终全量 pytest：**804 passed, 2 warnings in 39.34s**。
- 10 个不可改文件 SHA256 前 12 位全部匹配，见 §8。

## 2. A1 真实网关探针（沿用上一轮，未重做）

上一轮已用真实 `deepseek-chat` 完成两轮 tool calling：`first_tool_call` 与
`tool_result_followup` 均 HTTP 200，结论为**当前网关支持 `tools` / `tool_choice` 及工具结果回传后的第二轮调用**。
报告在 ignored 的 `qoder/gateway-probe-live.json`，不入库。已知缺口：CLI 报告不输出 usage，
需另开白名单变更补齐；本卡未改 `ai_service/**`。

## 3. A0a 生产总体计数聚合：脚本已交付，报告未生成

新增：

- `datasets/scripts/aggregate_production_outcomes.py`（只读 SELECT，不写库）；
- `tests/test_outcome_aggregation.py`（6 条）。

聚合维度：`runs.outcome_type`、`runs.diagnostics->>'error_code'`、无 run 终态 turn
（`SUPERSEDED`/`CANCELLED` 或该 turn 无 `SUCCEEDED` run）、`messages.feedback=DOWN`、
同会话 N 分钟内后续 turn 比例。输出每个维度的绝对计数与占比。

**报告 `datasets/expected/last_outcome_distribution.json` 未生成**：本机没有生产只读权限，
按卡 §1/A0a 验收 3 不得用本机或测试数据冒充生产分布。脚本在缺 `DATABASE_URL` 时以退出码 2 失败，
且不打印连接串。生产侧执行命令见脚本 docstring。

## 4. A0b 生产总体抽样脚本 + 标注指南：已交付，样本未生成

新增：

- `datasets/scripts/sample_production_turns.py`（只读 SELECT；简单随机 + 稀有层过采样）；
- `datasets/intent/annotation_guide.md`（抽样框、公式、脱敏、schema、一致性口径、红线）；
- `tests/test_production_turn_sampling.py`（5 条）。

关键实现：

- 抽样框为时间窗内**全部 turn**，不按 outcome 过滤；无 run 的 turn 保留；
- 主样本简单随机：按假名 `turn_id` 排序后 `random.Random(seed).sample`，同 seed 同结果；
- 稀有层 `--stratum existence|out_of_scope|multi_name|cross_turn` 只抽该层，
  输出 `oversampled=true`，不得并入总体率；
- 输出含 `turn_id`（HMAC 假名）、`merged_question`、`inputs`、`turn_status`、`outcome_type`、
  `error_code`、`has_next_turn_within_minutes`、`oversampled`、`sampled_at`；
- 脱敏复用导出器 `redact_text`，额外遮盖 `@姓名` 与 `sk-*`；
- 打印抽样前总体计数（outcome/has_run/stratum），用于加权与偏差检查。

**样本未生成**：无生产只读权限；未用合成/测试数据冒充总体。

## 5. A2 总体样本意图误判率：未完成

未取得 `datasets/intent/intent_cases_population.jsonl`（甲方回传或抽样+标注产物），
因此未生成 `datasets/expected/last_intent_report_population.json`。
按卡要求，未用 A3 失败富集样本、既有构造集或 A2' 条件指标顶替总体率。
总体率、95% 置信区间、分层率与 §8 条件 1 的 A4b 均保持“证据不足”。

## 6. A2' 构造集鲁棒性：已完成三项条件指标

新增 `datasets/scripts/eval_intent_robustness.py` 与报告
`datasets/expected/last_intent_robustness.json`；种子沿用已交付的
`datasets/intent/intent_robustness_seeds.jsonl`（未重写生成器）。

### 6.1 改写一致性

- 可比变体：164（24 族，排除 base、非含义保持变体和陈述句）；
- 偏离：25；人工三分类：`CLASSIFIER_BUG 21` / `NEEDS_RULING 4` / `VARIANT_NOT_EQUIVALENT 0`；
- 一致率（剔除前 / 剔除后）：**0.8476 / 0.8476**；未触发“VNE 超过偏离 1/3”停手条件。
- 按 `variant_kind` 的偏离率：
  - `scope` 11/26 = 0.4231；
  - `alternate` 9/19 = 0.4737；
  - `politeness` 3/48 = 0.0625；
  - `punctuation` 2/45 = 0.0444；
  - `whitespace`、`zero_width` 均为 0。
- 典型问题：加“在平台上/在特征目录中”限定词后，字段定义/单位问法被误判为存在性并清空 ref；
  “定义是什么”“来源表是哪张”“你好？”等改写在规则下不稳定。

### 6.2 兜底率与置信度分布

构造集：种子 216 + 金标 33，排除陈述句后 **240** 条。

| 指标 | 结果 |
| --- | --- |
| 低置信 fallback（knowledge_qa 且 confidence<=0.4） | 50/240 = **0.2083** |
| 无 feature_ref | 132/240 = **0.5500** |
| 应识别出 ref 但缺失（167 条中） | 65/167 = **0.3892** |
| 域外样本识别为域外 | 0/16 = **0.0000**（另有 16 条落到 unsupported） |
| 置信度分布 | 0.0–0.4: 50；0.4–0.6: 0；0.6–0.8: 167；0.8–1.0: 23 |

### 6.3 与 LLM 的分歧率

真实调用 `deepseek-chat`（用户明确授权使用生产 key；仅合成问题，不打印/不写密钥）：

- 选中/比对：40/40；分歧 31 条 = **0.7750**；
- 字段分歧：`aspects 23`、`feature_ref 20`、`task_intent 11`、`needs_clarification 6`；
- schema 错误 0、HTTP 错误 0；
- 分歧样本只保存问题与解析后的规则/模型字段，不保存响应正文；
- **分歧不是真值**，不得据此宣称准确率。

三项均为“构造集，条件指标”，未汇总成任何误判率，未与阈值比较。

## 7. A3 失败层归因：已按失败条件口径更新

更新 `datasets/scripts/eval_failure_attribution.py` 与报告：

- 新增 `NO_OUTCOME`（无 run 终态/取消）与 `conditioned_on="failure"`；
- 支持 `--candidates` 读取失败导出器 JSONL；该路径明确标注
  “失败条件构成比，不得表述为层失败率”；
- 默认报告（既有 E2E + L3 未解决样本）结果：

| 类别 | 数量 |
| --- | ---: |
| INTENT_ERROR | 8 |
| NO_EVIDENCE | 1 |
| INSUFFICIENT_COVERAGE | 1 |
| CATALOG_UNAVAILABLE | 0 |
| CLAIM_VALIDATION | 0 |
| MODEL_ERROR | 0 |
| NO_OUTCOME | 0 |
| OTHER | 9 |
| 合计 | 19 |

意图错误 8（42.11%）、意图正确但后续失败 2（10.53%）、意图正确性未知 9（47.37%）。
`NO_OUTCOME=0` 只代表该样本内没有无 run 终态用例，**不代表总体沉默失败为 0**。
失败导出器样本未实际导出（无生产只读权限），因此未生成基于该来源的构成比。

新增测试 `tests/test_failure_attribution_conditioned.py`（4 条）；
既有 `tests/test_failure_attribution.py` 5 条断言未削弱。

## 8. A4 §8 判定

### A4a 现在可判部分

| 条件 | 判定 | 证据 |
| --- | --- | --- |
| 2. 真正需要多轮自主探索、步骤无法预枚举 | **不满足** | `ai_service/runtime/driver.py` 为静态 Phase；工具仅 `search_knowledge`、`query_feature` 两个只读入口；无跨多数据源诊断的真实业务证据 |
| 3. 需要人工审批中断与恢复的长流程 | **不满足** | 在 `ai_service/**`、`feature_assistant/**` 检索 `approval/approve/interrupt/resume/checkpoint` 无实现或需求记录；CLARIFY 是一次性候选选择，不是跨小时审批 |
| 4. 工具多到必须让模型在受限集合自主选择 | **不满足** | 当前 2 个主要只读工具；权限/资源策略与固定 Workflow 已覆盖；无工具选择错误率证据 |
| 5. 跨小时/跨天且需最终一致的工作流 | **不满足** | 单次执行受 `agent_run_budget_seconds=20`、run/attempt 租约与重试约束；未发现跨小时/天等待恢复流程 |

条件 1 的“规则修补成本超过模型分类”代理证据：

- `git log --oneline -- ai_service/runtime/intent.py` 共 **3** 个提交；
- `git log --numstat` 显示新增 **59 / 605 / 160** 行；
- 2026-12-08 独立评审 R12–R19 共 **8** 个连续轮次，均落在意图/存在性/claims 同一面；
- `intent.py` 当前 812 行（上一轮实测记录）。
- 但缺少“模型分类”的延迟/token/失败率与规则修补工时对比，因此**不能得出“修补成本已超过模型分类”**。

### A4b 需要总体样本部分

条件 1 的“意图误判率长期高于阈值”判 **证据不足**：缺总体样本、95% 置信区间、甲方阈值与“长期”窗口定义；
不得用构造集 31.25% 或 A3 失败构成比顶替。`docs/agent-runtime-selection.md` 结论与顶部标注未修改。

## 9. 哈希与测试

不可改文件 SHA256 前 12 位（全部匹配卡内值）：

```text
f83baf953106 ai_service/runtime/intent.py
c7f754f76ec8 ai_service/runtime/driver.py
c1095b78fe93 ai_service/contracts/claims.py
abe5ecd77753 ai_service/runtime/tools.py
2f01d49aad60 ai_service/runtime/workflows.py
cd38e935e093 ai_service/runtime/model_builder.py
6fd920e374b0 feature_assistant/services/run_service.py
d9399a63516b feature_assistant/services/run_event_service.py
887196a79466 datasets/intent/intent_cases.jsonl
5f762529b8b9 datasets/expected/last_intent_report.json
```

本卡新产物（实测，最终）：

```text
74f76befd1ce datasets/scripts/aggregate_production_outcomes.py
c7a7578b86a6 datasets/scripts/sample_production_turns.py
7fad4f914310 datasets/intent/annotation_guide.md
e086e3ce9823 datasets/scripts/eval_intent_robustness.py
46689966b8e5 datasets/scripts/eval_failure_attribution.py
fc7c38fc6731 datasets/expected/last_intent_robustness.json（含 LLM 分歧结果）
2df011dbad6a datasets/expected/last_failure_attribution.json
```

A0a 报告与 A2 总体文件未生成，无哈希。

新增测试：

- `tests/test_outcome_aggregation.py`：6 条；
- `tests/test_production_turn_sampling.py`：5 条；
- `tests/test_intent_robustness.py`：6 条；
- `tests/test_failure_attribution_conditioned.py`：4 条；
- 既有 `tests/test_failure_attribution.py`、`tests/test_intent_confusion_eval.py` 断言未削弱。

## 10. 口径澄清

陈述句样本来自 R1–R18 绕过样本，回归问法来自 R7–R19，均截至 R19；后续新增样本必须标注来源轮次与用例 id。
本卡未改写历史 `discuss/` 文档。

## 11. 未验证项与卡 B 交接

### 未验证

1. A0a 生产总体分布未生成：无生产只读权限；不得用本机/测试库替代。
2. A0b 生产样本未生成：同上；A2 总体率与 A4b 因此未完成。
3. A3 未使用真实失败导出、未连接真实 RAG/目录/模型；`NO_OUTCOME` 只在样本内为 0。
4. A2' 是构造集条件指标；LLM 分歧不是真值；未验证真实问法分布。
5. A1 的 usage 缺口仍在 `ai_service/gateway_probe.py` CLI，需另开白名单变更。

### 卡 B 交接

1. **新基线**：开卡 `783 passed / 42.90s`；Ruff 全通过；10 个不可改文件哈希匹配；新增测试见 §9。
2. **接口/契约变化**：零生产变化；仅新增只读脚本/报告/指南。
3. **冲突/待裁定**：
   - A1 已证明 `deepseek-chat` 支持 tools/tool_choice 与工具结果第二轮，卡 B 可设计 shadow/工具循环，
     但仍须保留 claims/目录/权限/结算边界；
   - A2 未收口、总体率/置信区间/阈值均缺失，A4b 仍“证据不足”，卡 B 不得声称真实质量收益或据此强制路由；
   - A2' 显示规则在构造空间内存在明显改写不稳定（scope/alternate 偏离率约 0.42/0.47）与较高 LLM 分歧（0.775），
     可作为“值得做 shadow”的动机，但不能替代总体样本金标；
   - A0a 总体计数未取得，无法判断失败集中在知识层还是理解层；拿到只读权限后应先跑 A0a，再决定 A2 抽样规模。
