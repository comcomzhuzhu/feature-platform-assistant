# Agent Runtime 独立 AI-Service 实现评审（工作区快照）

> 状态：评审记录（归档），不是实现结论或验收报告。
> 日期：2026-12-03
> 评审对象：当前工作区未提交改动；AI-Service 已从进程内 Driver 拆分为独立服务后的快照。
> 对照依据：[20261203-agent-runtime-implementation-contract.md](20261203-agent-runtime-implementation-contract.md)，重点为 §13、§14、§15.2–§15.9、§15.11；以及 [20261203-ai-service-boundary-design.md](20261203-ai-service-boundary-design.md)。
> 评审方式：静态代码审查 + 导入探针 + Ruff；未连接真实模型、RAG、PostgreSQL 或飞书，未做跨服务端到端联调。

## 1. 实测与限制

- `python -m ruff check feature_assistant ai_service tests`：**通过**（All checks passed）。
- 尝试运行 `tests/test_agent_service_boundaries.py`：测试会话级迁移夹具在本机 SQLite 建索引时报
  `sqlite3.OperationalError: no such table: main.conversations`。这与 `AGENTS.md` 已记录的
  “沙箱内 SQLite 文件 DDL 会报 no such table；迁移、启动、pytest 需在沙箱外执行”一致。
- 因此本次**没有复跑完整 pytest**；实现记录中的“195 passed”无法在本环境独立证实，也未验证 PostgreSQL
  upgrade/downgrade/upgrade。
- 导入探针：`import ai_service.app` 后，`feature_assistant.models` 与 `feature_assistant.schemas`
  已进入 `sys.modules`，`feature_assistant.infrastructure.db` 未加载。

## 2. 总体结论

跨服务骨架基本成型：独立 `ai_service/`、execute 端点、NDJSON 事件接入、租约端点、Bearer 鉴权、
HTTP 客户端、唯一 `finish_attempt`、dispatch marker、outbox 恢复均已落地；上一轮的 outbox 卡死、
租约过期直接建单、旧 `finish` 双轨等问题已修复。

但当前**不能按 §15.9 与 §15.11.8 验收，也不能宣称“AI-Service 边界已完成”**。主要阻断点：

1. AI-Service 仍传递依赖 Session 的 ORM/配置/检索代码，导入边界测试存在漏检；
2. 用户授权、资源范围与 Evidence 版本/可见性仍未真正落地，启用真实 RAG 前不满足安全门禁；
3. 契约要求的验收测试缺口较大，且本机未取得全量测试与 PostgreSQL 迁移证据。

## 3. 上一轮问题修复确认

| 上轮问题 | 当前状态 | 证据 |
| --- | --- | --- |
| outbox 不回收过期 PROCESSING，崩溃后卡死 | 已修复 | `feature_assistant/services/handoff_outbox_service.py`：PENDING 与租约过期 PROCESSING 均可领取； attempts 达上限置 FAILED；`tests/test_handoff_outbox.py` 有恢复用例 |
| 租约过期路径直接 `HandoffService.escalate`，绕过开关/outbox | 已修复 | `feature_assistant/services/run_service.py` `expire_stale_runs`：仅 `agent_handoff_enabled=true` 时调用 `_enqueue_handoff_outbox` |
| 旧 `RunService.finish` 双轨兼容 | 已修复 | 旧方法已删除；生产代码无 `.finish(` 旧调用，唯一入口为 `finish_attempt` |
| Worker 直接 import Driver / 直接写事件 | 已修复 | `feature_assistant/worker/run_worker.py` 仅依赖契约、`HttpAgentServiceClient`、`RunService`；无 `AgentDriver`/`RunEventService` |
| 进程内执行，不符合独立 AI-Service 形态 | 形态上已修复 | 新增 `ai_service/`、`POST /v1/agent/execute`、事件与租约内部端点、独立容器与健康检查 |

## 4. 未覆盖 / 不完整 / 偏离条款（按严重程度排序）

### P0-1 AI-Service 的导入边界实质不成立，边界测试漏检

**违反**：§15.11.6.3、§15.11.8.6。

`ai_service` 仍直接导入：

- `feature_assistant.common.settings`（`ai_service/app.py`、`runtime/driver.py`、`runtime/tools.py`、`runtime/workflows.py`）；
- `feature_assistant.common.utils`（`runtime/driver.py`、`runtime/tools.py`）；
- `feature_assistant.infrastructure.retrieval`（`runtime/tools.py`）；
- `feature_assistant.schemas`（`runtime/tools.py` 的 `Citation`）。

其中 `feature_assistant.schemas` 导入 `feature_assistant.models.enums` 时会先执行
`feature_assistant/models/__init__.py`，从而加载全部 ORM 模型。导入探针已证实
`feature_assistant.models in sys.modules == True`。虽然 `infrastructure.db` 尚未加载、不会立即连库，
但“AI-Service 不依赖 Session 模型/服务/持久化包”的代码边界已被突破。

`tests/test_agent_service_boundaries.py` 只扫描
`feature_assistant.models`、`feature_assistant.services`、`feature_assistant.infrastructure.db`、
`feature_assistant.worker` 四个字符串，未禁止 `feature_assistant.schemas`、
`feature_assistant.infrastructure.retrieval`、`feature_assistant.common.*`，也不检查传递导入，
因此当前边界测试通过并不能证明契约成立。

**建议**：

1. 将 AI-Service 需要的配置、ID/时间工具、检索端口与 Citation 归一化逻辑下沉到 `ai_service` 自有模块，
   或抽到不依赖 ORM 的共享契约/基础包；
2. 边界测试改为基于真实导入（子进程 `import ai_service.app` 后检查 `sys.modules`）或静态依赖图，
   覆盖传递依赖；
3. 明确共享代码白名单，避免“只禁四个前缀”的字符串扫描。

### P0-2 用户授权、资源范围与证据元数据未落地

**违反**：§3.7、§5.2、§13.6、§13.10.4、§14.6、§15.2.1。

- `feature_assistant/agent/execution.py` 固定生成 `permission_codes=[]`、空 `RequestScope`，
  未从 Session 授权层带入用户权限、可访问资源、允许来源类型。
- `kb_read_v1` 资源策略在默认注册表中恒为 `True`；检索调用没有按 source_type/domain/visibility
  注入服务端过滤，模型与请求范围均未形成有效约束。
- `feature_assistant/services/run_service.py` 在落库时把缺失的 `source_version` 写成
  `"UNVERSIONED"`，把 `visibility` 固定写成 `"INTERNAL"`；`verify_outcome` 不校验版本与可见性。
- 冻结的 `Evidence` 模型本身没有 `visibility`、`source_type` 字段，无法传递/校验这些元数据。

当前 `search_knowledge` 默认 disabled，因此尚未产生实际越权检索或伪造引用；但在启用真实 RAG
或任何权威工具前，这是必须关闭的安全阻断项。契约明确禁止用伪造版本填充，也要求来源缺少稳定
`source_id/doc_version/visibility/trust` 时不得进入正式引用。

### P0-3 §15.9 / §15.11.8 验收测试缺口大，且缺少可复现的全量与迁移证据

已覆盖：契约重导出、Worker 不导入 Driver、execute 的 200/401/422/409、事件幂等/payload 冲突/非法行、
租约 active/404、客户端 4xx/5xx/超时、outbox 恢复与幂等等。

以下明确要求缺少测试或证据：

- golden fixture 与双端 `model_json_schema()` 完全一致（§15.11.6.2、§15.11.8.6）；
- 事件端点多行 ack 顺序、超过 100 条、单行超过 64 KiB、DB 失败 503 且无 `accepted`
  （§15.11.2、§15.11.8.2）；
- 租约 `active=false` 时停止新调用且不发送 `RUN_CANCELLED`；租约端点不可用时按失败收敛
  （§15.11.5、§15.11.8.5）；
- Worker dispatch marker 对同一 run 至多一次真实 HTTP 请求、重启不重发（§15.11.8.4）；
- Fake Adapter FT-01～FT-20 中的 RESPONSE_TOO_LARGE、Coverage 不完整、ToolUsage、
  同 attempt 重放、Fake/Real 一致性等（§15.8、§15.9.8）；
- finish 的 CLARIFY/DECLINE、DB rollback、租约恰好过期、Turn 已 FAILED 等分支（§15.9.4）；
- 迁移 downgrade/upgrade/upgrade 与 PostgreSQL 实跑（§15.9.2）；
- 全量 `pytest` 实跑结果（§15.9.9、§15.11.8.7）。

### P1-1 非法 execute 响应被当作“等待租约”，不符合不可重试故障语义

**违反**：§15.11.4.2。

`HttpAgentServiceClient` 对 `AgentExecutionResult` 校验失败（outcome/failure 同时为空或同时非空）
抛出普通 `AgentServiceError`；Worker 对该异常只记录日志并等待租约。契约要求按**不可重试执行故障**
结算，避免确定性协议错误白等一个租约周期。

位置：`feature_assistant/services/agent_client.py`、`feature_assistant/worker/run_worker.py`。

### P1-2 已终结 attempt 的迟到事件仍会进入 turn 事件流

**违反**：§4.2、§13.1。

`RunEventService._append` 只校验 `run.turn_id/attempt_no` 归属，不检查 Run 是否已终结、
attempt 是否仍有效。旧 attempt 迟到事件仍会分配新的 turn 级 `seq`，并出现在
`list_events(turn_id, after_seq)` 中。契约要求迟到事件不得改变终态、不得进入用户可见事件流
（可仅写内部诊断）。当前也缺少“迟到事件”测试。

### P1-3 租约过期收敛路径缺少权威终态事件

**违反**：§14.4。

`expire_stale_runs` 将 Run 置为 `EXPIRED`、Turn 置为 `QUEUED/FAILED`，必要时创建新 attempt
或写 handoff outbox，但没有写 `RUN_FAILED` 或 `RUN_CANCELLED`。事件流中旧 attempt 可能只有
进度事件而没有终态。契约要求 Session Service 在失败/重试状态提交时写权威 `RUN_FAILED`。

### P1-4 execute 入口未显式校验请求与 Run/Turn/Conversation/Attempt 的归属

**违反**：§14.2 校验不变式 1/2、§15.2.1。

AI-Service 只通过租约端点确认 `run_id` 是否活跃；租约响应不含 `turn_id/conversation_id/attempt_no`，
无法在进入 Driver 前核对四者一致。当前错位请求通常会在第一条事件上报时被 Session 以 409 拒绝，
从而在工具调用前停止，但这是间接保护，不是契约要求的执行前校验，错误语义也不明确。

### P1-5 租约失效/不可用时未发送非权威 `EXECUTION_FAILED`

**部分违反**：§15.11.5.4/5。

`ai_service/app.py` 捕获 `AgentCancelledError` 后直接返回 `ExecutionFailure`；Driver 取消路径
不发送 `EXECUTION_FAILED`。契约要求事件通道可用时发送
`EXECUTION_FAILED{error_code=LEASE_INVALID|LEASE_CHECK_UNAVAILABLE, retryable=true}`，
且不得发送 `RUN_CANCELLED`。不影响终态正确性，但丢失诊断轨迹。

### P2-1 finish 未按契约对 Run 行加锁

**偏离**：§15.4.1。

`finish_attempt` 通过 `session.get(Run)` 读取，随后只对 Turn 行 `SELECT ... FOR UPDATE`，
没有对 Run 行加锁并在锁内复核状态/lease_token。单 worker 串行下风险较低，但与契约字面要求
不一致，也缺少与 `expire_stale_runs` 并发结算的测试。

### P2-2 Claim / Evidence 表结构的契约内部冲突未消歧

§14.7.4 要求 `answer_claims.message_id` 外键、`claim.run_id == citation.run_id`、
`claim.message_id` 为最终 assistant message 的校验；§15.3.C 的表结构没有 `message_id`。
当前实现选择 §15.3.C：`AnswerClaim` 无 `message_id`，也没有显式的同 run 绑定断言。

类似地，§13.4 的 `claim_type`、§4.4 的 `schema_version` 与可见性字段，也未出现在 §15.2/§15.3
的最终 schema 中。需要在契约中明确“§15 取代上述字段”或补齐实现，否则验收时缺少统一口径。

### P2-3 `emit_many` 重试会重发整批，而非从首个未 ack 事件继续

**违反**：§15.11.2.9。

`HttpEventSink.emit_many` 每次重试都发送完整批次，没有根据已确认的 ack 前缀裁剪。当前 Driver
实际逐条 `emit`，主流程暂不受影响，但批量接口本身不满足契约。

### P2-4 AI-Service 的生产 token 启动校验不覆盖 uvicorn 直接启动

`ai_service/main.py` 在 `python -m ai_service.main` 时校验生产环境非空 token；`ai_service/app.py`
没有 lifespan 校验。若以 `uvicorn ai_service.app:app` 部署，空 token 仍可启动（请求会 401），
不满足“非测试环境 token 为空必须拒绝启动”。Session Service 已在 lifespan 正确校验。

### P2-5 Worker 测试替身形态与契约要求不完全一致

**偏离**：§15.11.7.3。

Worker 测试使用 `tests/fake_agent_service.py` 的进程内对象，而非契约建议的进程内 ASGI 或本地假
HTTP 服务。因此结算适配有覆盖，但真实请求序列化、Bearer 头、HTTP 错误映射与 Worker 的组合
没有端到端测试。

### P2-6 Turn 输入快照与历史角色在跨服务后退化

- `build_agent_request` 未调用 `load_inputs`，`AgentRequest.inputs` 始终为空，旧的
  `[M1] ...` 输入快照不再传给 AI-Service。
- `load_history` 返回的 `Q: ... A: ...` 文本被统一包装为 `role="user"`，丢失 assistant 角色。

不影响当前占位实现，但属于既有上下文能力回退，接入真实模型前应恢复。

## 5. 契约覆盖概览

| 契约域 | 状态 |
| --- | --- |
| §15.2 双端 Pydantic schema、单一真源、`outcome_type` | 基本覆盖；golden / schema 一致性测试缺失 |
| §15.3 migration、表/索引、LEGACY 回填 | 覆盖；downgrade 与 PostgreSQL 验证缺失 |
| §15.4 finish 事务、fencing、重试、终态事件 | 大部分覆盖；Run 行锁、过期终态事件、回滚测试不完整 |
| §15.5 / §15.11.2 EventSink、NDJSON、ack、幂等 | 主链路覆盖；批次上限、503、多行顺序、前缀重试测试不足 |
| §15.6 at-most-once dispatch | 代码覆盖；真实 HTTP 重发与重启测试不足 |
| §15.7 handoff outbox 恢复与幂等 | 覆盖，较上一轮明显完善 |
| §15.8 Fake Adapter FT-01～FT-20 | 约半数覆盖，未全量 |
| §15.11.1 固定端点、健康检查、职责边界 | 覆盖 |
| §15.11.3 服务间 Bearer 鉴权 | 覆盖；AI 应用启动 fail-closed 有缺口 |
| §15.11.4 超时与故障映射 | 大部分覆盖；非法执行结果处理偏离 |
| §15.11.5 租约取消通道 | 端点与检查器覆盖；行为测试和 EXECUTION_FAILED 缺失 |
| §15.11.6 契约真源与导入边界 | 真源重导出覆盖；导入边界实质不达标 |
| §15.11.7 旧链路删除 | 基本完成；测试替身形态部分偏离 |

## 6. 验收结论与复审门禁

**结论：有条件的技术进展，不是可验收的契约完成状态。**

建议按以下顺序处理后再复审：

1. **闭合架构边界（P0-1）**：移除 AI-Service 对 Session ORM/schema/检索实现/配置的依赖；
   用真实传递导入或依赖图测试守住边界。
2. **补齐安全与证据门禁（P0-2）**：Session 填充真实 principal/scope 与来源 ACL；工具执行前完成
   资源级授权；Evidence 传递并校验 visibility、稳定版本，移除 `UNVERSIONED` 与硬编码 `INTERNAL`。
3. **修复状态一致性（P1-1～P1-5）**：非法结果不可重试结算、拒绝终结 run 的迟到事件、过期路径补
   终态事件、execute 入口校验归属、补发 `EXECUTION_FAILED`。
4. **补齐验收证据（P0-3）**：至少覆盖 §15.11.8 全部 7 项、§15.9 的 finish/migration 项与 FT 清单；
   在 PostgreSQL 上验证 upgrade/downgrade/upgrade；在可运行环境执行完整 pytest，并以真实输出更新
   `discuss/20261203-agent-runtime-implementation.md` 的实测状态。
5. **消歧契约**：明确 §15.2/§15.3 对 §13.4、§14.7.4、§4.4 中 `message_id`、`claim_type`、
   `schema_version`、visibility 等字段的取代关系。

完成第 1、3 项并补齐第 4 项后，可重新评估“有条件通过”；在启用真实 RAG/权威工具前，
第 2 项必须单独验收。
