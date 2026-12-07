# 开发任务卡：Agent Runtime 复审问题修复（2026-12-04）

> 用途：交给另一个开发会话直接执行。本卡只覆盖**已确认的代码/部署问题**，不包含真实模型、RAG、
> 用户 ACL、特征目录等需要外部输入的新阶段。
> 完整证据与完成度分析：[20261204-agent-runtime-full-review.md](20261204-agent-runtime-full-review.md)。
> 唯一契约依据：[20261203-agent-runtime-implementation-contract.md](20261203-agent-runtime-implementation-contract.md)
> 的 §15.2、§15.2.1、§15.4、§15.7、§15.9、§15.11；冲突时以最新明确条款为准。

## 0. 给新会话的启动提示词（可直接复制）

```text
请在仓库 d:\pyproject\dewu-feature-platform-assistant 中执行
discuss/20261204-agent-runtime-fix-task-card.md。

先读 AGENTS.md、docs/DESIGN.md §2–§6、docs/HANDOFF.md §1–§2、
docs/CODE_GUIDE.md，以及任务卡引用的完整评审文档。当前有大量未提交改动，
不要重置、回滚或提交 Git，不要改动与任务无关的代码。

按 T1–T7 顺序修复，每项补回归测试。优先完成 T1–T4；T5–T7 可同批完成。
不要自行实现真实模型、真实 RAG、用户级 ACL、feature_requirement/gap_candidate
或权威特征目录，这些属于后续阶段。

完成后运行 ruff check feature_assistant ai_service tests 和完整 pytest。
若本机 SQLite 因 AGENTS.md 所述沙箱限制无法运行 pytest，明确记录“未实跑”及错误，
不得宣称全部通过；PostgreSQL 未提供时不要声称完成 PG 迁移验证。

按 AGENTS.md DoD 更新 discuss 变更记录和 docs/CODE_GUIDE.md 索引，
并在最终回复中给出：每项修改的文件、测试名、实际命令输出、未解决项。
```

## 1. 当前事实（避免重复排查）

- AI-Service 位于 `ai_service/`，Session 位于 `feature_assistant/`；两者通过 HTTP 通信。
- `ai_service` 已不得导入任何 `feature_assistant.*`；不要破坏该边界。
- Worker 不得导入 `AgentDriver`、`ai_service.runtime.driver` 或 `RunEventService`。
- 唯一 Run 结算入口是 `RunService.finish_attempt`；不要恢复旧 `finish`。
- 当前 `NullDraftBuilder`、`PlaceholderRetrieval` 和全局默认权限都是有意占位，不属于本卡要修复的 Bug。
- 测试数量约 256，但本沙箱只能完成 collect，不能作为“全部通过”的证据。

## 2. 必做任务

### T1 修复自由文本绕过 claim 与状态模板（P0）

**对应评审 R1。**

涉及：

- `ai_service/runtime/claims.py`：`render_outcome`、`_render_factual`、`_text_or_default`；
- `feature_assistant/services/run_service.py`：`_settle_outcome` 使用同一渲染结果；
- 必要时 `ai_service/contracts/agent.py`：明确 `AnswerDraft.closing` 的语义（优先不改 schema，
  直接忽略或只允许服务端固定 closing）。

要求：

1. ANSWER 正文只能来自已验证 claims；不得把 `draft.closing` 原样追加为事实内容。
2. 如保留 closing，只能是服务端固定、无外部事实、无 URL、无引用标记的文案；否则不输出。
3. CLARIFY 只输出一个结构化澄清问题。
4. DEGRADED / DECLINE / HANDOFF 由 **Session Service 服务端模板**按 outcome/reason code 生成；
   不得采用 `diagnostics["message"]` 作为最终用户文案。
5. HANDOFF 在 outbox 未成功前只能表达“建议转人工/将安排人工跟进”，不得出现“已转人工”
   “人工已接手”“已创建工单”等完成态断言。
6. 不得让 AI 输出 `[S#]`、source id 或 URL；引用标记仍由 renderer 根据已验证 Evidence 生成。

回归测试至少覆盖：

- closing 含未引用事实、`https://evil.example`、`[S9]` 时不会出现在最终消息；
- DEGRADED/DECLINE 的自由 `diagnostics.message` 不会覆盖服务端模板；
- HANDOFF 输入“已转人工”时，finish 后消息不含完成态措辞；
- outbox 成功后的 `handoff_notice` 才允许表达已转人工（既有行为不破坏）。

### T2 校验并约束 `citations.source_type`，避免 PG 落库失败（P0）

**对应评审 R2。**

涉及：

- `feature_assistant/services/run_service.py` `_settle_outcome`；
- `feature_assistant/models/enums.py` `KnowledgeSourceType`；
- `ai_service/contracts/agent.py` `Evidence.source_type`。

要求：

1. 在 finish 的证据校验阶段确认 source_type 是当前允许的枚举值，且满足数据库长度；
   不允许把任意 30 字符字符串直接写入 `VARCHAR(20)`。
2. 非法 source_type 按证据校验失败处理，走现有 `ClaimVerificationError` / 不可重试失败路径，
   不得触发 DB 异常、不得部分提交。
3. 不通过扩大 VARCHAR 或修改已发布历史迁移来掩盖问题。若确实需要新增来源类型，先单独更新枚举、
   契约和迁移评审，不在本任务中擅自扩展。
4. 保留“缺省 source_type 时按 EvidenceKind 映射”的既有兼容行为。

回归测试：

- `source_type="X"*21`（或 30）时 finish 返回失败结算且不写 message/citation/claim；
- 合法 `FEISHU_DOC` 等原值落库；
- source_type 为 `None` 时仍按 kind 映射。

### T3 为 handoff outbox 增加执行者 fencing（P0）

**对应评审 R3。**

涉及：`feature_assistant/services/handoff_outbox_service.py`。

要求：

1. 每次领取生成唯一 `lock_token`，或在条件更新中使用本次 `attempts` 作为版本；
   数据库已有字段不足以存 token 时，优先使用 `attempts + status + locked_until` 的乐观条件，
   不新增非必要迁移。
2. `_apply` 成功后的 `SUCCEEDED` 更新必须带当前所有权条件；不是当前持有者时不得覆盖。
3. `_mark_failed` 同样必须带所有权条件；旧执行者不得把新执行者的 PROCESSING/SUCCEEDED 改回
   PENDING/FAILED。
4. 副作用方法 `apply_agent_handoff` 可能已经提交 Ticket/Conversation/Message；若确认所有权丢失，
   不要尝试回滚或删除这些业务数据，只放弃 outbox 状态更新并记录 warning。重复执行仍须依靠
   `handoff:{run_id}` 与既有活跃工单复用来避免重复建单。
5. 保持过期 PROCESSING 回收、attempts 上限、FAILED 终态和现有幂等键语义。

回归测试：

- 模拟 worker-1 领取后租约过期，worker-2 重领；worker-2 成功后，worker-1 晚到的失败不得改变 SUCCEEDED；
- worker-1 晚到的成功不得覆盖 worker-2 的 PROCESSING/FAILED；
- 重复消费 SUCCEEDED 仍跳过，不重复建单。

### T4 清理生产配置模板并加固启动校验（P1）

**对应评审 R4。**

涉及：

- `.env.production.example`、`.env.example`（后者仅在确有同类问题时改）；
- `feature_assistant/app.py`、`ai_service/app.py` 的 lifespan；
- 必要时 `feature_assistant/common/settings.py`、`ai_service/settings.py`。

要求：

1. 删除 `.env.production.example` 中“实际配置:”及之后的重复配置段，只保留一份有效 KEY=VALUE 模板。
2. 核对前半段保留：`APP_ENV=production`、`INTERNAL_SERVICE_TOKEN`、`JWT_SECRET`、
   `AGENT_*`、`SESSION_SERVICE_URL` 等 AI-Service 与 Session 所需变量。
3. 生产环境遇到空值或已知公开占位值（至少 `CHANGE_ME_*`）时拒绝启动；开发/测试保持可用。
4. 生产环境强制 `JWT_ISSUE_ENABLED=false`；若为 true，启动失败并说明原因。
5. 不把真实密钥写入任何文件、测试或日志。

验证：配置模板可被 `docker compose --env-file .env.production.example config` 解析
（若本机无 Docker，则用 dotenv 解析并说明未执行 compose）；增加设置层/启动测试覆盖占位值与
生产签发开关。

### T5 解耦 Session 结算与 AI runtime 校验/渲染（P1）

**对应评审 R5。**

涉及：

- `feature_assistant/services/run_service.py` 对 `ai_service.runtime.claims` 的导入；
- 可选新共享模块，但必须先在变更文档说明位置与依赖方向。

要求：

1. Session 不得依赖 `ai_service.runtime.driver/tools/intent`；本任务进一步消除对
   `ai_service.runtime.claims` 的直接依赖。
2. 可选方案 A：把纯数据、无 IO 的 claim 校验与引用渲染移到双方都可依赖的契约/共享领域模块；
   方案 B：在 Session 侧实现独立最终校验与固定模板渲染。
3. 不允许复制两份规则后无同步测试；若共享，需有双端一致性测试。
4. 保持现有 `feature_assistant.schemas.agent_runtime` 只重导出唯一契约，不复制定义。

验收：`run_service.py` 不再出现 `ai_service.runtime` import；R1/T1 的安全语义在 Session 最终
结算侧同样成立。

### T6 补 PyJWT 锁文件与事件请求体限制（P1）

**对应评审 R6、R7。**

T6a：

- 在可安装依赖的环境把实际验证过的 PyJWT 版本补入 `requirements.lock`；
- 不编造版本号。若当前环境已有 PyJWT，可读取其版本并按现有 lock 格式补齐；
- 验证 Docker 的 `-r requirements.txt -c requirements.lock` 依赖解析不受影响。

T6b：

- 修改 `feature_assistant/routers/internal_agent.py`，不要在检查前 `await request.body()` 全量读入；
- 校验 Content-Length 与总字节上限；chunked 场景按行/块读取并累计，超限返回 400 `EVENT_INVALID`；
- 保留：100 条上限、单行 64 KiB、逐事件短事务 commit、成功后才 ack、409/503 响应中返回此前 acks。

测试：超过总字节的请求不会被完整处理；多行合法请求仍按顺序返回 ack；既有 400/409/503 语义不变。

### T7 明确事件 schema 与用户投影边界（P2，可只做低成本部分）

**对应评审 R8。**

1. 为 `PHASE_CHANGED`、`TOOL_STARTED`、`TOOL_FINISHED`、`CLAIM_VERIFIED`、
   `EXECUTION_FINISHED`、`EXECUTION_FAILED` 增加必需 payload 字段校验；非法事件按 400
   `EVENT_INVALID` 处理。
2. 不在本任务实现公开 SSE；但在 `RunEventService` 增加明确的投影白名单函数/注释边界：
   默认只允许安全 PHASE 文案与最终结果，TOOL/EVIDENCE/CLAIM/INTERNAL 不直接暴露给用户。
3. 若实现成本过高，至少在文档和代码接口上标明 `list_events` 是内部读取，不得直接作为用户 API
   响应，并创建后续任务；不要新增未鉴权的事件查询端点。

### T8 可选性能优化（P3，不阻塞）

**对应评审 R9。**

让 `HttpEventSink` 在 execute 请求范围内复用 `httpx.AsyncClient`，或使用应用级连接池；
确保关闭时机清晰，不引入跨事件循环共享 client 的问题。若改动影响测试注入的 client，可跳过，
只在变更记录中保留待办。

## 3. 明确不做

- 不实现真实 LLM/结构化 AnswerDraft；
- 不实现真实 RAG、知识库 ACL 或用户→权限映射；
- 不开放 `query_feature`、EXISTENCE、FEATURE_GAP、FEATURE_CHANGE；
- 不实现 feature_requirement 需求草案或 gap_candidate 生命周期；
- 不新增 SSE 公网端点、Redis/Kafka、多 worker 或调度器；
- 不修改已发布的历史 Alembic revision；当前 `e1a2b3c4d5f6` 虽仍在工作区，也优先通过输入校验
  避免 schema 变更；若必须改表，先说明理由并按项目迁移规范处理；
- 不执行 `git commit`、`git reset`、`git checkout -- .` 或部署到生产。

## 4. 完成定义（DoD）

1. T1–T4 全部有回归测试；T5–T7 按实际完成项补测试。
2. 运行：

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests
.\.venv\Scripts\python.exe -m pytest
```

3. 若 pytest 因沙箱 SQLite DDL 限制无法运行，必须在**沙箱外/正常环境**补跑；无法补跑时如实记录，
   不得写“全部通过”。
4. 不声称完成 PostgreSQL 验证，除非确实有可用 PostgreSQL 并执行了 upgrade/downgrade/upgrade。
5. 新增或更新一份 `discuss/YYYYMMDD_*.md` 修复记录，写明范围、接口/数据契约变化、限制、
   实际测试命令与结果；在 `docs/CODE_GUIDE.md` 登记。
6. 最终回复列出：已完成任务编号、修改文件、新增测试名、测试真实结果、未完成/待外部输入事项。

## 5. 建议验收清单（交给 reviewer）

- [ ] closing/diagnostics 自由文本不能产生无依据事实或“已转人工”完成态；
- [ ] 超长 source_type 不会导致 PG finish 回滚；
- [ ] 旧 outbox worker 无法覆盖新 worker 状态；
- [ ] 生产模板无重复段，占位密钥和签发开关被拒绝；
- [ ] Session 结算不再 import `ai_service.runtime`；
- [ ] PyJWT 已锁定；事件端点在读取全量 body 前/流式过程中限制大小；
- [ ] Ruff 与完整 pytest 的真实结果已记录；
- [ ] 没有把“真实模型/RAG/ACL 未实现”误报为本轮已完成。
