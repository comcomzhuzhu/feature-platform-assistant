# 特征口径知识 RAG 与真实回答接入

日期：2026-12-04

## 1. 范围

复用同级独立项目 `D:\pyproject\knowledge_base` 的 BGE-M3、Milvus 和混合检索能力，新增特征口径资料转换、独立集合与只读 `/retrieve`；当前 AI-Service 接入 HTTP RAG，并实现 OpenAI 兼容的结构化 `AnswerDraftBuilder`。

不包含：生产平台实时抓取、任意 SQL、权威特征目录/特征值查询、用户级 ACL、FEATURE_GAP/FEATURE_CHANGE、自动知识回流和真实数据效果验收。

## 2. 公开接口与数据契约

### knowledge_base

- `POST :8009/retrieve`，请求：`query/top_k/feature_ref/source_types/feature_domains/resource_ids/as_of`。
- 响应：`hits[] + coverage`。hit 包含 `source_type/source_id/doc_version/title/snippet/url/domain/resource_id/visibility/trust`，并可带 `chunk_id/feature_names/aliases/owner/observed_at/metadata`。
- 独立集合：`FEATURE_CHUNKS_COLLECTION`，未配置或不存在时返回 `COLLECTION_NOT_CONFIGURED`，不回退育儿集合。
- 导入：`python -m com.shizhuang.kb.feature_knowledge.import_data {table|code|ticket}`，支持 `--dry-run`。
- 来源版本：commit、显式版本或文件 SHA-256；表格/代码/工单按 `source_id` 替换当前 chunks。
- 可信度：表格默认 trusted，草稿/待确认/废弃为 unverified；代码/SQL 为 trusted；只有已解决工单的明确 resolution 或显式 confirmed 结论可为 trusted。

详细字段、列映射、错误码和命令见 `knowledge_base/docs/2026-12-04-feature-knowledge-rag.md`。

### 当前助手

- `ai_service/retrieval.py`：`HttpRagRetrieval`，Bearer token、超时、响应大小限制、严格必需字段校验；附加 metadata 允许忽略。
- `ai_service/runtime/model_builder.py`：`OpenAICompatibleStructuredDraftBuilder`，输出 `AnswerDraft`，evidence id 只能引用本次证据。
- `ai_service/runtime/driver.py`：RAG 失败不调用模型；模型非法非重试输出可使用一次修复预算；最终仍由 ClaimVerifier 和确定性 renderer 处理。
- `ai_service/app.py`：真实 provider 装配；启动/构建时校验 RAG URL、模型 key 和生产 RAG token。
- 本次 RAG 变更本身无 Session 表结构变更、无新迁移；运行前提是既有 Agent Runtime migration `e1a2b3c4d5f6`（`run_events/answer_claims/claim_citations/outcome_type/outbox` 等）已应用，不能理解为整个项目无需迁移。citations/claims 复用既有表与状态机。
- 需求、任务和独立评审编号见 [.trae/specs/feature-knowledge-rag/](../.trae/specs/feature-knowledge-rag/spec.md)。

## 3. 配置

```text
AGENT_SEARCH_KNOWLEDGE_ENABLED=true
RAG_BASE_URL=http://<knowledge-base-host>:8009
RAG_RETRIEVAL_TOKEN=<与 RAG_RETRIEVAL_TOKEN 一致>
MODEL_PROVIDER=openai_compatible
MODEL_BASE_URL=<OpenAI 兼容 /v1>
MODEL_API_KEY=<由环境注入>
MODEL_NAME=<模型名>
AI_MODEL_JSON_MODE_ENABLED=false
```

生产启用 RAG 必须配置非占位 token。Session 与 AI-Service 共享 `.env` 配置；旧 `MODEL_TIMEOUT_SECONDS` 仍用于旧 AnswerService，Agent 使用 `AI_MODEL_TIMEOUT_SECONDS`。

## 4. 实测状态（2026-12-04）

已执行：

- `knowledge_base`：19 passed；三种脱敏样例 dry-run 成功；查询服务 OpenAPI 包含 `/retrieve`；新增模块 Ruff 检查通过。
- 当前助手：HTTP RAG、结构化模型、Driver、工具等相关测试使用 `--noconftest` 执行通过；加入 AI-Service 入口、生产配置与 claims 修复 Review R1 后合计 **127 passed**（其中内存 SQLite 结算用例验证 answer/citation/claim link 的真实 ORM 落库）。全量 `ruff check feature_assistant ai_service tests` 通过。
- 跨项目契约实测：由 `features_example.csv` 生成真实 record/hit JSON，再由当前助手 `_RagResponse` 成功校验；64 字符 SHA-256 版本和附加 metadata 均兼容。
- 内存 SQLite 使用 `Base.metadata.create_all`，不是 Alembic 迁移一致性验证。

未完成/受限：

- 当前沙箱中完整 pytest 的 Alembic 临时文件 SQLite 迁移报 `no such table: main.conversations`，与 AGENTS.md 已记录的沙箱限制一致；因此未宣称完整测试套件通过。需在沙箱外执行 `ruff check feature_assistant ai_service tests` 与 `pytest`。
- 2026-12-04 后续复测 Milvus 可达，使用独立集合 `kb_feature_knowledge_smoke_20261204` 导入 2 条脱敏样例并成功检索；默认五类来源过滤返回 2 条，目标特征排第一。未改动育儿集合。该集合仅用于冒烟，不是正式 `FEATURE_CHUNKS_COLLECTION`。
- 真实 qwen-flash 经 HTTP `/retrieve` 和完整 AgentDriver 验证得到 `ANSWER`：3 条 claims、13 个事件、服务端 `[S1]`，定义/单位/加工逻辑通过证据校验。该验证使用内存事件 Sink，不是 PostgreSQL/飞书端到端。
- 2026-12-04 使用 `knowledge_base/.env` 中已配置的 `qwen-flash`，以合成证据直接验证真实结构化模型：生成 2 条 claim，通过 verify 与 renderer，输出带 `[S1]` 的定义和单位。该验证不是完整双服务 RAG 端到端，也未使用真实内部资料。
- 未提供真实 Excel/代码/工单导出，未完成至少 10 条真实样本的 Recall@5、引用正确率与回答质量验收。
- 未启动 Session + AI-Service 双进程完成 HTTP → RAG → 模型 → PostgreSQL → 飞书/网页投递的端到端请求；真实 Driver 与内存 Sink 已单独验证。

## 5. Qoder 评审核对（2026-12-04 晚）

评审原文：[review/20261204-qoder-feature-knowledge-rag-review.md](../review/20261204-qoder-feature-knowledge-rag-review.md)。以下为对照当前代码后的核验结论，不直接沿用其评分。

| 编号 | 核对结论 | 处理 |
| --- | --- | --- |
| P1-1 feature_ref 噪声 | **成立**。原正则会把 `feature`/`Hello` 等作为候选，且知识库名称查询会改变召回候选与排序 | 已修：只提取含 `_`/`.` 的字段样式并过滤协议字段；`feature_ref` 仅作名称增强，不限制向量其他命中；同时从 query 提取名称。新增噪声/正例测试；真实 Milvus 在 `feature_ref=feature` 时仍返回并命中目标 |
| P1-2 delegation JWT 未验证 | **事实成立，但属于既有服务间信任设计，不是本轮 RAG 回归**。Session JWT 只认证 Web 用户，不做角色/ACL；AI 信任 Session 生成的 body principal | 已在 DESIGN §5/§8 明确：只验内部共享 token、不得暴露公网、需强 token 和网络限制；不宣称已验证 delegation。真正用户级 ACL 另立任务 |
| P2-1 smalltalk 带 [S1] | **成立**，属既有 UX 问题，不影响事实 grounding | 暂不顺手重构；后续改为固定问候模板并评估是否移除 USER_INPUT citation |
| P2-2 Phase 表与特殊 FINALIZE 分支 | **成立**，属既有状态机可维护性问题 | 暂不扩大修改；后续将 FINALIZE 边显式纳入表并补图校验 |
| P2-3 每事件新建 HTTP client | **成立**，属性能优化 | 暂不修改；需与 AI-Service 生命周期一起管理连接池 |
| P2-4 租约检查频繁 | **成立**，但“6–8 次/3s”是估算，不是实测延迟 | 暂不缓存租约，避免牺牲取消/ fencing 正确性；后续用指标验证后再优化 |
| P2-5 响应顶层 extra=forbid | **成立** | 已改为顶层 `extra=ignore`，hits/coverage 必需字段仍严格校验；新增 trace_id 扩展响应测试 |
| P2-6 observed_at 使用 now | **成立** | 已贯通 `/retrieve hit → RetrievalCitation → Evidence`，优先来源时间，缺失回退当前时间；新增测试 |
| P2-7 VERSION 文本校验启发式 | **成立**，当前 prompt 限定固定格式，风险可控 | 暂不扩展协议；长期改为结构化版本字段 |
| §6 迁移口径 | **成立**，原文“无新迁移”缺少前提 | 已补充依赖既有 Agent Runtime migration `e1a2b3c4d5f6` |
| §6 规格链接 | **成立** | 已在本节补充 spec 链接 |
| 验收 blocked | **基本正确**，但第 14 行“三项”漏列完整 Alembic pytest；第 5 节实际列出四项 | 以本记录和 `review.md` 为准：真实内部样本、Session/渠道 E2E、完整 pytest/Alembic、正式集合导入均未完成；脱敏 Milvus/模型/Driver 冒烟已完成 |
| 上轮 7 个 P0 | 抽查到 AgentRequest、dispatch marker、finish outcome、handoff outbox、claim renderer 等对应代码；本次未逐项重新验收历史问题 | 不把“7 个均闭合”作为本次 RAG 验收结论；历史项仍以原实施/评审记录和完整测试为准 |

核对后新增/调整测试：`test_feature_intent_ref.py`，以及 HTTP RAG 的顶层扩展字段、observed_at 用例。最终合并回归 **130 passed**，`ruff check feature_assistant ai_service tests` 通过；知识库新增测试 **19 passed**，其中检索测试 9 个通过。

## 6. 限制与后续

1. `as_of` 仅过滤可解析的资料 `updated_at`，不是历史版本快照。
2. RAG 无命中不代表特征不存在；`coverage.complete=false`，未接权威目录前禁止 gap 结论。
3. 当前权限仍是全局 `knowledge:read`，不是用户级 ACL。
4. 群聊原始消息需先整理成问题、上下文、人工结论和确认状态；未确认 answer 不会成为正式引用。
5. 下一步需用户提供真实/脱敏资料路径、列名、可用 Milvus 与模型配置，再进行 Task 8 真实验收。
