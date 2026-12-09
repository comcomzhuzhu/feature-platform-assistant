# 任务卡 G：T4② 触发条件落地、error_code 残余补齐与指标分位数（2026-12-09）

> 用途：交给另一个开发会话直接执行。**本卡全部可在本机完成**，不依赖生产或部署环境。
> 三件事：T1 按裁定 A 落地 T4② handoff 触发条件；T2 补齐两处残余 `error_code`；T3 让理解层 P95 与成本可算。
> 依据：[docs/DESIGN.md](../docs/DESIGN.md) §13.7.2（两项「未验证」）、§13.7.3（残余 UNKNOWN 来源）、§13.7.4（阻塞项 2/3）；
> 卡 E 执行记录（`20261209-task-card-understanding-routing.md` 与其执行记录）、卡 F 执行记录。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是卡 A–F 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261209-task-card-handoff-trigger-errorcode-and-metrics.md（任务卡 G）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，用例数不低于当前基线（874）

只读本卡 + 白名单文件 + 卡内点名的规格切片 + AGENTS.md；不通读仓库、不读其他卡。

本卡不改路由语义、不改 claims/存在性门禁、不改 CONTRACT_VERSION、不放量。
T2 需要改 feature_assistant/**，按 §6 裁定项 1 取得授权后再动。
提交时只 git add 白名单文件，禁止 git add . / -A。
```

## 1. 开卡三步与停手条件

开卡三步（必须真实执行并把输出写进回报）：

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于 874）。

停手条件：

- 基线门禁不绿，或需要修改白名单以外的文件；
- T1 会放宽存在性门禁或改变 handoff 的既有 ①③ 行为；
- T2 未获授权却必须改 `feature_assistant/**`，或会改变结算语义；
- T3 会破坏既有 Prometheus 导出契约或有界维度校验。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

- **T4② 现状**：`ai_service/runtime/policy.py` 的 `_handoff_reason` 触发条件为
  `risk is HIGH and not catalog_available and not retrieval_available`；`driver.py` 有 **4 处**
  `self._policy.decide` 调用点，**均已传 `clarification_failures`（③ 已接线）**，
  但**没有任何一处**传 `catalog_available` / `retrieval_available`，因此 ② 分支不可达。
- **文案与触发必须一致**：`HANDOFF_UNAVAILABLE` 当前文案为
  「高风险问题在目录与知识库均不可用时转人工。」——按裁定 A 改触发后，**文案必须同步修改**，
  否则原因文本会与实际触发条件矛盾。
- **裁定 A（本卡执行口径）**：触发条件改为「**高风险 且 目录不可用**」，**不改编排**
  （不改线性 Phase 状态机、不做目录与 RAG 并行探测）。`retrieval_available` 不再是该触发的必要条件。
- `PolicyEngine.decide` 签名已含 `catalog_available` / `retrieval_available` / `clarification_failures`；
  本卡只补 driver 的传参，不改签名。
- **error_code 残余两处**（卡 F 记录）：① 重试中过期的 run；② `conversation_service` 批量取消 QUEUED run。
  卡 F 已在 `RunService.expire_stale_runs` / `_cancel_active_run` 写 `LEASE_EXPIRED` / `RUN_CANCELLED` +
  `cancel_reason`，本卡补剩余两处。
- **指标无分位数**：`ai_service/metrics.py` 的 `_Timing` 只有 `count` / `total`，
  `observe()` 只累加这两项；导出为 `_count` / `_sum`，**无 histogram bucket**，
  因此 DESIGN §13.7.2 的「理解层 P95」与「成本（按 run）」当前标为**未验证**。
- 不可改文件 sha256（前 12 位）：`ai_service/contracts/claims.py` `c1095b78fe93`、
  `ai_service/runtime/workflows.py` `2f01d49aad60`、`ai_service/runtime/intent.py` `acae7034ad30`。

## 3. 任务

### T1 T4② 按裁定 A 落地

- `policy.py`：触发条件改为 `risk is HIGH and not catalog_available`（去掉 `retrieval_available` 必要条件）；
  **同步修改 `HANDOFF_UNAVAILABLE` 文案**，使其与新触发一致。
- `driver.py`：在调用 `PolicyEngine.decide` 时传入 `catalog_available`。
  **driver 有 4 处 `decide` 调用点，必须全部补齐，不得只改一处**；补后需有测试锁定四处行为一致。
  **口径必须写死并可核对**：本卡采用**配置级可用性**
  —— `settings.agent_query_feature_enabled` 为真且 `catalog_base_url` 非空；
  运行时「目录调用硬失败」是否也触发见 §6 裁定项 2。
- 验收断言：
  1. 「高风险 + 目录未配置/禁用」时产出 HANDOFF，且 `handoff_reason` 文案与触发一致（新增单测）；
  2. 既有 ①显式请求、③连续澄清失败 ≥2 的行为**不回归**；
  3. 目录可用时不得因该条件误触发；
  4. 存在性门禁不变（存在性仍只认权威目录 + 完整 coverage + 快照）。

### T2 error_code 残余两处补齐

- 目标：① 重试中过期的 run、② `conversation_service` 批量取消的 QUEUED run，都要有**稳定**
  `error_code` + `cancel_reason`，使失败层 UNKNOWN 占比可继续下降。
- 必须先定位这两条路径的确切写入点（按符号定位），**不得**用「统一填 UNKNOWN/OTHER」掩盖缺失；
  新增错误码必须进枚举，且不改变既有码语义。
- 涉及 `feature_assistant/**` 时按 §6 裁定项 1 取得授权；**不得**改结算语义、不得绕过 `finish_attempt`。
- 验收断言：
  1. 两类 run 在测试中可归因（新增单测覆盖）；
  2. 成功路径行为无回归;
  3. 补齐后可用 DESIGN §13.7.3 的 SQL 复算（本卡不跑生产，只给出口径与本地验证）。

### T3 指标分位数（让 P95 与成本可算）

- 目标：使 DESIGN §13.7.2 中「理解层 P95」与「成本」两项从「未验证」变为**可查**。
- 两种实现任选其一，但必须写明口径与数据来源（推荐 A）：
  - A（推荐）为理解层耗时与模型耗时增加 **histogram bucket**，并在 Prometheus 文本导出中输出
    `_bucket` / `_count` / `_sum`；P95 由时序库或离线聚合计算；
  - B 定义从结构化日志聚合 P95 的口径（字段、窗口、脚本位置），不改指标结构。
- **不得**破坏既有导出契约（counter `_total`、数值 `_count` / `_sum`）与有界维度校验
  （未登记维度键必须仍然抛 `ValueError`）；新增维度需同步 `docs/DESIGN.md` §13.3。
- 验收断言：
  1. 现有 metrics 测试全绿；
  2. 能给出 P95 与按 run 成本的可执行计算口径（含数据来源）；
  3. 未登记维度仍报错（回归测试锁定）。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `ai_service/runtime/policy.py`（仅触发条件与文案）、`ai_service/runtime/driver.py`（仅 `decide` 传参）、`ai_service/metrics.py`（T3）、`feature_assistant/services/conversation_service.py` 与 `run_service.py`（T2 残余路径）、`tests/` |
| 失败码 | 新增错误码必须进枚举；不得复用既有码改变语义；不得统一填 UNKNOWN/OTHER |
| 验收断言 | 见 T1–T3 编号断言；全部可判定 |
| 预期哈希 | **不变**：`contracts/claims.py` `c1095b78fe93`、`workflows.py` `2f01d49aad60`、`intent.py` `acae7034ad30`、`datasets/intent/intent_cases.jsonl` `887196a79466`。**允许变**：`policy.py`（仅触发与文案）、`driver.py`（仅传参）、`metrics.py`、`conversation_service.py` / `run_service.py` 的 error_code 写入、docs、新增测试——改后实测写入回报 |
| 不做清单 | 不改编排（不做目录与 RAG 并行探测）、不改路由语义、不改 claims/存在性门禁、不改 `CONTRACT_VERSION`、不新增 `AgentEventType`；不新增依赖、不引入 Agent 框架；不建迁移；**不放量**；不打 `dist/`；不得统一填 UNKNOWN；不得破坏 Prometheus 导出契约与有界维度校验 |
| 规格切片 | `docs/DESIGN.md` §13.3（指标维度）、§13.7.2、§13.7.3、§13.7.4；`ai_service/runtime/policy.py` 的 `_handoff_reason` 与 `HANDOFF_UNAVAILABLE`；`ai_service/runtime/driver.py` 的 `PolicyEngine.decide` 调用点；`ai_service/metrics.py` 的 `_Timing` / `observe` / 导出；`feature_assistant/services/run_service.py` 的 `LEASE_EXPIRED` / `RUN_CANCELLED` 写入；`feature_assistant/services/conversation_service.py` 的 QUEUED 批量取消 |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；本卡无迁移、无部署副作用，回滚即 `git reset --hard` 到开工 HEAD |

## 5. 白名单 / 黑名单 / 预算

白名单：`ai_service/runtime/policy.py`（**仅** `_handoff_reason` 触发与 `HANDOFF_UNAVAILABLE` 文案）、
`ai_service/runtime/driver.py`（**仅** `decide` 传参）、`ai_service/metrics.py`、
`feature_assistant/services/conversation_service.py` 与 `feature_assistant/services/run_service.py`
（**仅** error_code / cancel_reason 写入路径，需授权）、`feature_assistant/models/enums.py`（新增错误码）、
`docs/DESIGN.md`（§13.3 / §13.7）、`tests/` 新增测试、
`discuss/20261209-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/contracts/claims.py`、`ai_service/runtime/workflows.py`、`ai_service/runtime/intent.py`、
`ai_service/contracts/agent.py` 的既有字段与 `CONTRACT_VERSION`、`ai_service/runtime/understanding.py`、
`migrations/**`、`docker*`、`deploy/**`、`.env*`、`dist/**`、`requirements*.txt`、`pyproject.toml`、
`datasets/intent/intent_cases.jsonl` 与其报告。

预算：约 350 行（触发与文案 + 两处 error_code + 指标分位数 + 测试）。超预算照实报，不砍断言、不把功能挪到卡外。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **T2 是否授权改 `feature_assistant/**`**（推荐 A）：
   - A（推荐）授权，仅限 error_code / cancel_reason 写入路径与枚举；理由：不补齐则失败层归因仍留残余 UNKNOWN。
   - B 不授权，只在 AI-Service 侧补；可能覆盖不到 Session 侧批量取消路径。
2. **「目录不可用」是否含运行时硬失败**（推荐 A）：
   - A（推荐）本卡只做**配置级**（开关关闭或 `catalog_base_url` 为空）；运行时硬失败另评估，
     因为它发生在 GATHER 阶段、晚于 `decide` 调用点，需二次决策或改编排。
   - B 同时实现运行时级（在目录硬失败点再次调用 policy）；改动更大，需评估是否越界。
3. **T3 用 histogram 还是日志聚合**（推荐 A）：
   - A（推荐）histogram bucket；理由：可直接由时序库算分位数，且不依赖日志留存。
   - B 日志聚合口径；改动小但依赖日志采集与留存策略。

## 7. 卡间交接（收口时必须给出，作为卡 H 的输入）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、不可改文件哈希、新增/修改文件哈希。
2. **接口/契约变化**：`HANDOFF_UNAVAILABLE` 文案与触发条件、`decide` 新增传参、
   新增错误码枚举、指标导出是否新增 `_bucket`（是否触碰导出契约）、是否触碰 `CONTRACT_VERSION`（应为否）。
3. **下一卡已存在的冲突或待裁定项**：T4② 是否已可达（决定 §13.7.4 阻塞项 2 能否勾掉）、
   error_code 残余是否清零、§13.7.2 的 P95/成本是否已可查、以及**卡 H 仍需的部署环境验证项**。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于 874；ruff 全绿。
4. 交付门禁：ruff → pytest → 新增测试全绿 → T1 触发与文案一致性断言通过 → T2 两类 run 可归因 →
   T3 现有 metrics 测试不回归 → 新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；可变文件与新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不改编排、不改路由语义、不动 claims/存在性门禁、不改 `CONTRACT_VERSION`、不新增依赖、不打 `dist/`；
   不得统一填 UNKNOWN/OTHER；不得破坏导出契约与有界维度校验；不得用放宽断言换绿。
9. 行号漂移：按符号名定位，行号只当入口。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
