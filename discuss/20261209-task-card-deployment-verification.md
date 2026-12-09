# 任务卡 H：部署环境验证与灰度前置闭环（2026-12-09）

> 用途：交给另一个开发会话直接执行。**本卡在已部署的生产/准生产环境上做验证**，不改代码语义、不放量。
> 六件事：端到端逐字段一致、HANDOFF 真实链路、error_code 生产复算、预算实测、回滚演练、灰度前置闭环判定。
> 依据：[docs/DESIGN.md](../docs/DESIGN.md) §13.7（门禁、告警线、error_code 口径、阻塞项）；
> 卡 E/F 执行记录；卡 G（本卡的部分前置，如已收口）。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是卡 A–G 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261209-task-card-deployment-verification.md（任务卡 H）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，用例数不低于当前基线（874，卡 G 收口后以卡 G 为准）

只读本卡 + 白名单文件 + 卡内点名的规格切片 + AGENTS.md；不通读仓库、不读其他卡。

生产安全硬约束（违反即停手）：
  - 生产库一律只读；任何写操作、配置变更、重启、放量都必须先拿到甲方逐项授权，并先记录现值；
  - 不得在生产跑测试数据；不得改生产数据；不得开启灰度放量；
  - 报告与日志不得包含真实 app secret / API key / token / 真实群或用户 ID；
  - 缺访问权限时停手回报，不得用本机或测试环境结果冒充生产结论。
提交时只 git add 白名单文件，禁止 git add . / -A。
```

## 1. 开卡三步与停手条件

开卡三步（必须真实执行并把输出写进回报）：

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于当前基线）。

停手条件：

- 缺生产只读 DB 连接、缺飞书测试群/测试会话、缺可回滚的配置变更窗口 → 停手回报并列明所需条件；
- 任何步骤需要写生产数据、改生产配置、重启服务或放量，而**未获甲方逐项授权**；
- 验证结果与卡内预期冲突（例如端到端出现字段不一致、HANDOFF 投递失败、预算实测超限）；
- 需要修改白名单以外的文件才能完成。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

**卡 G 交接事实（2026-12-09，必须按此施工）**

- **T4② 配置级已可达**：`driver.py` 的 **4 处** `PolicyEngine.decide` 调用点均已传
  `catalog_available=self._catalog_available()`（配置/装配级）；触发条件已改为「高风险且目录不可用」，
  `HANDOFF_UNAVAILABLE` 文案已同步。**运行时目录硬失败未接入**（裁定 A 明确另评估）。
- **error_code 新增三值**：`FailureCode` = `LEASE_EXPIRED` / `LEASE_EXPIRED_RETRYING` / `RUN_CANCELLED`；
  **新码只对新 run 生效**，旧 run 不追溯。重试中过期 run 的公开 `last_error` 已由 `lease expired`
  变为结构化码 `LEASE_EXPIRED_RETRYING`。
- **指标已可算分位数**：`ai_service/metrics.py` 对模型/理解层耗时（含按 provenance 命名的路由耗时）
  维护累计 bucket 并导出 `_bucket`；**但 `histogram_p95` 是桶上界、进程内累计、重启清零**，
  精度受桶宽限制——抓取时必须写明桶配置与该限制，**不得**把桶上界当作精确 P95。
- 卡 G 未覆盖、仍属本卡：真实飞书/Web 端到端、HANDOFF 投递/outbox 恢复、预算实测。
- 卡 G 基线：`884 passed`、ruff 全绿；`CONTRACT_VERSION` / `AgentEventType` 未变；
  不可改文件哈希 `c1095b78fe93` / `2f01d49aad60` / `acae7034ad30` / `887196a79466` 与卡内一致。

- 当前预算（卡 F 已落地）：AI-Service `agent_run_budget_seconds=24.0`、`rag_retrieval_timeout_seconds=5.0`、
  `ai_model_timeout_seconds=12.0`、`agent_understand_timeout_seconds=3.0`；
  Session `agent_run_budget_seconds=24.0`、`run_lease_seconds=60`、有效租约 `max(60, 24+30)=60`、HTTP 超时 30s。
  推导值：P95 叠加 `1.029+5+12=18.029s`、全超时 `3+5+12=20s`，均 ≤24s；单调 `12 < 24 < 30 < 60`。
  **这些是按超时上限推导，不是实测**——本卡要在部署环境实测真实 RAG/模型 P95。
- 理解层开关：`AGENT_UNDERSTAND_ROUTING_ENABLED` 默认 false；回滚 = 关开关。
- error_code 口径（DESIGN §13.7.3）：`runs` 无 error_code 列，读 `runs.diagnostics->>'error_code'`；
  失败层分母 = `status IN ('FAILED','EXPIRED','CANCELLED')` 或 `outcome_type='DEGRADED'`；
  成功结果（ANSWER/CLARIFY/DECLINE/HANDOFF）不计入失败层。
  任务卡 A 窗口原始 UNKNOWN `53/77=68.8%`，失败层 UNKNOWN `27/51=52.9%`。
  **补齐后的精确占比必须用同一窗口复算**，不得用本卡或卡 F 的分解值代替。
- 灰度阻塞项（DESIGN §13.7.4，五项）：卡 E T3 端到端与 HANDOFF 真实链路；卡 E T4②（卡 G 收口后可能已解）；
  本卡 T3 生产复算；预算部署验证；回滚演练。**全部闭环前不得放量**。
- 口径警告（DESIGN §13.7.5）：混合路由 task 指标对 deny 行按 `unsupported` 计，不得与纯规则报告混用；
  70 条混合路由来自 shadow 报告回放，不是实时 LLM 重跑，不得当实时基线。
- 不可改文件 sha256（前 12 位）：`ai_service/contracts/claims.py` `c1095b78fe93`、
  `ai_service/runtime/workflows.py` `2f01d49aad60`、`ai_service/runtime/intent.py` `acae7034ad30`。

## 3. 任务

### T1 端到端逐字段一致（开关开/关）

- 在真实飞书 / Web 入口，用**同一批真实问题**分别在 `AGENT_UNDERSTAND_ROUTING_ENABLED=false` 与 `true` 下执行，
  逐字段比对 answer / citations / claims。
- 必须记录：问题、两种模式下的 run_id、差异字段（若有）、以及是否存在性违规。
- 验收断言：
  1. 逐字段一致，或差异可解释且不涉及存在性/权限/引用正确性；
  2. 存在性违规为 0（`answer_claims kind='existence'` 的证据必须是 `CATALOG_RECORD` / `CATALOG_COVERAGE`）；
  3. 开关关闭时的行为与现网一致（无额外模型调用）。

### T2 HANDOFF 真实链路

- 触发一次 handoff（显式请求或连续澄清失败），验证：通知投递、outbox 恢复（失败重试）、
  人工接手后 AI 暂停与恢复。
- 验收断言：
  1. 通知实际送达，且 `handoff_ref` 写入成功；
  2. outbox 在失败场景下可重试且不重复产生副作用；
  3. 人工接手期间 AI 暂停、恢复路径可用。

### T3 error_code 生产复算

- **必须用部署后新窗口复算**：卡 F 已确认旧窗口的 run 不会被代码修复改变（旧 77 条不追溯），
  因此「补齐后占比」只能用**部署后新窗口**的同一 SQL 重跑，**不得**用旧窗口数字或本卡分解值代替。
- 已知基线（卡 F 记录）：旧窗口原始 UNKNOWN `53/77=68.8%` **不是失败率**；
  失败层（EXPIRED+DEGRADED）UNKNOWN 为 `10/34=29.4%`；部署后新窗口已有 **6 run** 小样本实测
  （本机经 nginx 8080 跑 3 条金标两轮），**样本量不足以给占比**，需扩到有统计意义的量再复算。
- 验收断言：
  1. 给出新窗口的失败层 UNKNOWN 占比与分子分母，并与旧窗口 `29.4%` 对比；
  2. 明确样本量与窗口范围；样本不足时只报计数与口径，**不得**外推成占比结论；
  3. 若卡 G 已补齐残余两处（重试中过期、批量取消），新窗口应能观察到
     `LEASE_EXPIRED` / `LEASE_EXPIRED_RETRYING` / `RUN_CANCELLED` 三码；
     若未观察到，必须写明原因（注意新码只对新 run 生效）。

### T4 预算实测

- 在部署环境实测真实 RAG 与模型 P95，验证当前 `24/5/12/3` 是否成立。
- **数据来源**：`/metrics` 的累计 `_bucket`（模型/理解层耗时）与 token 指标；
  必须同时记录**桶配置**与「桶上界、进程内累计、重启清零」三项限制；
  **不得**把 `histogram_p95` 当作精确 P95，需要时用桶内插值并写明误差方向。
- 验收断言：
  1. 给出实测 RAG P95、模型 P95、理解层 P95 与整轮 P95，并注明各自来源与桶限制；
  2. 验证单调关系 `单次超时 < 整轮 deadline < Session HTTP 超时 < run 租约` 仍成立；
  3. 成本按 token 指标聚合给出（按 run 成本需日志或指标维度支持，取不到就写未验证）；
  4. 若实测与推导冲突，给出新的建议值与推导（**本卡不改配置**，改配置需另行授权）。

### T5 回滚演练

- 在授权窗口内关闭 `AGENT_UNDERSTAND_ROUTING_ENABLED`，验证与现网行为一致；
  演练后恢复原值并记录。
- 验收断言：关开关后行为与现网一致；恢复后状态与演练前一致；全程有记录。

### T6 灰度前置闭环判定

- 逐项核对 DESIGN §13.7.4 的五项阻塞项，给出「已闭环 / 未闭环 + 缺什么」。
- **阻塞项 2 的判定口径已变化**：卡 G 已让 T4② 在**配置级可达**（4 处 `decide` 均已传
  `catalog_available`），因此该项应判为「配置级已闭环；运行时目录硬失败未接入，另评估」，
  **不得**再按「完全未接线」判定；是否把运行时硬失败列为放量阻塞，需在结论里显式写明并给出理由。
- **放量本身不在本卡范围**；本卡只出判定结论与剩余缺口清单。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | 部署环境的 app / ai-service 进程、飞书测试群、生产只读 DB、`docs/DESIGN.md` §13.7、`tests/`（仅回归） |
| 失败码 | 不新增错误码；若发现新失败形态，记录为待办而非现场改枚举 |
| 验收断言 | 见 T1–T6 编号断言；全部可判定 |
| 预期哈希 | **不变**：`contracts/claims.py` `c1095b78fe93`、`workflows.py` `2f01d49aad60`、`intent.py` `acae7034ad30`、`datasets/intent/intent_cases.jsonl` `887196a79466`。本卡原则上**不改生产代码**；如需改，必须先获授权并记录 |
| 不做清单 | **不放量**；不改生产数据；不在生产跑测试数据；不擅自改配置或重启；不改 claims/存在性门禁、不改 `CONTRACT_VERSION`、不新增 `AgentEventType`；不新增依赖；不打 `dist/`；不得用本机/测试环境结果冒充生产结论；报告不得含真实密钥与真实群/用户 ID |
| 规格切片 | `docs/DESIGN.md` §13.7.1–§13.7.5；`ai_service/settings.py` 与 `feature_assistant/common/settings.py` 的预算字段；`discuss/20261209-task-card-budget-and-rollout-gates.md` 与其执行记录（预算推导）；卡 E 执行记录（开关与 provenance）；卡 G 执行记录（若已收口） |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；生产侧回滚 = 恢复配置现值 + 关闭 `AGENT_UNDERSTAND_ROUTING_ENABLED` |

## 5. 白名单 / 黑名单 / 预算

白名单：`discuss/20261209-<本卡主题>.md`（变更记录）、`docs/CODE_GUIDE.md`（只新增登记行）、
`docs/DESIGN.md`（仅在实测后更新 §13.7 的「未验证」标记与实测数字）、
验证脚本（建议放 `datasets/scripts/`，只读）、`tests/`（仅回归，不新增生产逻辑测试）。

黑名单：`ai_service/**` 与 `feature_assistant/**` 的生产代码（本卡原则上不改）、
`ai_service/contracts/claims.py`、`ai_service/runtime/workflows.py`、`ai_service/runtime/intent.py`、
`migrations/**`、`docker*`、`deploy/**`、`.env*`（生产 env 只读，不改）、`dist/**`、
`requirements*.txt`、`pyproject.toml`、`datasets/intent/intent_cases.jsonl` 与其报告。

预算：约 200 行（验证脚本 + 记录 + 文档更新）。超预算照实报，不砍断言。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **生产操作授权范围**（推荐 A）：
   - A（推荐）只读 DB + 飞书测试群 + 只读配置查看；配置变更与重启逐项单独授权。
   - B 一次性授权配置变更窗口（含回滚演练）；需明确窗口时长与回滚责任。
2. **T5 回滚演练是否在本卡做**（推荐 A）：
   - A（推荐）做，但必须在授权窗口内、先记录现值、演练后恢复并记录；
   - B 只做「关开关后与现网一致」的只读验证，不做实际切换。
3. **实测与推导冲突时是否允许改配置**（推荐 A）：
   - A（推荐）不允许；本卡只给建议值与推导，改配置另开卡并授权。
   - B 允许在窗口内调整并复测；需接受配置漂移风险。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、不可改文件哈希、验证脚本与记录文件哈希。
2. **接口/契约变化**：本卡应为**零**；若非零（例如实测需要新增指标或错误码），必须写明并说明授权情况。
3. **下一卡已存在的冲突或待裁定项**：§13.7.4 五项的闭环结论、实测 P95 与预算建议值、
   error_code 补齐后的失败层 UNKNOWN 占比、以及**是否具备进入 S1（A/B 5%）的条件**
   （放量本身另开卡）。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于基线；ruff 全绿。
4. 交付门禁：ruff → pytest → T1–T6 逐项有结论（含未验证标记）→ 新增 `discuss` 变更记录 →
   `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：**生产只读优先**；写操作/配置变更/重启/放量必须逐项授权并记录现值；
   不得在生产跑测试数据、不得改生产数据；不得用本机或测试结果冒充生产结论；
   报告不得含真实密钥、token、真实群/用户 ID。
9. 行号漂移：按符号名定位，行号只当入口。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
