# Agent Runtime 实现（P1 + Session Service 结算前置）

> 依据：[20261203-agent-runtime-implementation-contract.md](20261203-agent-runtime-implementation-contract.md)
> 状态：已实现并测试；Agent 执行已拆为独立 AI-Service，未接入真实模型/RAG。

## 1. 范围

本次落地实施契约的第 15 节代码级设计：

- 独立 AI-Service：`ai_service/`（execute 入口、Phase Driver、规则意图、Workflow、工具、Claim 校验）；
- 双端版本化契约：`ai_service/contracts/agent.py` 为唯一真源，`feature_assistant/schemas/agent_runtime.py` 只重导出；
- 跨服务事件：`POST /internal/v1/agent/events` NDJSON + 逐条 durable ack；`GET /internal/v1/agent/runs/{run_id}/lease` 租约检查；
- `run_events` / `answer_claims` / `claim_citations` / `handoff_outbox` 四张新表与 `runs` / `citations` 扩展；
- `RunService.finish_attempt` 结算事务、at-most-once dispatch marker、EventSink 幂等与 seq 分配；
- HANDOFF outbox 领取/幂等执行；
- Worker 通过 `HttpAgentServiceClient` 调用 AI-Service，不再 import `AgentDriver`、不再直接写事件。

## 2. 公开接口

| 接口 | 说明 |
| --- | --- |
| `RunService.claim_next()` | 返回值新增 `lease_token` / `trace_id` / `owner_user_id`；`trace_id = turn_id` |
| `RunService.mark_dispatched(run_id)` | 发起 AgentRequest 前写 at-most-once marker；第二次返回 False |
| `RunService.finish_attempt(run_id, attempt_no, lease_token, outcome | execution_failure)` | 返回 `FinishResult(disposition, run_status, turn_status, next_run_id, handoff_effect_id)` |
| `RunEventService.append(event)` | 事件短事务写入；`event_id` 幂等，`(run_id, client_seq)` 冲突抛 `RunEventConflictError(409)` |
| `RunEventService.list_events(turn_id, after_seq)` | 按 turn 内 `seq` 断线重放 |
| `HandoffOutboxService.run_once()` | 领取 PENDING / 租约过期 PROCESSING，调用 `apply_agent_handoff`，幂等键 `handoff:{run_id}` |
| `HttpAgentServiceClient.execute(request)` | 调用 AI-Service `POST /v1/agent/execute`，解析 outcome/failure，区分 4xx/409/5xx/超时 |
| `ai_service.app.execute_agent` | 单 attempt 执行并返回 `AgentExecutionResult`；重复并发 run_id 返回 409 |
| `HttpEventSink.emit/emit_many` | NDJSON 上报，逐条等待 ack，同 event_id 有界重试 |
| `HttpLeaseChecker.is_cancelled` | 调用 Session 租约端点，不可确认时停止执行 |

旧 `RunService.finish(run_id, reply, error)` 已删除，唯一结算入口为 `finish_attempt`。

## 3. 输入输出与数据契约

- `AgentRequest.request_id == run_id`；`trace_id == turn_id`；`attempt_no` 由 Session Service 生成，模型不可指定。
- `AgentOutcome`：事实型（ANSWER/FEATURE_GAP/FEATURE_CHANGE）必须有 `AnswerDraft`；HANDOFF 必须有原因。
- `AnswerClaim.evidence_ids` 至少 1 个；`USER_REQUIREMENT` 只能绑定 `USER_INPUT`；`EXISTENCE` 在 MVP 拒绝；`RAG_CHUNK` 的 `trust=unverified` 拒绝。
- 成功类型字段统一为 `outcome_type`（`AgentOutcome.outcome_type` 与 `runs.outcome_type`）；`ReplyType` 枚举保留。
- `run_events` 的 turn seq 冲突自动重试 1 次（2–10ms 抖动）；`event_id` / `client_seq` 冲突不重试，直接 409。
- 落库映射：
  - `Evidence.evidence_id → citations.id`（已存在时改用新 id），`evidence_kind/trust/observed_at/tool_call_id` 写入新列；
  - `source_type` 保持既有 `KnowledgeSourceType` 语义（RAG_CHUNK→MANUAL、CATALOG_RECORD→SQL），证据类型写入 `evidence_kind`；
  - `answer_claims(run_id, claim_id/position)` 唯一；`claim_citations(answer_claim_id, citation_id)` 唯一；
  - `run_events(turn_id, seq)` 与 `(run_id, client_seq)` 唯一。
- 终态事件由 Session Service 在 finish/取消事务内写 `RUN_COMPLETED` / `RUN_FAILED` / `RUN_CANCELLED`，不依赖 AI-Service 事件。

## 4. 限制与关键取舍

1. **独立部署**：AI-Service 是独立容器/进程（8100），不连接数据库；Session Service 的 Worker 只通过 HTTP 客户端调用。
2. **真实结构化模型未就绪**：`search_knowledge` 默认 disabled，Driver 稳定返回 DEGRADED，不伪造事实回答。
3. **HANDOFF 默认只建议**：`AGENT_HANDOFF_ENABLED=false`，只保存 `handoff_reason` 与诊断，不建工单/outbox；开启后由 outbox 在事务外建单。
4. **失败耗尽统一走 outbox**：`finish_attempt` 与 `expire_stale_runs` 都只写 outbox 意图，不直接调用 `HandoffService`；开关关闭时不建单。
5. **EXISTENCE / FEATURE_GAP / FEATURE_CHANGE 关闭**：没有权威特征目录与完整 Coverage，不接受存在性 claim；契约已预留枚举。
6. **SQLite 仅测试**：`SELECT ... FOR UPDATE` 在 SQLite 退化为无操作，靠唯一约束兜底；PostgreSQL 下按 Turn 行锁分配 seq。
7. **事件背压**：`HttpEventSink` 每批最多 100 条、每行 64 KiB，await ack 后才继续；重试耗尽抛 `EventSinkFailure` 停止 Driver。
8. **seq 冲突重试**：只对同一 turn 的 seq 竞争重试一次，使用 2–10ms 随机抖动；不重试 `event_id` / `client_seq` 冲突，避免把调用方错误吞掉。
9. **取消边界**：AI-Service 在 Phase/模型/工具调用前检查租约；通道不可用时停止执行并按失败收敛，不宣称即时中断。

## 5. 实测状态

- 2026-12-04 复测：`python -m ruff check feature_assistant ai_service tests`：通过。
- 2026-12-04 复测：`python -m pytest -q`：256 passed（全部 Agent Runtime 用例 + JWT 身份签发/解码/过期/伪造头用例）。
- 迁移 `e1a2b3c4d5f6`（down_revision `b3e7d1c9a5f2`）：SQLite 临时库 upgrade / downgrade / upgrade 与 ORM 列一致性测试通过；PostgreSQL 实跑未在本环境执行。
- 未连接真实模型、真实 RAG 或飞书生产环境；真实 AI-Service 端到端联调待后续。
- 未完成项：AI-Service execute 入口的 Run/Turn/Attempt 归属预校验（评审 P1-4）仍依赖租约端点与事件 409 间接保护。
