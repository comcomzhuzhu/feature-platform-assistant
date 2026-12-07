# Agent Run 可观测性与排障 API

日期：2026-12-05

## 1. 范围

本次按已批准的 `.trae/specs/agent-run-observability/spec.md` 实施两项 P0 与 P1 遥测：

1. 新增受 `INTERNAL_SERVICE_TOKEN` 保护的只读诊断 API，按 `run_id` 或 `trace_id` 聚合全部 attempt、事件、校验/repair、模型/RAG 摘要、claims、citations 和最终答案。
2. 新增校验失败/修复事件，以及模型调用、RAG 检索的结构化结束事件。
3. 解析模型 usage，保留 RAG score/coverage，记录来源过滤和候选处置。
4. AI-Service → RAG/模型传播 trace headers，新模型/RAG/Session 结算日志带 run 上下文。

不包含：Prometheus/OpenTelemetry/LangSmith、告警规则、完整离线质量评测集、JEV/语义安全检测、admin 角色、用户级文档 ACL、前端页面和自动知识回流。

本次**无数据库表/列变更、无新 Alembic revision、无依赖变更**。诊断数据来自既有 `runs / run_events / answer_claims / claim_citations / citations / messages / turns`。

## 2. 诊断 API

```text
GET /internal/v1/agent/diagnostics?run_id=<run_id>
GET /internal/v1/agent/diagnostics?trace_id=<trace_id>
Authorization: Bearer <INTERNAL_SERVICE_TOKEN>
```

- `run_id` 与 `trace_id` 必须且只能提供一个；缺失或同时提供返回 `400 RUN_OR_TRACE_ID_REQUIRED`。
- token 缺失/错误返回 `401`；对象不存在返回 `404 RUN_NOT_FOUND` 或 `TRACE_NOT_FOUND`。
- 按 `run_id` 查询会使用该 run 的有效 `trace_id`（为空时回退 `turn_id`），返回同一 trace 下的全部 run，包括同 trace 的其他 turn，而不只是当前 turn/run。
- 按 `trace_id` 查询同时匹配 `runs.trace_id` 与历史 `turn_id`，兼容 `trace_id` 为空的旧数据。
- 响应顶层为 `trace_id/query/truncated/turns/runs`。每个 run 包含：
  - attempt、status、outcome_type、last_error、diagnostics、时间、provider/model 和 token 汇总；
  - 按 `client_seq` 排序的 `events`，其中 `seq` 保留 turn 级全局序号；
  - `validations` 摘要与 `repair_count`；
  - claims 及其 `citation_ids/evidence`；
  - answer message id、最终文本和 outcome digest；
  - 若 `runs.model/prompt_tokens/completion_tokens` 为空，则从 `MODEL_CALL_FINISHED` 汇总模型名和 token。

安全与体量：

- 只读，不提交事务、不改变 run/event/message，不调用 worker、RAG 或模型。
- 最多返回 100 个 run；单 run 最多 1000 条事件、100 条 claim。任一限额触发时顶层 `truncated=true`，对应 run 的 `events_truncated/claims_truncated=true`；不是跨 run 共享一个全局事件/claim 配额。
- 为避免 ORM selectin 加载无关全文，查询显式延迟 `Turn.messages/input_messages/runs` 与 `Run.citations`。事件和 claim 采用逐 run `LIMIT MAX+1`，简单但最多产生约 `2 × 100` 次小查询；该接口面向低频排障，不作为高 QPS 聚合 API。
- citation 不返回完整 snippet，只返回 `snippet_chars` 和 `snippet_sha256_16`；最终 answer 文本仍返回，供排障核对。
- `runs.diagnostics` 和事件 payload 是内部诊断数据，可能含来源 ID、错误码和 scope；不得直接暴露给普通用户。

## 3. 新事件契约

事件真源仍为 `ai_service/contracts/agent.py`，契约版本更新为 `2026-12-05`。

### `VALIDATION_FINISHED`

必需 payload：

```text
check_name, error_code, result, attempt_no, repair_index, duration_ms
```

可选：`claim_id`、`evidence_ids`、`side`。

- `result=FAIL`：首次校验/解析失败且仍准备修复。
- `REPAIRED`：修复后的模型输出或 claim 候选实际通过；成功时 `error_code=NONE`。
- `DEGRADED`：无修复预算、修复调用失败、第二次校验失败或 Session 复验失败。
- `side=ai_service` 或 `session_settlement`。Session 复验的 `duration_ms=0`、`repair_index=0`，因为该路径没有 AI 修复上下文，不表示真实测量耗时。

`ClaimVerificationError` 增加可选 `claim_id/evidence_ids`；claim 循环会补齐当前 claim 上下文。

### `MODEL_CALL_FINISHED`

必需：`status/duration_ms/call_index/repair_index/attempt_no/model/prompt_version/contract_version`。

可选：`error_code/input_tokens/output_tokens`。

- `status=OK/INVALID_OUTPUT/ERROR/DEADLINE`。
- 每次实际 build 调用均产生一条，包括假 Builder/NullDraftBuilder；没有 usage 时 token 为 `null`，不伪造 0。
- 真实 OpenAI 兼容客户端解析 `usage.prompt_tokens/completion_tokens`，并兼容 `input_tokens/output_tokens`；响应中的 `model` 优先。
- `prompt_version=structured-claims-v1`，`contract_version` 取共享契约版本。
- HTTP 失败发生在拿到 usage 前时只记录错误和默认模型；非法 JSON 已拿到 usage 时保留该 usage。

### `RAG_RETRIEVAL_FINISHED`

必需：`status/duration_ms/attempt_no/upstream_count/returned_count/candidates`。

可选：`error_code/retryable/filtered_count/source_type_filtered/domain_filtered/resource_filtered/visibility_filtered/over_limit/rejected_count/coverage/top_scores/upstream_trace_id`。

- `upstream_count=null` 表示请求失败、上游数量未知；`0` 表示成功响应确实没有 hits。
- 过滤按固定优先级记录首个原因：`SOURCE_TYPE_FILTERED → DOMAIN_FILTERED → RESOURCE_FILTERED → VISIBILITY_FILTERED`，最终通过为 `RETURNED`。
- 正常返回时 `filtered_count = upstream_count - returned_count`，等于四类互斥首因之和。
- 若通过 scope 的结果超过 20 条，工具返回 `RESPONSE_TOO_LARGE`：`filtered_count` 只统计四类过滤，另以 `over_limit/rejected_count` 记录因上限拒绝的数量；此时 `returned_count=0`，不能把上限拒绝伪装成权限或 scope 过滤。
- `candidates` 最多 10 条，每条仅含 source/title/version/score/trust/visibility/disposition、`snippet_chars` 和 `snippet_sha256_16`，不含完整 snippet。
- coverage 只保留 `complete/queried_scope/missing_partitions` 的有界摘要；`queried_scope` 的键值会转为字符串并截断。
- `TOOL_FINISHED` 保留原有工具状态、错误码、耗时和结果数量；RAG 事件提供进一步明细。

## 4. Trace 与日志

- AI-Service 通过 ContextVar 保存当前 attempt 的 `trace_id/run_id/turn_id/attempt_no`，Driver 结束后 reset，避免并发串用。
- RAG 与模型 HTTP 请求传播：
  - `X-Trace-ID`
  - `X-Run-ID`
  - `X-Turn-ID`
  - `X-Attempt-No`
- 新模型/RAG 日志使用统一 `trace_id=... run_id=... turn_id=... attempt_no=...` 前缀。
- Session 成功/失败结算日志补充 `trace_id`，历史 run 回退 `turn_id`。
- 不传播 Authorization、principal、权限列表或用户问题正文；不记录 API key、完整 prompt、模型原始响应和完整证据正文。

## 5. 兼容性与取舍

- `RetrievalProvider.search` 现在允许返回 `RetrievalBatch` 或旧的 `list[RetrievalCitation]`；旧测试/适配器无需全部改写。旧列表没有 coverage 和 upstream_count 时按列表长度补计数。
- `ToolResult.diagnostics` 是新增可选字典，只用于运行遥测，不进入模型 prompt 或最终回答。
- 诊断 API 是内部运维入口，不是管理员用户角色；拥有共享内部 token 即可读取，因此必须限制网络暴露并独立轮换 token。
- 事件仍是同步 durable ack 路径。新增事件增加一次/多次 HTTP 持久化开销，事件存储故障仍会中断执行；本轮没有改为异步旁路日志，也没有降低既有可靠性要求。
- AI-Service 在事件出口把 payload 控制在约 32 KiB 内：超大候选/coverage/top scores/evidence ids 会被裁剪并标记 `payload_truncated=true`，必要时进一步递归截断字符串。Session 另限制 evidence id 最多 20 项、每项 256 字符，防止绕过 AI-Service 的异常请求。该预算保护 NDJSON 64 KiB 单行上限，但极端情况下外层字段仍占用少量空间；不把该机制解释为完整的日志脱敏系统。
- 没有把模型 token 立即写回 `runs` 列，避免额外迁移和长事务；诊断响应从事件汇总。跨 run 的成本聚合仍需后续指标平台或离线查询。
- 诊断 API 不提供分页游标和按时间/状态的全局 run 搜索，只支持已知 run/trace 的排障查询。

## 6. 实测状态（2026-12-05）

已执行并通过：

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests
```

结果：`All checks passed!`

最近一次定向回归：

```powershell
.\.venv\Scripts\python.exe -m pytest --noconftest `
  tests/test_agent_service_boundaries.py `
  tests/test_agent_contracts.py tests/test_agent_claims.py `
  tests/test_agent_tools.py tests/test_agent_driver.py `
  tests/test_http_rag_retrieval.py tests/test_structured_draft_builder.py `
  tests/test_ai_service_execute.py tests/test_run_diagnostics.py `
  tests/test_rag_finish_sqlite.py -q
```

初次实现后结果：**149 passed**。R1 七项整改后为 155 passed；R2 两项边界整改后为 157 passed；R3 中长 ID/Session 旁路/循环 payload 整改后，最终当前定向回归为 **160 passed**（同一组 10 个测试文件）。覆盖 usage 解析、模型/RAG trace header、四类过滤、候选上限、校验 FAIL/REPAIRED/DEGRADED、无 repair/模型调用预算、诊断跨 attempt/跨 turn 组装、400/401/404、只读检查、历史 turn_id 回退、逐 run 截断、超大 evidence id 事件预算，以及内存 SQLite 的 Session 复验失败事件。

完整 `pytest -q` 已于 2026-12-05 执行：**357 errors，0 passed/failed 进入用例执行阶段**，全部在 `migrations/versions/52d84575eeb7_initial_schema_v2_six_tables.py` 创建 `ix_conversations_channel` 时因 `sqlite3.OperationalError: no such table: main.conversations` 失败；耗时约 159 秒。因此完整套件仍为环境阻塞，不能宣称通过。

限制：

- `tests/test_agent_finish.py` 使用完整 `conftest.py` 时，在 Alembic 初始迁移创建索引阶段报 `sqlite3.OperationalError: no such table: main.conversations`，18 个用例均未进入执行；这是 AGENTS.md 已记录的沙箱限制，不是本次断言通过。
- `tests/test_internal_agent_api.py`、`tests/test_ai_service_event_sink.py` 中依赖完整 conftest 的用例不能用 `--noconftest` 运行；本轮未将其计入通过数。需在沙箱外执行完整 `pytest`，验证 NDJSON 新事件在真实临时 SQLite/Alembic 环境中的持久化。
- 未启动 Session + AI-Service + PostgreSQL + RAG + 模型做真实端到端请求，未验证真实 token usage 字段与所选模型网关完全一致。
- 未做 Prometheus/OTel、告警、跨服务全局 trace 视图和质量指标统计。

## 7. 后续建议

1. 在正常环境补跑完整 `pytest`，重点看事件顺序、NDJSON ack、finish 和迁移一致性。
2. 用一个真实失败/修复 run 调用诊断 API，检查响应体量、敏感字段和排障可读性。
3. 若需要按模型、错误码、时间聚合，再把高频事件接入 OTel/指标系统；不要先为聚合新增大量可空列。
4. 离线质量评测和抽样语义检测另立任务，不能用本轮“事件已记录”代替回答质量验收。
