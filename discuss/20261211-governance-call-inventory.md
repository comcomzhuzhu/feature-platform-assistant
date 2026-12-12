# G0：外部调用矩阵与候选定档（2026-12-12）

> 刀卡：`discuss/20261211-task-card-g0-call-inventory.md`
> 总案：`discuss/20261211-governance-complexity-consistency-plan.md`
> 性质：**只读审计**。未修改 `ai_service/`、`feature_assistant/`、`tests/`、`datasets/`，未删除任何文件、符号或配置，未执行 G1/G2/G3，未 commit。
> 审计基线：开卡 HEAD `21367dae6ff9ffb289602419c1604d3295b327ff`；审计期间 HEAD 漂移见 §1.2。

## 1. 基线与工作区

### 1.1 开卡真实结果

开卡 `git status --porcelain`：

```text
 M ai_service/execution/engine.py
 M ai_service/runtime/agent_runtime.py
 M datasets/expected/last_eval_suite.json
 M docs/AI_SERVICE.md
 M docs/CODE_GUIDE.md
 M docs/DESIGN.md
 M feature_assistant/services/run_event_service.py
 M tests/test_runtime_acceptance.py
?? datasets/expected/last_eval_failed.json
?? discuss/20261211-candidate-lookup-observability-and-dead-rules.md
?? discuss/20261211-governance-complexity-consistency-plan.md
?? discuss/20261211-next-iteration-quality-observability-plan.md
?? discuss/20261211-task-card-g0-call-inventory.md
?? discuss/20261211-task-card-g1-dead-code-config.md
?? discuss/20261211-task-card-g2-call-observability.md
?? discuss/20261211-task-card-g3-doc-closure.md
?? review/20261211-qoder-dewu-vs-sz260716-comparison.md
```

`git rev-parse HEAD`：

```text
21367dae6ff9ffb289602419c1604d3295b327ff
```

检查命令与结果：

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
# All checks passed!

.\.venv\Scripts\python.exe -m pytest -q
# 623 passed, 2 warnings in 33.36s
```

警告仅为 `lark_oapi` 内部 `datetime.utcfromtimestamp()` 与 `asyncio.get_event_loop()` 的 DeprecationWarning，与本卡无关。**基线已确认，不是环境阻塞。**

### 1.2 审计期间 HEAD 漂移

审计期间，另一会话提交：

| commit | 内容 | 对本报告的影响 |
| --- | --- | --- |
| `fdd611c` | 澄清候选事件/指标、删除 `run_event_service` 三条不可达旧事件校验、runtime 测试 | 开卡时的 engine/runtime/run_event_service 未提交改动已入库；报告按提交后的现行代码复核 |
| `13551d0` | 治理总案、G0–G3 刀卡、对比评审、CODE_GUIDE 登记 | 只新增文档与索引，无运行时代码 |

审计结束时 `git status --porcelain` 只剩：

```text
 M datasets/expected/last_eval_suite.json
?? datasets/expected/last_eval_failed.json
```

本卡没有回滚或覆盖上述评测报告，也没有修改 `datasets/expected/**`。G1 开工时必须重新记录 HEAD 与基线，不能直接沿用本报告的“工作区差异”快照。

### 1.3 核查方法与边界

- 按刀卡点名的模块阅读；引用搜索覆盖 `ai_service/`、`feature_assistant/`、`tests/`、`datasets/scripts/`、`deploy/`、根目录 env 示例、Docker/compose 与必要的 `docs/`。
- 对候选同时查符号名、文件名、配置环境变量名；不以单次 grep 定罪。
- `.env`、`.env.production` 等真实配置未读取、未复制密钥/token；本报告不记录任何真实 ID。
- 未做动态导入、外部部署机或真实 HTTP 调用验证；此类项标 C/未确认。

---

## 2. 外部调用矩阵

### 2.1 数量与覆盖

本报告把“一次逻辑外部调用/本地外部数据读取”列为一行，共 **10 行**：

1. `LLM-UNDERSTAND`
2. `LLM-GENERATE`（含 repair 子调用）
3. `CATALOG-RESOLVE`
4. `RAG-PLANNED`
5. `RAG-CLARIFY-CANDIDATES`
6. `SOP-LOCAL-READ`
7. `LEASE-CHECK`
8. `EVENT-REPORT`
9. `SESSION-EXECUTE`（Session → AI-Service）
10. `DIAGNOSTICS-READ`（Session 内部只读 DB 聚合，非外部网络；为闭环 usage 单列）

其中前 9 行是刀卡要求的调用面，第 10 行是 usage 数据流的终点，不计入“外部 HTTP 调用数”。**刀卡要求的 9 类调用全部覆盖；每行均有入口、触发、时限、事件、指标、usage、失败语义、测试和处置。**

### 2.2 矩阵

| ID / 入口 | 触发分支；计划内外 | 超时与 deadline | 开始 / 结束事件 | 指标 | usage | 失败语义 | 现有测试 | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **LLM-UNDERSTAND**；`ai_service/understanding/service.py::UnderstandingService.understand` | 每次 runtime 开始、租约预检后；固定阶段，计划外（先于 plan） | `AGENT_UNDERSTAND_TIMEOUT_SECONDS` 默认 3，生产曾显式 8；`AGENT_UNDERSTAND_MAX_TOKENS=512`；**未按 `request.deadline_at` 缩减** | 无开始事件；`UNDERSTANDING_FINISHED`（status/error/task/aspects/mentions/clarify_reason/needs_clarification/latency） | `agent_understanding{result,error_code}`；JSON/schema 失败另计 `agent_schema_failures{stage="understanding"}`；runtime `agent_stage_seconds{stage="understanding"}` | 解析 `prompt_tokens/completion_tokens` 到 `UnderstandingResult`；**事件不带 model/token**；成功日志有 token；不进 response/run 列 | 超时/传输/5xx 最多 2 次；4xx/JSON/schema/禁止项不重试；最终 `DEGRADED(UNDERSTANDING_UNAVAILABLE)` | `tests/test_understanding_service.py` 成功/超时/5xx/4xx/JSON/schema/禁止项/历史；`test_agent_runtime_target.py` 理解失败降级 | **G2 必补** model/input/output；deadline 约束属 **FOLLOW-UP** |
| **LLM-GENERATE**；`ai_service/execution/generation.py::ClaimGenerator.generate` | 仅 `CONSULTATION` 且执行 OK、有可用证据；EXISTENCE/SOP/CLARIFY/DECLINE/HANDOFF/SMALLTALK/无证据跳过；固定阶段，计划外（由 plan 决定是否需要） | `AGENT_GENERATION_TIMEOUT_SECONDS=12`；`AGENT_GENERATION_MAX_TOKENS=2048`；**未按 deadline 缩减** | 无开始事件；`MODEL_CALL_FINISHED`（status/attempts/repairs/error/claims；失败时 error_detail/preview/finish_reason） | runtime `agent_generation{result}`、`agent_stage_seconds{stage="generation"}`；JSON/schema 失败 `agent_schema_failures{stage="generation"}` | 每次 HTTP 响应解析 usage；结果保存**最后一次成功/失败调用值**（详见 §3）；**事件不带 model/token**；成功/失败日志有 token；不进 response/run 列 | 超时/HTTP 错误不 repair；JSON/schema/禁止项/unknown evidence 最多 repair 1 次；最终 `MODEL_UNAVAILABLE` 或 `MODEL_INVALID_OUTPUT`，由 verifier/render 降级 | `tests/test_generation_target.py` 成功、围栏/截断、repair、schema、禁止项、usage、JSON mode；`test_agent_runtime_target.py` 事件与降级 | **G2 必补** model/token，并明确 `last_call` 或改阶段累计；deadline 属 **FOLLOW-UP** |
| **CATALOG-RESOLVE**；`ai_service/tools/catalog.py::CatalogTool.resolve` | EXISTENCE 必走；CONSULTATION 有 `feature_ref` 时前置探测；计划内 step。未装配时返回 NOT_CONFIGURED，CONSULTATION 不阻断 RAG | `CATALOG_TIMEOUT_SECONDS=3`、connect=1；`CATALOG_MAX_RESPONSE_BYTES=1MiB`；按 `deadline_at` 缩减，预留 0.25s | 计划内：聚合 `TOOL_STARTED/TOOL_FINISHED`；无独立每工具开始事件 | `agent_tool_calls{tool="catalog",status}`；`agent_stage_seconds{stage="execution"}` | 不适用 | scope 拒绝、超时、连接/HTTP、响应过大、缺 snapshot、覆盖不足分别归一；EXISTENCE 短路/降级；CONSULTATION 目录失败只影响【目录核验】段 | `tests/test_tools_target.py`、`test_execution_target.py`、`test_catalog_mock_backend.py`、`test_runtime_acceptance.py` | **一致**；每工具独立耗时/诊断不在 G2 强制重构 |
| **RAG-PLANNED**；`ai_service/tools/rag.py::RagTool.retrieve` | CONSULTATION 有非 SOP 来源时；SOP 模板改走本地数据；计划内 step | `RAG_RETRIEVAL_TIMEOUT_SECONDS=5`、connect=3（部署示例有 5）；`RAG_MAX_RESPONSE_BYTES=2,000,000`；按 deadline 缩减 | 与 catalog 共用一对聚合 `TOOL_STARTED/TOOL_FINISHED`；`tool_calls=len(tool_results)`，`evidence/coverage/error_code` 为最终聚合 | 每工具结果 `agent_tool_calls{tool="rag",status}`；execution stage | 不适用 | 空 query/source、scope 拒绝、超时/连接/HTTP/响应过大/非法响应；非 OK 中断后续；DEGRADED 或无证据 | `test_tools_target.py` 18 例、`test_execution_target.py`、`test_runtime_regressions.py`、`test_cross_service_protocol.py` 共享 client | **一致**；聚合事件不区分同批每个工具的错误，属 **ACCEPTED**（见 G2 明确不补） |
| **RAG-CLARIFY-CANDIDATES**；`ExecutionEngine.lookup_candidates` → `RagTool.retrieve` | 仅 CLARIFY 且问题为 MULTIPLE_NAMES / AMBIGUOUS_REFERENCE / **MISSING_SUBJECT**；计划外追加；RAG 未配置、scope 空、query 空时不发起 | 同 RAG-PLANNED；`top_k≤5`；按 deadline；发生在计划步骤前，无独立预算扣减 | 独立 `TOOL_STARTED`（steps=0、purpose=clarify_candidates）与 `TOOL_FINISHED`（同 purpose、coverage/evidence/error） | `agent_tool_calls{tool="rag",status}`；execution stage | 不适用 | 失败不阻断 CLARIFY；verifier 无候选时 renderer 回退固定问句 | `test_runtime_acceptance.py` 候选事件/指标；`test_agent_runtime_target.py` 缺主体候选；`test_clarify` 相关渲染 | **一致**；`RuntimeBudget` 未实际计数见 C-03，预算硬限制属 **FOLLOW-UP** |
| **SOP-LOCAL-READ**；`execution/sop_source.py::LocalSopSource.resolve/get_by_query` + `load_sop_records` | SOP 模板且 query 能映射 scenario；执行层识别 `plan.template=SOP`，不调用 RagTool；本地 JSONL，非网络 | 无网络超时/deadline 检查；首次使用懒加载；文件缺失/OSError/坏行/缺字段返回空或跳过 | 复用计划内 `TOOL_STARTED/TOOL_FINISHED`，结果 `tool="rag"`、`diagnostics.source=local_sop`；无独立文件读取事件 | `agent_tool_calls{tool="rag",status}`（把本地 SOP 记为 rag）；`agent_sop_inconsistent`（结构字段与 snippet 不一致） | 不适用 | 文件缺失/不可读/坏行 → 无记录；未映射/非 ACTIVE/unverified/restricted → EMPTY；SOP_NOT_FOUND 固定降级 | `tests/test_sop_handbook.py`、`test_sop_structured_evidence.py`、`test_hard_constraints_and_contract.py` | **需 G3/部署确认**：Dockerfile 未 `COPY datasets`，compose 未见挂载；源码仓库测试正常，镜像内文件存在性**未确认**，不得直接判为可删 |
| **LEASE-CHECK**；`cancellation.py::HttpLeaseChecker.get_lease` | `/v1/agent/execute` 入口预检 + runtime 内 5 个检查点（理解前、候选/工具前、生成前、校验前、结算前）；基础设施调用 | `SESSION_LEASE_TIMEOUT_SECONDS=3`，connect≤1；**不按 request.deadline 缩减**；每次新建/复用 client | 无开始/结束事件；取消时 `RUN_SETTLED state=CANCELLED`；不可用走 DEGRADED `RUN_SETTLED` | runtime 内停止时有 `agent_outcome{outcome_type="CANCELLED"/"DEGRADED"}`；入口预检直接返回 failure，无 outcome 指标；**无 lease 调用次数/耗时/错误指标** | 不适用 | 404 → available=true/inactive；非 200、超时、协议错误 → available=false；停止后续调用；取消事件失败只告警，不掩盖租约结论 | `tests/test_cross_service_protocol.py` active/404/inactive/坏响应/超时/client 不关闭；runtime 检查点测试 | **G2 可选**：不新增事件类型，若补指标须用有界 reason；当前无 lease 专用指标记为可选，不阻塞 G1 |
| **EVENT-REPORT**；`observability/events.py::HttpEventSink.emit/emit_many` + `EventEmitter.emit` | 每个 runtime 阶段事件及终态事件；基础设施调用，计划外 | `SESSION_EVENT_TIMEOUT_SECONDS=10`，connect≤2；最多 3 次尝试、间隔 0.2s；5xx/传输错误重试，4xx 不重试；**不受 request.deadline 约束** | 自身即事件通道；无“事件上报的事件” | **无 event sink 成功/重试/失败指标**；失败最终影响 outcome/HTTP failure | 不适用 | 无 durable ack、ack 数不匹配、被拒绝、重试耗尽 → `EventSinkFailure`，执行终止；取消终态上报失败仅告警 | `test_cross_service_protocol.py` NDJSON/ack/4xx/5xx/部分 ack/超时/序列；`test_internal_agent_api.py`、`test_run_events.py` | **G2 可选/FOLLOW-UP**：补 sink 指标可以，但不得新增 EventType；deadline 与最坏耗时是**行为问题**，另开任务 |
| **SESSION-EXECUTE**；`feature_assistant/services/agent_client.py::HttpAgentServiceClient.execute` | worker 领取并 mark_dispatched 后，每 attempt 一次；Session → AI-Service，计划外 | `AI_SERVICE_REQUEST_TIMEOUT_SECONDS=30`，`AI_SERVICE_CONNECT_TIMEOUT_SECONDS=3`；实际 `min(30, 距 deadline 剩余+5s，至少5s)` | Session 日志 `ai_service_request_start/http_response/error`；不写 run event；AI-Service 侧事件流见上 | Session 侧 HTTP client 指标：**未确认/未发现**；结算有 `runs_succeeded/generate_seconds` | `AgentExecuteResponse` **无 usage/model 字段**；worker 不读 token；finish_attempt 不写 run.model/token | 409 不重发；401/403/422/协议错误不可重试并结算失败；超时/连接/5xx 不重发，等租约新 attempt；其余 4xx rejected | `tests/test_agent_client.py` 9 例；`tests/test_run_attempts.py`、`test_consistency.py`、`test_hardening.py`、fake client | **G2 必补事件 usage 即可，不要求改 response**；若要写 run 列见 §3 与 FOLLOW-UP |
| **DIAGNOSTICS-READ**；`feature_assistant/services/run_diagnostics.py::RunDiagnosticsService` | 内部 `/internal/v1/agent/diagnostics`；只读 DB，不调用模型/RAG | 无外部超时；每 run 最多 1000 events、100 claims；跨 trace 最多 100 runs | 不适用 | 不适用 | 优先 `runs.*`，为空才汇总 `MODEL_CALL_FINISHED.input_tokens/output_tokens`；model 取 `run.model` 或事件最后非空 model | 历史异常 validation payload 跳过，不让诊断 500；不存在 404 | `tests/test_run_diagnostics.py` run 优先/回退/截断/历史 validation | **G2 必补/修正**：新事件字段 + repair_count 口径；不得重复相加 |

### 2.3 明确不在矩阵内

- 飞书 client、消息投递、CSAT/提醒、工单/outbox：按总案 §3.2 不展开，不能据此推断其无外部调用。
- Prometheus 抓取、RAG 服务内部 Milvus/embedding、mock catalog 进程外实现：不属于本仓库这一侧的直接调用，未审计。
- `gateway_probe.py` 是人工探针，不在主链路；只复用 `AI_MODEL_TIMEOUT_SECONDS`，不纳入运行时调用计数。

---

## 3. usage 字段流专项

### 3.1 实际字段流

```text
DeepSeek/OpenAI 兼容响应 usage.prompt_tokens / completion_tokens
├─ UnderstandingService._usage()
│  → UnderstandingResult.prompt_tokens / completion_tokens / model
│  → 成功/失败日志
│  → runtime UNDERSTANDING_FINISHED：未携带 model/token
│  → 不进入 AgentExecuteResponse，不写 runs
│
└─ ClaimGenerator._usage()
   → _ModelCall.prompt_tokens / completion_tokens
   → GenerationResult.prompt_tokens / completion_tokens（失败也保留）
   → 成功/失败日志
   → runtime MODEL_CALL_FINISHED：未携带 model/token
   → 不进入 AgentExecuteResponse，不写 runs

AgentExecuteResponse { outcome, answer_text, citations, failure, diagnostics }
→ 无 usage/model
→ RunWorker 不读取 usage
→ RunService.finish_attempt / _settle_outcome：
   run.provider = "openai_compatible"（仅空值时）
   不写 run.model / prompt_tokens / completion_tokens
→ runs.model / prompt_tokens / completion_tokens 对新 Agent run 通常为 NULL
```

全仓写入点核查（`run.model =`、`run.prompt_tokens =`、`run.completion_tokens =`、构造 `Run(...)`）只发现测试夹具显式赋值；生产 `_create_run` 不设置这些列，`_settle_outcome` 也不回填。因此：

- `RunDiagnosticsService` 的 `run.prompt_tokens is not None` 分支主要服务**历史/测试数据**；
- 对当前新 run，只能走事件回退，而事件目前又没有 token，故诊断接口实际返回 `prompt_tokens=null`、`completion_tokens=null`、`model=null`；
- `run.provider="openai_compatible"` 会显示，但 provider 不是 model；
- `run.diagnostics` 只写 outcome.diagnostics 与候选 token，不含 usage。

### 3.2 repair / 多次尝试口径

| 场景 | 当前 `GenerationResult` 值 | 证据 |
| --- | --- | --- |
| 首次成功 | 首次响应 usage | 局部变量赋值后返回 |
| 首次失败、repair 成功 | **repair 第二次响应 usage**；首次值仅在第二次 usage 缺失时保留 | 第二次调用后按 `if call.prompt_tokens is not None` 覆盖 |
| 首次失败、repair 仍失败 | **repair 第二次响应 usage**（若有） | 同上；失败结果也携带 |
| 首次调用 HTTP/超时失败 | 通常 `None` | `_ModelCall.failure` 无 usage |
| 理解重试 | 成功时返回**成功那一次** usage；最终失败时返回最后一次 `_degraded` 传入值（部分早期异常分支可能为 None） | `UnderstandingService` 循环内局部解析 |
| 多 attempt | 每个 run attempt 独立 result/事件；Session 诊断按 run 分组，跨 attempt 不合并成单 run token | `RunDiagnosticsService._run_item` 每 run 单独汇总 |

**不存在“把累计值误标 total 后重复相加”的现行实现**，因为事件根本没有 token。G2 若直接把 `GenerationResult` 当前值命名为 `total_tokens` 会产生口径错误：它实际是**最后一次调用值**。

### 3.3 诊断聚合与重复累计风险

`RunDiagnosticsService._run_item`：

- `observed_model`：按事件顺序，用非空 `payload["model"]` 覆盖，最终是**最后一个非空模型名**；
- `input_tokens` / `output_tokens`：遍历该 run 的**所有** `MODEL_CALL_FINISHED`，每个事件各 append 一次，最后 `sum`；
- 返回优先级：`run.prompt_tokens` 非空 → 只用 run 列；否则 `sum(input_tokens)`。completion 同理；
- **run 列与事件不会相加**，因此只要 G2 保持“一次阶段事件一个值”，不会因 run 列已有值而重复累计；
- 但如果同一阶段既发“每次调用事件”又发“阶段合计事件”，现有无差别 `sum` 会重复。当前每 run 只有一条 `MODEL_CALL_FINISHED`，G2 不应新增第二条汇总事件。

### 3.4 `repair_count` 连带问题

`RunDiagnosticsService.repair_count` 仍从历史 `VALIDATION_FINISHED` 的 `repair_index` 去重计数。当前 `EventType` 只有 8 类，新链路不再发 `VALIDATION_FINISHED`，所以新 run 的 `validations=[]`、`repair_count=0`，即使 `MODEL_CALL_FINISHED.repairs=1`。

这不是 token 重复问题，但会误导“生成是否 repair”的诊断。G2 应在不新增 EventType、不改历史 payload 兼容的前提下，用现有 `MODEL_CALL_FINISHED.repairs` 补充新 run 的 repair 数；历史 `VALIDATION_FINISHED` 逻辑保留（D 类历史数据）。

### 3.5 G2 最小改动点（只定位，不在 G0 修改）

1. `ai_service/runtime/agent_runtime.py`
   - `UNDERSTANDING_FINISHED` 增加 `model`、`input_tokens=understanding_result.prompt_tokens`、`output_tokens=completion_tokens`；
   - `MODEL_CALL_FINISHED` 增加 `model=generation.model`、同口径 token；
   - 若沿用最后一次值，增加 `token_scope="last_call"`；若改成阶段累计，则必须在 `ClaimGenerator` 内对首次+repair 求和且处理 None，再标 `stage_total`。
2. `feature_assistant/services/run_event_service.py`
   - `_PAYLOAD_RULES` 给两个事件加可选 `optional_nonnegative_int`；现有分支已支持；
   - 可选字符串 `model` 目前无 `optional_str`，需最小新增通用分支与测试，或选择不做 Session 侧类型校验（G2 刀卡要求评估）。
3. `feature_assistant/services/run_diagnostics.py`
   - 保持 run 列优先、事件回退；
   - 可让 `repair_count` 在无历史 validation 时读取 `MODEL_CALL_FINISHED.repairs`；不要删除历史 validation 读取。
4. `feature_assistant/services/run_service.py` / `agent_client.py` / `contracts/response.py`
   - **不是必改**。若要写 runs 列，必须先扩展 response usage 并在 finish_attempt 独立测试；G2 刀卡允许小范围但不强制。G0 建议本轮不做，诊断事件先闭环。

---

## 4. 候选清单与 A/B1/B2/C/D 定档

### 4.1 数量口径

以下按**可独立交接的候选条目**计数，共 **16 项**：

- **A：1 项**（Session `agent_max_tool_calls` 配置）
- **B1：0 项**
- **B2：1 项**（`RuntimeBudget` 下限/校验相关测试与通用预算覆盖）
- **C：10 项**（C-03～C-12；X-01/X-02 为已消除线索，不占档位）
- **D：4 项**

另外有 2 组“**已经删除/不存在，不是待删项**”（X-01：旧 `answer_service.py`、`model_client.py`、`retrieval.py`；X-02：Session 旧 model/retrieval 配置），单独在 §4.2 总表记录，不计入 A/B/C/D，避免 G1 重复报功或误删 `.pyc`/历史文档。

### 4.2 候选总表

| # | 符号 / 配置 / 文件 | 搜索范围与引用证据 | 档位 | 建议处理 / 影响文件 |
| --- | --- | --- | --- | --- |
| X-01 | `feature_assistant/infrastructure/model_client.py`、`retrieval.py`、`services/answer_service.py` | 文件 glob：均不存在；全仓符号名只在 `discuss/`、`review/`、`.trae/specs/`、当前态“已删除”说明中出现；历史记录指向 commit `9b03c48` 已删除；`__pycache__` 有旧 `.pyc`，但 Python 不因无源码而导入同名模块 | **已消除（不计档；旧 `.pyc` 不纳入删除）** | G1 **不要删源码或历史文档**；如工作区确有孤立 `__pycache__`，属运行产物，由清理策略另定，不影响 git。G3 可核对当前态“已删除”表述 |
| X-02 | Session `feature_assistant/common/settings.py` 旧 `model_provider/model_base_url/model_api_key/model_name/model_timeout_seconds/retrieval_provider` | `feature_assistant/` 全目录零匹配；Settings 现无这些字段；env 示例无 `MODEL_PROVIDER/RETRIEVAL_PROVIDER`；同名 `MODEL_BASE_URL/MODEL_NAME` 由 **AI-Service** `ai_service/settings.py` 消费，不能按环境变量名误判为 Session 死配置 | **已消除（不计档；同名 env 现行）** | G1 不碰 `ai_service/settings.py` 的 `model_*`、`ai_model_*`；真实部署 env 即使残留旧键也因 `extra="ignore"` 不生效，清理真实 env 不属本卡/G1 黑名单 |
| A-01 | **Session** `Settings.agent_max_tool_calls` + `.env.example` / `.env.production.example` 的 `AGENT_MAX_TOOL_CALLS` | 全仓精确查 `agent_max_tool_calls`：Session 仅 settings 定义；`feature_assistant/` 无 `settings.agent_max_tool_calls`；worker/agent_client/run_service 不读取；tests/datasets 无 Session 字段断言。注意：AI-Service 有自己的同名字段并传入 `RuntimeBudget`，部署 env 为两服务共享，故删除 Session 字段**不等于**删除 AI-Service 配置 | **A（但需 G1 最后复核共享 env 影响）** | G1 可删 `feature_assistant/common/settings.py` 第 64 行附近字段；**模板条目先确认是否同时用于 AI-Service**：若模板是共享 env 且 AI-Service 仍读取，**只删 Session 字段，不删 env 模板行**。本报告不把“删 env 行”列入确定施工包 |
| C-03 | **AI-Service** `AIServiceSettings.agent_max_tool_calls`、`RuntimeBudget.max_tool_calls` | `app.build_runtime` 读取并构造；`RuntimeBudget` 被保存为 `self._budget`，但 runtime 全文无 `self._budget` 使用；工具步骤由 `ExecutionPlan` 契约封闭 ≤2，候选 RAG 为计划外第 3 次；测试断言构造下限 2 | **C（配置有消费者，但预算未强制执行；不是零引用死配置）** | **不得按 A 删除**。G2 不改变预算；是否恢复计数/上限属 **FOLLOW-UP**（行为变化）。G3 修正“仅用于装配”的表述，明确“当前不生效” |
| B2-01 | `tests/test_agent_runtime_target.py::test_budget_requires_at_least_two_tool_calls`、`test_runtime_acceptance.py::test_tool_budget_allows_two_step_plan_and_rejects_below_two` 及 `RuntimeBudget` 构造用例 | 它们覆盖 `RuntimeBudget.__post_init__` 与两步计划，不是旧 AnswerService 独占测试；若未来删预算类，需要另行决定是否保留“两步计划可执行”的通用行为覆盖 | **B2** | G1 **不删**；只有 C-03 经专项裁决删除 `RuntimeBudget` 时，才迁移/保留“catalog+rag 两步可执行”测试。当前无 G1 测试删除项 |
| C-04 | `metrics.py` 允许标签 `sop_found`、`prompt_version`、`direction`、`model`、`reason` 等 | 实际 incr/observe：`sop_found` 没有作为指标标签使用（只出现在 renderer diagnostics）；`prompt_version/direction` 无 AI 指标调用；`model` 仅通用测试 `test_metrics_prometheus.py::test_metric_labels_are_escaped` 使用；`reason` 未发现指标调用；`stage/result/error_code/template/outcome_type/tool/status` 有真实调用 | **C（通用有界标签白名单，非死代码；`sop_found` 等为预留）** | G1 不建议为精简而删白名单：`model` 有通用转义测试，G2 可能使用；`sop_found/prompt_version/direction/reason` 可在 G3 标“预留”或另开小卡，不属可证无消费者的符号。若 G1 要删，必须连带删归一化分支和测试，收益低、风险无必要 |
| C-05 | `ToolStatus.SKIPPED` 与 `_STATUS_VALUES` 的 `"SKIPPED"` | 全仓 `ToolStatus.SKIPPED` 无生产者；状态由 OK/EMPTY/FAILED/DENIED/TIMEOUT/INVALID_INPUT/RESPONSE_TOO_LARGE/NOT_CONFIGURED 产生；但它是跨工具归一化枚举与指标白名单的一部分，可能用于历史 payload/外部兼容 | **C（未使用枚举值，可能有历史/外部读取）** | G1 不删；若未来确认无历史事件与外部客户端依赖，再按契约清理。D 类历史事件中的字符串不能因删除枚举而失效读取 |
| C-06 | `run_event_service.validate_event_payload` 的 `bool` / `str_list` / `optional_nonnegative_int` / `list` 通用分支 | 当前 `_PAYLOAD_RULES` 只用 `str`、`nonnegative_int`；`optional_nonnegative_int` 当前无规则使用，但 **G2 刀卡明确要求用它新增 token 校验**；`bool/str_list/list` 当前无规则使用，且没有直接单测；它们是通用校验分支而非独立公开 API | **C（`optional_nonnegative_int` 是 G2 必需；其余为低价值通用分支）** | G1 **不删 optional 分支**；`bool/str_list/list` 若 G1 想删，需单独立项并证明无外部直接调用 `validate_event_payload`（router 有调用，但 event_type 仅限 8 类）。本报告把它们保留为 C，不列入 A/B1，避免与 G2 冲突 |
| D-01 | `RunDiagnosticsService` 对 `VALIDATION_FINISHED` / `EXECUTION_FINISHED` 的读取 | 当前 EventType 不产生这些事件；测试 `test_run_diagnostics.py`、`test_eval_candidate_export.py` 用历史 payload 验证读取；历史 run_events 仍在数据库 | **D（历史数据兼容读取）** | 不删；G2 只补新 `MODEL_CALL_FINISHED.repairs` 回退，不替换历史逻辑 |
| D-02 | `run_event_service.append_session_event` 写入的 `RUN_COMPLETED` / `RUN_CANCELLED` | 不在 AI-Service `EventType` 8 类中，但由 Session 权威终态直接写入；worker/诊断/测试读取 | **D（Session 自有历史/终态事件，不是死事件）** | 不得因“不在 ai_service EventType”删除；G2 不新增/改事件类型 |
| D-03 | `datasets/expected/last_eval_suite.json`、`last_eval_failed.json`、旧 shadow/intent 报告 | 评测历史与当前基线；`last_eval_suite.json` 开卡时已有他人未提交修改；G0 禁止改 expected | **D（历史/评测资料）** | 不删、不覆盖；G3 可在报告中说明全量/重跑文件覆盖关系 |
| D-04 | `discuss/**`、`review/**`、`.trae/specs/**`、`migrations/**` 中旧模块/旧配置引用 | 历史设计、评审、已执行任务与迁移；多处明确写“已删除” | **D** | 永不因当前无引用而删；G3 只可在索引/当前态文档加“历史/已删除”标注，不改写历史正文 |
| C-07 | `ExecutionResult.diagnostics` 及 `steps/tool_calls` 聚合 | runtime/verifier/renderer 不读取它做业务判断；`test_execution_target.py` 断言 `tool_calls` 与 `steps`；`AgentExecuteResponse.diagnostics` 只透传 `RuntimeResult.diagnostics`（当前仅 template），并非 ExecutionResult.diagnostics | **C（测试可见的执行诊断数据，可能供后续 API/排查使用）** | 不列入 G1 删除；若 G1 要精简，需先确认无外部诊断消费者并处理 B2 测试。G2 可在不改变 response 契约的前提下继续只依赖事件 |
| C-08 | `AI_MODEL_TIMEOUT_SECONDS` | `ai_service/settings.py` 定义；`gateway_probe.py` 使用；`test_runtime_budget_settings.py` 断言并参与超时单调关系；`.env` 模板与 `deploy/start.sh` 使用 | **C（不是死配置，但只服务探针/预算检查，不服务主链路）** | 不得按“主模型超时”误解；G1 不删。G3 应明确“只被 gateway_probe 使用；主链路用 understand/generation 独立超时” |
| C-09 | `SOP-LOCAL-READ` 的 `datasets/sop/feature_platform_sop.jsonl` 与打包/镜像关系 | 源码 `DEFAULT_SOP_PATH` 指向仓库 `datasets/sop`；测试从源码读取；`deploy/build_deploy_zip.py` 的 `DATASET_DIRS` 含 `sop`；但根 `Dockerfile` 只 COPY migrations/feature_assistant/ai_service/entrypoint，`docker-compose.yml` 与 `deploy/docker-compose.full.yml` 未见 datasets 挂载 | **C（部署形态未确认，不是死数据）** | G1 不删数据/加载器；G3/部署复查必须确认实际运行镜像/工作目录是否包含 datasets。若确认镜像缺失，应另开部署修复任务，不能在 G1 顺手改 Dockerfile（黑名单） |
| C-10 | `AGENT_RUN_BUDGET_SECONDS`、`AI_SERVICE_*`、`SESSION_*` | 均有 Settings 字段与消费者。`feature_assistant/agent/execution.py::build_agent_request` 实际用 `deadline = now + max(5, effective_run_lease_seconds - 10)`；默认 `run_lease_seconds=60`、`agent_run_budget_seconds=24` 时 effective lease=60，因此 **deadline 约 50s，不是 24s**。`agent_run_budget_seconds` 只通过 `effective_run_lease_seconds=max(run_lease, budget+30)` 间接影响租约；`AI_SERVICE_REQUEST_TIMEOUT_SECONDS=30` 是 HTTP 客户端上限；AI-Service session 超时用于事件/租约 | **C（现行配置；预算命名与实际 deadline 语义需确认）** | 不删；G2 不改超时/预算；G3 不得把 24s 写成请求硬 deadline；是否统一预算口径属 **FOLLOW-UP** |
| C-11 | `AI_MODEL_JSON_MODE_ENABLED`、`AGENT_GENERATION_MAX_TOKENS`、`AGENT_EXISTENCE_TEXT_GATE_ENABLED` 等近期新增配置 | 均有明确消费者：JSON mode 在 understanding/generation payload；max_tokens 在生成请求；gate 在 ClaimVerifier；不属于 S10 已删的同名旧键（旧 `AI_MODEL_JSON_MODE_ENABLED` 曾因无消费者删除，2026-12-11 重新接入） | **C（现行）** | G1 不得误删；G3 核对模板与默认值 |
| C-12 | `feature_assistant/infrastructure/__init__.py` | 只有包说明 docstring；`db.py` 是现行数据库基础设施；旧 model/retrieval 已不存在 | **C（包标记，现行导入路径）** | 不删；G1 不要把整个 infrastructure 目录当旧链路删除 |

### 4.3 为什么没有更多 A/B1

刀卡点名的旧链路已在 `9b03c48` / 2026-12-08 清理过；本轮工作区也没有这些文件。其余“零引用”多半属于：

1. 历史事件兼容（D）；
2. G2 马上要用的校验/标签（C）；
3. 有测试覆盖但测试对象是通用行为（B2）；
4. 有真实装配消费者、只是运行时未强制（C-03）；
5. 部署/外部脚本无法排除（C）。

因此 G1 应按**零或一项小删除**预期推进，不设行数 KPI。

---

## 5. 可直接交给 G1 的施工包

### 5.1 确定可做（A/B1）

#### G1-1：删除 Session 侧 `agent_max_tool_calls` 字段（A-01）

- 文件：`feature_assistant/common/settings.py`
- 符号：`Settings.agent_max_tool_calls`
- 删除前必须再次执行的复核：

```text
agent_max_tool_calls
settings.agent_max_tool_calls
AGENT_MAX_TOOL_CALLS
```

范围：`feature_assistant/`、`ai_service/`、`tests/`、`datasets/`、`deploy/`、根 env 示例、`docker-compose*.yml`、`docs/`。

- **关键边界**：AI-Service `AIServiceSettings.agent_max_tool_calls` 与 `app.build_runtime` 不动。
- `.env.example` / `.env.production.example` / `deploy/.env.full.example` 中的 `AGENT_MAX_TOOL_CALLS` **暂不列入删除**：这些模板被两个服务共享，AI-Service 仍读取。只有 G1 证明某一模板只被 Session 使用，才能删对应行；否则保留并在 G3 标注“AI-Service 读取，Session 同名字段已删”。
- 测试：当前没有 Session 字段独占测试，故无 B1 测试删除；跑全量即可。
- 文档：只可直接改把该键描述为 Session 预算的句子；C-03 的“预算未强制执行”归 G3/FOLLOW-UP，不在 G1 改行为。

#### B1 项

**零项。** 不删除任何测试文件；测试总数若因 G1 减少，必须能逐项对应到被删符号的独占测试。

### 5.2 G1 明确不能碰

| 项 | 原因 |
| --- | --- |
| `ai_service/settings.py` 的 `model_base_url/model_api_key/model_name/ai_model_*`、RAG/catalog/generation/understanding 配置 | 现行消费者；与 Session 旧 `model_*` 不是一回事 |
| AI-Service `agent_max_tool_calls` / `RuntimeBudget` | C-03：有装配引用，未强制属行为问题，不能当死配置删 |
| `optional_nonnegative_int` 校验分支 | G2 必用 |
| `bool/str_list/list` 校验分支、指标标签白名单、`ToolStatus.SKIPPED` | C-04/C-05/C-06：保留待专项确认，不为精简而删 |
| 旧 `VALIDATION_FINISHED` / `EXECUTION_FINISHED` 诊断读取、`RUN_COMPLETED/RUN_CANCELLED` | D-01/D-02：历史与 Session 终态事件 |
| `discuss/`、`review/`、`.trae/specs/`、`migrations/`、`datasets/expected/` | D 类或刀卡黑名单 |
| `ExecutionResult.diagnostics`、SOP 数据/加载器、infrastructure 包 | C-07/C-09/C-12 |
| 真实 `.env.production` / `deploy/.env.production` | G1 黑名单；本卡未复制其值 |

### 5.3 G1 建议顺序

1. 重新记录 HEAD/status 并跑基线（因审计期间有他人提交）；
2. 只做 G1-1 的引用复核与小批删除；若复核发现 Session 通过动态 `getattr(settings, ...)` 或外部脚本使用，则降级 C，停止该项；
3. 跑 `ruff check feature_assistant ai_service tests datasets` 与 `pytest -q`；
4. 新建 `discuss/20261211-governance-g1-removal.md`，逐项记录“删/不删”和测试数量变化；
5. 不做 G2 的 usage/事件字段，不做 G3 全面文档重写。

**若 G1 认为收益不足，也可以结论为“零代码删除”**；A-01 是唯一候选，不构成必须删除的 KPI。

---

## 6. 可直接交给 G2 的施工包

### 6.1 必补（不新增 EventType、不迁移、不改状态机）

| 优先级 | 任务 | 文件/测试 | 验收口径 |
| --- | --- | --- | --- |
| P0 | `UNDERSTANDING_FINISHED` 补 `model`、`input_tokens`、`output_tokens` | `ai_service/runtime/agent_runtime.py`；复用 `UnderstandingResult` 字段；`tests/test_agent_runtime_target.py` / `test_understanding_service.py` | 有 usage 时为整数；无 usage 为 null/省略且不报错；非法负数/布尔按 optional 规则处理 |
| P0 | `MODEL_CALL_FINISHED` 补 `model`、`input_tokens`、`output_tokens`，并明确 `last_call` 或 `stage_total` | `agent_runtime.py`、`generation.py`；`test_generation_target.py`、runtime 事件测试 | 首次+repair 用例明确断言口径；不得把最后一次值叫 total；每 run 仍只有一条阶段事件 |
| P0 | Session payload 可选 token 校验；按需最小 `optional_str` | `run_event_service.py`；`tests/test_run_events.py` 或内部 API 测试 | 使用现有 `optional_nonnegative_int`；`model` 类型校验有测试；不改 EventType 枚举 |
| P0 | 诊断保持“run 列优先、事件回退”，并补多模型事件汇总测试 | `run_diagnostics.py`；`tests/test_run_diagnostics.py` | run 列有值时不叠加事件；为空时汇总；理解+生成若都写同一事件名会被一起求和——**因此理解事件若也叫 `UNDERSTANDING_FINISHED`，当前诊断只扫 `MODEL_CALL_FINISHED`，不会把理解 token 计入**。G2 需明确：run 级 total 是否应包含理解+生成；若包含，要显式扫描两类事件且避免口径混淆 |
| P1 | 新 run 的 `repair_count` 从 `MODEL_CALL_FINISHED.repairs` 回退 | `run_diagnostics.py`；诊断测试 | 历史 validation 仍可计数；新 run repairs=1 时显示 1；不新增事件 |
| P1 | 保留候选 RAG `purpose=clarify_candidates` 与计划内聚合事件的区分 | 现有实现已有；`test_runtime_acceptance.py` | 不重构为每工具一对事件，不把 purpose 变成高基数标签 |

**关于理解 token 是否计入 run total 的裁决建议**：现有 `RunDiagnosticsService` 只汇总 `MODEL_CALL_FINISHED`，历史语义更像“回答生成模型用量”。若 G2 把理解事件也纳入求和，会改变 `prompt_tokens` 的含义。最小且不误导的方案：

- `MODEL_CALL_FINISHED.input/output_tokens` 表示**生成阶段**；
- `UNDERSTANDING_FINISHED.input/output_tokens` 单独展示理解用量；
- `runs.prompt_tokens/completion_tokens` 与诊断现有字段继续保持“生成阶段/历史口径”，**不要把理解与生成相加后写入同一字段**；
- 如需整轮总成本，另开 FOLLOW-UP 定义 `total_model_tokens`，不能在 G2 悄悄改口径。

### 6.2 可选补

1. **lease/event sink 指标**：调用次数、状态、重试次数、阶段耗时；标签只用有界 `result/reason`，不放 run_id/URL。若实现会新增指标名而非 EventType，属 G2 允许的观测增强；若刀卡希望最小范围，可只记录日志并留 FOLLOW-UP。
2. **每工具独立耗时**：当前 execution stage 是整批耗时，catalog/rag 各自只有状态计数。可用现有 `agent_stage_seconds{stage="execution"}` 之外的方式，但不得给标签塞 run_id；优先级低。
3. **`ExecutionResult.diagnostics` 进入诊断**：当前只在事件里有聚合；若排障需要，可评估把 step_diagnostics 放入现有 `TOOL_FINISHED` payload（受 8KB 限制），不新增接口。
4. **`model` 的 optional_str 通用校验**：若评估后认为 Session 无需校验任意 payload 字符串，也可明确不做，只由 Pydantic 事件契约保证 payload 是 dict。

### 6.3 明确不补（本轮 G2）

- 不新增 `EventType`、数据库表/列、迁移、HTTP 接口；
- 不把每次 catalog/RAG/lease/event 上报改成独立事件类型；
- 不实现 token 费用、预算告警、fallback、会话级监控 UI；
- 不改 temperature、max_tokens、timeout、repair/重试次数、outcome、错误码、状态机；
- 不把模型/事件调用纳入 deadline 缩减（会改变行为，转 FOLLOW-UP）；
- 不写 runs token 列，除非另做 response 扩展与独立结算测试；本报告建议本轮不做；
- 不删除历史 `VALIDATION_FINISHED` 读取，不改 `datasets/expected/**`。

---

## 7. G3 文档同步清单

只记录会误导 G1/G2 施工的事实冲突；G0 本身未改这些当前态文档。

1. **`docs/AI_SERVICE.md` §9/§11：`AGENT_MAX_TOOL_CALLS` 表述需修正**
   - 现状写“仅用于装配 RuntimeBudget（计划 steps≤2，实际最多 2 次）”，但 `self._budget` 未被 runtime 使用，候选召回是计划外第 3 次且无预算计数。
   - G3 应明确“计划结构封闭 + deadline 控制；RuntimeBudget 当前只做构造下限校验，不执行调用计数”，避免误以为第 3 次会被预算拦截。
2. **token 口径**
   - G2 完成后同步：事件键 `input_tokens/output_tokens`、`model`、`token_scope`（若加）、理解与生成是否分别展示、run 列是否为空、repair_count 新旧来源。
   - `docs/DESIGN.md` 中 `prompt_tokens/completion_tokens` 字段表需注明是 runs 列还是事件回退，避免把数据库列与事件键混为一谈。
3. **旧 Session 模型/检索链路**
   - `README.md`、`docs/DESIGN.md`、`docs/HANDOFF.md` 已写“旧 AnswerService/model_client/retrieval 已删除”，与事实一致，**不要重新列为待删**。
   - `docs/CODE_GUIDE.md` 若登记历史任务卡，可加“旧链路已于 2026-12-08 删除”索引注记；不改 `discuss/` 正文。
4. **`AI_MODEL_TIMEOUT_SECONDS`**
   - 明确只被 `gateway_probe.py` 与预算测试使用，主链路模型超时是 `AGENT_UNDERSTAND_TIMEOUT_SECONDS` / `AGENT_GENERATION_TIMEOUT_SECONDS`。
5. **预算/deadline 口径**
   - `AGENT_RUN_BUDGET_SECONDS=24` 当前只参与 `effective_run_lease_seconds` 下界；`build_agent_request` 的 deadline 是 `effective_run_lease_seconds-10`，默认约 50s，HTTP 客户端另有 30s 超时。G3 应按代码改写“24s 整轮预算”的旧表述；若负责人要让 24s 成为真正 deadline，则另开行为变更任务。
6. **SOP 部署边界**
   - 若 C-09 确认镜像/挂载不含 datasets，G3 必须写实际部署方式与限制；不能继续让读者假设镜像天然带手册。
7. **事件清单**
   - 当前 8 类 `EventType` 与 Session 自有 `RUN_COMPLETED/RUN_CANCELLED` 要区分；历史 `VALIDATION_FINISHED/RAG_RETRIEVAL_FINISHED/EXECUTION_FINISHED` 只在诊断兼容/历史数据中出现，不能写成新链路会emit。
8. **候选 RAG**
   - 已在 `docs/AI_SERVICE.md` 有 `purpose=clarify_candidates` 与 MISSING_SUBJECT 触发描述（审计 HEAD 已含），G3 只需核对与最终代码一致，不重复改写。
9. **历史文档**
   - `discuss/20261203-*`、`20261206/07-*` 中旧文件路径与配置是历史事实，不改正文；可在索引或顶部补“已删除/已被取代”标注。

---

## 8. FOLLOW-UP（需行为变化、迁移或部署裁决）

| 项 | 为什么不在 G1/G2 做 | 建议负责方/复查条件 |
| --- | --- | --- |
| **模型调用与事件上报不受 `request.deadline_at` 缩减** | 会改变超时/取消/重试行为；事件 3 次×10s 可能接近或超过 HTTP 客户端 30s 上限。另发现默认 request deadline≈50s，而 `AGENT_RUN_BUDGET_SECONDS=24` 只间接影响租约，文档“整轮预算”与实际 deadline 不一致 | 另开预算收口任务；先确认 24s 是目标预算还是仅租约下界，再统一 deadline、HTTP timeout、租约与事件重试关系 |
| **`RuntimeBudget.max_tool_calls` 未实际计数，候选 RAG 为计划外第 3 次** | 恢复/新增计数可能改变 CLARIFY 或未来工具行为；当前计划契约已封闭 steps≤2 | 若要硬限制，需明确候选调用是否计入、超限如何降级，并补 runtime 测试 |
| **runs.model/prompt_tokens/completion_tokens 生产不回填** | 需扩展 `AgentExecuteResponse` usage、worker 透传与 finish_attempt；虽无需迁移，但属结算契约变化 | G2 后如仍需 SQL 汇总成本，再开小卡；先保证诊断事件可见 |
| **理解+生成的整轮 token 总成本口径** | 现有诊断字段只汇总 MODEL_CALL_FINISHED，直接相加会改变语义 | 产品/评测确认“生成成本”还是“整轮成本”；必要时新增明确字段而非复用旧列 |
| **SOP 数据是否进入生产镜像** | 改 Dockerfile/打包/挂载超出 G0/G1 白名单 | 部署负责人用实际容器验证 `/app/datasets/sop/feature_platform_sop.jsonl` 是否存在；缺失则另开部署修复 |
| **旧 `.pyc` / 工作区清理** | 不属于 git 源码删除，且可能正在被运行进程使用 | 如需清理，停服后按部署流程处理；G1 不把 `__pycache__` 当源码提交或删除 |
| **外部脚本是否仍 import 旧模块** | 源码已删，无法通过仓内搜索证明仓外没有；但当前也没有可保留的兼容壳 | 若有仓外脚本反馈 import 失败，恢复所需最小适配或更新脚本；当前不阻塞 G1 |

---

## 9. 未确认项与 G1 前置阻塞

### 9.1 未确认

1. 生产部署机实际环境变量与镜像内容（本卡未读取真实 env、未登录部署机）。
2. 仓外脚本、外部 API 客户端是否读取 `ExecutionResult.diagnostics`、`ToolStatus.SKIPPED` 或旧事件 payload。
3. 动态导入/插件式调用：仓内未发现，但无法证明仓外不存在。
4. SOP JSONL 在运行容器内是否存在（C-09）。
5. 审计期间另一会话后续是否还会改同一批 runtime/settings 文件；G1 开工需重新 `git diff`。

### 9.2 阻塞判断

- **G1 无环境阻塞**：ruff 全绿、pytest 623 passed，SQLite 基线正常。
- **G1 范围阻塞（轻微）**：唯一 A-01 的 env 模板行被 AI-Service 共享，不能整键删除；若负责人要求“连 env 一起删”，必须先明确只删 Session 字段还是同时影响 AI-Service。本报告建议只删 Session 字段、保留共享 env。
- **G2 无 EventType/迁移阻塞**：现有 `optional_nonnegative_int` 与 `MODEL_CALL_FINISHED` 足以承载最小 usage 方案；但“理解 token 是否计入 run total”需按 §6.1 的口径裁决，建议分别展示。
- **不建议把 C/D 项作为 G1 完成指标**；若 A-01 复核后也降级，则 G1 可如实报告“零代码删除”。

---

## 10. 给最终交接的一句话

矩阵覆盖 9 类调用 + 1 个诊断终点；旧 AnswerService/model_client/retrieval 与 Session 旧 model/retrieval 配置**早已不存在**。G1 唯一可考虑的 A 项是 **Session 侧 `agent_max_tool_calls` 字段**（共享 env 不删），B1=0；G2 的核心是**把已有 model/token 从 result 放进现有事件、保持生成阶段口径、修新 run repair_count 回退**，并明确不把理解 token 静默并入生成总成本。
