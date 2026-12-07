# Agent Runtime 复审问题修复（2026-12-04，T1–T7）

> 状态：已实现并测试；对应任务卡 [20261204-agent-runtime-fix-task-card.md](20261204-agent-runtime-fix-task-card.md) 与完整评审 [20261204-agent-runtime-full-review.md](20261204-agent-runtime-full-review.md)。
> 契约依据：[20261203-agent-runtime-implementation-contract.md](20261203-agent-runtime-implementation-contract.md) §13.7、§14.7.6、§15.2.1、§15.4、§15.7、§15.9、§15.11。
> 范围：只修代码/部署问题；未接入真实模型、RAG、用户 ACL、特征目录。

## 1. T1 自由文本绕过 claim 与状态模板

- ANSWER 只渲染已验证 claims；`AnswerDraft.closing` 仅接受服务端白名单固定文案，其余丢弃。
- CLARIFY 只输出结构化澄清问题。
- DEGRADED/DECLINE/HANDOFF 使用服务端固定模板，忽略 `diagnostics.message`。
- 模型文本中的 `[S#]` 与 URL 在渲染前移除；引用标记只由 renderer 生成。
- HANDOFF 首次回答只表达“建议转人工”，outbox 成功后的 `handoff_notice` 才允许“已转人工”。

## 2. T2 `source_type` 校验

- finish 前校验 `Evidence.source_type` 属于既有 `KnowledgeSourceType` 且 ≤ `citations.source_type` 列宽（20）。
- 非法值按 `ClaimVerificationError("INVALID_SOURCE_TYPE")` 走不可重试失败，不写 message/citation/claim。
- `source_type=None` 仍按 `EvidenceKind` 映射。

## 3. T3 handoff outbox fencing

- 领取后以 `status=PROCESSING + attempts=<本次领取值>` 作为所有权版本。
- 执行前确认所有权；SUCCEEDED 与 PENDING/FAILED 回写都带同一条件，rowcount != 1 时放弃 outbox 更新并 warning。
- 副作用已产生的业务数据不回滚/删除，重复执行依赖 `handoff:{run_id}` 与活跃工单复用。

## 4. T4 生产配置与启动校验

- 删除 `.env.production.example` 的“实际配置:”重复段，只保留一份 KEY=VALUE。
- 新增 `validate_production_settings`（Session/AI-Service）：
  - `INTERNAL_SERVICE_TOKEN`、`JWT_SECRET`、`DATABASE_URL` 不能为空或含 `CHANGE_ME`；
  - 生产 `JWT_ISSUE_ENABLED` 必须为 false。
- 模板本身仍保留 `CHANGE_ME_*` 占位；未替换时生产启动失败。

## 5. T5 共享 claims 模块

- `ai_service/runtime/claims.py` 迁移为 `ai_service/contracts/claims.py`（纯数据、无 IO）。
- AI-Service Driver 与 Session `run_service.py` 共同依赖同一实现；`run_service.py` 不再 import `ai_service.runtime`。
- 边界测试断言两侧使用同一 `verify_outcome/render_outcome` 对象。

## 6. T6 依赖锁与事件 body 限制

- `requirements.lock` 补 `PyJWT==2.15.1`（本机实际安装版本）。
- 事件端点先检查 `Content-Length`，chunked 请求按块累计总字节；单批总上限 `100 × (64 KiB + 1)`。
- 保留 100 条、单行 64 KiB、逐事件短事务、commit 后 ack、409/503 返回此前 acks。

## 7. T7 事件 payload 与投影边界

- `PHASE_CHANGED`、`TOOL_STARTED`、`TOOL_FINISHED`、`CLAIM_VERIFIED`、`EXECUTION_FINISHED`、`EXECUTION_FAILED` 校验必需 payload 字段，非法返回 400 `EVENT_INVALID`。
- `list_events` 明确标注为内部读取，不得直接作为用户 API；用户 SSE 投影白名单列为后续任务，未新增公开事件端点。
- T8（EventSink 连接复用）未做。

## 8. 接口与数据契约变化

- 无数据库迁移、无新表/列。
- 新增 `ai_service/contracts/claims.py` 作为双端共享的纯校验/渲染模块。
- 事件端点新增总字节上限与 payload 校验；响应错误码仍为 `EVENT_INVALID`。
- 生产启动 fail-closed 规则见 T4；开发/测试环境不受影响。

## 9. 实测状态

- `.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests`：通过。
- `.\.venv\Scripts\python.exe -m pytest -q`：281 passed，2 warnings（第三方 DeprecationWarning）。
- `pip install --dry-run --no-index -r requirements.txt -c requirements.lock`：解析通过（PyJWT 2.15.1 已锁定）。
- 本机未提供 PostgreSQL，未执行 PG upgrade/downgrade/upgrade；SQLite 迁移往返测试通过。
- 未做真实双进程联调、真实模型/RAG/ACL、评测与性能基准。

## 10. 未完成 / 后续

1. T8 EventSink 连接复用（P3）。
2. 用户级 ACL 数据源与角色映射。
3. 用户事件 SSE 投影白名单与公开端点（需鉴权设计）。
4. PostgreSQL 迁移实跑与真实双进程联调。
