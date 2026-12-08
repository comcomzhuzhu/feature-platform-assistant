# 任务卡 A：阶段 0 收口、真实样本意图基线与 §8 触发条件判定（2026-12-08）

> 用途：交给另一个开发会话直接执行。**本卡只取证、不改行为**：不改任何生产代码、不改现行选型结论、不建迁移、不打包。
> 背景结论与本卡来源：上一轮已完成「网关探针 / RAG coverage 三态 / 共享 HTTP client / 意图混淆基线 / 选型文档冲突标注」，
> 见 [20261208-gateway-probe-coverage-and-intent-baseline.md](20261208-gateway-probe-coverage-and-intent-baseline.md)。
> 本卡是它的**收口与取证**：把「离线自检」变成「真实网关结论」，把「合成+回归样本」变成「真实分布」，并把实测数字逐条对照
> [docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §8 的五条触发条件，产出可拍板的判定表。
> 下一张卡（LLM 理解 shadow 竖切）**依赖本卡交付物**，本卡未收口不得开工。

## 0. 给新会话的启动提示词（可直接复制）

```text
请在仓库 d:\pyproject\dewu-feature-platform-assistant 中执行
discuss/20261208-task-card-evidence-and-s8-verdict.md（任务卡 A）。

先读 AGENTS.md、docs/CODE_GUIDE.md，以及卡内「规格切片」点名的章节。
本卡不改生产代码：ai_service/** 与 feature_assistant/** 全部在黑名单内。

按 A1–A4 顺序执行。A1（真实网关探针）与 A2（真实脱敏样本）需要外部输入，
缺输入时按卡内「停手条件」停手回报，不得用离线/合成结果冒充真实结果。

完成后运行：
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q
按 AGENTS.md DoD 新增 discuss 变更记录并在 docs/CODE_GUIDE.md 登记一行。
本卡自行提交一次（git commit -F），提交前确认 git status 只含白名单文件。
最终回复给出：改动文件清单、实际命令输出末行、测试名与用例数、未验证项、给卡 B 的三项交接。
```

## 1. 开工前三步与停手条件

开卡前三步（必须真实执行并把输出写进回报）：

1. `git status --porcelain` —— 必须为空；非空即停手回报（说明有并行会话在改）。
2. `git rev-parse HEAD` —— 期望 `e2ab54032ceaf0c8e1d55d8c34130936d96c4fc7`；不一致即停手回报。
3. 跑基线门禁：
   `.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）
   `.\.venv\Scripts\python.exe -m pytest -q`（期望末行形如 `778 passed in <N>s`；用例数低于 778 或出现 failed 即停手回报）。

停手条件（命中即停手回报，不得自行绕过）：

- 工作树非干净，或 HEAD 与上面不一致；
- 基线门禁不绿；
- A1 无 `MODEL_API_KEY` / `MODEL_BASE_URL` / `MODEL_NAME`（探针 `--live` 缺 key 时会提示退出且不发请求，**不得把离线结果写成 live 结论**）；
- A2 无 PostgreSQL 只读权限，且甲方未提供脱敏真实问法样本；
- A3 需要真实 Session/AI-Service/RAG 环境而本机没有（无 PostgreSQL）——只允许退化为「意图层 + L3 录制回放」归因，并在回报写明；
- 任何任务需要改黑名单文件才能完成；
- 归因主类别定义出现歧义且本卡未裁定。

## 2. 事实锚点（避免重复排查）

已实测事实，直接引用，不要重新推导：

- HEAD `e2ab54032ceaf0c8e1d55d8c34130936d96c4fc7`，工作树干净。
- 意图基线现有产物：`datasets/intent/intent_cases.jsonl`（71 行 = 64 条问法 + 7 条 `sample_kind=statement` 陈述句；
  `origin` 取值 `synthetic` 33 / `regression_synthetic` 31 / `claim_safety` 7；4 条带 `history`），
  报告 `datasets/expected/last_intent_report.json`（`schema_version=intent-confusion-v1`）。
- 现有基线实测值（不要重算当新结论）：any_mismatch 20/64=0.3125；task macro-F1 0.6818（`feature_consultation` 15 对 / 14 误判 `knowledge_qa`）；
  `definition` aspect 召回 13/28=0.4643；`existence` 召回 27/27=1.0、forbidden 误标 0、high_risk_miss_rate 0；
  feature_ref P=1.0/R=0.9655；澄清 recall 0.8333、过度澄清 0；域外 4 条全漏（recall 0）。
- 评测脚本 CLI：`datasets/scripts/eval_intent_confusion.py`（`--cases` / `--output`；直接 import 真实
  `RuleBasedIntentClassifier`，不复制规则）；`datasets/scripts/run_eval_suite.py`
  （`--base-url` / `--internal-token` / `--gold` / `--report` / `--timeout` / `--poll` / `--limit` /
  `--min-recall` / `--min-citation-correct` / `--max-p95`）；`datasets/scripts/check_agent_replay.py`（L3 录制回放，6 条固定用例）；
  `feature_assistant/cli/export_eval_candidates.py`（`--output` / `--since` / `--until` / `--limit` / `--no-text`，需 PostgreSQL 只读）。
- 探针 CLI：`python -m ai_service.gateway_probe`（默认 MockTransport 离线自检）、`--live`（读真实模型配置）、`--output <path>`。
- 现有测试：`tests/test_intent_confusion_eval.py` 断言用例数 ≥60、id 唯一、`expected_existence_cases` ≥20、
  `report["failures"]` 非空（**禁止为变绿删除失败样本**）、`len(rows)+len(statement_observations)==len(cases)`。

## 3. 任务

### A1 真实模型网关 tool calling 探针（阶段 0 硬门禁）

- 消费点：`ai_service/gateway_probe.py`（`--live`）；结论写入本卡变更记录，并作为卡 B 的硬前置。
- 失败码：探针退出码 `0`=全部通过、`1`=未通过/不支持；缺 key 时提示退出且不发请求。
- 验收断言：
  1. 报告 JSON 必须含 `probe_version`、`mode="live"`、`overall ∈ {passed, unsupported, failed, inconclusive}`、`checks[]`；
  2. 报告不得包含密钥、问题正文、工具参数值、响应正文、`Authorization`；
  3. `overall` 必须由真实 HTTP 往返产生，报告中记录模型名、HTTP 状态、耗时、usage；**离线自检结果不得写入本项**；
  4. 结论必须明确回答一句：当前网关**是否支持** `tools` / `tool_choice` 与工具结果回传后的第二轮调用。
- 无 key 时的正确行为：停手回报「阶段 0 未完成」，不得填写 `overall`。
- 规格切片：`ai_service/gateway_probe.py` 模块 docstring 与 `--live` 分支；`discuss/20261208-gateway-probe-coverage-and-intent-baseline.md` §2.1、§5。

### A2 真实脱敏样本扩样并重跑意图基线

- 消费点：`datasets/scripts/eval_intent_confusion.py`（`--cases` / `--output`）；新报告供 §8 判定与卡 B 阈值使用。
- 失败码：脚本 `DatasetError`（文件不存在 / JSON 非法 / 缺 id 或 question / 重复 id / 缺 expected）即数据不合格。
- 硬约束：**不得修改 `datasets/intent/intent_cases.jsonl` 与 `datasets/expected/last_intent_report.json`**（保持既有基线可复现）。
  真实样本写入新文件 `datasets/intent/intent_cases_real.jsonl`，报告写入 `datasets/expected/last_intent_report_real.json`。
- 验收断言：
  1. 新文件每行字段与既有 schema 一致：`id` / `source` / `origin` / `question` / `expected{task_intent, aspects, feature_ref, needs_clarification, forbidden_aspects}`，可选 `history`；
  2. `origin` 必须为 `real_desensitized`（真实脱敏），**不得混入 synthetic / regression_synthetic**；
  3. 真实问法条数 ≥ 50，且 id 与既有 71 条不重复；
  4. 样本不得包含真实用户/群标识、token、密钥、完整内部文档正文（按 AGENTS.md §8 脱敏边界）；
  5. 报告必须包含六类指标：`task_confusion` + `task_macro_f1`、`aspects`、`feature_ref`、`clarification`、`out_of_scope`、`existence`（含 `high_risk_miss_rate`），缺一即失败；
  6. `failures` 必须完整保留，不得删除或改期望值换绿；
  7. 新增测试：真实样本文件 schema 校验、条数下限、`origin` 取值、与既有 id 不重复、报告六类指标齐全。
- 规格切片：`datasets/intent/intent_cases.jsonl`（字段样例）；`datasets/scripts/eval_intent_confusion.py` 的 `--cases` / `--output` 与报告结构；`tests/test_intent_confusion_eval.py`（既有断言不得放宽）。

### A3 端到端失败归因（意图错 vs 意图对但无证据/覆盖不足/目录不可用）

- 消费点：本卡新增只读脚本（建议 `datasets/scripts/eval_failure_attribution.py`），输入为金标与既有评测产物，不改任何服务代码。
- 主归因类别（每条用例**恰好一个**，计数之和必须等于用例数）：
  `INTENT_ERROR` / `NO_EVIDENCE` / `INSUFFICIENT_COVERAGE` / `CATALOG_UNAVAILABLE` / `CLAIM_VALIDATION` / `MODEL_ERROR` / `OTHER`。
- 验收断言：
  1. 输出分布表 + 每类至少一条样例 id；
  2. 「意图正确但最终失败」与「意图错误」两类占比必须分别给出（这是判断瓶颈在理解层还是知识层的唯一依据）；
  3. 无真实环境时允许只对「意图层 + L3 录制回放」归因，并显式标注未覆盖真实 RAG/目录/模型；
  4. 新增测试：类别枚举封闭、计数和等于用例数、缺输入时以明确错误退出。
- 规格切片：`datasets/gold/gold_qa.jsonl` 与 `datasets/gold/LABELING.md`；`datasets/l3/agent_replay_cases.jsonl`；`docs/EVAL_SYSTEM.md`（指标口径与判定）；`ai_service/runtime/tools.py` 中 `INSUFFICIENT_COVERAGE` / `NO_EVIDENCE` 的语义区分（行号按符号定位）。

### A4 §8 触发条件逐条判定表

- 消费点：本卡变更记录；供甲方拍板与卡 B 开工前置。
- 验收断言：对 [docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §8 的**五条**触发条件逐条给出
  `满足 / 不满足 / 证据不足` + 证据文件路径与关键数字，**不得留空、不得用「基本满足」这类模糊措辞**；
  条件 1 必须同时给出「真实样本误判率」与「规则修补成本」的证据；条件 2–5 必须写明当前事实（例如工具数量、是否存在人工审批中断、是否存在跨小时流程）。
- 明确不做：**不得修改 `docs/agent-runtime-selection.md` 的结论**（顶部「已被 2026-12-08 提案挑战（待确认）」标注保持原样）。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `eval_intent_confusion.py`（`--cases`/`--output`）、`gateway_probe.py`（`--live`）、新增归因脚本、`tests/test_intent_confusion_eval.py`、卡 B 的阈值与前置判定 |
| 失败码 | 探针 `0/1`（缺 key 提示退出不发请求）；评测脚本 `DatasetError`（文件缺失/JSON 非法/缺 id 或 question/重复 id/缺 expected）；归因脚本缺输入时明确错误退出 |
| 验收断言 | 见 A1–A4 各项编号断言；全部为可判定条件，禁止「正常/合理/基本」措辞 |
| 预期哈希 | **不变**：`ai_service/runtime/intent.py` `f83baf953106`、`ai_service/runtime/driver.py` `c7f754f76ec8`、`ai_service/contracts/claims.py` `c1095b78fe93`、`ai_service/runtime/tools.py` `abe5ecd77753`、`ai_service/runtime/workflows.py` `2f01d49aad60`、`ai_service/runtime/model_builder.py` `cd38e935e093`、`feature_assistant/services/run_service.py` `6fd920e374b0`、`feature_assistant/services/run_event_service.py` `d9399a63516b`、`datasets/intent/intent_cases.jsonl` `887196a79466`、`datasets/expected/last_intent_report.json` `5f762529b8b9`（sha256 前 12 位，交付前用 `sha256sum` 复核）。**由本卡实测后写入回报、不预设**：新增的真实样本文件、真实报告、探针报告、归因报告 |
| 不做清单 | 不改 `ai_service/**`、`feature_assistant/**`；不改 `docs/agent-runtime-selection.md` 结论；不改既有 71 条样本与既有报告；不新增依赖；不建表/迁移；不打 `dist/` 包；不宣称线上误判率或线上 tool calling 支持 |
| 规格切片 | `docs/agent-runtime-selection.md` §8（按节标题定位，行号约 135–145）；`discuss/20261208-gateway-probe-coverage-and-intent-baseline.md` §2.1/§3/§5；`datasets/scripts/eval_intent_confusion.py`；`ai_service/gateway_probe.py`；`datasets/scripts/run_eval_suite.py`；`feature_assistant/cli/export_eval_candidates.py`；`datasets/gold/LABELING.md`；`docs/EVAL_SYSTEM.md` |
| 回滚 HEAD | `e2ab54032ceaf0c8e1d55d8c34130936d96c4fc7`（工作树干净；本卡只新增数据/脚本/测试/文档，回滚即 `git reset --hard` 到该 HEAD，无迁移、无部署副作用） |

## 5. 白名单 / 黑名单 / 预算

白名单（本卡只允许改这些）：

- `datasets/intent/intent_cases_real.jsonl`（新增）
- `datasets/expected/last_intent_report_real.json`（新增，脚本生成）
- `datasets/scripts/eval_failure_attribution.py`（新增）
- `datasets/expected/last_failure_attribution.json`（新增，脚本生成）
- 探针报告输出路径（建议 `qoder/gateway-probe-live.json`；`qoder/` 已在 `.gitignore`，不要提交）
- `tests/` 下新增测试文件（不得修改既有断言使其变弱）
- `discuss/20261208-<本卡主题>.md`（新增变更记录）
- `docs/CODE_GUIDE.md`（只允许新增登记行）

黑名单（禁改）：`ai_service/**`、`feature_assistant/**`、`migrations/**`、`docs/agent-runtime-selection.md`、`docs/DESIGN.md`、`docs/AI_SERVICE.md`、`docker*`、`deploy/**`、`.env*`、`dist/**`、`requirements*.txt`、`pyproject.toml`。

预算：本卡以数据与只读脚本为主，代码预算约 300 行（归因脚本 + 测试）。超预算照实报，不砍断言、不把功能挪到卡外。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **真实样本来源**（推荐 A）：
   - A（推荐）由甲方提供脱敏真实问法 JSONL；理由：本机无 PostgreSQL 只读权限，导出 CLI 跑不了，且生产导出涉及脱敏责任。
   - B 本机连生产只读库用 `export_eval_candidates` 导出；需甲方提供只读连接与授权。
   - C 先扩 L3/金标样本；**不计入「真实分布」**，不能用于 §8 条件 1 的「长期/真实」判据。
2. **归因是否必须真实环境**（推荐 A）：
   - A（推荐）先做「意图层 + L3 录制回放」归因，真实端到端归因等有环境再补；理由：本机无 PG/RAG/模型网关。
   - B 要求本卡必须完成真实端到端归因；无环境则整卡停摆。
3. **§8 条件 1 的阈值**（推荐 A）：
   - A（推荐）本卡只出数字与分布，阈值由甲方在卡 B 开工前裁定；理由：现行文档未定义阈值，本卡不得自造。
   - B 由本卡按经验给建议阈值；会引入不可追溯的数字。

## 7. 卡间交接（收口时必须给出，作为卡 B 的输入）

1. **新基线**：全量 `pytest -q` 末行（用例数 + 耗时）、`ruff` 结果、不可改文件 sha256 复核结果、新增报告文件 sha256。
2. **接口/契约变化**：本卡应为**零**；若非零（例如新增脚本需要读新字段），必须写明函数签名、字段生命周期与影响面。
3. **卡 B 已存在的冲突或待裁定项**：真实样本误判率与分布、§8 五条判定结论、阈值是否已裁定、探针 `overall` 结论（决定卡 B 走「结构化理解 + 静态 Workflow」还是允许工具循环）。

## 8. 已知口径待澄清（本卡不改历史文档）

`discuss/20261208-gateway-probe-coverage-and-intent-baseline.md` 内部存在一处表述不一致：§2.4 写 7 条陈述句来自
「R1–R18 绕过」，§3 写 31 条回归问法来自「R7–R19」；仓库最新独立评审已到 R19。两者是不同子集，可以同时成立，
但按「最新轮次」统计时容易对不上。

处理方式（**不要直接改那份已归档文档**，`discuss/` 只追加不改写）：在本卡新增的变更记录里写明
「陈述句样本 R1–R18、回归问法 R7–R19，均截至 R19；后续新增样本必须标注来源轮次与用例 id」。
若发现实际来源与上述描述不符，**停手回报**，不要自行改写历史文档或改样本 `source` 字段。

## 9. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md 通用约定。不通读仓库、不读其他卡。
2. 开卡前三步必须真实执行：`git status --porcelain`、`git rev-parse HEAD`、跑基线门禁（ruff + pytest）；输出进回报。
3. 基线双保险：门禁末行格式 + 用例数同时核对；任一不符即停手。
4. 交付门禁（本项目六段）：`ruff check feature_assistant ai_service tests datasets` → `pytest -q` → 数据集/报告校验测试 → 新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用本卡给定值复核；新产物一律实测后写入回报，**不许猜、不许为「变」而改数据或改断言**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交，`git commit -F <消息文件>`；提交前 `git status` 确认只含白名单文件；提交信息写清「做了什么 / 为什么 / 未验证项」。
8. 硬规则：不改生产代码、不动迁移、不写 `dist/`、不提交 `qoder/`、不把离线或合成结果写成真实结论、不宣称未验证项已验证。
9. 行号漂移：按符号名/节标题定位，行号只当入口；发现漂移写进回报，不逐条回写。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
