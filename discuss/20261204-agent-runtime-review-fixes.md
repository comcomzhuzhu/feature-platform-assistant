# Agent Runtime 评审修复记录（2026-12-04）

> 状态：已实施并测试；对应评审 [20261203-agent-runtime-ai-service-review.md](20261203-agent-runtime-ai-service-review.md)。
> 依据：[20261203-agent-runtime-implementation-contract.md](20261203-agent-runtime-implementation-contract.md) §15.2、§15.2.1、§15.9、§15.11。
> 范围：仅修复评审指出的边界、安全门禁、状态一致性与验收测试缺口；不改变既有 HTTP 端点与数据库表结构。

## 1. 修复项

| 评审项 | 处理 | 关键位置 |
| --- | --- | --- |
| P0-1 AI-Service 导入边界不成立 | AI-Service 改用自有 `settings/utils/retrieval`，源码不再出现 `feature_assistant`；边界测试改为子进程真实导入全部 `ai_service` 模块并检查 `sys.modules` | `ai_service/settings.py`、`ai_service/utils.py`、`ai_service/retrieval.py`、`tests/test_agent_service_boundaries.py` |
| P0-2 授权、范围与证据元数据未落地 | `Evidence` 增加 `source_type/visibility`；Session 注入默认权限码与来源范围；`kb_read_v1` 要求 `knowledge:read`；检索按来源类型与 `RESTRICTED` 可见性过滤；事实 claim 必须有稳定 `source_version` 且拒绝 `RESTRICTED`；`citations` 按证据元数据落库 | `ai_service/contracts/agent.py`、`ai_service/runtime/claims.py`、`ai_service/runtime/tools.py`、`feature_assistant/agent/execution.py`、`feature_assistant/services/run_service.py` |
| P1-1 非法 execute 响应被当作等待租约 | 新增 `AgentServiceProtocolError`；Worker 按不可重试 `ExecutionFailure` 结算 | `feature_assistant/services/agent_client.py`、`feature_assistant/worker/run_worker.py` |
| P1-2 迟到事件进入事件流 | `RunEventService._append` 在非 RUNNING 的 Run 上拒绝外部事件；Session 权威终态事件保留 `allow_terminal` | `feature_assistant/services/run_event_service.py` |
| P1-3 租约过期缺权威终态事件 | `expire_stale_runs` 写 `RUN_FAILED(will_retry)` 或 `RUN_CANCELLED(TURN_TERMINAL)` | `feature_assistant/services/run_service.py` |
| P1-5 取消时缺诊断事件 | Driver 取消路径在事件通道可用时发送非权威 `EXECUTION_FAILED`，携带 `LEASE_INVALID` / `LEASE_CHECK_UNAVAILABLE` | `ai_service/runtime/driver.py` |
| P2-1 finish 未锁 Run 行 | `finish_attempt` 使用 `SELECT ... FOR UPDATE` 读取 Run 并在锁内复核状态/lease_token | `feature_assistant/services/run_service.py` |
| P2-2 契约字段冲突 | 契约文档明确 `message_id/claim_type/schema_version` 的取代关系，并把 `source_type/visibility` 写回 §15.2 | 实施契约 §15.2.1、§15.11.9 |
| P2-3 emit_many 重发整批 | 按服务端 partial `acks` 前缀裁剪，只重试未确认事件 | `ai_service/event_sink.py` |
| P2-4 uvicorn 直接启动缺 token 校验 | `ai_service.app` lifespan 在非测试环境 token 为空时拒绝启动 | `ai_service/app.py` |
| P2-6 输入快照与历史角色退化 | Worker 加载 `TurnMessage` 输入快照；`Q:/A:` 历史恢复为 user/assistant 角色 | `feature_assistant/agent/execution.py`、`feature_assistant/worker/run_worker.py` |

## 2. 公开契约与数据契约

- 无新增/删除 HTTP 端点；`POST /v1/agent/execute`、`POST /internal/v1/agent/events`、`GET /internal/v1/agent/runs/{run_id}/lease` 不变。
- `Evidence` 新增可选 `source_type: str | None` 与 `visibility: PUBLIC | INTERNAL | RESTRICTED`（默认 `INTERNAL`）。
- 事实型 claim 引用的 Evidence 必须 `source_version` 非空；`RESTRICTED` 不得进入最终回答；`USER_INPUT` 只能支撑 `USER_REQUIREMENT`。
- `citations` 落库使用 Evidence 的 `source_type/visibility/trust/source_version`，缺失 `source_type` 时按证据类型映射既有枚举，不再写 `UNVERSIONED` 或固定 `INTERNAL`。
- `AgentRequest.principal.permission_codes` 与 `AgentRequest.scope.allowed_source_types` 由 Session 配置注入；AI-Service 只能收窄，不能扩大。

## 3. 限制

1. 用户级 SSO/ACL 尚未接入：Session 目前注入配置默认权限码与来源范围；`agent_search_knowledge_enabled=false` 时不会发生真实检索。
2. 迁移只在临时 SQLite 上验证 upgrade/downgrade/upgrade；PostgreSQL 实跑未在本环境执行（用户确认后续配置数据库后再补）。
3. 未连接真实模型/RAG/飞书生产环境；真实 Adapter 仍需复用同一契约测试集。

## 4. 实测状态

- `.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests`：通过。
- `.\.venv\Scripts\python.exe -m pytest -q`：256 passed，2 warnings（JWT 与检索范围过滤用例加入后总数）。
- 新增覆盖：导入边界子进程探针、golden fixture 与双端 `model_json_schema()`、NDJSON 多行/上限/64 KiB/503、execute 取消失败映射、租约过期终态事件、迟到事件拒绝、finish CLARIFY/DECLINE/Turn FAILED/恰好过期/过期后迟到 finish/DB rollback、dispatch marker at-most-once、服务不可用重启不重发、Worker + AI-Service ASGI HTTP、权限/来源/可见性/trust 门禁、Evidence tool_call_id 关联、FT-08/09/10/15/18/19/20 相关语义、emit_many 前缀重试、lifespan fail-closed、迁移往返、execute 归属预校验（422 / inactive / unavailable）。

## 5. P1-4 补充（同日）

- 租约端点响应增加 `turn_id`、`conversation_id`、`attempt_no`，仍保持只读与短事务。
- `/v1/agent/execute` 在 acquire attempt 后、进入 Driver 前读取租约快照：
  - 快照不可用 → `200 + ExecutionFailure(LEASE_CHECK_UNAVAILABLE, retryable=true)`；
  - `active=false` → `200 + ExecutionFailure(LEASE_INVALID, retryable=true)`，只发非权威 `EXECUTION_FAILED`；
  - 归属字段不一致 → `422 {"error_code":"REQUEST_IDENTITY_MISMATCH"}`，不进入 Driver、不发事件。
- Worker 客户端解析 4xx 的 `error_code`（兼容 `detail.error_code`）；422 走既有 `AgentServiceRejected` 不可重试结算，失败码保留为 `REQUEST_IDENTITY_MISMATCH`。
- 契约同步：§15.11.5.1 响应字段、§15.11.5.8 预校验、§15.11.8.8 验收条款、§15.11.9 修订记录。

## 6. 评审残留复核（同日）

已补：

1. `RetrievalCitation` 新增必填 `trust`，Adapter 不再写死 `trust="trusted"`，避免伪造证据可信等级。
2. `ToolExecutor` 把本次 `tool_call_id` 回填到未携带该字段的 Evidence，保证 FT-01 的调用关联。
3. 新增测试：`emit_many` 按已 ack 前缀重试（P2-3）、AI-Service lifespan 生产空 token 拒绝启动（P2-4）、AI-Service 不可用后 Worker 重启不重发、租约过期后的迟到 finish 返回 STALE、下游超时映射、`AgentExecutionResult` outcome/failure 恰好一个非空。

仍需设计输入、未在本轮实现：

1. **用户级授权**：仓库只有 `dev_header`/JWT 身份解析，没有反向的“用户 → 权限码/可访问资源/业务域”ACL 数据源；[DESIGN.md](../docs/DESIGN.md) 与 [HANDOFF.md](../docs/HANDOFF.md) 把角色/ACL 列为 P1。当前 `AgentRequest.principal.permission_codes` 与 `scope` 来自配置默认值；启用真实 RAG 前需要明确用户级映射来源。
2. **检索域/资源过滤**：已按用户确认的最小方案实现（见 [20261204-retrieval-scope-filter.md](20261204-retrieval-scope-filter.md)）：命中可选携带 `domain/resource_id`，scope 非空时 fail closed，空表示不限制；用户级 ACL 数据源仍待 SSO/角色接入。
3. **FT-19 顺序重放**：AI-Service 当前只拒绝并发重复（409）；同一 run 顺序第二次请求由 Session `execution_dispatched_at` marker 在源头阻止。契约 §15.11.4.4 只定义并发 409；若要求 AI-Service 自身跨请求拒绝顺序重放，需要补充 TTL/持久化幂等设计。
4. PostgreSQL 迁移实跑按用户要求暂缓；P2-5 仅新增一个 Worker + AI-Service ASGI 端到端用例，其余存量用例仍使用进程内 Fake 客户端。
