# 任务卡 A：阶段 0 收口、总体样本意图基线、失败层归因与 §8 触发条件判定（2026-12-08）

> 用途：交给另一个开发会话直接执行。**本卡只取证、不改行为**：不改任何生产代码、不改现行选型结论、不建迁移、不打包。
> **本文件是刀卡（可执行）。同目录下 `20261208-task-card-a-evidence-verdict.md` 与
> `20261208-task-card-a-population-sampling-and-robustness.md` 是执行记录，不是刀卡，不要执行它们。**
> 背景：上一轮已完成「网关探针 / RAG coverage 三态 / 共享 HTTP client / 意图混淆基线 / 选型文档冲突标注」，
> 见 [20261208-gateway-probe-coverage-and-intent-baseline.md](20261208-gateway-probe-coverage-and-intent-baseline.md)。
> **本卡的方法论红线**（写死，不得违反）：
> 1. 总体误判率**只能**来自总体抽样样本；失败导出器与评审回归集**不得**用于计算任何"率"。
> 2. 失败层归因允许用失败富集样本，但只能报**条件构成比**，必须显式标注条件，不得升级为"某层失败率"。
> 3. §8 触发条件拆成「现在可判」与「需总体样本」两部分，证据不足就写证据不足，不得用代理数字顶替。
> 下一张卡（LLM 理解 shadow 竖切）依赖本卡交付物，本卡未收口不得开工。

## 0. 给新会话的启动提示词（可直接复制）

```text
请在仓库 d:\pyproject\dewu-feature-platform-assistant 中执行
discuss/20261208-task-card-evidence-and-s8-verdict.md（任务卡 A）。

先读 AGENTS.md、docs/CODE_GUIDE.md，以及卡内「规格切片」点名的章节。
本卡不改生产代码：ai_service/** 与 feature_assistant/** 全部在黑名单内。

按 A0a → A0b → A1 → A2' → A2 → A3 → A4 顺序执行。
A0a（总体计数聚合）、A0b（抽样脚本 + 标注指南）、A2'（改写一致性 / 兜底率 / 与 LLM 分歧率）本机可完成，必须交付；
A1 需要真实模型网关；A2/A3 的总体样本需要生产只读权限或甲方回传脱敏样本。
缺输入时按 §1「停手条件」停手回报，**不得用失败导出、合成样本或回归集冒充总体样本**，
**也不得把 A2' 的条件指标汇总成误判率或与阈值比较**。

完成后运行：
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q
按 AGENTS.md DoD 新增 discuss 变更记录并在 docs/CODE_GUIDE.md 登记一行。
本卡自行提交一次（git commit -F），提交前确认 git status 只含白名单文件。
最终回复给出：改动文件清单、实际命令输出末行、测试名与用例数、未验证项、给卡 B 的三项交接。
```

## 1. 开工前三步与停手条件

开卡三步（必须真实执行并把输出写进回报）：

1. `git status --porcelain` —— **只记录，不要求为空**。多会话并发是常态，其他会话的未提交改动**不是**本卡的停手理由。
   硬要求只有一条：本会话**不得修改白名单以外的文件**；提交前用 `git status --porcelain` 复核本会话新增/修改的文件是否都在白名单内。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。HEAD 会因本卡自身的提交、并行会话的提交而变化，
   在卡里钉死哈希必然造成误停（本卡已因此误停多次）。判断"某项是否已交付"只看 §9「已交付 / 仍阻塞」，不要靠哈希。
3. 跑基线门禁：`.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `.\.venv\Scripts\python.exe -m pytest -q`（期望**无 failed**，且用例数**不低于 §9 记录的最新基线**，当前 804）。

停手条件（命中即停手回报，不得自行绕过）：

- 基线门禁不绿：ruff 报错，或 pytest 出现 failed / 用例数低于 §9 基线；
- 本会话不得不修改**白名单以外**的文件才能完成；
- A1 无 `MODEL_API_KEY` / `MODEL_BASE_URL` / `MODEL_NAME`（探针 `--live` 缺 key 会提示退出且不发请求，**不得把离线结果写成 live 结论**）；
- A2/A3 既无生产只读权限、也未收到甲方回传的总体脱敏样本 → **A2/A3 停手，但 A0a、A0b、A2' 与 A4a 必须完成**；
- 出现"只能靠失败导出或回归集估算总体率"的情况 → 停手回报，不得降级口径。

**明确不构成停手理由**：工作树非空、HEAD 与卡内任何记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

已实测事实，直接引用，不要重新推导：

- 开卡基线 HEAD 以 §9「已交付 / 仍阻塞」记录的最新收口提交为准；历史值 `e2ab54032ceaf0c8e1d55d8c34130936d96c4fc7` 已过期。
- **失败导出器是失败条件化的**：`feature_assistant/services/eval_candidate_export.py` 的 `OUTCOME_TYPES = {"DEGRADED","CLARIFY","HANDOFF"}`，
  另加 `Message.feedback == "DOWN"`。因此它**不含**成功 ANSWER、**不含** DECLINE、**不含**无 run 终态的轮次
  （supersede/cancel、worker 失败、用户撤回、问完就走）。**禁止用它计算任何总体率。**
- 意图基线现有产物：`datasets/intent/intent_cases.jsonl`（71 行 = 64 条问法 + 7 条 `sample_kind=statement`；
  `origin` 取值 `synthetic` 33 / `regression_synthetic` 31 / `claim_safety` 7；4 条带 `history`），
  报告 `datasets/expected/last_intent_report.json`（`schema_version=intent-confusion-v1`）。
- 现有基线数值（**是构造样本上的不一致率，不是总体误判率**）：any_mismatch 20/64=0.3125；task macro-F1 0.6818
  （`feature_consultation` 15 对 / 14 误判 `knowledge_qa`）；`definition` aspect 召回 13/28=0.4643；
  `existence` 召回 27/27=1.0、forbidden 误标 0、high_risk_miss_rate 0；feature_ref P=1.0/R=0.9655；
  澄清 recall 0.8333、过度澄清 0；域外 4 条全漏。
- 评测脚本 CLI：`datasets/scripts/eval_intent_confusion.py`（`--cases` / `--output`；直接 import 真实
  `RuleBasedIntentClassifier`）；`datasets/scripts/run_eval_suite.py`（`--base-url` / `--internal-token` / `--gold` /
  `--report` / `--timeout` / `--poll` / `--limit` / `--min-recall` / `--min-citation-correct` / `--max-p95`）；
  `datasets/scripts/check_agent_replay.py`（L3 录制回放，6 条固定用例）。
- 探针 CLI：`python -m ai_service.gateway_probe`（默认 MockTransport 离线自检）、`--live`、`--output <path>`。
- 标注规范已有：`datasets/gold/LABELING.md`（金标复核流程、`LABELED`/`VERIFIED` 状态、双人一致建议）。
- **A2' 种子生成器已存在**（本轮已交付，勿重写）：`datasets/scripts/generate_intent_robustness_seeds.py`
  → `datasets/intent/intent_robustness_seeds.jsonl`（24 族 / 216 行；`--check` 自校验通过、ruff 通过、重复生成哈希一致；
  不依赖 `ai_service`/网络/数据库）。字段含 `family_id` / `variant_kind` / `meaning_preserving` /
  `label_confidence` / `expected_is_constructed`；保留 `source` 以 `human:` / `llm:` 开头的既有行。
- **仅供背景的预览值（不是交付结论，不得写进任何报告）**：把种子喂给现有
  `eval_intent_confusion.py` 后，22 个含义保持族中有 14 个出现族内不一致（族一致率约 0.36），
  偏离主要来自 `scope`（如「在平台上，X 的口径是什么？」被判成存在性并丢失 feature_ref）与 `alternate` 变体。
  该预览未做「分类器缺陷 vs 变体不等价」的人工三分类，因此**不能**当作一致性结论。
- 现有测试 `tests/test_intent_confusion_eval.py` 断言：用例数 ≥60、id 唯一、`expected_existence_cases` ≥20、
  `report["failures"]` 非空（**禁止为变绿删除失败样本**）、`len(rows)+len(statement_observations)==len(cases)`。
- 本机已有构造集规模（全部是构造分布，**不得当作总体**）：`datasets/gold/gold_qa.jsonl` 33 条已复核
  （另有 80 条候选未复核）；`datasets/intent/intent_cases.jsonl` 71 条；`datasets/l3/agent_replay_cases.jsonl` 6 条。
- 可聚合字段（用于 A0a，不需要样本）：`runs.outcome_type`（String(24)）、`runs.diagnostics`（JSON，含 `error_code`）、
  `turns.status`、`messages.feedback`。

## 3. 任务

### A0a 生产总体计数聚合（本机可完成，**优先级最高**）

- 目的：**不需要样本、不需要标注**，用只读聚合直接拿到总体分布，回答「失败集中在哪一层、沉默失败多大」。
- 交付物：`datasets/scripts/aggregate_production_outcomes.py`（只读聚合，**不写库**）+ `datasets/expected/last_outcome_distribution.json`。
- 必须聚合的维度（写死）：
  1. `runs.outcome_type` 计数（ANSWER / CLARIFY / DEGRADED / DECLINE / HANDOFF / NULL）；
  2. `runs.diagnostics->>'error_code'` 计数（失败层分布）；
  3. **无 run 终态**的 turn 计数（`turns.status` 为 SUPERSEDED / CANCELLED，或该 turn 无 SUCCEEDED run）；
  4. `messages.feedback` 为 DOWN 的计数；
  5. 追问率代理：同会话在 N 分钟内出现后续 turn 的比例。
- 验收断言：
  1. 输出必须含时间窗、每个维度的绝对计数与占比；
  2. **不得**按结果过滤后再聚合（否则退化为失败导出器）；
  3. 无生产只读权限时停手回报，**不得用本机或测试数据冒充生产分布**；
  4. 新增测试：给定假数据时聚合不按结果过滤、计数与占比自洽。
- 判读规则（写进变更记录）：若失败主要集中在 `NO_EVIDENCE` / `INSUFFICIENT_COVERAGE` / `CATALOG_*`，说明瓶颈在知识与目录层，
  意图层升级收益有限；若主要集中在 CLARIFY / 域外（DECLINE 缺失）/ 无 ref，说明瓶颈在理解层，卡 B 值得做。

### A0b 生产总体抽样脚本 + 标注指南（本机可完成，必须交付）

- 目的：让**有生产只读权限的人**一条命令产出脱敏总体样本，从而解锁 A2；本卡执行方不需要 DB 权限。
- 交付物：
  1. `datasets/scripts/sample_production_turns.py`（只读 SQL/ORM 抽样，**不写库**）；
  2. `datasets/intent/annotation_guide.md`（标注字段、判定规则、一致性口径、脱敏边界）。
- 抽样框（写死）：指定时间窗内**全部入站轮次**，不论结果。必须覆盖：成功 ANSWER、DECLINE、CLARIFY、DEGRADED、HANDOFF，
  以及**无 run 终态**的轮次（supersede/cancel、worker 失败、用户撤回、问完就走）。
- 抽样单元：turn（`merged_question` + `turn_messages` 快照），不是单条 message。
- 抽样方法：主样本**简单随机抽样**（无偏、无需加权）；稀有层（存在性问法、域外、多名称、跨轮省略）**定向过采样并单独标记**，
  过采样部分**不得**并入总体率。
- 样本量公式（写进指南）：n = z²p(1−p)/e²，z=1.96、p≈0.3 → ±5% 约 323 条、±10% 约 81 条；精度目标见 §6 裁定项 1。
- 时间窗：≥2 周，覆盖周内/周末与不同时段；不得只取事故日。
- 脱敏（写死）：去除 open_id / union_id / chat_id / 姓名 / token / 密钥 / 内部文档正文；保留问题结构、特征名、结果类型与层信息。
- 验收断言：
  1. 脚本对给定 `--since/--until/--n/--seed` 产出可复现样本（同 seed 同结果），并输出各结果类型与各层的**抽样前总体计数**（用于加权与偏差检查）；
  2. 脚本输出**不得**按 outcome 过滤（除非显式 `--stratum` 过采样，且过采样样本必须带 `oversampled=true`）；
  3. 样本行必须含：`turn_id`（脱敏稳定 id）、`merged_question`、`inputs` 快照、`outcome_type`、`error_code`（若有）、
     `has_next_turn_within_minutes`（用于识别"问完就走/追问"）、`oversampled`、`sampled_at`；
  4. 新增测试：脚本在给定假数据下不按结果过滤、seed 可复现、输出不含上述敏感字段。
- 规格切片：`feature_assistant/services/eval_candidate_export.py`（**作为反面参照**：它按失败过滤）；`datasets/gold/LABELING.md`；
  `feature_assistant/models/models.py` 的 turns / runs / messages / turn_messages 字段；`docs/EVAL_SYSTEM.md`。

### A1 真实模型网关 tool calling 探针（阶段 0 硬门禁）

- 消费点：`ai_service/gateway_probe.py`（`--live`）；结论写入本卡变更记录，并作为卡 B 的硬前置。
- 失败码：退出码 `0`=全部通过、`1`=未通过/不支持；缺 key 时提示退出且不发请求。
- 验收断言：
  1. 报告含 `probe_version`、`mode="live"`、`overall ∈ {passed, unsupported, failed, inconclusive}`、`checks[]`；
  2. 报告不得包含密钥、问题正文、工具参数值、响应正文、`Authorization`；
  3. `overall` 必须来自真实 HTTP 往返，记录模型名、HTTP 状态、耗时、usage；**离线自检结果不得写入本项**；
  4. 结论必须明确回答：当前网关**是否支持** `tools` / `tool_choice` 与工具结果回传后的第二轮调用。
- 无 key 时的正确行为：停手回报「阶段 0 未完成」，不得填写 `overall`。

### A2 总体样本意图误判率（需要 A0b 样本）

- 消费点：`datasets/scripts/eval_intent_confusion.py`（`--cases` / `--output`），输入为**总体样本标注后**的文件。
- 硬约束：
  1. **不得修改** `datasets/intent/intent_cases.jsonl` 与 `datasets/expected/last_intent_report.json`（保持既有构造集基线可复现）；
  2. 总体样本写入 `datasets/intent/intent_cases_population.jsonl`，报告写入 `datasets/expected/last_intent_report_population.json`；
  3. `origin` 必须为 `real_population`；**不得混入** `synthetic` / `regression_synthetic` / `claim_safety`；
  4. 回归集与金标集**继续单独报告**，不得并入总体率。
- 验收断言：
  1. 报告必须给出**总体率 + 95% 置信区间**，并同时给出按层（结果类型、是否过采样）的分层率；
  2. 过采样样本必须单列，且总体率计算必须排除或按抽样前总体计数加权（写明所用口径）；
  3. 六类指标齐全：`task_confusion` + `task_macro_f1`、`aspects`、`feature_ref`、`clarification`、`out_of_scope`、
     `existence`（含 `high_risk_miss_rate`），缺一即失败；
  4. `failures` 完整保留，不得删样本或改期望换绿；
  5. 必须显式写出**样本来源与时间窗**、抽样方法、样本量与精度；缺任一项视为不可用于 §8 判定；
  6. 新增测试：总体样本文件 schema、`origin` 取值、与既有 71 条 id 不重复、报告含置信区间与分层率。
- 若未取得总体样本：本项标记「未完成」，**不得**用 A3 的失败富集样本或既有构造集顶替；此时必须完成 A2'。

### A2' 无真实样本时的替代指标（本机可完成，**一律不得当作误判率**）

- 目的：在没有总体样本时，仍然回答「规则本身稳不稳、脆在哪」，并为是否启动卡 B 提供可度量依据。
- 交付物：`datasets/scripts/eval_intent_robustness.py` + `datasets/expected/last_intent_robustness.json`
  （种子由已交付的 `generate_intent_robustness_seeds.py` 产出，**不要重写生成器**）。
- 三项指标（每项报告必须写明「构造集，条件指标」）：
  1. **改写一致性**：对每条种子问题生成 K 个改写（口语化、语序、错别字、中英混排、标点、加「这个特征」、加平台/目录限定词），
     要求 `task_intent` / `aspects` / `feature_ref` / `needs_clarification` 完全一致；输出**一致率**与最不稳定的问题族；
     改写族**优先用确定性模板生成**（参考 `datasets/scripts/generate_gold_questions.py` 的 PLAN 模式：按类别分配、结果可复现），
     只有真正的语义同义改写才需要 LLM 或人工，且必须标注来源并抽检；
  2. **兜底率与置信度分布**：广覆盖构造集（按「问题类型 × 实体形式 × 措辞风格 × 是否跨轮」分类树填充）上，
     落入低置信 fallback 的占比、无 `feature_ref` 占比、域外是否被识别为域外；
  3. **与 LLM 的分歧率**：让模型独立产出结构化理解（同一枚举），逐条比对，输出分歧率与分歧样本清单
     （**分歧不是真值**，只用于定位脆点；不得据此宣称准确率）。
- 硬约束：
  1. 三项指标**不得**汇总成任何"误判率""准确率"数字，也不得与阈值比较；
  2. 种子问题**不得**全部取自 R7–R19 回归集（那是攻击面构造，会高估脆弱性）；必须包含金标集与新写的分类树样本；
  3. **偏离必须人工三分类**：每条「变体输出 ≠ base 输出」必须标为 `CLASSIFIER_BUG` / `VARIANT_NOT_EQUIVALENT` /
     `NEEDS_RULING`；一致率主指标只在剔除 `VARIANT_NOT_EQUIVALENT` 后计算，且必须**同时报告剔除前后的数字**；
  4. 若 `VARIANT_NOT_EQUIVALENT` 占比偏高（例如超过偏离总数的 1/3），说明种子设计有问题 → **停手回报**，
     不得据此改分类器，也不得删变体换绿；
  5. 报告必须给出**按 `variant_kind` 的偏离统计**（哪种改写最脆弱）；
  6. 新增测试：一致率计算正确、种子来源分布被记录、报告含「构造集，条件指标」标注、偏离三分类计数自洽。
- 判读规则（写进变更记录）：一致率低 / 兜底率高 → 规则本身是瓶颈，卡 B 值得做；一致率高且兜底率低 →
  规则在构造空间内稳定，瓶颈可能在检索与覆盖，应先看 A0a 的层分布。

### A3 失败层归因（口径分层）

- 主归因类别（每条用例**恰好一个**，计数之和必须等于用例数）：
  `INTENT_ERROR` / `NO_EVIDENCE` / `INSUFFICIENT_COVERAGE` / `CATALOG_UNAVAILABLE` / `CLAIM_VALIDATION` / `MODEL_ERROR` /
  `NO_OUTCOME`（无 run 终态）/ `OTHER`。
- 口径分层（写死）：
  1. **总体样本** → 可报"各层失败率"（分母为全部轮次）；
  2. **失败富集样本**（如 `export_eval_candidates` 导出）→ 只能报"失败样本内的构成比"，报告标题与字段必须带
     `conditioned_on=failure`，**不得**出现"某层失败率"字样；
  3. 两种口径的结果**不得**混在同一张表或同一个数字里。
- 验收断言：
  1. 输出分布表 + 每类至少一条样例 id；
  2. 「意图正确但最终失败」与「意图错误」占比分别给出；
  3. 必须单列 `NO_OUTCOME`（沉默失败）占比——这是失败导出器看不见的部分；
  4. 无真实环境时允许只对「意图层 + L3 录制回放」归因，并显式标注未覆盖真实 RAG/目录/模型；
  5. 新增测试：类别枚举封闭、计数和等于用例数、失败富集口径必须带 `conditioned_on=failure`、缺输入时明确错误退出。
- 规格切片：`datasets/gold/gold_qa.jsonl`、`datasets/l3/agent_replay_cases.jsonl`、`docs/EVAL_SYSTEM.md`；
  `ai_service/runtime/tools.py` 中 `INSUFFICIENT_COVERAGE` 与 `NO_EVIDENCE` 的语义区分（按符号定位）。

### A4 §8 触发条件判定（拆成可判 / 需样本两部分）

- A4a（**现在必须完成**）：对 [docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §8 条件 2–5 逐条给
  `满足 / 不满足` + 结构性证据（工具数量、是否存在人工审批中断、是否存在跨小时流程、是否出现无法预先枚举的多轮探索）；
  对条件 1 的**"规则修补成本超过模型分类"**给代理证据（评审轮次 R1–R19 全部落在同一面、`intent.py` 规模增长、每轮新增谓词/词元数）。
- A4b（**需要 A2**）：条件 1 的"意图误判率长期高于阈值"——必须用 A2 的总体率 + 置信区间 + 甲方裁定的阈值；
  未取得总体样本时写 `证据不足`，**不得**用构造集 31.25% 或失败富集构成比顶替。
- 验收断言：五条条件逐条有结论与证据路径；A4a 不得留空；A4b 允许写"证据不足"但必须写明缺什么。
- 明确不做：**不得修改 `docs/agent-runtime-selection.md` 的结论**（顶部「已被 2026-12-08 提案挑战（待确认）」标注保持原样）。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `aggregate_production_outcomes.py`（新增）、`sample_production_turns.py`（新增）、`eval_intent_robustness.py`（新增）、`eval_intent_confusion.py`（`--cases`/`--output`）、`gateway_probe.py`（`--live`）、新增归因脚本、`tests/test_intent_confusion_eval.py`、卡 B 的阈值与前置判定 |
| 失败码 | 探针 `0/1`（缺 key 提示退出不发请求）；评测脚本 `DatasetError`（文件缺失/JSON 非法/缺 id 或 question/重复 id/缺 expected）；抽样与归因脚本缺输入时明确错误退出 |
| 验收断言 | 见 A0–A4 各项编号断言；全部可判定，禁止「正常/合理/基本」措辞 |
| 预期哈希 | **不变**：`ai_service/runtime/intent.py` `f83baf953106`、`ai_service/runtime/driver.py` `c7f754f76ec8`、`ai_service/contracts/claims.py` `c1095b78fe93`、`ai_service/runtime/tools.py` `abe5ecd77753`、`ai_service/runtime/workflows.py` `2f01d49aad60`、`ai_service/runtime/model_builder.py` `cd38e935e093`、`feature_assistant/services/run_service.py` `6fd920e374b0`、`feature_assistant/services/run_event_service.py` `d9399a63516b`、`datasets/intent/intent_cases.jsonl` `887196a79466`、`datasets/expected/last_intent_report.json` `5f762529b8b9`（sha256 前 12 位，交付前 `sha256sum` 复核）。**由本卡实测后写入回报、不预设**：抽样脚本、标注指南、总体样本、总体报告、探针报告、归因报告 |
| 不做清单 | 不改 `ai_service/**`、`feature_assistant/**`；不改 `docs/agent-runtime-selection.md` 结论；不改既有 71 条样本与既有报告；不新增依赖；不建表/迁移；不打 `dist/` 包；**不用失败导出器或回归集计算任何总体率**；**不把失败富集构成比写成层失败率**；**不把 A2' 的一致率/兜底率/分歧率汇总成误判率或准确率，也不得与阈值比较**；不宣称线上误判率或线上 tool calling 支持 |
| 规格切片 | `docs/agent-runtime-selection.md` §8（按节标题定位）；`discuss/20261208-gateway-probe-coverage-and-intent-baseline.md` §2.1/§3/§5；`feature_assistant/services/eval_candidate_export.py`（反面参照：失败条件化过滤）；`feature_assistant/models/models.py` 的 `runs.outcome_type` / `runs.diagnostics` / `turns.status` / `messages.feedback`（A0a 聚合维度）；`datasets/scripts/eval_intent_confusion.py`；`ai_service/gateway_probe.py`；`datasets/scripts/run_eval_suite.py`；`datasets/gold/LABELING.md`；`docs/EVAL_SYSTEM.md` |
| 回滚 HEAD | 以 §9 记录的最新收口提交为准（当前为 `7095e4a3c0637b84d4882a5a5db657d8b1d46ec0`）；本卡只新增数据/脚本/测试/文档，回滚即 `git reset --hard` 到该 HEAD，无迁移、无部署副作用 |

## 5. 白名单 / 黑名单 / 预算

白名单（本卡只允许改这些）：

- `datasets/scripts/aggregate_production_outcomes.py`（新增）
- `datasets/expected/last_outcome_distribution.json`（新增，脚本生成）
- `datasets/scripts/sample_production_turns.py`（新增）
- `datasets/intent/annotation_guide.md`（新增）
- `datasets/scripts/generate_intent_robustness_seeds.py`（已交付，本卡只允许在其基础上扩种子，不得重写）
- `datasets/scripts/eval_intent_robustness.py`（新增）
- `datasets/intent/intent_robustness_seeds.jsonl`（已生成；扩种子时保留既有行）
- `datasets/expected/last_intent_robustness.json`（新增，脚本生成）
- `datasets/intent/intent_cases_population.jsonl`（新增，甲方回传或抽样+标注产物）
- `datasets/expected/last_intent_report_population.json`（新增，脚本生成）
- `datasets/scripts/eval_failure_attribution.py`（新增）
- `datasets/expected/last_failure_attribution.json`（新增，脚本生成）
- 探针报告输出路径（建议 `qoder/gateway-probe-live.json`；`qoder/` 已在 `.gitignore`，不要提交）
- `tests/` 下新增测试文件（不得修改既有断言使其变弱）
- `discuss/20261208-<本卡主题>.md`（新增变更记录）
- `docs/CODE_GUIDE.md`（只允许新增登记行）

黑名单（禁改）：`ai_service/**`、`feature_assistant/**`、`migrations/**`、`docs/agent-runtime-selection.md`、
`docs/DESIGN.md`、`docs/AI_SERVICE.md`、`docker*`、`deploy/**`、`.env*`、`dist/**`、`requirements*.txt`、`pyproject.toml`、
**`datasets/intent/intent_cases.jsonl` 与 `datasets/expected/last_intent_report.json`（既有构造集基线）**。

预算：本卡以数据与只读脚本为主，代码预算约 600 行（聚合脚本 + 抽样脚本 + 鲁棒性脚本 + 归因脚本 + 测试）。
超预算照实报，不砍断言、不把功能挪到卡外。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **总体样本精度目标**（推荐 A）：
   - A（推荐）±10%（约 81 条）先跑通流程，后续补到 ±5%（约 323 条）；理由：先拿到无偏方向，再决定是否加大样本。
   - B 一次到位 ±5%（约 323 条）；标注成本更高、周期更长。
   - C 只做定性分层报告、不给总体率；**这样 A4b 永远无法判定**，需甲方明确接受。
2. **生产抽样由谁执行**（推荐 A）：
   - A（推荐）本卡交付脚本，由甲方/运维在生产只读环境运行并回传脱敏 JSONL；理由：本机无生产库权限，且脱敏责任在数据持有方。
   - B 给执行会话临时只读连接；需甲方提供连接与授权，并接受脱敏由执行方完成。
3. **是否允许 LLM 预标注 + 人工复核**（推荐 A）：
   - A（推荐）允许 LLM 预标注，但**必须**人工复核，且抽取 ≥20% 做双人一致性（建议 κ ≥ 0.7）；理由：纯人工成本高，纯 LLM 会把模型偏差写进金标。
   - B 全人工双人标注；最可靠但成本最高。
   - C 仅 LLM 预标注不复核；**不接受**，会把模型偏差当金标。
4. **A3 是否接受"仅失败富集样本"**（推荐 A）：
   - A（推荐）不接受作为主结果，只允许作为条件构成比附带报告；理由：会掩盖 `NO_OUTCOME` 沉默失败与成功样本中的错答。
   - B 接受失败富集构成比作为 A3 主结果；需甲方明确知悉其不可用于层失败率。
5. **A2' 的种子来源与规模**（推荐 A）：
   - A（推荐）金标 33 条 + 新写分类树样本 ≥60 条，R7–R19 回归集占比 ≤1/3；理由：回归集是攻击面构造，占比过高会高估脆弱性。
   - B 全部用现有 71 条；实现快但脆弱性被高估，且与既有基线高度重叠。
   - C 全部新写；与既有基线不可比。
6. **A0a 总体计数由谁执行**（推荐 A）：
   - A（推荐）与 A0b 抽样同一人/同一只读账号执行，先出计数再决定是否抽样；理由：计数成本极低，且能直接决定 A2 是否值得做。
   - B 只交付脚本，等甲方安排窗口；本卡不阻塞 A2'。
7. **是否扩大时间窗**（推荐 A）：
   - A（推荐）保持 2026-11-25 → 2026-12-09（70 条，已是普查），先把 A2 跑通；理由：无抽样误差，先拿到无偏方向。
   - B 扩到 30 天以获得更大总体；分层率更稳，但标注成本线性上升。
   - C 两者都做（先 70 条标注，再补 30 天增量）；成本最高。

## 7. 卡间交接（收口时必须给出，作为卡 B 的输入）

1. **新基线**：全量 `pytest -q` 末行（用例数 + 耗时）、`ruff` 结果、不可改文件 sha256 复核结果、新增报告文件 sha256。
2. **接口/契约变化**：本卡应为**零**；若非零（例如抽样脚本需要读新字段），必须写明函数签名、字段生命周期与影响面。
3. **下一卡已存在的冲突或待裁定项**：A0a 总体层分布结论（失败集中在知识层还是理解层）、A2' 一致率/兜底率/分歧率结论、
   A2 总体率与置信区间（或"未取得样本"）、A3 各层失败率与 `NO_OUTCOME` 占比、A4a 五条判定结论、A4b 是否仍证据不足、
   阈值是否已裁定、探针 `overall` 结论（决定卡 B 走「结构化理解 + 静态 Workflow」还是允许工具循环）。

## 8. 已知口径待澄清（本卡不改历史文档）

`discuss/20261208-gateway-probe-coverage-and-intent-baseline.md` 内部存在一处表述不一致：§2.4 写 7 条陈述句来自
「R1–R18 绕过」，§3 写 31 条回归问法来自「R7–R19」；仓库最新独立评审已到 R19。两者是不同子集，可以同时成立，
但按「最新轮次」统计时容易对不上。

处理方式（**不要直接改那份已归档文档**，`discuss/` 只追加不改写）：在本卡新增的变更记录里写明
「陈述句样本 R1–R18、回归问法 R7–R19，均截至 R19；后续新增样本必须标注来源轮次与用例 id」。
若发现实际来源与上述描述不符，**停手回报**，不要自行改写历史文档或改样本 `source` 字段。

## 9. 已交付 / 仍阻塞（2026-12-09 更新）

**已交付（不要再重做）**

第一批（记录见 [20261208-task-card-a-evidence-verdict.md](20261208-task-card-a-evidence-verdict.md)，提交 `d5d3fa8`）：

- A1：`deepseek-chat` 真实两轮 tool calling 通过（`first_tool_call` / `tool_result_followup` 均 HTTP 200），
  结论为**当前网关支持 `tools` / `tool_choice` 与工具结果回传后的第二轮调用**；报告 `qoder/gateway-probe-live.json` 不入库。
- A3（有限范围）：`datasets/scripts/eval_failure_attribution.py` + `datasets/expected/last_failure_attribution.json` +
  `tests/test_failure_attribution.py`；19 个未解决用例分布 `INTENT_ERROR 8 / NO_EVIDENCE 1 /
  INSUFFICIENT_COVERAGE 1 / OTHER 9`。
- A4 初版判定：条件 1 证据不足，条件 2–5 不满足。

第二批（提交 `7095e4a`）：

- A0a 脚本 `datasets/scripts/aggregate_production_outcomes.py` + 测试（**未跑生产数据**）；
- A0b 脚本 `datasets/scripts/sample_production_turns.py` + `datasets/intent/annotation_guide.md` + 测试（**未跑生产数据**）；
- **A2' 已跑完**：`datasets/scripts/eval_intent_robustness.py` + `datasets/expected/last_intent_robustness.json`。
  实测（构造集条件指标，**不是误判率**）：22 族 / 164 个可比变体 / 25 处偏离，改写一致率 **0.8476**；
  偏离三分类 `CLASSIFIER_BUG 21 / NEEDS_RULING 4 / VARIANT_NOT_EQUIVALENT 0`；
  按变体类型偏离率 `alternate 47.4%`、`scope 42.3%`、`politeness 6.3%`、`punctuation 4.4%`；
  兜底率 `0.2083`；与 LLM 分歧率 `0.775`（分歧不是真值）。
- A3 已补 `NO_OUTCOME` 类别与 `conditioned_on=failure` 标注；A4a 完成（条件 2–5 不满足 + 条件 1 代理证据）。

**生产运行已交付（2026-12-09，窗口 2026-11-25 → 2026-12-09）**

- A0a 生产报告：`qoder/last_outcome_distribution.json`（turns 70 / runs 77 / messages 204）。
  **必须归档到 `datasets/expected/last_outcome_distribution.json`**（`qoder/` 已 gitignore，其他会话与提交都看不到）。
- A0b 生产样本：`qoder/population_sample.jsonl`，70 行。
  **该窗口总体只有 70 个 turn，所以这是普查而不是抽样**（`--n 81` 无法超出总体，`oversampled` 全为 false）。
  因此 A2 不需要再抽样，改为**全量标注这 70 条**：无抽样误差，只剩标注误差。
- 分布要点：turn `COMPLETED 67 / FAILED 3`；run `outcome_type` 为 `ANSWER 26 / DEGRADED 24 / NULL 27`；
  `error_code` 为 `UNKNOWN 53 / VERSION_TEXT_MISMATCH 12 / MODEL_INVALID_OUTPUT 5 / NO_STRUCTURED_DRAFT 3 /
  FEATURE_CATALOG_REQUIRED 2 / RAG_TIMEOUT 1 / RAG_UPSTREAM_UNAVAILABLE 1`；`feedback_down = 0`；追问率 `10/70 = 0.1429`。
  样本中 `inputs` 为空的有 12 条，标注前需确认是否影响判定。

**两条必须写进结论的解读限制**

1. **`error_code` 有 68.8% 是 UNKNOWN**（53/77）。这会让 A3 的失败层归因继续大量落入 `OTHER`，
   总体口径仍然不可用。**在补齐 error_code 落库之前，不得声称已定位失败层。**
2. **意图错误通常不产生 `error_code`**（它影响路由，而不是产生失败码）。因此这份分布**不能**回答
   「瓶颈在理解层还是知识层」，只能说明「有失败码的失败主要落在模型结构化输出与校验（VERSION_TEXT_MISMATCH /
   MODEL_INVALID_OUTPUT / NO_STRUCTURED_DRAFT 共 20 条），检索层失败很少（RAG_* 共 2 条）」。
   意图层占比仍必须靠 A2 标注得出。

**A1 仍未完全完成**

- `ai_service/gateway_probe.py` 的 CLI 报告**仍不含顶层 usage**；现有 live 报告里的 `usage` 是执行方用一次性
  进程内观察器注入的（报告 `usage_note` 已注明）。卡内 A1 断言要求报告含 usage → 需一次白名单变更补齐。
- live 报告 `qoder/gateway-probe-live.json` 未归档入库。
- 仍只验证了单工具串行两轮；并行工具调用、复杂 Pydantic schema 成功率、限流/超时/断连未验证。

**A2 数据集已交付（2026-12-09）**

- 标注脚本 `datasets/scripts/annotate_population_sample.py`（含 13 字段说明、枚举常量与校验；复核时改 `ANNOTATIONS` 表后重跑即可）。
- 数据集 `datasets/intent/intent_cases_population.jsonl`（70 条，`origin=real_population`，**甲方已复核**）。
- 首轮总体报告（临时路径 `qoder/tmp/population_probe.json`，**未归档**）：any_mismatch `33/70=0.4714`、task macro-F1 `0.59`；
  `unsupported` 10 条**全部**被判 `knowledge_qa`；域外召回 `0/9`；应澄清未澄清 `10/12`；`definition` 召回 `0.61`；
  `lookup` 召回 `0/2`；`feature_ref` P=1.0 / R=0.95；存在性 5 例零漏判，但 2 条「X 是哪个特征」被误标 `existence`。
- 口径限制（必须随数字一起引用）：这是**该窗口 70 条普查 + LLM 预标注经甲方复核**的结果，
  **不得**表述为「线上误判率」或「长期趋势」；窗口内 25/70 是 6 个问题的重复，另有 12 条问候、4 条噪声，
  明显混入测试流量。`exclude_from_rate` 的 9 条当前**未**从报告中排除。

**仍待办**

| 项 | 缺什么 | 谁提供 |
| --- | --- | --- |
| A0a 产物归档 | `qoder/last_outcome_distribution.json` → `datasets/expected/last_outcome_distribution.json` | 执行会话（无需外部输入） |
| A2 报告达标 | `eval_intent_confusion.py` 不产出 95% 置信区间、不按结果类型/过采样分层、不排除 `exclude_from_rate` 的 9 条 | 需扩展脚本 + 测试 |
| A3 总体口径 | 依赖 `error_code` 落库补齐（当前 68.8% UNKNOWN） | 需另开白名单变更 |
| A4b | 可给「该窗口普查」口径的判定；**不得**声称「长期高于阈值」 | 甲方裁定阈值与观察窗口 |
| A1 usage 缺口 | `gateway_probe.py` CLI 输出 usage | 需另开白名单变更 |

**A2' 不需要生产连接、不需要样本**（只用已提交的 216 行种子 + 纯本地分类器），已完成，不要因为「没有生产数据」而重复停手。

**三处口径差异（以本卡为准）**：

1. **产物路径**：本卡用 `datasets/intent/intent_cases_population.jsonl` 与
   `datasets/expected/last_intent_report_population.json`；执行记录按早期版本提到的是
   `intent_cases_real.jsonl` / `last_intent_report_real.json`（实际未生成）。不要按旧路径找文件。
2. **A3 分母与类别**：现有归因的分母是「未解决用例」，属**失败条件构成比**（已补 `NO_OUTCOME` 类别与
   `conditioned_on=failure` 标注）；本卡要求总体样本才能给层失败率。**不得**把现有分布当作各层失败率。
3. **A1 遗留缺口**：`ai_service/gateway_probe.py` 的 CLI 报告仍不输出 usage（执行方用一次性包装器补录）。
   本卡 A1 断言要求报告含 usage → 需另开白名单变更补齐，或在卡 B 白名单中显式允许。

**对卡 B 的影响**：A1 已证明协议层可行；A2' 已给出规则脆点证据（`alternate` / `scope` 改写最脆，21 处偏离被判为分类器缺陷）。
但 A2 未收口，卡 B 仍不得声称真实质量收益或据此决定强制路由（见卡 B §6 裁定项 4）。

## 10. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md 通用约定。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行：`git status --porcelain`（记录）、`git rev-parse HEAD`（记录）、跑基线门禁（ruff + pytest）；输出进回报。
   **不得**因工作树非空或 HEAD 与卡内记录不符而停手。
3. 基线双保险：pytest 末行格式 + 用例数不低于 §9 基线；ruff 全绿。任一不符即停手。
4. 交付门禁（本项目六段）：`ruff check feature_assistant ai_service tests datasets` → `pytest -q` → 新增测试全绿 →
   新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用本卡给定值复核；新产物一律实测后写入回报，**不许猜、不许为「变」而改数据或改断言**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `git add -A`，其他会话的未提交改动不得被本卡带进提交）；
   提交前用 `git status --porcelain` 确认本会话新增/修改的文件都在白名单内；提交信息写清「做了什么 / 为什么 / 未验证项」。
8. 硬规则：不改生产代码、不动迁移、不写 `dist/`、不提交 `qoder/`；**不用失败条件化样本算总体率**、
   **不把条件构成比写成层失败率**、**不用构造集数字顶替总体率**；不把离线或合成结果写成真实结论；不宣称未验证项已验证。
9. 行号漂移：按符号名/节标题定位，行号只当入口；发现漂移写进回报，不逐条回写。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
