# Qoder 评审：特征口径知识 RAG 与真实回答接入（AI-Service）

> 评审人：Qoder
> 日期：2026-12-04
> 评审对象：`discuss/20261204-feature-knowledge-rag.md` 及其 AI-Service 代码实现
> 配套阅读：`.trae/specs/feature-knowledge-rag/{spec,tasks,review}.md`、`knowledge_base/docs/2026-12-04-feature-knowledge-rag.md`
> 性质：独立代码 + 文档评审；未修改业务代码、数据库或迁移。
> 核验方式：本机逐文件阅读 `ai_service/` 与 Session 侧接入点；未运行完整 pytest（沙箱 SQLite DDL 限制），未做真实资料端到端验收。

## 1. 总体结论

**代码评审：有条件通过（conditional pass）。** 实现质量高，安全边界、 fail-closed、claim 级 grounding 与 MVP 能力收缩都落到了代码，且把上一轮实施契约评审的 7 个 P0 基本闭合。

**生产验收：blocked。** 不是代码缺陷，而是三项外部条件未满足：真实资料 Recall/引用质量评测（CP-U1）、Session+AI+PostgreSQL+飞书/网页完整端到端、沙箱外完整 Alembic pytest。这三项不能用局部测试或内存 Sink 冒烟替代。

评分（10 分制）：

| 维度 | 分数 |
| --- | ---: |
| 架构与分层 | 9.0 |
| 安全与 fail-closed | 8.5 |
| 契约一致性 | 8.5 |
| 证据/引用正确性 | 8.0 |
| 检索召回质量（未实测） | 6.0 |
| 可观测与性能 | 7.0 |
| 文档与验收证据 | 7.5 |

## 2. 上一轮实施契约 P0 的闭合核对

| 上轮 P0 | 实现证据 | 判定 |
| --- | --- | --- |
| P0-1 AgentRequest 未定义 | `contracts/agent.py:104-124` 含 request_id/trace_id/run_id/attempt_no/conversation_id/principal/scope/deadline/cancellation_ref | 闭合 |
| P0-2 同 attempt 重试撞 client_seq | Session `run_service.py:498-512` `mark_dispatched` at-most-once marker + AI `attempt_registry.py` 进程内拒重入；一 attempt 一次 HTTP 执行 | 闭合 |
| P0-3 ReplyType 状态/存储映射 | Session `run_service.py:752` `run.outcome_type` 落库；`finish_attempt` 按 outcome 分流；migration `e1a2b3c4d5f6` | 闭合 |
| P0-4 终端事件与 finish 顺序 | `contracts/agent.py:377` `SESSION_TERMINAL_EVENTS` 由 Session 写；AI 只发 `EXECUTION_FINISHED`（`driver.py:592-597`） | 闭合 |
| P0-5 HANDOFF 副作用入事务 | `run_service.py:764,888` HANDOFF 意图在 finish 事务内写 outbox，实际转人工事务外执行 | 闭合 |
| P0-6 ToolSpec 缺权限元数据 | `contracts/agent.py:202-213` required_permissions/resource_policy_id/risk_level；`tools.py:108-117` 执行前校验 | 闭合 |
| P0-7 answer/claim 渲染关系 | `claims.py:230-259` 确定性 renderer，answer 由 claims 渲染；模型 closing 忽略（`claims.py:42-59`） | 闭合 |

结论：上轮 P0 均已落到代码，不是仅停留在文档。

## 3. 做得好的地方

1. **纯核心共享校验**：`contracts/claims.py` 无 IO/ORM，AI 执行侧与 Session 结算侧共用，避免两套规则漂移。
2. **RAG 失败绝不伪装空知识**：`retrieval.py:204-214` 非 2xx/非法响应转稳定 ToolStatus；`tools.py:149-152` OK 但空证据转 `EMPTY_OK_RESULT`；401/403 → DENIED 不降级。
3. **deadline 收缩**：`retrieval.py:222-233`、`model_builder.py:159-166` 单次调用受剩余预算约束并预留收尾时间（I-3 修复）。
4. **VERSION claim 正文校验**：`claims.py:177-204` 剥离固定前缀后要求余量为空，堵住“真实引用 + 编造版本号”（I-2 修复）。
5. **MVP 硬边界**：`claims.py:79-82,137-141` 拒绝 FEATURE_GAP/CHANGE/EXISTENCE；`tools.py:373-406` query_feature 永远 NOT_IMPLEMENTED；`workflows.py:96-98` business_query 禁用。
6. **引用标记服务端独占**：`claims.py:47-53` 剥离模型自带 `[S#]` 与 URL，renderer 重新编号。
7. **生产配置 fail-closed**：`settings.py:61-83` 启用 RAG/模型必须真实配置，生产拒绝占位 token。
8. **prompt injection 防御**：`model_builder.py:184-199` 明确证据为不可信数据，unverified 只能转述不能写成事实。
9. **租约 fail-closed**：`cancellation.py:91-93` 租约端点不可用时按取消处理，停止后续调用。

## 4. 新发现问题

### P1（建议上线前处理）

**P1-1 feature_ref 抽取噪声会污染检索过滤。**
`intent.py:50,134-137` 用 `[A-Za-z_][A-Za-z0-9_.]{2,80}` 取第一个标识符样 token 作为 feature_ref；`driver.py:435-439` 既把它拼进 query 又作为 `feature_ref` 过滤下发。混合中英文问题里 “feature”“user_”“Hello” 等都可能被当成特征名，服务端按 feature_ref 过滤后可能把真实命中全部滤掉，造成假 EMPTY。这直接影响 CP-U1 召回质量。建议：feature_ref 仅在明确特征名/ID 模式时抽取，或只作为 query 增强不作为硬过滤；并补“噪声 feature_ref 不应清空命中”的回归用例。

**P1-2 AI-Service 不校验 delegation JWT，信任请求体 principal。**
`app.py:84-93` 仅用共享 `internal_service_token` 鉴权；`AgentRequest.principal`（含 permission_codes）来自请求体，AI 侧不做 JWT 验证（`contracts/agent.py:88-94` 的 delegation_ref/credential_ref 未被校验）。这与 boundary 设计“身份只来自已验证 JWT、不信任 body”有偏差。当前作为内网共享 token 的信任简化可接受，但必须：(a) 在文档显式记录该偏差与信任边界；(b) 确保 Session 侧 principal 由已验证身份生成（`20261204-jwt-identity.md` 已在 HTTP 入口做 HS256）；(c) 生产共享 token 强度与轮换有保障。否则一旦 Session 配置错误，AI 会无条件信任 body 权限。

### P2（可后续优化）

**P2-1 smalltalk 渲染出带引用的事实 claim，UX 怪异。**
`driver.py:522-550` 对问候生成 `USER_REQUIREMENT` claim “用户发送了问候。” 并绑定 USER_INPUT 证据，renderer 会输出 “用户发送了问候。[S1]” + 收尾。用户说“你好”却看到一条带 [S1] 的“事实”，不自然。建议 smalltalk 直接返回服务端固定问候模板，不构造事实 claim。

**P2-2 Phase 转移表与运行时断言不一致。**
`phases.py:30` 静态表 `DECIDE → {VERIFY}`，但 `phases.py:43-45` 的 `assert_transition` 允许任意非 DONE → FINALIZE。运行时实际走 DECIDE→FINALIZE（`driver.py:279-285`），靠隐藏 override 而非表本身。违背“相位是数据、表是唯一事实源”原则。建议把 FINALIZE 显式加入所有非 DONE 相机的允许集，删除特殊分支，让 `validate_phase_graph` 校验的就是真实运行图。

**P2-3 每次事件新建 HTTP client。**
`event_sink.py:55` 未注入 client 时每条事件新建/关闭 AsyncClient；`app.py:54-57` 的 `build_event_sink` 未复用 client。单 run 约 13 事件即 13 次 TCP 建连。建议进程级复用 client（注入或 lifespan 管理）。

**P2-4 租约检查频率偏高。**
`driver.py` 在每次 `_change_phase`/`_build_draft`/`_gather_knowledge` 都调 `_check_cancelled`，每次是一个 3s 超时的 HTTP GET（`cancellation.py:39-82`）。单 run 可能 6–8 次租约请求，既增延迟也增 Session 负载，且占用 20s 预算。建议短 TTL 缓存租约快照或降低检查频率（保留工具/模型调用前检查即可）。

**P2-5 RAG 响应包络 extra=forbid 的前向兼容风险。**
`retrieval.py:63` `_RagResponse` 顶层 `extra="forbid"`，而 hit 级 `extra="ignore"`。文档称“附加 metadata 允许忽略”，但只在 hit 级成立；knowledge_base 若新增顶层字段（如 trace_id）会使整包校验失败 → RAG_INVALID_RESPONSE。建议包络也 `extra="ignore"` 或显式版本化契约。

**P2-6 Evidence.observed_at 用归一化时间而非来源时间。**
`tools.py:332` `observed_at=utcnow()`，丢弃 RAG hit 可能携带的来源观测时间，削弱证据时间溯源。建议优先采用来源 observed_at，缺失再回退 now。

**P2-7 VERSION 校验为启发式，措辞敏感。**
`claims.py:194-199` 靠固定前缀/连接词剥离判断余量，合法但稍复杂的表述（如带快照日期括号）会被误拒。当前 prompt 已约束模型只写“资料版本为 <version>”，风险可控；长期建议 VERSION claim 用结构化版本字段而非自由文本校验。

## 5. 验收缺口（生产门禁，非代码 fail）

1. **CP-U1 真实资料质量未评分**：缺至少 10 条真实/脱敏样本的 Recall@5、引用正确率、回答质量；`review.md` 该项未评分，门槛 >=4。P1-1 的 feature_ref 噪声会直接影响此项，建议先修再测。
2. **完整端到端未做**：真实 qwen-flash + AgentDriver 冒烟用内存 Sink（`主文档 §4`），未启动 Session+AI 双进程跑 HTTP→RAG→模型→PostgreSQL→飞书/网页。需补一次真实双服务端到端。
3. **沙箱外完整 pytest 未跑**：`主文档 §4` 明确 Alembic 临时 SQLite 在沙箱报 `no such table`，127 passed 含 `--noconftest` 子集。需在沙箱外执行 `ruff check feature_assistant ai_service tests` 与完整 `pytest`，并跑 `alembic upgrade head` 一致性。
4. **Milvus 冒烟集合非正式集合**：`kb_feature_knowledge_smoke_20261204` 仅冒烟，正式 `FEATURE_CHUNKS_COLLECTION` 未导入真实资料。

## 6. 文档口径核对

- 主文档“无 Session 表结构变更、无新迁移”**仅就本次 RAG 变更自身成立**：`run_events/answer_claims/claim_citations/outcome_type/outbox` 来自先前的 agent-runtime migration `e1a2b3c4d5f6`，本次 RAG 复用既有表。读者不应理解为“整体无需迁移”。建议在 §2 补一句“依赖 agent-runtime migration 已应用”。
- 主文档与 `review.md` 对“已实测/未完成”的区分诚实，未把内存 Sink 冒烟冒充端到端，符合项目核验规范。
- `spec/tasks/review` 位于 `.trae/specs/feature-knowledge-rag/`，与 discuss 主文档分离；建议在主文档 §1 增加指向该目录的链接，便于追溯 AC/TR 编号。

## 7. 建议与门禁

**进入生产灰度前必须：**
1. 修复 P1-1（feature_ref 噪声过滤）并补回归用例；
2. 文档化 P1-2 的信任边界偏差，确认 Session principal 来源与共享 token 治理；
3. 沙箱外跑通完整 ruff + pytest + alembic 一致性；
4. 完成一次真实双服务端到端（含 PostgreSQL 落库与渠道投递）；
5. 提供 >=10 条真实/脱敏样本，CP-U1 评分 >=4，重点看 FEATURE_GAP 误报与引用正确率。

**可并行优化（不阻塞）：** P2-1～P2-7。

**结论：** 代码实现达到可评审通过水准，上轮 P0 已闭合；但生产验收 blocked 于真实数据评测、完整端到端与沙箱外测试三项外部条件。先修 P1-1/P1-2，再补齐验收证据，方可灰度。
