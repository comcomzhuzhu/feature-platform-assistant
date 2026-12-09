# 任务卡 F 执行记录：预算重设、error_code 终态补齐与灰度门禁

> 任务卡：[20261209-task-card-budget-and-rollout-gates.md](20261209-task-card-budget-and-rollout-gates.md)
> 执行日期：2026-12-09
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §12.4、§12.5
> 口径：样本数字均来自「该窗口 70 条普查 + LLM 预标注经甲方复核」，不是线上误判率或长期趋势；
> A0a 生产分布是 2026-11-25～12-09 的窗口聚合，不是长期趋势。

## 1. 结论

| 项 | 状态 | 结论 |
| --- | --- | --- |
| T1 预算与超时重设 | 完成 | 24/5/12/3；开关关与开、P95 与全超时均 ≤24s；单调关系 12<24<30<60 |
| T2 error_code 落库补齐 | 部分完成 | 终态租约过期/取消补齐 `LEASE_EXPIRED` / `RUN_CANCELLED`；旧窗口实测分解完成（53=成功 26+EXPIRED 10+历史不一致 17；失败层 10/34=29.4%）；补齐后新窗口未复算 |
| T3 灰度门禁与告警线 | 完成 | 落到 `docs/DESIGN.md` §13.7，含阶段、告警线、指标来源、阻塞项、回滚 |
| 放量 | 未做 | 卡 E T3/T4② 与 T2 生产复算未闭环，不得放量 |

未改路由、claims/存在性门禁、`CONTRACT_VERSION`、`AgentEventType`、driver 的澄清映射与 provenance；
未新增依赖；未建迁移；未打 `dist/`。

## 2. T1：预算与超时重设

### 2.1 新值

| 配置 | 旧值 | 新值 | 依据 |
| --- | --- | --- | --- |
| `AGENT_RUN_BUDGET_SECONDS` | 20 | **24** | 开关开启全超时 20s × 1.2 余量 |
| `RAG_RETRIEVAL_TIMEOUT_SECONDS` | 8 | **5** | 降低串行等待，单次超时必须小于整轮预算 |
| `AI_MODEL_TIMEOUT_SECONDS` | 15 | **12** | 同上；为理解层与 RAG 留出预算 |
| `AGENT_UNDERSTAND_TIMEOUT_SECONDS` | 3 | **3** | 保持不变；实测 P95 1.029s |

同步：`ai_service/settings.py`、`feature_assistant/common/settings.py`、`.env.example`、
`.env.production.example`、`deploy/.env.full.example`、`docs/AI_SERVICE.md` 配置表。
`deploy/.env.full.example` 原为 60/45/20，违反「整轮预算 < Session HTTP 30s」的单调关系，已一并改为 24/12/5。

### 2.2 推导（开关关闭与开启两种情形）

| 情形 | 计算 | 结果 |
| --- | --- | --- |
| 开关关闭（RAG + 回答模型） | 5 + 12 | 17s ≤ 24s |
| 开关开启、理解层 P95（实测 1.029s） | 1.029 + 5 + 12 | 18.029s ≤ 24s |
| 开关开启、三者全超时 | 3 + 5 + 12 | 20s ≤ 24s |
| 20% 余量 | 20 × 1.2 | 24s |

单调关系：`max(5, 12, 3)=12s < 24s < Session HTTP 30s < 有效租约 60s`。
Session `effective_run_lease_seconds = max(RUN_LEASE_SECONDS 60, int(24)+30=54) = 60`。

限制：RAG 与回答模型没有实测 P95，推导用其**超时上限**作为保守边界；只有理解层 P95=1029ms
是实测值。`agent_max_model_calls=2`/`agent_max_tool_calls=4` 未按倍数叠加：整轮预算按墙钟
deadline 收敛，超时后 driver 转 DEGRADED；该口径与卡 C 的「三者同时打满」一致。

新增 `tests/test_runtime_budget_settings.py`（4 条）锁定默认值与单调关系，改配置破坏关系即失败。

## 3. T2：error_code 落库补齐

### 3.1 UNKNOWN 来源定位

`runs` 没有 error_code 列；A0a 读取 `runs.diagnostics->>'error_code'`，缺失记 `UNKNOWN`。
任务卡 A 窗口 `77 run`：

任务卡 A 窗口 `77 run`，甲方补充的 run.status 聚合：

| status | outcome_type | error_code | count |
| --- | --- | --- | --- |
| EXPIRED | NULL | UNKNOWN | 10 |
| SUCCEEDED | ANSWER | UNKNOWN | 26 |
| SUCCEEDED | DEGRADED | 具体码 | 24 |
| SUCCEEDED | NULL | UNKNOWN | 17 |

- 26 条 ANSWER 是成功结果，按设计没有 error_code，**不计入失败层**；
- 24 条 DEGRADED 全部已有具体码（VERSION_TEXT_MISMATCH 12 / MODEL_INVALID_OUTPUT 5 /
  NO_STRUCTURED_DRAFT 3 / FEATURE_CATALOG_REQUIRED 2 / RAG_TIMEOUT 1 / RAG_UPSTREAM_UNAVAILABLE 1）；
- 10 条 EXPIRED 是失败层无码；旧数据不会因本次代码修复追溯补码，修复覆盖新的终态过期；
- 17 条 SUCCEEDED + outcome_type=NULL 是**历史数据不一致**：当前 `_settle_outcome` 必然写
  outcome_type，现网代码不会产生该组合；它不计入失败层，单列数据质量桶，backfill 未授权。

结论：原始 UNKNOWN `53/77=68.8%` 不是失败率；失败层（EXPIRED+DEGRADED）UNKNOWN 为
`10/34=29.4%`；另有 `17/77=22.1%` 的 SUCCEEDED/NULL 历史不一致需单独处理。

### 3.2 补齐路径

`feature_assistant/services/run_service.py`（仅 error_code 写入路径）：

- `expire_stale_runs`：
  - 租约过期且 turn 已终态 → `diagnostics.error_code=LEASE_EXPIRED` + `cancel_reason=TURN_TERMINAL`，
    run 置 CANCELLED；
  - 重试耗尽 → `diagnostics.error_code=LEASE_EXPIRED`，turn 置 FAILED；
  - **重试中**的 attempt 保持既有公开行为（`last_error="lease expired"`），不写 error_code，
    避免改变既有 `test_run_attempts` 的公开断言。
- `_cancel_active_run`：`diagnostics.error_code=RUN_CANCELLED` + `cancel_reason=<reason_code>`。

复用既有 `LEASE_EXPIRED` / `RUN_CANCELLED` 字符串，**没有新增错误码**，因此未改枚举/契约；
`CONTRACT_VERSION` 未变。成功路径（ANSWER/CLARIFY/DECLINE/HANDOFF）未改。

新增 `tests/test_run_error_code_settlement.py`（2 条）：终态租约过期写码且保留既有 diagnostics；
turn 终态取消写 `RUN_CANCELLED` 与 `cancel_reason`。

### 3.3 补齐前后对比

| 口径 | 补齐前 | 补齐后 |
| --- | --- | --- |
| A0a 原始 UNKNOWN | 53/77 = 68.8% | 旧 run 不追溯；用部署后新窗口复算 |
| 失败层 UNKNOWN（EXPIRED+DEGRADED） | 10/34 = 29.4% | 新终态过期写码；旧 10 条不变 |
| SUCCEEDED + NULL outcome（历史不一致） | 17/77 = 22.1% | 独立数据质量桶；backfill 未授权 |
| ANSWER 成功（无码） | 26/77 = 33.8% | 不计入失败层 |
| DEGRADED | 24 条全部有码 | 不变 |
| 终态租约过期 | 无码 | `LEASE_EXPIRED`（代码+单测） |
| finish 时 turn 终态取消（本窗口无 CANCELLED 行） | 无码 | `RUN_CANCELLED` + `cancel_reason`（代码+单测） |
| 重试中的过期 attempt | 无码 | 保持不变（非终态失败） |
| `conversation_service` 批量取消 QUEUED run（本窗口无 CANCELLED 行） | 无码 | 未覆盖（黑名单，残余来源） |

已由甲方提供同一窗口的 run.status 聚合（上表）；旧 77 条不会因代码修复而改变。
补齐后的精确占比需在部署后用**新窗口**重跑同一 SQL：
`SELECT status, COALESCE(outcome_type,'NULL'), COALESCE(diagnostics->>'error_code','UNKNOWN'), count(*)`
`FROM runs WHERE created_at >= ... AND < ... GROUP BY 1,2,3`。

**部署后新窗口实测（2026-12-09，本机经 nginx 8080 跑 3 条金标评测两轮，共 6 run）**：

| status | outcome | code | count |
| --- | --- | --- | --- |
| SUCCEEDED | ANSWER | UNKNOWN | 3 |
| SUCCEEDED | DEGRADED | RAG_TIMEOUT | 1 |
| SUCCEEDED | DEGRADED | VERSION_TEXT_MISMATCH | 2 |

- 失败层 UNKNOWN = **0/3 = 0%**（3 条 DEGRADED 全部有码）；
- 原始 UNKNOWN = 3/6 = 50%，全部是成功 ANSWER，不是失败；
- 本窗口无 EXPIRED/CANCELLED，`LEASE_EXPIRED` 生产路径未被样本覆盖，仍以单测为准；
- 6 条只是冒烟样本，不得当作长期比率或线上趋势。

## 4. T3：灰度门禁与告警线

已写入 `docs/DESIGN.md` §13.7：

- 阶段：S0 shadow ≥4h 且偏差 ≤2% → S1 A/B 5%（≥200 turn 或 24h）→ S2 100%；pass³ 用离线 replay；
- 告警线：存在性违规 0、DEGRADED 率、追问率、澄清率、理解层 P95、成本；
- 指标来源：
  - 存在性违规：`answer_claims kind='existence'` + `claim_citations`/`citations.evidence_kind`；
    辅以 `run_events VALIDATION_FINISHED result=FAIL`；
  - DEGRADED/澄清：`runs.outcome_type`（A0a 聚合）；
  - 追问率：A0a `follow_up.rate`（30 分钟窗口）；
  - 理解层 P95：当前 `/metrics` 只有 count/sum，无分位数 → **未验证**，需日志或 histogram；
  - 成本：`model_tokens` / `understanding_routing_*_tokens`；按 run 成本需日志聚合 → **未验证**；
- 阻塞项（缺一不得放量）：卡 E T3 端到端与 HANDOFF 投递/outbox 恢复/人工接手；
  卡 E T4②「目录/RAG 均不可用」信号；本卡 T2 生产复算；预算部署验证；回滚演练；
- 回滚：`AGENT_UNDERSTAND_ROUTING_ENABLED=false`，无迁移、无数据副作用；
- 口径警告：混合路由 task 对 deny 行按 `unsupported` 计，不得与纯规则报告混用；
  70 条混合路由来自 shadow 报告回放，不是实时基线。

## 5. 接口/契约变化

- 配置默认值：`AGENT_RUN_BUDGET_SECONDS 24`、`RAG_RETRIEVAL_TIMEOUT_SECONDS 5`、
  `AI_MODEL_TIMEOUT_SECONDS 12`；Session 侧预算同步 24；HTTP 30 与租约 60 未变。
- `Run.diagnostics` 在终态租约过期/取消时新增 `error_code` 与 `cancel_reason`；公开
  `last_error` 对终态路径会优先展示稳定码（`_public_error_text` 既有逻辑），重试中路径不变。
- 未改 `CONTRACT_VERSION`、`AgentEventType`、路由、claims/存在性门禁、driver。

## 6. 未验证

1. 旧窗口分解已完成（EXPIRED 10 + ANSWER 26 + DEGRADED 24 全有码 + SUCCEEDED/NULL 17，
   失败层 `10/34=29.4%`）；部署后新窗口 6 run 实测失败层 UNKNOWN `0/3=0%`，但样本小且
   无 EXPIRED/CANCELLED，`LEASE_EXPIRED` 生产路径未观察，仍以单测为准；17 条历史不一致待 backfill 裁定。
2. 理解层 P95 与按 run 成本：`/metrics` 无分位数/无分 run 成本。
3. 卡 E T3 端到端与 HANDOFF 真实投递、outbox 恢复、人工接手。
4. 卡 E T4②「目录/RAG 均不可用」handoff 信号。
5. 新预算在部署环境的真实 RAG/模型 P95（推导用超时上限，非实测）。
6. `conversation_service` 批量取消 QUEUED run 的残余 UNKNOWN（黑名单未改）。

## 7. 哈希与命令

不可改文件复核（sha256 前 12 位，与卡内一致）：

| 文件 | 哈希 |
| --- | --- |
| `ai_service/contracts/claims.py` | `c1095b78fe93` |
| `ai_service/runtime/workflows.py` | `2f01d49aad60` |
| `ai_service/runtime/policy.py` | `be3387866344` |
| `ai_service/runtime/intent.py` | `acae7034ad30` |
| `datasets/intent/intent_cases.jsonl` | `887196a79466` |

本卡产物：

| 文件 | 哈希 |
| --- | --- |
| `ai_service/settings.py` | `28f47da0cc32` |
| `feature_assistant/common/settings.py` | `7b295a40de55` |
| `feature_assistant/services/run_service.py` | `e08008ee934e` |
| `docs/AI_SERVICE.md` | `2b9ee05d5c4d` |
| `docs/DESIGN.md` | `79b7d3c8b91d` |
| `tests/test_runtime_budget_settings.py` | `ea1fb74a9f22` |
| `tests/test_run_error_code_settlement.py` | `9557a2a85bd7` |

收口门禁：`ruff` All checks passed；`pytest -q` **874 passed**（开卡基线 868；新增 6 条）。

## 8. 交接

1. **新基线**：874 passed、ruff 全绿；预算 24/5/12/3，Session 预算 24、HTTP 30、租约 60；
   `CONTRACT_VERSION`、`AgentEventType`、路由、claims 未变。
2. **error_code**：旧窗口 UNKNOWN 53 = ANSWER 26 + EXPIRED 10 + SUCCEEDED/NULL 17；24 条 DEGRADED
   全有码，失败层 10/34=29.4%。部署后新窗口 6 run：3 ANSWER（成功无码）+ 3 DEGRADED
   （RAG_TIMEOUT 1 / VERSION_TEXT_MISMATCH 2），失败层 UNKNOWN 0/3=0%。旧 10 条 EXPIRED 不追溯；
   新终态过期由单测覆盖；17 条历史不一致待 backfill。
3. **灰度**：DESIGN §13.7 已列全部门禁与阻塞项；卡 E T3/T4②、T2 生产复算、预算部署验证与
   回滚演练未闭环，**本卡不放量**。
