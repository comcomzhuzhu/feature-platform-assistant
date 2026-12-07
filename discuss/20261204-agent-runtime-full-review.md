# Agent Runtime 方案与实现完整度评审（2026-12-04）

> 状态：评审归档，供后续开发会话使用；不是验收通过记录。
> 评审基线：2026-12-04 当前未提交工作区快照；Git HEAD 为 `d94ae76`，大量实现仍未提交。
> 对照方案：[20261203-agent-runtime-implementation-contract.md](20261203-agent-runtime-implementation-contract.md)，重点为 §8–§10、§13–§15、§15.11；上位边界见 [20261203-ai-service-boundary-design.md](20261203-ai-service-boundary-design.md)。
> 配套任务卡：[20261204-agent-runtime-fix-task-card.md](20261204-agent-runtime-fix-task-card.md)。

## 1. 本次核验范围与限制

已核验：

- 方案各阶段目标、字段与验收条款；
- `ai_service/` 的 execute、Driver、工具、Claim、事件上报、租约检查；
- `feature_assistant/` 的 Worker、Agent client、内部事件/租约 API、`RunService.finish_attempt`、`RunEventService`、handoff outbox、JWT 身份；
- ORM、Alembic migration、部署模板与依赖；
- 测试清单、golden fixture、实现/修复记录。

实际执行：

- `python -m ruff check feature_assistant ai_service tests`：通过。
- `python -m pytest --collect-only -q`：收集到 256 个测试。
- 完整 pytest 在本沙箱仍因 SQLite DDL 限制失败：
  `sqlite3.OperationalError: no such table: main.conversations`。
  该限制已记录在 `AGENTS.md`，因此本次不能证明 256 个测试实际全部通过。
- 导入探针确认：`import feature_assistant.worker.run_worker` 不会加载
  `ai_service.runtime.driver`，但会加载 `ai_service.runtime.claims`。
- 未连接真实模型、RAG、PostgreSQL、飞书，未做跨服务真实进程联调或性能压测。

## 2. 总体判断

**独立 AI-Service 的技术主链路已基本成型，但完整 MVP 业务闭环和上线门禁尚未完成。**

分三种验收口径：

| 验收口径 | 结论 |
| --- | --- |
| P1 Runtime、跨服务协议、事件与结算骨架 | 基本完成；仍有若干正确性、安全和部署问题需要修复 |
| RAG 知识问答、特征咨询、需求草拟、可信引用 | 未完成；真实 AnswerDraft 模型与真实 RAG 均未接入，feature_requirement 没有专门业务输出 |
| 生产上线 / 灰度 | 不通过；用户级 ACL、PostgreSQL 迁移验证、真实端到端、评测集、性能基准均未闭环 |

上一轮重点问题中，以下已得到实质修复：

- AI-Service 不再导入任何 `feature_assistant.*`，并新增子进程传递导入测试；
- `Evidence` 增加 `source_type/visibility`，事实 claim 要求稳定 `source_version`，拒绝 `RESTRICTED`；
- 非法 execute 响应按不可重试协议错误结算；
- 终结 Run 的迟到外部事件被拒绝；
- 租约过期路径补写 `RUN_FAILED/RUN_CANCELLED`；
- `finish_attempt` 已对 Run 使用 `SELECT ... FOR UPDATE`；
- execute 入口校验 run/turn/conversation/attempt 归属；
- outbox 可回收过期 `PROCESSING`；
- `emit_many` 支持按已确认前缀重试；
- Worker 恢复输入快照与 Q/A 历史角色；
- 契约已明确 `message_id/claim_type/schema_version` 的取代关系。

## 3. 方案本身的问题

1. **多版本文档仍有冲突。** §13.2 的 `display_text/usage/gap_candidate`、§3.6 的 Coverage、
   §13.5 的检索输入，与 §15.2 的最终 Pydantic 定义并不完全一致。虽然后节优先，但评审和验收时
   仍应先明确“§15.2/§15.3/§15.11 为最终口径，早期同名定义仅保留历史”。
2. **“Runtime 完成”与“业务能力完成”混在一起。** 实现记录中的“已实现并测试”主要证明骨架和
   Fake/占位链路，不代表真实知识问答、需求草拟或生产可用。
3. **用户级 ACL 只有占位设计。** 当前权限码和来源范围来自全局配置；JWT 只解决“用户是谁”，
   没有“用户能访问哪些域/资源/文档”的权威数据源。
4. **评测与性能门禁尚无产物。** 50–100 条匿名标注样本、指标定义/计算脚本、质量阈值、
   单 worker p50/p95、队列等待和积压恢复基准均未交付。阈值可以 TBD，但指标与样本 schema
   应先冻结。
5. **真实工具安全仍停留在注册表层。** `allowed_hosts`、响应大小、HTTP 超时、重定向拒绝等
   尚无真实 HTTP Adapter 执行；不能把 `map_http_status` 和 Fake Adapter 测试等同于完整工具安全。

## 4. 功能完成度

| 能力 | 状态 | 事实依据 / 缺口 |
| --- | --- | --- |
| Phase、意图、Workflow 骨架 | 基本完成 | 状态图、规则分类、静态注册表、GATHER/REPAIR 次数限制已实现 |
| execute、409、归属预校验、错误映射 | 基本完成 | 并发重复 run 返回 409；租约快照校验四元归属；4xx/5xx/超时分类 |
| RunEvent 幂等、seq、after_seq | 基本完成 | event_id 幂等、turn seq、client_seq 冲突、迟到事件拒绝；尚无用户 SSE 投影 |
| finish 事务与 attempt 重试 | 大部分完成 | message/citation/claim/终态事件/outbox 同事务；仍有来源字段与模板问题 |
| Claim × Evidence | 框架完成 | 类型、版本、RESTRICTED、伪造 evidence id、重复 ID 等校验已具备；自由文本 closing 可绕过 claim 覆盖 |
| HANDOFF outbox | 大部分完成 | 过期租约可回收、幂等键、事务外执行；缺旧执行者 fencing |
| 真实 RAG | 未完成 | `PlaceholderRetrieval` 返回空列表；没有真实 Provider |
| 结构化 AnswerDraft 模型 | 未完成 | `NullDraftBuilder` 永远返回 `None`，打开 RAG 后也只会安全 DEGRADED |
| feature_requirement / gap_candidate | 基本未实现 | 只有意图与 Workflow 名称；没有需求草案、候选缺口结构或确认建单链路 |
| query_feature / 权威目录 | 仅契约占位 | disabled + NOT_IMPLEMENTED；无 Coverage 完整性与真实目录能力 |
| 用户级权限与资源 ACL | 未完成 | 全局默认权限，所有用户相同；JWT 不携带角色/域/资源声明 |
| 评测、性能、PostgreSQL 迁移验证 | 未完成 | 有 SQLite 迁移往返测试和 golden fixture；无 PostgreSQL 实跑、评测集和基准报告 |

## 5. 已确认的代码问题

### R1（高）自由文本可绕过 claim 与服务端模板约束

**违反**：§13.9、§14.7.6、§15.2.1 的安全语义。

- `ai_service/runtime/claims.py` 的 `_render_factual` 会把 `outcome.draft.closing` 直接追加到答案；
  closing 不对应任何 claim，也不检查 URL、引用标记或事实断言。
- `render_outcome` 对 DEGRADED/DECLINE/HANDOFF 使用 `outcome.diagnostics["message"]` 原文。
  这使 AI 可以自行决定状态文案，例如在 outbox 尚未成功时声称“已转人工/人工已接手”。
- Session 的 `finish_attempt` 复用同一渲染结果，因此恶意/错误文本会直接落库并投递。

**修复方向**：

- ANSWER 只渲染 claims；closing 若保留，只能是服务端定义的固定非事实文案，否则不输出。
- CLARIFY 可使用结构化澄清问题；DEGRADED/DECLINE/HANDOFF 由 Session 按 reason code/outcome 类型
  选择固定模板，忽略 AI 提供的自由 `message`。
- 增加回归测试：closing 中包含未引用事实、URL、`[S9]`，以及 HANDOFF 声称已转派时，
  最终消息均不得出现这些内容。

### R2（高）`source_type` 长度未按数据库列约束校验

- `Evidence.source_type` 允许最长 30 字符；
- `citations.source_type` 是 `VARCHAR(20)`；
- `_settle_outcome` 直接写入 `evidence.source_type`，没有枚举/长度校验。

PostgreSQL 下，21–30 字符的值可通过 Pydantic，却会在 finish 时导致
`value too long for type character varying(20)`，整个结算事务回滚；SQLite 不强制长度，
测试可能无法暴露。

**修复方向**：finish 前校验 source_type 属于既有 `KnowledgeSourceType` 且长度合法；
不合法按证据校验失败处理，不得触发数据库异常。若未来新增知识来源，应先扩展枚举并通过迁移
明确列长度，不能由模型自由填写。

### R3（高）handoff outbox 缺少执行者 fencing

`HandoffOutboxService._claim` 可让租约过期的 PROCESSING 被新执行者重领并递增 attempts；
但旧执行者结束后：

- 成功路径无条件写 `SUCCEEDED`；
- `_mark_failed` 无条件重新读取当前行并可能写回 `PENDING/FAILED`。

因此旧执行者可能覆盖新执行者状态、造成重复 handoff notice 或状态回退。

**修复方向**：以 `id + status=PROCESSING + attempts=<本次领取值>`（或新增 lock_token）作为
所有者条件；执行副作用前在事务内确认所有权，成功/失败更新都必须带同一条件，rowcount != 1 时
放弃更新。增加“旧执行者晚到的成功/失败不得覆盖新执行者”的并发测试。

### R4（中高）生产配置模板存在重复段、歧义行与已知占位密钥

`.env.production.example` 第 123 行后出现无 `=` 的“实际配置:”及第二段重复配置，且与前半段
取值不同，例如提醒时间、长连接开关。不同 env_file 解析器对重复键和无效行的处理可能不同，
应消除歧义。

另外，生产启动只检查 token/secret **非空**，因此 `CHANGE_ME_*` 这类公开占位值也能通过；
`JWT_ISSUE_ENABLED=true` 在生产误开时仍允许匿名签发任意 `sub`。

**修复方向**：

- 删除第二段重复配置和“实际配置:”行，只保留一份权威模板；
- 用 `docker compose config` 验证解析结果；
- 生产环境对已知 `CHANGE_ME_*`/空值 fail closed，并强制 `JWT_ISSUE_ENABLED=false`；
- 这些属于部署加固；其中“拒绝占位值”是对 §15.11.3.3 的增强，不是原契约明文要求。

### R5（中）Session 与 AI runtime 仍共享校验/渲染实现

`feature_assistant/services/run_service.py` 直接导入
`ai_service.runtime.claims.verify_outcome/render_outcome`。

AI-Service 不依赖 Session 的边界已经成立，但 Session 反向依赖 AI 执行实现，导致两个部署单元
共享运行时代码。它不违反 §15.11.6.4 对 **worker** 的字面限制，但不符合“Session 只依赖契约和
HTTP 客户端”的独立服务方向，也会让结算侧最终校验与执行侧校验无法独立演进。

**修复方向**：先更新契约允许的共享位置，再把无 ORM、无 Driver 依赖的确定性校验/渲染提取为
双端共享领域模块；或在 Session 侧实现独立的最终校验。不要简单复制两份后放任规则漂移。

### R6（中）PyJWT 未进入版本锁

`requirements.txt` 新增 `PyJWT>=2.8.0`，`requirements.lock` 没有 PyJWT。

Docker 使用 `-r requirements.txt -c requirements.lock`。约束文件中没有该包时通常不会导致安装失败，
但 PyJWT 不会被锁定到已验证版本，镜像构建的可复现性不足。

**修复方向**：在可安装依赖的环境重新导出/补充 lock，记录实际验证过的 PyJWT 版本；不要手工编造。

### R7（中）事件端点先完整读取 body，再检查批量上限

`internal_agent.ingest_events` 先 `await request.body()`，之后才检查 100 行和单行 64 KiB。
超大请求会在限制生效前进入内存。虽然有内部 Bearer 鉴权，仍不符合批量上限的安全目的。

**修复方向**：先检查 Content-Length 与总字节上限；对 chunked 请求按行流式读取并累计字节，
超限立即返回约定的 400 `EVENT_INVALID`，保留此前已提交事件的 acks。

### R8（中）事件 payload 缺少按 event_type 的结构化校验，用户投影未实现

`AgentEvent.payload` 是任意 dict；固定事件必需字段尚未按 §13.7/§14.4 校验，也没有敏感字段扫描。
`list_events` 直接返回 ORM 事件，没有 INTERNAL/PROGRESS/USER 白名单转换。

当前没有公开 SSE 端点，因此尚未形成实际前端泄漏；但接入 SSE 前必须完成 payload 校验和用户投影，
不能直接把 `run_events` 透传给用户。

### R9（低）EventSink 每条事件新建 HTTP client

`HttpEventSink` 每次 emit 都创建并关闭 `httpx.AsyncClient`，无法复用连接池。高频 Phase/Tool
事件下会增加建连开销。建议按 execute 请求或应用生命周期共享 client。

## 6. 不属于本轮 Bug、但阻塞业务验收的事项

1. **真实 AnswerDraft 模型**：当前 `NullDraftBuilder` 固定返回 None；没有结构化 JSON 输出、
   解析失败、一次修复和真实模型门禁。
2. **真实 RAG**：当前只有检索协议、过滤和 Fake/Placeholder；没有真实知识源、doc_version、
   visibility/trust 映射和 ACL 数据。
3. **用户级 ACL**：需要先明确“用户 → 权限码/域/资源”的权威来源，不能由实现者猜测。
4. **feature_requirement / gap_candidate**：需要产品确认需求草案格式、候选缺口生命周期及用户确认
   建单流程后再实现。
5. **权威特征目录**：没有 Coverage 完整性、权限、scope 和 owner 承诺前，不得开放 existence、
   FEATURE_GAP 或 FEATURE_CHANGE。
6. **PostgreSQL 迁移与性能/评测**：需在真实环境补 upgrade/downgrade/upgrade、p50/p95、队列等待、
   积压恢复、50–100 条样本与指标脚本。

## 7. 建议的验收顺序

1. 修复 R1–R3，堵住错误回答、结算失败与 outbox 并发覆盖；
2. 清理 R4 部署模板与生产启动校验；
3. 处理 R5–R8 的边界、依赖锁、请求限制和事件 schema；
4. 在可运行环境执行完整 pytest、Ruff、PostgreSQL 迁移往返和真实双进程联调；
5. 再单独启动“真实模型 + RAG + 用户 ACL”的业务能力阶段；
6. 最后执行评测、性能基准和灰度门禁。
