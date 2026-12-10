# R6：runtime / observability / app 装配

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §9（Runtime）、§10（可观测与评测）；
> 实施计划：[discuss/20261210-llm-replaces-rule-intent.md](20261210-llm-replaces-rule-intent.md) 卡 R6。
> 性质：整体重写第七张刀卡。新链路首次端到端装配，不接线旧 driver/model_builder。

## 1. 范围

- `ai_service/runtime/agent_runtime.py`：薄状态机、预算、租约检查点、六段事件；
- `ai_service/observability/events.py`：新 `Event`/`EventAck` 的 NDJSON durable ack 通道；
- `ai_service/observability/metrics.py`：有界维度 + histogram bucket；
- `ai_service/app.py`：新 `/v1/agent/execute`、`/healthz`、`/metrics`，Bearer 鉴权、
  attempt 防重、租约预检、身份四元组校验；
- `contracts/event.py` 增加 `RENDER_FINISHED`，覆盖渲染段事件；
- `render/` 增加 `render_degraded` 与 `UNDERSTANDING_UNAVAILABLE` /
  `TOOL_BUDGET_EXHAUSTED` 固定文案。

## 2. 公开接口

| 名称 | 说明 |
| --- | --- |
| `AgentRuntime.run(request, events=..., lease_checker=...)` | 返回 `RuntimeResult`（state / outcome / rendered / failure_code） |
| `RuntimeBudget` | `max_tool_calls >= 2`；模型调用固定为理解 1 次 + 生成 1 次 |
| `StaticSignalProvider` | 必须显式提供 `catalog_available` / `retrieval_available`；`clarification_failures` 从 history 固定澄清问题计数；`precondition_gate` 可注入 |
| `EventEmitter` / `HttpEventSink` / `InMemoryEventSink` | 新事件契约、NDJSON、durable ack；失败抛 `EventSinkFailure` |
| `observability.metrics` | `agent_stage_seconds` histogram、`agent_outcome`、`agent_verification`（含 error_code）、`agent_dropped_claims` 等 |
| `AgentExecuteResponse` | `outcome` / `answer_text` / `citations` / `failure` / `diagnostics`，outcome 与 failure 恰好一个 |

## 3. 运行时语义

- **三态**：`RUNNING` / `SETTLED` / `CANCELLED`；阶段语义由 `ExecutionPlan` 表达，无 Phase FSM；
- **预算**：理解 1 次（独立 3s）+ 生成 1 次（独立 12s），repair 只在生成层；
  工具上限 `max_tool_calls`（>=2，默认取 `AGENT_MAX_TOOL_CALLS` 与 2 的较大值）；
  deadline 在每个检查点判断，耗尽直接 `DEGRADED(DEADLINE_EXCEEDED)`；
- **租约检查点**：理解前、工具前、生成前、结算前；`available=False` 或 `active=False`
  立即 `CANCELLED`，不再调用模型/工具；取消事件为诊断性，事件失败不掩盖租约结论；
- **PolicySignals**：`catalog_available` / `retrieval_available` 来自配置与工具注册状态，
  不提供 fail-safe 默认；`clarification_failures` 统计 history 中服务端固定澄清问题；
  `precondition_gate` 为可注入的渠道/人群门控（当前 Request 尚无渠道字段，默认未配置）；
- **事件失败即终止**：`EventEmitter` 每次 emit 等待 durable ack；异常或 `accepted=False`
  抛 `EventSinkFailure`，runtime 不再继续后续阶段；
- **attempt 防重**：app 使用进程内 `AttemptRegistry`；Session 侧 dispatch marker 仍是防重权威。

## 4. 事件与指标

六段事件（另有 settlement）：

| 阶段 | EventType |
| --- | --- |
| 理解 | `UNDERSTANDING_FINISHED` |
| 策略 | `PLAN_CREATED` |
| 执行 | `TOOL_STARTED` / `TOOL_FINISHED` |
| 生成 | `MODEL_CALL_FINISHED` |
| 校验 | `VERIFICATION_FINISHED` |
| 渲染 | `RENDER_FINISHED` |
| 结算 | `RUN_SETTLED` |

指标维度：`stage` / `result` / `error_code` / `template` / `outcome_type` / `tool` /
`status` / `sop_found` / `reason` / `model` / `prompt_version` / `direction`；
耗时指标带 histogram bucket（0.05–30s，含 `+Inf`），桶上界不是精确 P95。
`CLAIM_VERIFICATION_FAILED`、`SOP_NOT_FOUND` 进入 `agent_verification` 的
`error_code`；`dropped_claims` 进入 `agent_dropped_claims` 计数器。

## 5. app 装配

- `POST /v1/agent/execute`：Bearer → attempt 防重（409）→ 租约预检与四元组
  （run/turn/conversation/attempt，422）→ `AgentRuntime.run` → 结构化响应；
  租约不可用/失效返回 200 + `failure`（`LEASE_CHECK_UNAVAILABLE` / `LEASE_INVALID`），
  事件失败返回 200 + `EVENT_SINK_UNAVAILABLE`，内部异常返回 `AGENT_INTERNAL_ERROR`；
- `GET /healthz`：无需鉴权；`GET /metrics`：内部 token，导出新 observability 指标；
- 装配：`UnderstandingService` / `PolicyEngine` / `ExecutionEngine(catalog, rag)` /
  `ClaimGenerator` / `ClaimVerifier` / `AnswerRenderer` / `HttpEventSink` /
  `HttpLeaseChecker`；工具可用性由 `AGENT_*_ENABLED` 与 base_url 真实计算。

## 6. 旧 app 的临时处理

为满足“既有测试不得变红”，旧 `app.py` 在本次变更中复制到
`tests/support/legacy_app.py`，仅服务旧链路测试；6 个旧测试文件的 import 指向该副本，
断言未修改。生产入口 `ai_service/app.py` 已是新链路，旧副本不参与生产装配；
R7 收口时随旧 driver/contracts 一起删除。

## 7. 测试

- `tests/test_agent_runtime_target.py`（11 个）：完整 happy path + 六段事件、
  工具 FAILED 降级、生成失败降级、校验失败指标、SOP 无命中模板、deadline 预算、
  理解前/工具前租约不可用、事件失败终止、预算下限、澄清失败计数；
- `tests/test_agent_app_target.py`（8 个）：Bearer、结构化响应、attempt 409、
  身份 422、租约失败零 runtime、事件失败结构化返回、`/metrics` 鉴权与导出、`/healthz`；
- 既有测试全部保留并通过（旧链路测试指向 test-only legacy app）。

## 8. 实测状态

- ruff：通过；
- 新增测试 19 passed；全量 pytest 1087 passed。

## 9. 未验证项

- 未接真实 Session Service：事件 NDJSON/ack 端点与结算响应由既有协议假设，未做真实联调；
- 渠道/人群前置门控尚未有 Request 字段，`precondition_gate` 只是注入点，默认未配置；
- Session 侧 dispatch marker 仍需在 R7/部署侧确认与新 app 的配合；
- 指标仅进程内、重启清零；未接 Prometheus/告警；
- 未做真实模型/RAG/目录网关下的端到端时延与预算实测；
- 旧 app 副本与旧 runtime 仍在仓库，R7 删除。
