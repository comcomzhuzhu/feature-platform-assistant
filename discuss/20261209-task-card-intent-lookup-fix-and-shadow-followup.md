# 任务卡 C：lookup 误判修复、shadow 口径补齐与灰度前置（2026-12-09）

> 用途：交给另一个开发会话直接执行。本卡合并了四项优先级：T1 修规则（**B4 门禁唯一阻塞项**）、
> T2 补 aspects 精确率、T3 补未验证项、T4 并行小项（可延后）。
> 背景：卡 B（LLM 理解 shadow）已执行完毕，B4 门禁未通过——存在性高危差异 2 条。
> **本文件是刀卡（可执行）。同目录 `20261208-task-card-*.md` 是卡 A/B 的规格与执行记录，不要执行它们。**
> 口径红线：本卡引用的所有数字都来自「该窗口 70 条普查 + LLM 预标注经甲方复核」，
> **不得**表述为线上误判率、准确率或长期趋势。

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261209-task-card-intent-lookup-fix-and-shadow-followup.md（任务卡 C）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空；其他会话的改动不是停手理由
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，用例数不低于 804

只读本卡 + 白名单文件 + 卡内点名的规格切片 + AGENTS.md；不通读仓库、不读其他卡。

按 T1 → T2 → T3 → T4 顺序执行。T1 是门禁阻塞项，必须先完成并复跑 B4 到高危差异 0。
T4 为可延后项：窗口不足时按「超预算照实报、不砍断言」处理，写进未验证项即可。

本卡显式授权修改 ai_service/runtime/intent.py（仅限 lookup/existence 判定分支）；
除此之外不得修改任何生产代码，不得把 LLM 理解接入路由。
提交时只 git add 白名单文件，禁止 git add . / -A。
```

## 1. 开卡三步与停手条件

开卡三步（必须真实执行并把输出写进回报）：

1. `git status --porcelain` —— **只记录**。硬要求只有一条：本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**（钉死哈希在多会话并发下必然误停）。
   本卡开工时的参考 HEAD 为 `3944063bf7f4b2dba4b988e9a93749db15a7dac7`，仅供记录。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数**不低于 804**）。

停手条件：

- 基线门禁不绿，或本会话不得不修改白名单以外的文件才能完成；
- T1 的任一验收断言无法满足（**不得**通过放宽既有断言、删除样本或改期望值来通过）；
- T3 需要真实飞书/web 入口或压测环境而当前不可得 → 只记录未验证，不得编造数字；
- 需要改 `ai_service/contracts/claims.py`、`ai_service/runtime/workflows.py`、`feature_assistant/**`
  或 `CONTRACT_VERSION` 才能完成。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

已实测事实，直接引用：

- **B4 结果（卡 B 已交付）**：`datasets/expected/last_understanding_shadow.json`，
  70/70 比对完成，fallback 0、schema 失败 0；规则 vs LLM 一致率 task 0.6286 / aspects 0.5143 /
  feature_ref 0.6571 / needs_clarification 0.8429 / out_of_scope 0.9429 / 全字段一致 0.2857；
  shadow 延迟 P50 725ms / P95 1191ms；tokens 17005 / 6971。
  存在性高危差异 2 条：`POP-0004`「用户近1天点击次数是哪个特征？」、`POP-0055`「实付金额是哪个特征？」，
  规则标 `existence`，LLM 标 `definition+lookup`。
- **金标独立确认这是规则缺陷**：在 A2 总体报告里，这两条本身就是
  `aspect_forbidden:existence` + `aspect_missing:lookup`。因此门禁应通过**修规则**解决，
  **不得**通过「细化 shadow 存在性高危判定口径」把门禁调绿。
- **同一份 70 条金标上的对比（只读分析实测，非交付物）**：
  规则 task 0.629 / aspects 召回 0.743 / forbidden 违规 2 条 / feature_ref 20/21 /
  needs_clarification 0.857 / out_of_scope 0.871 / 存在性漏判 0/5；
  LLM task 0.829 / aspects 召回 1.000 / forbidden 违规 0 / feature_ref 21/21 /
  needs_clarification 0.929 / out_of_scope 0.929 / 存在性漏判 0/5。
- **三条解读限制（必须随数字一起引用）**：
  1. aspects 的 1.000 是**召回口径**（必须命中的方面是否都在），多标不算错；
     `POP-0001` 上 LLM 标 `definition+usage` 而金标只要 `definition` → **必须补精确率**才能判断是否多标。
  2. 金标与 shadow 均由 LLM 产出（金标经甲方复核），存在**共享偏差**风险。
  3. 70 条中 25 条是 6 个问题的重复，另有 12 条问候、4 条噪声，窗口明显混入测试流量。
- 不可改文件 sha256（前 12 位）：`ai_service/contracts/claims.py` `c1095b78fe93`、
  `ai_service/runtime/workflows.py` `2f01d49aad60`、`datasets/intent/intent_cases.jsonl` `887196a79466`。
  `ai_service/runtime/intent.py` 当前为 `f83baf953106`，**T1 必然修改它**，改后实测哈希写入回报。
- 复跑命令：shadow 报告用 `datasets/scripts/eval_understanding_shadow.py`
  （参数见卡 B 变更记录）；总体意图报告用 `datasets/scripts/eval_intent_confusion.py --cases ... --output ...`。

## 3. 任务

### T1 修规则：把「X 是哪个特征」从 existence 改判 lookup（门禁阻塞项）

- 授权范围（本卡显式授权，卡 B 的黑名单在此不适用）：只允许修改
  `ai_service/runtime/intent.py` 中与 lookup / existence 判定相关的分支。
  **不得**改动存在性严格单名称校验、residual 词元白名单、名称提取、兼容矩阵与澄清逻辑。
- 验收断言：
  1. `POP-0004`、`POP-0055` 的规则输出 `aspects` 含 `lookup`、**不含** `existence`；
  2. 重跑总体意图报告后，`aspect_forbidden:existence` 违规数从 2 降为 **0**，`aspect_missing:lookup` 从 2 降为 **0**；
  3. 存在性高危漏判仍为 **0/5**（`expected_existence_cases` 不变）；
  4. 既有构造集回归全绿：`tests/test_feature_intent_ref.py`、`tests/test_intent_confusion_eval.py`、
     `tests/test_intent_robustness.py` 不得变红，**不得放宽或删除既有断言**；
  5. 复跑 B4 后 `existence_high_risk.count == 0`；
  6. 新增回归测试锁定该类问法不被判 existence：至少覆盖中文「是哪个特征」、英文等价问法、
     带礼貌前缀各 1 条。

### T2 补 aspects 精确率（判断 LLM 的 1.000 是真准还是多标）

- 消费点：`datasets/scripts/eval_understanding_shadow.py` 与其报告 `datasets/expected/last_understanding_shadow.json`。
- 验收断言：
  1. 报告新增 `aspects_precision`（LLM 标出的方面中属于金标必须命中的比例）与
     `aspects_overlabel`（多标方面的分布：方面 → 条数）；
  2. 给出 LLM 多标 top 方面与条数，并显式回答「多标是否会把无关方面带进检索与回答」；
  3. 给出判定建议：若多标率高于 §6 裁定项 2 的阈值，必须在**接路由之前**修 prompt 或在 policy 层过滤；
     **本卡不做任何路由改动**；
  4. 新增测试：报告字段存在、精确率与多标计数自洽。

### T3 补未验证项（上线前置）

- 验收断言：
  1. 真实飞书/web 入口开启 shadow 开关后，线上 answer / citations / claims 与开关关闭时**逐字段一致**
     （必须端到端验证，不能只停在 Driver 层）；
  2. 限流 / 重试场景下 shadow 的 P50 / P95 与 fallback 率，给出触发条件与数字；
  3. shadow **关闭**时热点问句 P95 无回归：给出开关关闭前后的 P95 对比数字；
  4. 20s 总预算余量核算：shadow P95（当前 1191ms）+ RAG 超时 8s + 回答模型超时 15s 与
     `agent_run_budget_seconds=20` 的关系必须写明；若存在超预算风险，列出需要调整的配置项清单
     （**本卡不改配置**）。
- 环境不可得时：只记录未验证项与所需环境，**不得**编造数字。

### T4 并行小项（可延后）

- T4a `error_code` 落库补齐（当前 68.8% UNKNOWN，阻塞 A3 层归因）；
- T4b A2 报告达标：补 95% 置信区间、按 `production.outcome_type` 与 `oversampled` 分层、
  排除 `exclude_from_rate` 的 9 条；
- T4c 时间窗扩到 30 天并重跑 A0a / A0b / A2。
- 每项独立可交付；窗口不足时按「超预算照实报、不砍断言」处理，写进未验证项。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `ai_service/runtime/intent.py`（T1）、`datasets/scripts/eval_understanding_shadow.py` 与其报告（T2）、`datasets/scripts/eval_intent_confusion.py`（T1 复跑）、`tests/test_feature_intent_ref.py` 等回归（T1）、路由切换的前置判定（T2/T3） |
| 失败码 | 分类器无错误码；T1 任一断言失败即停手回报，不得放宽断言；T2/T3 缺环境时以「未验证」记录，不得编造 |
| 验收断言 | 见 T1–T4 各项编号断言；全部可判定，禁止「正常/合理/基本」措辞 |
| 预期哈希 | **不变**：`ai_service/contracts/claims.py` `c1095b78fe93`、`ai_service/runtime/workflows.py` `2f01d49aad60`、`datasets/intent/intent_cases.jsonl` `887196a79466`。**允许变**：`ai_service/runtime/intent.py`（T1 必然修改，当前 `f83baf953106`）、`eval_understanding_shadow.py`（T2）、新增测试与报告——改后实测哈希写入回报，不预设 |
| 不做清单 | **不把 LLM 理解接入路由**（不得影响线上答案、澄清、工具选择）；不动 `claims.py`、`workflows.py`、`feature_assistant/**`；不改 `CONTRACT_VERSION`、不新增 `AgentEventType`、不新增依赖、不引入 Agent 框架；不改既有 71 条构造集与其报告；不重标 `intent_cases_population.jsonl`；不打 `dist/` 包；不得用放宽断言/删样本/改期望换绿 |
| 规格切片 | `discuss/20261208-task-card-understanding-shadow.md`（B4 门禁与 shadow 边界）；`discuss/20261208-task-card-evidence-and-s8-verdict.md` §9（A2 口径与限制）；`ai_service/runtime/intent.py` 的 lookup / existence 判定分支（按符号定位，行号只当入口）；`datasets/scripts/eval_understanding_shadow.py`；`datasets/scripts/eval_intent_confusion.py`；`docs/agent-runtime-selection.md` §8 |
| 回滚 HEAD | 开工参考 `3944063bf7f4b2dba4b988e9a93749db15a7dac7`（仅记录，不作判据）；本卡无迁移、无部署副作用，回滚即 `git reset --hard` 到开工 HEAD + 关闭 shadow 开关（默认即关闭） |

## 5. 白名单 / 黑名单 / 预算

白名单：

- `ai_service/runtime/intent.py`（**仅限** lookup / existence 判定分支）
- `datasets/scripts/eval_understanding_shadow.py`
- `datasets/expected/last_understanding_shadow.json`（脚本生成）
- `datasets/expected/last_intent_report_population.json`（T1 复跑产物）
- `tests/` 新增测试文件（不得放宽既有断言）
- `discuss/20261209-<本卡主题>.md`（新增变更记录）、`docs/CODE_GUIDE.md`（只新增登记行）
- T4 若执行：`ai_service/services` 侧 error_code 落库相关文件（**需先按 §6 裁定项 3 确认**）

黑名单：`ai_service/contracts/claims.py`、`ai_service/runtime/workflows.py`、`ai_service/contracts/agent.py`
的既有字段与 `CONTRACT_VERSION`、`feature_assistant/**`（T4a 除外，需裁定）、`migrations/**`、
`docker*`、`deploy/**`、`.env*`、`dist/**`、`requirements*.txt`、`pyproject.toml`、
`datasets/intent/intent_cases.jsonl` 与其报告、`datasets/intent/intent_cases_population.jsonl`。

预算：约 350 行（规则修复 + 报告字段 + 测试）。超预算照实报，不砍断言、不把功能挪到卡外。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **是否授权修改 `intent.py`**（推荐 A）：
   - A（推荐）授权，仅限 lookup / existence 判定分支；理由：金标已独立确认这是规则缺陷，且是门禁唯一阻塞项。
   - B 不授权，改为在 policy 层拦截该类问法；改动面更大且与规则层重复。
2. **aspects 多标可接受阈值**（推荐 A）：
   - A（推荐）先量化再定：多标率 >20% 即视为不可接受，必须在接路由前修 prompt 或在 policy 层过滤。
   - B 由本卡直接给结论；会引入不可追溯的数字。
3. **T4 是否纳入本卡**（推荐 A）：
   - A（推荐）纳入但标记为可延后；窗口不足时写未验证项。
   - B 全部拆成独立卡；本卡只做 T1–T3。
4. **路由切换是否另开卡**（推荐 A）：
   - A（推荐）另开卡；理由：接路由会改变线上答案，必须单独评审与灰度方案。
   - B 在本卡内一并做；风险高，不建议。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行（用例数 + 耗时）、`ruff` 结果、不可改文件哈希复核结果、
   `intent.py` 改后哈希、新报告哈希。
2. **接口/契约变化**：T1 是否改动 `intent.py` 的公开行为（应仅限该类问法）、T2 报告新增字段、
   是否触碰 `CONTRACT_VERSION`（应为否）。
3. **下一卡已存在的冲突或待裁定项**：T1 后 B4 高危差异是否为 0、aspects 精确率与多标结论、
   T3 三项未验证是否补齐、20s 预算余量结论、以及路由切换卡的前置是否满足。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md 通用约定。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行（`git status` 记录、`git rev-parse HEAD` 记录、跑基线门禁）；输出进回报。
   **不得**因工作树非空或 HEAD 与卡内记录不符而停手。
3. 基线双保险：pytest 末行格式 + 用例数不低于 804；ruff 全绿。任一不符即停手。
4. 交付门禁：`ruff check feature_assistant ai_service tests datasets` → `pytest -q` → 新增测试全绿 →
   T1 复跑 B4 高危差异为 0 → 新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用本卡给定值复核；可变文件与新产物实测后写入回报，**不许猜、不许为「变」而改断言**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）；
   提交信息写清「做了什么 / 为什么 / 未验证项」。
8. 硬规则：不接路由、不动 claims/存在性门禁/renderer、不改 `CONTRACT_VERSION`、不新增依赖、
   不打 `dist/`；**不得用放宽断言、删样本、改期望值换绿**；缺环境时只记录未验证，不编造数字。
9. 行号漂移：按符号名/节标题定位，行号只当入口；发现漂移写进回报，不逐条回写。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
