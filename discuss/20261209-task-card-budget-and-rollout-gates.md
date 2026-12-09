# 任务卡 F：预算重设、灰度门禁与 error_code 落库（2026-12-09）

> 用途：交给另一个开发会话直接执行。**本卡不做路由改动**，只做三件事：
> 按实测重设预算与超时、补齐 `error_code` 落库（灰度监控前提）、把上线门禁与告警线落成可执行的文档与检查。
> **硬前置：任务卡 E 已收口**（理解层接线与开关已就绪）。依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §12.4、§12.5。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是卡 A–E 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261209-task-card-budget-and-rollout-gates.md（任务卡 F）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，用例数不低于当前基线（868）

只读本卡 + 白名单文件 + 卡内点名的规格切片 + AGENTS.md；不通读仓库、不读其他卡。

硬前置：任务卡 E 已收口（AGENT_UNDERSTAND_ROUTING_ENABLED 存在且默认 false）。
卡 E 的 T3（端到端隔离与 HANDOFF 真实投递/人工接手）与 T4②（目录/RAG 均不可用信号）**仍未闭环**，
它们是灰度阻塞项：本卡不放量，只把阻塞项写进门禁文档。
本卡不改路由、不改 claims/存在性门禁、不改 CONTRACT_VERSION、
不改 driver 的澄清映射与 provenance 记录。
提交时只 git add 白名单文件，禁止 git add . / -A。
```

## 1. 开卡三步与停手条件

开卡三步（必须真实执行并把输出写进回报）：

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于当前基线）。

停手条件：

- 任务卡 E 未收口；
- 基线门禁不绿，或需要修改白名单以外的文件；
- 新预算值无法给出**可核对的推导**（必须写明各超时与 P95 的关系）；
- error_code 落库会改动 Session 结算语义或需要迁移而未获授权；
- 门禁指标无法从现有事件/指标中取得（则只能写未验证，不得编造）。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

**卡 E 交接事实（2026-12-09，必须按此施工）**

- 理解层**已接线**：`ai_service/settings.py` 的 `agent_understand_routing_enabled`（默认 false），
  `.env.example` 有 `AGENT_UNDERSTAND_ROUTING_ENABLED=false`；回滚只需关开关。
  `CONTRACT_VERSION`、`AgentEventType`、`policy.py`、`claims.py`、`workflows.py` 均未变
  （`intent.py` 因卡 C 变更，当前 sha256 前 12 位 `acae7034ad30`）。
- 路由 provenance ∈ `rule_fastpath / llm / rule_fallback`；fallback 原因、耗时、token 写入日志、
  路由指标与 `EXECUTION_FINISHED` payload；**开关关闭时不新增字段**。
- 策略层 `deny` 在 LLM 路径产出固定 `DECLINE`；LLM 失败一律回退规则，无未捕获异常。
- **口径警告**：混合路由的 task 指标对 `deny` 行按 `unsupported` 计，
  **不得与纯规则报告混用**；70 条混合路由结果基于**已提交 shadow 报告回放**，
  不是实时 LLM 重跑，**不得当作实时基线**。
- `policy.py` 的缺主体澄清问题不在 claims 固定集合内，driver 已确定性映射到
  `claims.py` 的 `_SERVICE_CLARIFICATIONS`（`请提供具体特征名。`）或存在性专用固定问题，
  **绝不透传模型文本**——本卡不得改这条映射。
- **T4② 未接线**：`driver.py` 未向 `PolicyEngine.decide` 传入 `catalog_available` /
  `retrieval_available`（grep 为空）；原因是线性状态机下目录硬失败即 DEGRADED、
  RAG 硬失败时目录已成功，"两者均不可用"在当前编排下不会同时成立。
- **T3 未验证**：真实飞书/Web 入口的逐字段一致、HANDOFF 投递、outbox 恢复与人工接手均未测（缺部署环境）。

**预算与 error_code 现状**

- 预算现状（`ai_service/settings.py`）：`agent_run_budget_seconds=20.0`、`agent_max_model_calls=2`、
  `agent_max_tool_calls=4`、`agent_max_repairs=1`、`rag_retrieval_timeout_seconds=8.0`、
  `ai_model_timeout_seconds=15.0`、`agent_understand_timeout_seconds=3.0`。
- 实测（任务卡 C）：shadow P95 1029ms；**P95 叠加 1.029 + 8 + 15 = 24.029s > 20s**；
  三者同时打满 3 + 8 + 15 = **26s > 20s**；若 RAG 逼近 8s，回答模型只剩约 10.97s。
- Session 侧：有效租约 = `max(RUN_LEASE_SECONDS, AGENT_RUN_BUDGET_SECONDS + 30)`；
  Session → AI-Service HTTP 超时默认 30s。
- error_code 现状（任务卡 A 生产分布）：`runs.error_code` **UNKNOWN 53/77 = 68.8%**，
  可见码为 `VERSION_TEXT_MISMATCH 12 / MODEL_INVALID_OUTPUT 5 / NO_STRUCTURED_DRAFT 3 /
  FEATURE_CATALOG_REQUIRED 2 / RAG_TIMEOUT 1 / RAG_UPSTREAM_UNAVAILABLE 1`。
- 门禁参考（业界）：shadow ≥4 小时且与现网偏差 ≤2% → A/B 5% → 100%；判据用 **pass^k**
  （当前 LLM task 单次 0.829 ⇒ pass³≈0.57）；告警线 hallucination >5%、成本 >2x 基线、P50 >5s。

## 3. 任务

### T1 预算与超时重设

- 给出新值与**推导过程**（每个超时与实测 P95 的关系、与 Session 租约和 HTTP 超时的关系），
  至少覆盖 `AGENT_RUN_BUDGET_SECONDS`、`RAG_RETRIEVAL_TIMEOUT_SECONDS`、`AI_MODEL_TIMEOUT_SECONDS`、
  `AGENT_UNDERSTAND_TIMEOUT_SECONDS`，以及 Session 侧租约与 HTTP 超时是否需要同步调整。
- **推导必须覆盖两种情形**：开关**关闭**（当前生产路径）与开关**开启**（理解层已接线，
  额外叠加理解层 P95，实测约 1.0s / shadow P95 1029ms）。只按关闭情形推导视为未完成。
- 约束：`单次模型/工具超时 < 整轮 deadline < Session HTTP 超时 < run 租约`。
- 同步 `ai_service/settings.py`、`feature_assistant/common/settings.py`（如需）、
  `.env.example`、`.env.production.example`、`deploy/.env.full.example`、`docs/AI_SERVICE.md`、`docs/DESIGN.md`（如涉及）。
- 验收断言：
  1. 新预算下「P95 叠加」与「全超时」两种情形、在开关开与关两种状态下均**不超**整轮预算；
  2. 租约与 HTTP 超时满足上述单调关系；
  3. 新增测试锁定默认值与单调关系（改配置不得破坏关系）。

### T2 error_code 落库补齐

- 目标：把当前 68.8% 的 UNKNOWN 显著降低，使失败层归因与灰度监控可用。
- 必须先定位 UNKNOWN 的来源（哪类 run/哪条路径没有写 `diagnostics.error_code`），再补齐；
  **不得**用「统一填 OTHER/UNKNOWN」掩盖问题。
- 涉及 `feature_assistant/**` 时，按 §6 裁定项 1 取得授权；不得改结算语义、不得绕过 `finish_attempt`。
- 验收断言：
  1. 给出补齐前后的 UNKNOWN 占比对比（用同一批数据复算）；
  2. 新增错误码必须进枚举与契约，且不破坏既有 `error_code` 语义；
  3. 补齐不得改变成功路径的行为（回归测试）。

### T3 灰度门禁与告警线

- 把门禁落成**可执行**的检查或文档：shadow ≥4h 且偏差 ≤2% → A/B 5% → 100%；
  判据用 pass^k；告警线至少含：存在性违规必须为 0、DEGRADED 率、追问率、澄清率、
  理解层 P95、成本；回滚开关与回滚条件。
- **必须把下列阻塞项写进门禁文档**（缺一即不得放量）：
  卡 E 的 T3 端到端逐字段一致、HANDOFF 真实投递 / outbox 恢复 / 人工接手；
  卡 E 的 T4②「目录/RAG 均不可用」信号未接线。
- 指标口径必须写明：混合路由 task 指标对 `deny` 行按 `unsupported` 计，
  **不得与纯规则报告混用**；70 条混合路由结果来自 shadow 报告回放，**不得当作实时基线**。
- 每个指标必须写明**数据来源**（哪个事件/指标/接口）；取不到的写未验证，**不得编造**。
- 验收断言：门禁文档或脚本可被另一个会话按步骤执行；指标来源可核对；阻塞项清单完整。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `ai_service/settings.py`、`feature_assistant/common/settings.py`、`feature_assistant/services/run_service.py`（error_code 写入路径）、`docs/AI_SERVICE.md`、三个 env 模板、`tests/` |
| 失败码 | 新增错误码必须进枚举；不得复用既有码改变语义；不得把缺失统一填成 UNKNOWN/OTHER |
| 验收断言 | 见 T1–T3 编号断言；全部可判定 |
| 预期哈希 | **不变**：`ai_service/contracts/claims.py` `c1095b78fe93`、`ai_service/runtime/workflows.py` `2f01d49aad60`、`ai_service/runtime/policy.py` `be3387866344`、`ai_service/runtime/intent.py` `acae7034ad30`、`datasets/intent/intent_cases.jsonl` `887196a79466`。**允许变**：settings、run_service 的 error_code 写入路径、env 模板、docs、新增测试——改后实测写入回报 |
| 不做清单 | 不改路由、不改 claims/存在性门禁、不改 `CONTRACT_VERSION`、不新增 `AgentEventType`；**不改 driver 的澄清映射与 provenance 记录**；**不得把 shadow 回放报告当作实时基线**；不新增依赖、不引入 Agent 框架；不建迁移（除非裁定授权）；不打 `dist/`；不得用「统一 UNKNOWN」掩盖缺失；**本卡不放量** |
| 规格切片 | `docs/agent-runtime-selection.md` §12.4、§12.5；`ai_service/settings.py`；`feature_assistant/common/settings.py`；`feature_assistant/services/run_service.py` 的 `_settle_failure` / `diagnostics.error_code` 写入；`ai_service/runtime/policy.py` 的 `PolicyEngine.decide`（只读参考，不得改）；`ai_service/contracts/claims.py` 的 `_SERVICE_CLARIFICATIONS` 与 `ai_service/runtime/driver.py` 的 `_CLARIFY_MISSING_SUBJECT_*`（只读参考）；`discuss/20261209-intent-lookup-fix-and-shadow-followup.md` §5（预算核算）；`discuss/20261208-task-card-evidence-and-s8-verdict.md` §9（error_code 分布） |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；配置变更可回滚，error_code 落库若涉及 schema 需先裁定 |

## 5. 白名单 / 黑名单 / 预算

白名单：`ai_service/settings.py`、`feature_assistant/common/settings.py`、
`feature_assistant/services/run_service.py`（**仅** error_code 写入路径）、
`feature_assistant/models/enums.py`（新增错误码枚举，如需）、`.env.example`、`.env.production.example`、
`deploy/.env.full.example`、`docs/AI_SERVICE.md`、`docs/DESIGN.md`（如涉及预算/观测口径）、
`tests/` 新增测试、`discuss/20261209-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/contracts/claims.py`、`ai_service/runtime/workflows.py`、`ai_service/runtime/intent.py`、
`ai_service/runtime/driver.py`（本卡不改路由与编排）、`ai_service/contracts/agent.py` 的既有字段与
`CONTRACT_VERSION`、`migrations/**`、`docker*`、`deploy/**`（除 `.env.full.example`）、`dist/**`、
`requirements*.txt`、`pyproject.toml`、`datasets/intent/intent_cases.jsonl` 与其报告。

预算：约 300 行（配置 + error_code 写入 + 测试 + 门禁文档）。超预算照实报，不砍断言、不把功能挪到卡外。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **error_code 落库是否授权改 `feature_assistant/**`**（推荐 A）：
   - A（推荐）授权，仅限 error_code 写入路径与枚举；理由：不补齐则灰度期无法判断失败层。
   - B 不授权，只在 AI-Service 侧补；可能无法覆盖 Session 侧失败路径。
2. **新预算数值**（推荐 A）：
   - A（推荐）按「P95 叠加 + 20% 余量」设定，并把 RAG 与回答模型超时同步下调；理由：避免靠拉长总预算掩盖串行等待。
   - B 直接把总预算提到 30s；需同步 Session 租约与 HTTP 超时，代价更大。
3. **门禁是脚本还是文档**（推荐 A）：
   - A（推荐）先落文档 + 现有指标核对表，脚本化留到有部署环境；理由：当前缺真实环境。
   - B 本卡即写脚本；缺数据源时无法验证。
4. **预算推导是否要求「开关开启」实测**（推荐 A）：
   - A（推荐）要求：开关开启后理解层 P95 约 1.0s 必须计入推导；无环境时按 shadow 实测值推导并记未验证。
   - B 只按开关关闭情形推导；会低估接线后的真实成本。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、不可改文件哈希、新增/修改文件哈希。
2. **接口/契约变化**：新预算默认值、新增错误码枚举、error_code 写入路径变化、是否触碰 `CONTRACT_VERSION`（应为否）。
3. **下一卡已存在的冲突或待裁定项**：UNKNOWN 占比补齐前后对比、门禁指标的数据来源是否齐备、
   **卡 E 的 T3 与 T4② 是否已闭环**（未闭环则放量条件不成立）、预算推导是否覆盖开关开启情形、
   以及**放量本身不在本卡范围**。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于基线；ruff 全绿。
4. 交付门禁：ruff → pytest → 新增测试全绿 → 预算单调关系断言通过 → error_code 前后对比给出 →
   新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；可变文件与新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不改路由、不动 claims/存在性门禁、不改 `CONTRACT_VERSION`、不新增依赖、不打 `dist/`；
   不得用「统一 UNKNOWN/OTHER」掩盖缺失；不得编造未验证的数字。
9. 行号漂移：按符号名定位，行号只当入口。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
