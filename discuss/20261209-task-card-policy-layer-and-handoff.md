# 任务卡 D：确定性策略层、aspects 过滤与 handoff 一等命令（2026-12-09）

> 用途：交给另一个开发会话直接执行。**本卡不改路由**：`driver` 仍由规则分类器决定 workflow，
> 本卡只新增确定性策略层、把 aspects 多标过滤掉、并把 handoff 提升为模型/策略可发出的一等命令。
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §12.1（策略层待建）、§12.4（缺口 1、2）。
> **本文件是刀卡（可执行）。同目录 `20261208-task-card-*.md` / `20261209-task-card-*.md` 是卡 A/B/C 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261209-task-card-policy-layer-and-handoff.md（任务卡 D）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，用例数不低于当前基线

只读本卡 + 白名单文件 + 卡内点名的规格切片 + AGENTS.md；不通读仓库、不读其他卡。

本卡不改路由：driver 仍用规则分类器；不得把 LLM 理解接入路由（那是卡 E）。
不得修改 ai_service/contracts/claims.py、ai_service/runtime/workflows.py、ai_service/runtime/intent.py。
提交时只 git add 白名单文件，禁止 git add . / -A。
```

## 1. 开卡三步与停手条件

开卡三步（必须真实执行并把输出写进回报）：

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于当前基线）。

停手条件：

- 基线门禁不绿，或本会话不得不修改白名单以外的文件才能完成；
- 需要改 `claims.py`、`workflows.py`、`intent.py`、`feature_assistant/**` 或 `CONTRACT_VERSION` 才能完成；
- aspects 过滤规则无法在**不改变存在性安全语义**的前提下写定；
- handoff 分支会绕过 Session 唯一结算或既有 outbox 语义。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

- `ai_service/runtime/understanding.py` 已有 `ConversationUnderstanding`（含 `task_intent` / `aspects` /
  `feature_mentions` / `resolved_query` / `sop_scenario` / `multi_intent` / `out_of_scope` /
  `needs_clarification` / `clarification_reason` / `confidence` / `provenance`）与
  `UnderstandingShadow.understand()`；当前**只做 shadow**，不参与路由。
- 路由现状：`driver.py` 的 `intent = self._classifier.classify(request.question)`；
  shadow 在 `_run_understanding_shadow` 旁路执行。
- **handoff 缺口**：`driver.py` 中 grep 不到任何 HANDOFF 产生分支；HANDOFF 只存在于契约层
  （`contracts/agent.py` 的 `ReplyType.HANDOFF`）。
- aspects 多标实测（任务卡 C）：LLM aspects 精确率 0.6234；多标行 28/70（40%）；
  多标分布 `usage 17 / definition 7 / lookup 3 / quality 2`；阈值为 20%。
- 存在性安全现状：存在性只认权威目录 + 完整 coverage + 快照；`allow_repair=False`；
  `catalog.py` 严格区分 `not_found` 与 `insufficient_coverage`。
- 不可改文件 sha256（前 12 位）：`contracts/claims.py` `c1095b78fe93`、
  `runtime/workflows.py` `2f01d49aad60`、`runtime/intent.py` 见 `datasets/expected/last_intent_report_population.json` 同期记录。

## 3. 任务

### T1 新增确定性策略层 `ai_service/runtime/policy.py`

- 纯函数/纯类，不发起网络与数据库调用；输入为 `ConversationUnderstanding` **或** 既有 `IntentResult`
  （两者都要支持，便于卡 E 接线前先离线验证）。
- 输出 `PolicyDecision`，至少包含：`workflow_id`（或 `None` 表示拒绝）、`aspects`（过滤后）、
  `needs_clarification`、`clarification_question`（**只能取服务端固定问题**）、`risk_tier`、
  `handoff`（bool）与 `handoff_reason`、`deny_reason`、`filtered_aspects`（被过滤的方面与原因）。
- 规则（写死，不得交给模型）：
  1. 枚举与兼容矩阵校验：非法组合 → `deny_reason`，不得静默 fallback；
  2. 风险分层：`existence` / 权限 / 目录覆盖 = `high`；`definition` / `unit` / `source` / `version` /
     `lineage` / `quality` / `lookup` = `medium`；`smalltalk` / `unsupported` = `low`；
  3. 缺主体、多名称、存在性+属性混合 → `needs_clarification=true` + 服务端固定问题；
  4. 存在性结论只允许走目录分支；策略层不得产出任何存在性事实；
  5. 域外（`out_of_scope`）必须 `deny` 或固定拒答，**不得**降级成 `knowledge_qa`。

### T2 aspects 多标过滤

- 在策略层按 workflow 允许的方面做白名单过滤，并记录 `filtered_aspects`（方面 + 原因），保证可解释。
- 过滤规则必须写死且可测；`usage` 只在 workflow 允许或问题本身含接入语义时保留
  （多标里 `usage` 占 17 次，是主要噪声源）。
- 验收断言：
  1. 在 70 条金标上，过滤后 LLM aspects 多标率 ≤ **20%**（当前 40%）；
  2. 过滤不得删掉金标要求必须命中的方面（`expected.aspects` 召回不得下降）；
  3. 存在性高危仍为 0；被过滤方面必须出现在 `filtered_aspects` 中且计数自洽。

### T3 handoff 一等命令

- 在 `driver.py` 增加 HANDOFF 产生分支：当策略层判定 `handoff=true` 时产出 `ReplyType.HANDOFF` outcome，
  携带 `handoff_reason`，并复用既有 handoff outbox / Session 结算语义。
- **不得**绕过 Session 唯一结算、不得在 AI-Service 侧直接产生业务副作用。
- 验收断言：
  1. 策略层判定 handoff 时，driver 产出 HANDOFF outcome（新增单测覆盖）；
  2. HANDOFF outcome 仍走既有 `finish_attempt` 与 outbox，不新增第二套副作用通道；
  3. 非 handoff 场景的行为与当前完全一致（回归测试）。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `driver.py`（新增 policy 调用点与 handoff 分支，**不改路由**）、`ai_service/runtime/policy.py`（新增）、`tests/`、`datasets/expected/last_intent_report_population.json`（复跑验证） |
| 失败码 | 策略层拒绝用 `deny_reason` 枚举；不得复用或污染既有 `error_code` 体系 |
| 验收断言 | 见 T1–T3 编号断言；全部可判定，禁止「正常/合理」措辞 |
| 预期哈希 | **不变**：`contracts/claims.py` `c1095b78fe93`、`runtime/workflows.py` `2f01d49aad60`、`datasets/intent/intent_cases.jsonl` `887196a79466`。**允许变**：`driver.py`、新增 `policy.py`、新增测试与报告——改后实测写入回报 |
| 不做清单 | **不改路由**（不得让 LLM 理解影响 workflow 选择）；不改 `claims.py` / `workflows.py` / `intent.py`；不改 `feature_assistant/**`；不改 `CONTRACT_VERSION`、不新增 `AgentEventType`；不新增依赖；不引入 Agent 框架；不打 `dist/`；不得用放宽断言换绿 |
| 规格切片 | `docs/agent-runtime-selection.md` §12.1、§12.4；`ai_service/runtime/understanding.py` 的 `ConversationUnderstanding`；`ai_service/runtime/driver.py` 的 `classify(...)` 调用点与 outcome 产出分支；`ai_service/contracts/agent.py` 的 `ReplyType` / `WorkflowId`；`discuss/20261209-intent-lookup-fix-and-shadow-followup.md` §3（aspects 多标实测） |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录，不作判据）；本卡无迁移、无部署副作用，回滚即 `git reset --hard` 到开工 HEAD |

## 5. 白名单 / 黑名单 / 预算

白名单：`ai_service/runtime/policy.py`（新增）、`ai_service/runtime/driver.py`（**仅**新增 policy 调用点与 handoff 分支）、
`tests/` 新增测试、`discuss/20261209-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）、
`datasets/expected/last_intent_report_population.json`（复跑产物）。

黑名单：`ai_service/contracts/claims.py`、`ai_service/runtime/workflows.py`、`ai_service/runtime/intent.py`、
`ai_service/contracts/agent.py` 的既有字段与 `CONTRACT_VERSION`、`feature_assistant/**`、`migrations/**`、
`docker*`、`deploy/**`、`.env*`、`dist/**`、`requirements*.txt`、`pyproject.toml`、
`datasets/intent/intent_cases.jsonl` 与其报告。

预算：约 400 行（策略层 + 过滤 + handoff 分支 + 测试）。超预算照实报，不砍断言、不把功能挪到卡外。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **handoff 触发条件**（推荐 A）：
   - A（推荐）策略层按风险分层与固定规则判定（高风险且目录/RAG 均不可用、连续澄清失败、显式请求人工）；
     理由：可枚举、可审计。
   - B 允许模型直接发出 handoff 命令；需先定义命令枚举与校验，否则与「模型不得决定业务结论」冲突。
2. **aspects 过滤是策略层硬规则还是 prompt 约束**（推荐 A）：
   - A（推荐）策略层硬规则 + 记录 `filtered_aspects`；理由：可测、可解释、不依赖模型服从。
   - B 只改 prompt；实测多标 40%，不可靠。
3. **policy 是否同时支持 `IntentResult` 输入**（推荐 A）：
   - A（推荐）两者都支持，便于卡 E 接线前离线验证；理由：降低接线风险。
   - B 只支持 `ConversationUnderstanding`；接线前无法用现有规则输出验证策略层。

## 7. 卡间交接（收口时必须给出，作为卡 E 的输入）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、不可改文件哈希复核、新增文件哈希。
2. **接口/契约变化**：`PolicyDecision` 字段与枚举、`deny_reason` 取值、handoff 触发规则、
   `driver.py` 新增分支的位置与行为。
3. **下一卡已存在的冲突或待裁定项**：aspects 过滤后多标率实测值、handoff 触发条件是否已裁定、
   策略层对 70 条金标的判定分布、以及仍未验证的项。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md 通用约定。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于基线；ruff 全绿。
4. 交付门禁：ruff → pytest → 新增测试全绿 → T2 多标率 ≤20% 且召回不降 → T3 handoff 单测通过 →
   新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用本卡给定值复核；可变文件与新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不改路由、不动 claims/存在性门禁、不改 `CONTRACT_VERSION`、不新增依赖、不打 `dist/`；
   不得用放宽断言、删样本、改期望值换绿。
9. 行号漂移：按符号名定位，行号只当入口。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
