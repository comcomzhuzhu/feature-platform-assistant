# 文档索引（CODE GUIDE）

> 更新时间：2026-12-10
> 本文件只做索引，不记录功能细节。规范见 [AGENTS.md](../AGENTS.md)。
> `docs/` 只放与当前真实代码对应的文档；历史变更与调研放 `discuss/`，只追加不改写。

## 1. 现行文档（先读）

| 文档 | 状态 | 内容 |
| --- | --- | --- |
| [README.md](../README.md) | 现行 | 项目定位、当前状态、文档地图、快速开始、接口 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 现行 | 系统架构与模块手册：端到端消息时序、评测入口、Session/渠道/Worker/AI-Service 模块职责、数据写入顺序、失败恢复与排障入口 |
| [FEATURES.md](FEATURES.md) | 现行 | 功能地图：渠道/会话/AI-Service/RAG/部署的功能状态、代码入口、历史设计与限制；含本会话工作清单 |
| [AI_SERVICE.md](AI_SERVICE.md) | 现行 | AI-Service 当前态设计：服务边界、execute/health/metrics、新契约、LLM 理解、确定性策略、工具与执行、生成/校验/渲染、薄 runtime、事件与指标、配置、评测资产与限制 |
| [DESIGN.md](DESIGN.md) | 现行 | 总体设计 v3：分阶段范围、整体架构、飞书交互协议、功能流程、数据表、状态机、可观测规范（§13）、评测规范（§14）、参考实现、路线 |
| [HANDOFF.md](HANDOFF.md) | 现行 | 交接：已定结论、待办、后续替换点、已知坑、关键文件索引 |
| [PACKAGING.md](PACKAGING.md) | 现行 | 打包流程：前置检查、`build_deploy_zip.py` 用法、包内容/排除项、SHA256 与关键文件自检、部署覆盖与回滚、PG uid 70 / 端口绑定约束 |
| [agent-runtime-selection.md](agent-runtime-selection.md) | **已实施（R1–R7 + S1–S6，529 passed）** | ai-service 架构唯一设计文档：设计目标与硬约束、架构总览、模块与职责、契约（Understanding / ExecutionPlan / Evidence 含结构化 SOP 字段 / Claim / Outcome）、理解层（LLM 唯一意图来源）、策略层（principal→知识范围、风险分层、aspects 过滤、域外专用通道、前置门控**未启用**、handoff、计划模板）、工具（catalog / rag / **SOP 走本地手册供给不检索**、approved sources）、校验与渲染（含引用上限与结构化优先）、薄 runtime、可观测与评测、实施状态与已知遗留、风险、验收；附录 A 选型判据、附录 B 业界对照与来源 |
| [EVAL_SYSTEM.md](EVAL_SYSTEM.md) | 设计待开发 | 接口驱动评测：内部评测端点（免工单绑定、抑制出站）、粘性多消息与历史继承、金标生成脚本、Recall@5/引用正确率/无依据率/P95、一键评测与阈值门禁 |
| [OBSERVABILITY_FRONTEND.md](OBSERVABILITY_FRONTEND.md) | 设计待开发 | 前端两页：用户会话页与可观测流水线页（11 节点、状态与原因码）、pipeline 视图接口与指标统计 |
| [MODEL_HARDENING.md](MODEL_HARDENING.md) | 设计待开发 | 同供应商模型 fallback、字符估算上下文预算、字段级 claim 检查与单位别名表 |
| [CODE_GUIDE.md](CODE_GUIDE.md) | 现行 | 本索引 |

## 2. 设计与调研（现行依据）

| 文档 | 状态 | 内容 |
| --- | --- | --- |
| [20261205-ai-agent-architecture-research.md](../discuss/20261205-ai-agent-architecture-research.md) | 外部调研与适配建议（未实施） | Agent 工作流、RAG、权威特征目录、引用校验、人工接管、观测与评测；含 GitHub 作者/Star 快照和分阶段建议 |
| [20261208-project-engineering-management.md](../discuss/20261208-project-engineering-management.md) | 外部工具调研与工程治理建议（未实施） | 多会话角色分工、任务状态与交接契约、GitHub Projects/CODEOWNERS、架构/依赖/死代码/覆盖率/链接工具、文档防漂移和定期清理节奏；含 21 个工具 Star 快照与用法 |
| [20261203-agent-runtime-design.md](../discuss/20261203-agent-runtime-design.md) | 历史设计提案（部分内容已被后续裁决取代） | 原始 Runtime 方案；与最终裁决或实施契约冲突的部分不作为实现依据，保留供追溯 |
| [20261203-agent-runtime-final-decision.md](../discuss/20261203-agent-runtime-final-decision.md) | 历史设计基线（已被实施契约与当前代码取代） | 分层意图、Workflow Router、状态机、事件所有权、RAG/HTTP 工具边界、证据判定与 MVP 顺序；当前实现以 `AI_SERVICE.md` 为准 |
| [20261203-agent-runtime-implementation-contract.md](../discuss/20261203-agent-runtime-implementation-contract.md) | 实施契约（已实现，含 §15.11 跨服务协议与 §15.11.9 消歧） | 定义 AgentRequest/AgentOutcome 等 Pydantic Schema、RunEvent/claims/citations/handoff_outbox Migration、finish_attempt 事务、EventSink/EventAck、at-most-once attempt 调度、HANDOFF 恢复、独立 AI-Service 端点/NDJSON/鉴权/超时与 Fake Tool Adapter 契约测试 |
| [20261203-qoder-agent-runtime-implementation-contract-review.md](../discuss/20261203-qoder-agent-runtime-implementation-contract-review.md) | 历史评审（P0 已在后续整改中处理） | AgentRequest、同 attempt 重试、ReplyType 映射、终端事件、HANDOFF 事务、Tool 权限、answer/claim 关系 7 项；整改见 20261204 review-fixes/review2-fixes |
| [20261204-qoder-feature-knowledge-rag-review.md](../review/20261204-qoder-feature-knowledge-rag-review.md) | Qoder 评审（P1-1/P1-2 已核对修正，P2 待办） | 特征口径 RAG 评审；原 P1-1 噪声 feature_ref 已修，P1-2 信任边界已补文档；P2 优化项与真实资料/完整端到端验收仍待处理，核对结论见主变更文档 |
| [20261208-qoder-ai-service-architecture-review.md](../review/qoder/20261208-qoder-ai-service-architecture-review.md) | Qoder 评审（**部分过期**，已加更正注记） | ai-service 架构方向与功能缺口评审；架构方向结论已由 [agent-runtime-selection.md](agent-runtime-selection.md) 的目标态设计取代；P0-1「`tools.py` 硬编码 `Coverage(complete=False)`」已被 coverage 三态归一化取代；多处行号已漂移，按符号名定位 |
| [20261208-code-design-consistency-review.md](../review/20261208-code-design-consistency-review.md) | 评审（归档） | 代码↔设计一致性评审报告；结论与整改见对应 `discuss/` 变更记录 |
| [20261205-qoder-union-identity-and-disambiguation-review.md](../review/20261205-qoder-union-identity-and-disambiguation-review.md) | Qoder 评审（P1/P2 已逐条核对并整改，4 项待决策） | union_id 身份 + 特征消歧/失败评测候选两功能评审：均代码有条件通过、生产验收 BLOCKED；事件入口 fail-open、绑定回调 TOCTOU、群会话越权注入、Driver 状态不确定、导出候选字段错配；评测闭环判定为「部分基础」。整改见 [20261205-qoder-review-remediation.md](../discuss/20261205-qoder-review-remediation.md) |
| [20261203-agent-runtime-implementation-contract-review.md](../discuss/20261203-agent-runtime-implementation-contract-review.md) | 历史评审（问题已在后续版本整改） | run/attempt/seq 冲突、结果落库、claim-evidence 矩阵、citations 迁移、Tool 认证等当时缺口；当前状态以代码和 `AI_SERVICE.md` 为准 |
| [20261203-agent-runtime-ai-service-review.md](../discuss/20261203-agent-runtime-ai-service-review.md) | 实现评审（归档，2026-12-03 工作区快照） | 独立 AI-Service 后的契约复核：确认 outbox 恢复、旧 finish 删除等修复；列出导入边界、授权/证据元数据、验收测试缺口及 finish/事件/租约一致性问题，结论为暂不可按 §15.9/§15.11.8 验收 |
| [20261203-agent-runtime-final-review.md](../discuss/20261203-agent-runtime-final-review.md) | 历史评审反馈（后续已处理或明确推迟） | 可行性、实施边界、run 状态确定性、事件持久化/claim 落库/工具契约/单一 KB 等当时问题；剩余项以 HANDOFF 和 20261207 一致性审查为准 |
| [20261203-agent-routing-research.md](../discuss/20261203-agent-routing-research.md) | 外部机制调研与设计修订 | LangBot、Dify、FastGPT、Chatwoot AI Agents、OpenAI Agents SDK、LangGraph 的意图路由、Agent Loop、工具和状态隔离机制；含核验声明与本项目建议 |
| [20261203-ai-service-boundary-design.md](../discuss/20261203-ai-service-boundary-design.md) | 历史设计提案（已被 §15.11 实施契约取代） | AI-Service 边界、内部执行协议与分阶段任务；冲突部分以实施契约 §15.11 为准 |
| [20261126-vendor-ai-research.md](../discuss/20261126-vendor-ai-research.md) | 设计依据 | 厂商公开实践调研、轻量方案复核、失效顺序、最小改进 |
| [20261126-csat-handoff-timeout-research.md](../discuss/20261126-csat-handoff-timeout-research.md) | 设计依据 | Chatwoot / Zammad / FreeScout 源码调研：CSAT 时机、两段式超时、confirmed/assumed 口径与落地设计 |
| [20261126-channel-iteration-design.md](../discuss/20261126-channel-iteration-design.md) | 设计依据 | 渠道方案：飞书工单群 AI 先答、网页聊天窗、群聊交互协议、工单分类 |
| [20261126-data-model-redesign.md](../discuss/20261126-data-model-redesign.md) | 设计依据 | 会话/数据模型重设计：参考实现、取舍、迁移与不变式；最终以 DESIGN §6 为准 |
| [20261202-ticket-group-binding-design.md](../discuss/20261202-ticket-group-binding-design.md) | 设计依据（Phase 1–3 已实施；§8.6 配置行与 §15 代码快照结论已失效，就地已标注） | P0 飞书工单群：平台机器人建群回调绑定、无绑定群不建会话、仅空闲卡关单；网页聊天窗与转人工 P2；迁移仅 DDL；`summary` 非空；`group_msg` 已实测可用 |
| [20261129-multichannel-ticket-conversation-design.md](../discuss/20261129-multichannel-ticket-conversation-design.md) | 归档（已被 20261202 取代） | 原多渠道 Ticket 聚合/渠道会话隔离/网页签名令牌设计讨论与 Chatwoot 等仓库调研证据，仅存档 |
| [20261125-vendor-ai-research-initial.md](../discuss/20261125-vendor-ai-research-initial.md) | 归档 | 初期调研原始产出（未读代码），已被上一行复核文档取代 |

## 3. 变更记录（新 → 旧）

| 文档 | 内容 |
| --- | --- |
| [20261210-s9-test-coverage.md](../discuss/20261210-s9-test-coverage.md) | S9 执行：新增 3 个测试文件 / 34 例——`HttpEventSink`（NDJSON、durable ack、部分 ack、4xx 不重试/5xx 与超时重试、幂等键）、`HttpLeaseChecker`（有效/404/未激活/5xx/坏 JSON/超时）、`SharedHttpClients`（trust_env 边界、统一 close、单错不阻断）22 例；runtime 理解失败→`DEGRADED(UNDERSTANDING_UNAVAILABLE)`、工具 FAILED/DENIED/TIMEOUT 降级、§13.3 resolved_query 只影响检索、repair/tool/deadline 预算 10 例；S7 引用标记 runtime 回归 2 例；生产代码零改动，全量 581 passed |
| [20261210-s8-dead-code-cleanup.md](../discuss/20261210-s8-dead-code-cleanup.md) | S8 执行：删除 `tools/rag.py` 的 `sop_mode` 分支与两个占位常量（连带 `tools/__init__` 再导出、`test_tools_target` 占位用例、`import_sop.py` 改本地常量）、`EventType.RETRIEVAL_FINISHED`、`HttpLeaseChecker.is_cancelled`/`TraceContext.log_fields`、`agent_model_call_seconds`/`agent_tool_seconds` 两个 histogram、`settings.py` 六项无消费者配置（同步删 `AI_MODEL_*` 两个 env 条目）；`test_understanding_shadow.py` 重命名 `test_understanding_main_chain.py`；全量 547 passed（删除 1 条失效用例） |
| [20261210-s7-hard-constraints-and-contract.md](../discuss/20261210-s7-hard-constraints-and-contract.md) | S7 执行：生成层禁止项补引用标记 `[S#]`/`[S\d+]` 与结构性 Markdown，renderer 兜底剥离（合法 `[S1]` 仍由 renderer 生成、不误伤 `[注]`）；`CONTRACT_VERSION` 收敛到 `contracts/common.py` 单一真源（`2026-12-10`）；`Evidence.title` 可选 ≤255（仅 SOP_RECORD，renderer 优先 title、回退 snippet）；`sop_inconsistent` 新增 `agent_sop_inconsistent_total` 指标（仅告警不拦截）；新增 13 个测试函数（19 例），全量 548 passed |
| [20261210-task-card-s10-doc-sync.md](../discuss/20261210-task-card-s10-doc-sync.md) | 任务卡 S10（待执行，**收口卡**）：① 文档同步——AI_SERVICE.md、README.md、FEATURES.md、ARCHITECTURE.md §5、DESIGN.md、HANDOFF 标注；② 残留清理——Session 侧 RETRIEVAL_FINISHED 死规则（不得误删仍在用的 RAG_RETRIEVAL_FINISHED）、ai-service TOOL_BUDGET_EXHAUSTED 不可达分支；③ 生产 env 死键清理（根与 deploy 的 .env.production，只删两行，已获授权） |
| [20261210-task-card-s9-test-coverage.md](../discuss/20261210-task-card-s9-test-coverage.md) | 任务卡 S9（待执行）：测试补齐——HttpEventSink（NDJSON/ack/重试/部分 ack）、HttpLeaseChecker、SharedHttpClients 零测试；runtime 理解降级→DEGRADED；§13.3 resolved_query 不覆盖 question/输入快照；只补测试不改生产代码 |
| [20261210-task-card-s8-dead-code-cleanup.md](../discuss/20261210-task-card-s8-dead-code-cleanup.md) | 任务卡 S8（待执行）：死代码与残留清理——tools/rag.py 的 sop_mode（含占位常量与连带测试/脚本）、从不 emit 的 RETRIEVAL_FINISHED、无调用方的 is_cancelled/log_fields、从不 observe 的两个 histogram、无消费者配置、残留测试文件名；删除前必须 grep 复核 |
| [20261210-task-card-s7-hard-constraints-and-contract.md](../discuss/20261210-task-card-s7-hard-constraints-and-contract.md) | 任务卡 S7（待执行，最高优先）：硬约束缺口与契约一致性——生成层禁止项补引用标记 [S#] 与 Markdown + renderer 兜底剥离（当前模型可伪造引用，违反硬约束 2）、CONTRACT_VERSION 两处不一致、Evidence 补 title、sop_inconsistent 告警或拦截 |
| [20261210-s5-integration-and-ops.md](../discuss/20261210-s5-integration-and-ops.md) | S5 执行：T4 打包 zip 实际构建（266 文件，SHA256 `e147e1…`，含新模块、无真实 env/密钥）；T3 静态核对 Prometheus 抓取配置（双 job、credentials_file）与本地 `/metrics` 401/200 冒烟，未接真实 Prometheus、告警阈值待甲方；T1/T2 因缺少 Session/准生产与飞书测试群权限停手；发现生产 `.env.production` 的 `AGENT_ALLOWED_SOURCE_TYPES` 不含 SOP（未改，需授权） |
| [20261210-s6-sop-structured-evidence.md](../discuss/20261210-s6-sop-structured-evidence.md) | S6 执行：`LocalSopSource._evidence()` 填充 `sop_scenario/owner_role/entry_url/required_fields/steps/prerequisites/sop_status/sop_trust`（保留 snippet）；renderer 结构化优先、缺失回退 snippet，诊断 `sop_source`/`sop_inconsistent`；按用户裁定未接线门控；新增 5 条测试，全量 529 passed |
| [20261210-task-card-s6-gate-wiring-and-sop-evidence.md](../discuss/20261210-task-card-s6-gate-wiring-and-sop-evidence.md) | 任务卡 S6（待执行，纯代码）：T1 门控接线（app 传 precondition_gate + 可配置规则表结构，规则内容留空待运营，不得编造）；T2 结构化 SOP 字段生产（LocalSopSource 填充 + 渲染结构化优先/snippet 回退，S2 渲染断言不得回归）；T3 门控原因码可追溯（可延后） |
| [20261210-s4-readme-sync.md](../discuss/20261210-s4-readme-sync.md) | S4 执行：README 架构/目录树/链路/接口/配置同步到目标态（理解→策略→执行→生成→校验→渲染→结算）；补 mock 目录启动、SOP 来源与现役配置；新增 §11.1 七项「未接线/未验证」；相对链接核对 52/52 存在；只改文档，pytest 仍 524 passed |
| [20261210-s3-contract-gaps.md](../discuss/20261210-s3-contract-gaps.md) | S3 执行：`Request` 新增可选 `channel/audience/channel_context` 与确定性 `PreconditionRules`/`evaluate_precondition`/`build_precondition_gate`（门控优先于 out_of_scope 与 SOP，命中 HANDOFF 不返回手册）；`Evidence` 新增可选结构化 SOP 字段（仅 SOP_RECORD，entry_url http(s)，列表/长度有界）；JSON mode 裁定不启用并补 `agent_schema_failures` 指标与拒答可达性测试；`.env*` 的 `AGENT_ALLOWED_SOURCE_TYPES` 补 SOP；新增 26 条测试，全量 524 passed |
| [20261210-s2-sop-handbook.md](../discuss/20261210-s2-sop-handbook.md) | S2 执行：SOP 数据补 `entry_url`/`ACTIVE`/`sop-20261210`/`trusted`；新增 `policy/sop.py` 显式映射（REGISTER_FEATURE→REGISTER_EXISTING 等）与 `execution/sop_source.py` 本地手册供给（SOP 步骤零外部 RAG、未命中 EMPTY→SOP_NOT_FOUND）；策略层 SOP 优先于 EXISTENCE、跳过高风险不可用；renderer 输出场景/前置/必填项/步骤/飞书链接；新增 `import_sop.py` 每 scenario 一 chunk；Session 默认 allowed_source_types 加 SOP；新增 11 条测试 + 调整 1 条既有 SOP 空命中用例，全量 498 passed |
| [20261210-s1-catalog-contract-and-mock-backend.md](../discuss/20261210-s1-catalog-contract-and-mock-backend.md) | S1 执行：`CatalogRecord` 新增可选 `description/feature_set/qps/resource_id/granularity/window/data_type/unit/doc_url/trust/visibility`（缺失不影响旧契约）；新增 `datasets/mock_catalog/` mock 权威后端（token 模糊匹配、快照/coverage 场景可注入、401/延迟）；新增 15 条联调测试；`not_found`/coverage/失败码语义未改 |
| [20261210-task-card-s5-integration-and-ops.md](../discuss/20261210-task-card-s5-integration-and-ops.md) | 任务卡 S5（待执行，需真实环境）：Session↔AI-Service 联调、飞书入口验证、指标接 Prometheus 与告警线（桶上界≠精确 P95）、打包 zip 实际构建；生产只读优先，写操作/配置/重启/放量逐项授权；不放量 |
| [20261210-task-card-s4-readme-sync.md](../discuss/20261210-task-card-s4-readme-sync.md) | 任务卡 S4（待执行）：README 目录树/链路/接口/配置同步到目标态架构（理解→策略→执行含生成→校验→渲染→结算），删除指向已删文件的引用；README 有他人未提交改动，冲突需停手 |
| [20261210-task-card-s3-contract-gaps.md](../discuss/20261210-task-card-s3-contract-gaps.md) | 任务卡 S3（待执行）：Request 加渠道/人群字段并落地 precondition_gate（确定性门控函数）、Evidence 加结构化 SOP 字段、JSON mode 裁定（推荐不启用，约束解码可能阻断拒答路径） |
| [20261210-task-card-s2-sop-handbook.md](../discuss/20261210-task-card-s2-sop-handbook.md) | 任务卡 S2（待执行）：SOP 补 entry_url（飞书 wiki 链接）与状态、切片入库脚本、SopScenario↔scenario 映射；**「怎么注册特征/新增特征流程」不查目录**，直接返回手册总结 + 飞书链接 |
| [20261210-task-card-s1-catalog-contract-and-mock-backend.md](../discuss/20261210-task-card-s1-catalog-contract-and-mock-backend.md) | 任务卡 S1（待执行）：CatalogRecord 扩字段（特征含义/特征集/QPS/资源ID/粒度/窗口/类型/单位/文档链接）+ mock 权威后端（token 模糊匹配、快照版本、coverage）；数据源 datasets/feature_csv（22 列，SYNTHETIC 标注） |
| [20261210-r7-cleanup.md](../discuss/20261210-r7-cleanup.md) | R7 收口：删除旧 `runtime/*`、`contracts/{agent,claims}`、`event_sink/metrics/telemetry/retrieval/catalog`、`feature_identity` 与 shadow/routing 开关；Session 契约切到 `ai_service/contracts`（新增 `contracts/response.py`），结算改为持久化 AI-Service 渲染结果；评测资产改为 LLM 理解（A2 71 条 / A2' 286 条）、新增 `eval_existence_gate.py`（误杀 0/70）、L3 回放新链路 6/6；同步 docs、`.env*`、打包清单；全量门禁见提交记录 |
| [20261210-r6-runtime-observability-app.md](../discuss/20261210-r6-runtime-observability-app.md) | R6 装配：新增目标态 `runtime/agent_runtime.py` 薄状态机（理解 1 次 + 生成 1 次、工具预算、四处租约检查点、六段事件、真实 PolicySignals）、`observability/`（NDJSON durable ack + 有界指标/histogram）、新 `app.py`（Bearer、attempt 防重、租约预检、身份四元组、结构化响应）；`EventType` 增加 `RENDER_FINISHED`；旧 app 临时移到 `tests/support/legacy_app.py` 保旧测试绿；19 条新增测试、全量 1087 passed |
| [20261210-r5-verification-render.md](../discuss/20261210-r5-verification-render.md) | R5 校验与渲染：新增 `verification/`（EXISTENCE 只绑目录证据、存在断言门禁、证据子集/版本/可见性/trust/approved sources、R4 状态语义、校验失败直接 DEGRADED）与 `render/`（ANSWER 只拼接已验证 claims、引用上限 5、存在性/SOP/固定错误码模板、skipped 路径不降级）；50 条单测通过、ruff 通过；未接线 |
| [20261210-r5a-generation.md](../discuss/20261210-r5a-generation.md) | R5a 生成层：新增 `execution/generation.py`，ExecutionResult + Request → 结构化 AnswerDraft；EXISTENCE 短路/SOP/非生成模板/非 OK 执行/无证据均不调模型；只允许引用 prompt 提供的 evidence_id，禁止 existence/URL/SQL/工具名；非法输出 repair 1 次；新增 `AGENT_GENERATION_TIMEOUT_SECONDS`/`AGENT_GENERATION_MAX_TOKENS`；19 条单测通过、ruff 通过；未接线 |
| [20261210-r4-tools-and-execution.md](../discuss/20261210-r4-tools-and-execution.md) | R4 执行：新增只读 `tools/catalog.py`（目录记录/覆盖证据、not_found 与 insufficient_coverage 分离、快照必填、范围前置）与 `tools/rag.py`（coverage 三态、空结果≠失败、401/403/超时分离、SOP 占位集合）；新增 `execution/engine.py` 按计划顺序执行、EXISTENCE 短路、deadline 与证据聚合；36 条单测通过、ruff 通过；未接线 |
| [20261210-r3-policy-engine.md](../discuss/20261210-r3-policy-engine.md) | R3 执行：新增确定性策略层 `policy/scope.py` + `engine.py`，`Understanding + Request + PolicySignals → ExecutionPlan`；principal 知识范围 fail-closed、风险分层、aspects 白名单与三种 FilterReason、固定澄清、域外专用通道、前置门控、四类 handoff、模板/步骤白名单；SOP 只经 `rag + [SOP]`；21 条单测通过、ruff 通过；未接线 |
| [20261210-r2-understanding-service.md](../discuss/20261210-r2-understanding-service.md) | R2 执行：新增目标态 LLM 结构化理解层（`understanding/prompt.py` + `service.py`），只使用新 Understanding 契约；一次调用产出全部字段、history 仅指代消解、`resolved_query` 允许为空；禁止项与 schema 校验；网络/超时/5xx 重试 1 次，JSON/schema/禁止项不重试，最终降级 `UNDERSTANDING_UNAVAILABLE`；独立超时与 token；19 条单测通过、ruff 通过；未接线 |
| [20261210-r1-contracts-freeze.md](../discuss/20261210-r1-contracts-freeze.md) | R1 执行：按目标态设计 §4 冻结 Request / Understanding / ExecutionPlan / Evidence / Claim / Outcome / Event；步骤工具封闭为 `catalog`/`rag`（SOP 用 `rag+source_types=[SOP]`）、模板与步骤白名单、理解层禁止项、Outcome 形状与证据来源矩阵；新建 `understanding/`、`policy/`、`execution/`、`tools/`、`verification/`、`render/`、`observability/` 空骨架；旧契约与 runtime 未动，R7 删除；22 条契约单测通过、ruff 通过 |
| [20261210-llm-replaces-rule-intent.md](../discuss/20261210-llm-replaces-rule-intent.md) | **整体重写实施计划**（非迁移）：重写原则、刀卡 R1–R7（契约与骨架 / 理解层 / 策略层 / 工具与执行 / 校验与渲染 / runtime 与装配 / 收口删除）、新建模块清单、废弃清单（`intent.py` 831 行、`driver.py` 2205 行旧编排、三个开关、三个 placeholder）、裁定项 D1–D7、评测与测试资产处置、配置与部署、风险、验收、现状锚点 |
| [20261210-existence-hybrid-discovery.md](../discuss/20261210-existence-hybrid-discovery.md) | 存在性混合方案：具体字段名走权威目录；类目/中文泛称转“相似特征发现”（RAG 候选定义 + 固定免责声明，不代表存在性结论）；目录不可用时给固定“无法核验”提示而非一律转人工；权限/UNSURE 等高风险仍 HANDOFF；新增 `DISCOVERY_CLOSING`/`CATALOG_UNAVAILABLE_TEXT`；ruff 通过、901 passed |
| [20261210-off-path-gating-and-budget-override.md](../discuss/20261210-off-path-gating-and-budget-override.md) | 复核整改：ON 修复（VERSION 归一、数据类型补齐、`Extra data` 容错、prompt 收紧）收进 `AGENT_UNDERSTAND_ROUTING_ENABLED`，OFF 路径恢复改动前严格解析/不改写 claim/prompt；补 4 条 OFF 回归基线；`deploy.sh` 新增 `APPLY_BUDGET_DEFAULTS=true` 显式覆盖 24/5/12/3（默认不覆盖，需授权）；ruff 通过、898 passed |
| [20261210-deployment-verification-acceptance-review.md](../discuss/20261210-deployment-verification-acceptance-review.md) | 卡 H 验收复核：独立复跑门禁（890 passed、ruff 全绿）与四项不可改哈希；确认 T3/T6 结论正确且诚实；**必须整改两项**——`model_builder.py` 的 draft 后处理无条件生效会改变现网 OFF 路径（违反卡 E 等价性不变量）且执行记录「未改生产代码」与事实矛盾；卡 F 预算重设在部署侧未生效（仍为 90/8/60/3）；T1 待 G002 复跑、T2/T3/T4 需授权或真实流量；不放量 |
| [20261209-vendor-kb-retrieval.md](../discuss/20261209-vendor-kb-retrieval.md) | knowledge_base 检索子集 vendored 到 `deploy/knowledge_base/kb_src`（17 个文件，字节一致）；启动器/打包默认改用仓库内路径，`--kb-root` 变为可选兜底；ruff 排除 vendored 目录；BGE 模型与 Milvus 仍为外部资源 |
| [20261209-deploy-env-key-sync.md](../discuss/20261209-deploy-env-key-sync.md) | 部署脚本补齐新配置项：`deploy.sh` / `deploy/start.sh` 仅追加缺失 key（理解 shadow/routing、timeout、max_tokens、预算、目录开关），不覆盖现网值；预算差异只提示；`bash -n` 通过 |
| [20261209-routing-regression-fixes.md](../discuss/20261209-routing-regression-fixes.md) | 卡 H 后续修复：G003 `business_query` 误判（定义措辞确定性纠偏 + prompt 规则）、G005/G007 VERSION claim 归一为绑定证据 `source_version`、G008 计算类措辞、G002 证据数据类型补齐（收紧为按 intent 特征匹配、仅限草稿已引用证据）；G009/G008 `MODEL_INVALID_OUTPUT` 日志定位为 `Extra data`，改为只取首个完整 JSON 对象并丢弃尾部，部署后恢复；2026-12-10 复核整改后上述后处理/prompt 仅在 routing 开启时生效；`claims.py` 未改；新增 14 条测试，合计 898 passed |
| [20261209-deployment-verification.md](../discuss/20261209-deployment-verification.md) | 任务卡 H 执行：2026-12-10 五轮复跑；`Extra data` 修复（`fde9930`）后同代码 OFF/ON 均 10/10 ANSWER、0 DEGRADED，6 条文本差异可解释、citations 10/10 一致、0 存在性违规，**T1 闭环**；剩余 T2 outbox 未验证（handoff_enabled=false）、T3 生产样本 0、T4 无 histogram 样本，S1 不具备条件 |
| [20261209-task-card-deployment-verification.md](../discuss/20261209-task-card-deployment-verification.md) | 任务卡 H（待执行，需部署环境）：T1 端到端逐字段一致（开关开/关）、T2 HANDOFF 真实投递/outbox 恢复/人工接手、T3 error_code 生产复算（§13.7.3 SQL）、T4 预算实测（当前 24/5/12/3 为推导值非实测）、T5 回滚演练、T6 灰度前置五项闭环判定；生产只读优先，写操作/配置变更/重启/放量需逐项授权；**不放量** |
| [20261209-handoff-trigger-and-errorcode-metrics.md](../discuss/20261209-handoff-trigger-and-errorcode-metrics.md) | 任务卡 G 执行：T4② 触发改为「高风险且目录不可用」（配置级），`HANDOFF_UNAVAILABLE` 文案同步，driver 四处 decide 传 `catalog_available`；新增 `FailureCode`，重试中过期写 `LEASE_EXPIRED_RETRYING`、批量取消写 `RUN_CANCELLED` + `cancel_reason`；理解层/模型耗时加 histogram bucket + `histogram_p95`，§13.7.2 P95/成本转可查；部署后 39 run 失败层 UNKNOWN 0/20=0%（含时区口径修正）；未放量 |
| [20261209-task-card-handoff-trigger-errorcode-and-metrics.md](../discuss/20261209-task-card-handoff-trigger-errorcode-and-metrics.md) | 任务卡 G（待执行，本机可做）：T1 按裁定 A 落地 T4②（触发条件改为「高风险且目录不可用」，不改编排，`HANDOFF_UNAVAILABLE` 文案必须同步改，driver 需传 `catalog_available`）；T2 补齐两处残余 error_code（重试中过期、`conversation_service` 批量取消 QUEUED run）；T3 为理解层耗时与模型耗时提供可算 P95 的口径（histogram bucket 或日志聚合），使 §13.7.2 两项「未验证」变为可查 |
| [20261209-budget-rollout-and-error-code.md](../discuss/20261209-budget-rollout-and-error-code.md) | 任务卡 F 执行：预算 20→24、RAG 8→5、模型 15→12（开关开/关的 P95 与全超时均 ≤24s，12<24<30<60）；终态租约过期/取消补 `LEASE_EXPIRED`/`RUN_CANCELLED`（实测原始 UNKNOWN 53/77=68.8% 分解为 ANSWER 成功 26 + EXPIRED 10 + SUCCEEDED/NULL 历史不一致 17；24 条 DEGRADED 全有码，失败层 10/34=29.4%；部署后新窗口 6 run 失败层 UNKNOWN 0/3=0%（样本小、无 EXPIRED））；DESIGN §13.7 落灰度门禁/告警线/阻塞项；未放量 |
| [20261209-understanding-routing.md](../discuss/20261209-understanding-routing.md) | 任务卡 E 执行：新增 `AGENT_UNDERSTAND_ROUTING_ENABLED`（默认 false），规则快路径 → LLM 理解 → 规则 fallback；澄清收敛到 claims 固定问题；开关关闭零额外调用且事件 payload 不变；70 条混合路由 task 0.8857 / aspects 召回 1.0 / 澄清 0.8714 / 域外召回 0.4444 / 存在性高危 0；T4 ③ 已接线、② 受线性状态机阻塞；T3 端到端未验证 |
| [20261209-policy-layer-and-handoff.md](../discuss/20261209-policy-layer-and-handoff.md) | 任务卡 D 执行：新增确定性策略层 `policy.py`（双输入、风险分层、固定澄清、deny 枚举、aspects 白名单 + `usage` 接入语义过滤）；70 条金标多标 40%→12.86%（17 条 usage 全部可解释过滤，非 deny 行金标 aspects 全保留，存在性高危 0）；driver 新增 HANDOFF 一等命令（显式转人工，复用既有结算/outbox）；未接 LLM 路由；另两条 handoff 触发条件待卡 E |
| [20261209-task-card-budget-and-rollout-gates.md](../discuss/20261209-task-card-budget-and-rollout-gates.md) | 任务卡 F（待执行，硬前置卡 E）：T1 按实测重设预算与超时（现状 P95 叠加 24.029s > 20s 预算）；T2 补齐 `error_code` 落库（当前 UNKNOWN 68.8%，灰度监控前提）；T3 落灰度门禁与告警线（shadow ≥4h/2% → A/B 5% → 100%，pass^k 判据）；不改路由 |
| [20261209-task-card-understanding-routing.md](../discuss/20261209-task-card-understanding-routing.md) | 任务卡 E（待执行，硬前置卡 D）：理解层接线——规则快路径 → LLM 结构化理解 → 规则 fallback，由 `AGENT_UNDERSTAND_ROUTING_ENABLED`（默认 false）控制；开关关闭须逐字节等价、存在性高危 0、金标指标不劣于规则基线；不做灰度放量 |
| [20261209-task-card-policy-layer-and-handoff.md](../discuss/20261209-task-card-policy-layer-and-handoff.md) | 任务卡 D（待执行）：新增确定性策略层 `ai_service/runtime/policy.py`（命令 → workflow 映射、风险分层、澄清与拒绝）、aspects 多标过滤（实测 40% → 目标 ≤20% 且召回不降）、handoff 提升为一等命令（当前 driver 无 HANDOFF 分支）；不改路由 |
| [20261209-intent-lookup-fix-and-shadow-followup.md](../discuss/20261209-intent-lookup-fix-and-shadow-followup.md) | 任务卡 C 执行：修复「X 是哪个特征」由 existence 改判 lookup（总体报告 forbidden 2→0、lookup 缺失 2→0、存在性漏判 0/5）；B4 复跑 `existence_high_risk=0`；shadow 报告新增 aspects 精确率 0.6234 与多标 28/70（40%，超 20% 阈值，接路由前须收敛）；T3 三项缺环境未验证、20s 预算 24.029s 风险；T4 延后 |
| [20261209-task-card-intent-lookup-fix-and-shadow-followup.md](../discuss/20261209-task-card-intent-lookup-fix-and-shadow-followup.md) | 任务卡 C（待执行）：T1 修规则把「X 是哪个特征」从 existence 改判 lookup（B4 门禁唯一阻塞项，金标已独立确认为规则缺陷）；T2 补 aspects 精确率与多标分布；T3 补端到端/限流/P95 无回归与 20s 预算余量；T4 并行小项（error_code 落库、A2 报告 CI+分层、扩窗 30 天）可延后；显式授权改 `intent.py` 的 lookup/existence 分支，禁止接路由 |
| [20261208-task-card-b-understanding-shadow-implementation.md](../discuss/20261208-task-card-b-understanding-shadow-implementation.md) | 任务卡 B 实施：`ConversationUnderstanding` 契约与禁止内容校验、默认关闭的 LLM 理解 shadow（独立 3s/512 tokens、只写日志与指标）、主链路与 Session 结算隔离测试、A2 样本规则 vs LLM 对照；**存在性高危差异 2 条，下一卡门禁未通过** |
| [20261208-task-card-a-population-sampling-and-robustness.md](../discuss/20261208-task-card-a-population-sampling-and-robustness.md) | 任务卡 A 收口：A0a 只读总体聚合脚本（生产报告未生成）、A0b 总体抽样脚本+标注指南、A2 总体样本未完成、A2' 改写一致性 0.8476/兜底率 0.2083/LLM 分歧 0.775、A3 失败条件构成比与 `NO_OUTCOME`、A4a 条件 2–5 不满足与 A4b 证据不足 |
| [20261208-task-card-a-evidence-verdict.md](../discuss/20261208-task-card-a-evidence-verdict.md) | 任务卡 A 执行记录：真实网关 `deepseek-chat` 两轮 tool calling 通过（含 usage）；A2 真实样本缺失未完成；L3+金标 E2E 有限归因（19 个未解决：INTENT 8/NO_EVIDENCE 1/COVERAGE 1/OTHER 9）；§8 条件 1 证据不足、2–5 不满足；含哈希与卡 B 交接 |
| [20261208-task-card-understanding-shadow.md](../discuss/20261208-task-card-understanding-shadow.md) | 任务卡 B（待执行）：LLM 理解 shadow 竖切——新增 `ConversationUnderstanding` 契约与默认关闭的旁路理解调用，只记录不参与路由；不改规则分类器/claims/workflow；含禁止项、指标维度、事件契约三条裁定项与卡间交接 |
| [20261208-task-card-evidence-and-s8-verdict.md](../discuss/20261208-task-card-evidence-and-s8-verdict.md) | 任务卡 A（**部分已执行**）：A1/A3/A4 已由上一行执行记录完成；**待执行**为 A0a 生产总体计数聚合、A0b 抽样脚本+标注指南、A2' 改写一致性/兜底率/分歧率（含偏离人工三分类）、A2 总体样本误判率与 A3 总体口径（需真实样本）；含与执行记录的三处口径差异、停手条件与 6 项裁定项 |
| [20261208-gateway-probe-coverage-and-intent-baseline.md](../discuss/20261208-gateway-probe-coverage-and-intent-baseline.md) | 阶段 0 模型网关 tool calling 探针（默认离线自检；真实 `--live` 未验证）；RAG coverage 三态归一化与 `INSUFFICIENT_COVERAGE` 归因；AI-Service 共享 httpx 连接池；意图混淆矩阵数据集与评测脚本首轮基线；标注运行时选型文档冲突 |
| [20261208-single-agent-runtime-selection.md](../discuss/20261208-single-agent-runtime-selection.md) | 单 Agent/LLM 路由选型：GitHub 成熟方案与 Star 快照，拆解当前 Driver 复杂度、跨轮检索、预算/延迟、HTTP 连接和事件 ack 瓶颈；推荐先验证网关 tool calling，再以 Pydantic AI 替换通用编排，保留 claims/目录策略/事件与 Session 结算 |
| [20261208-intent-routing-review.md](../discuss/20261208-intent-routing-review.md) | 意图识别 review：确认纯规则现状与实测误判，核对历史继承/SOP/需求 workflow 缺口；结合 Anthropic、Dify、Pydantic AI 与既有调研，给出“规则前置 + 按需结构化语义理解 + 确定性 Dispatcher”的分阶段方案 |
| [20261208-eval-channel-and-design-updates.md](../discuss/20261208-eval-channel-and-design-updates.md) | 内部评测通道实施：复用 `feishu_group` 通道与 `ConversationService.ask`，预建会话免工单绑定，评测环境不配飞书凭据以抑制出站；含设计口径修正与实测限制 |
| [20261208-gold-eval-observability-and-model-hardening-design.md](../discuss/20261208-gold-eval-observability-and-model-hardening-design.md) | 设计提案（已被三份 docs 取代）：金标问答集（80 条，含粘性多消息）与 Recall@5/引用正确率/无依据陈述率/P95；统一评测报告与 histogram；模型 fallback、上下文预算与字段级 claim 检查；含现状缺口证据与 6 项待拍板 |
| [20261208-l3-replay-gate-and-doc-sync.md](../discuss/20261208-l3-replay-gate-and-doc-sync.md) | 文档一致性校正（组件表/枚举/CI 状态/版本锁退出码）与 L3 Agent 回放门禁：6 条录制用例、`check_agent_replay.py`、每日 `eval-l3.yml`；确定性判定，不含真实模型质量结论 |
| [20261208-fallback-removal-existence-and-review-fixes.md](../discuss/20261208-fallback-removal-existence-and-review-fixes.md) | 删除 dev_header/disabled 与 placeholder/旧 AnswerService；CLOSED 归档提示和内部运维 ID 日志边界；权威目录完整 coverage + 固定 EXISTENCE 回答；E1–E5 部署/验收/指标/CI 整改；含契约变化、无迁移说明与未闭环实测限制 |
| [20261207-code-docs-consistency-review.md](../discuss/20261207-code-docs-consistency-review.md) | 代码↔文档一致性审查：修正上下文/claims/校验/指标/CI/CLOSED 等过时描述；完整报告见 `review/20261207-code-docs-consistency-review.md`，列出生产安全、关单重开、日志脱敏、EXISTENCE、旧 AnswerService 去留等待决策项 |
| [FEATURES.md](FEATURES.md) / [AI_SERVICE.md](AI_SERVICE.md) | 2026-12-07 纯文档整理：新增功能地图与 AI-Service 当前态设计，汇总部署、日志、诊断、修复及历史功能入口；无服务代码或数据契约变更 |
| [20261207-metrics-prometheus-integration.md](../discuss/20261207-metrics-prometheus-integration.md) | 指标对接时序库：Session 与 AI-Service 各自新增 `GET /metrics`（Prometheus text exposition，内部 token 保护）、计数器导出 `_total`、数值样本导出 `_count`/`_sum`、min/max 与比率不导出；新增 `ai_service/metrics.py` 与模型调用埋点（`model_calls`/`model_call_seconds`/`model_tokens`）；新增 `deploy/prometheus/prometheus.yml` 与可选叠加层 `docker-compose.prometheus.yml`；473 passed，真实抓取未实测 |
| [20261207-observability-and-eval-implementation.md](../discuss/20261207-observability-and-eval-implementation.md) | 可观测与评测补齐实施：指标端点加内部 token 鉴权、指标 API 改带界维度（`channel`/`outcome_type`/`model`/`prompt_version`，`snapshot()` 改序列列表）、`feishu_ack_ms` → `feishu_ack_seconds`、新增 L2 目录评测 `tests/test_catalog_eval.py`（C01–C10）、L1 报告补 `version_lock`、新增 `ci.yml` 与 `eval-l1.yml`；含破坏性变更与 464 passed 实测 |
| [20261207-eval-system-review-and-spec.md](../discuss/20261207-eval-system-review-and-spec.md) | 评测系统评审与规范（未改代码）：现状仅覆盖检索层（26 条断言 + 25 条冒烟），Agent 端到端/权威目录/SOP 零覆盖、无 CI、数据大部分合成、无相关性阈值、无质量指标实现与版本锁；定义 L1–L4 分层、指标口径、数据集与判定规范、CI 与脱敏要求；规范已固化到 `DESIGN.md` §14 |
| [20261207-observability-review-and-spec.md](../discuss/20261207-observability-review-and-spec.md) | 可观测系统评审与规范（未改代码）：事件与诊断 API 已成熟，缺口集中在指标层（`/api/v1/metrics` 无鉴权、单实例重启清零、无有界维度、AI-Service 侧无指标、无跨 run 聚合）；定义三类信号边界、指标命名与维度、事件与脱敏、trace 与诊断 API 规范；规范已固化到 `DESIGN.md` §13 |
| [20261207-feishu-e2e-retrieval-triage.md](../discuss/20261207-feishu-e2e-retrieval-triage.md) | 用户反馈飞书基础联调已跑通；“有没有用户分享特征/分享视频的”降级案例待取证：区分同轮合并、`chat_id` 跨线程历史、RAG 无命中/过滤、模型与 claim 校验，附内部诊断和只读 SQL 排查步骤 |
| [20261207-evidence-observed-at-utc.md](../discuss/20261207-evidence-observed-at-utc.md) | `Evidence.observed_at` 统一归一化为 naive UTC：修复真实 RAG 时间戳带时区导致 Postgres `citations.observed_at` 写入抛 asyncpg `DataError`、turn 卡 `RUNNING`；不涉及 schema |
| [20261207-alembic-logging-fix.md](../discuss/20261207-alembic-logging-fix.md) | Alembic `fileConfig` 关闭 `disable_existing_loggers`：避免进程内迁移禁用应用 logger，修复 `agent_client` 日志断言；不涉及 schema |
| [20261207-flat-fullstack-deploy-zip.md](../discuss/20261207-flat-fullstack-deploy-zip.md) | 平铺版全链路部署 zip：默认 `RAG_MODE=external`，兼容 `.env.product(.txt)`；关键链路日志、内部诊断验收、Windows `.env` 覆盖规则与外部 Milvus/模型边界 |
| [20261207-tempdir-cleanup-hardening.md](../discuss/20261207-tempdir-cleanup-hardening.md) | 清理 `qoder/tmp` 与 `dist` staging 残留；打包脚本 staging 改 `try/finally`、conftest 临时库目录改 `atexit` 兜底、pytest `tmp_path_retention_policy=none` |
| [20261205-catalog-and-sop-implementation.md](../discuss/20261205-catalog-and-sop-implementation.md) | 权威目录伪接口适配器、`query_feature` 工具与 Driver 编排、合法否定/覆盖不足降级、`EXISTENCE` 仅目录证据、`origin` 与 SOP 模板；HANDOFF 升级、冲突提示、KB 侧 `origin` 与 SOP 检索未实现 |
| [20261205-feature-knowledge-layered-design.md](../discuss/20261205-feature-knowledge-layered-design.md) | 特征知识三层设计（权威接口/口径证据/SOP 独立集合）、权威元数据伪接口契约、`origin` 来源维度、否定结论口径与 `datasets/` 现状核对；未改代码，含待补评测用例与 SOP 草稿位置 |
| [20261205-fullstack-one-command-package.md](../discuss/20261205-fullstack-one-command-package.md) | 全链路一条命令打包：单 tar.gz 含 assistant/AI-Service/轻量 Feature RAG/PostgreSQL/compose，外部 Milvus 与 BGE 模型挂载；`deploy/build_package.py`、`start.sh`、`verify.sh`，未做真实镜像构建 |
| [20261205-qoder-review-remediation.md](../discuss/20261205-qoder-review-remediation.md) | Qoder 评审逐条核对与整改：Driver 状态确定性、导出候选字段对齐、诊断 token 掩码、跨仓空值语义、`candidate_count` 校验、绑定并发与冲突不覆盖、发起人优先排序、`sender_union_id` 长度、`tickets.requester_union_id` 索引迁移；全量 pytest 归因与待决策项 |
| [20261205-ticket-requester-union-identity.md](../discuss/20261205-ticket-requester-union-identity.md) | 工单发起人改用 union_id：回调姓名/值班 union 名单/建群时间、消息与卡片贯通、仅 requester 免 @、迁移 `f6b7c8d9e0a1`；历史 open_id 回退不回填 |
| [20261205-feature-disambiguation.md](../discuss/20261205-feature-disambiguation.md) | 特征规范化/身份/状态、真实候选消歧、Web/飞书签名选择闭环、失败轨迹脱敏评测 JSONL、Milvus 新集合边界与实测限制 |
| [20261205-run-observability.md](../discuss/20261205-run-observability.md) | 内部 run/trace 诊断 API、校验/修复/模型/RAG 事件、usage 与候选过滤摘要、trace header；无迁移，完整 pytest 与真实端到端仍待补验 |
| [20261204-feature-knowledge-rag.md](../discuss/20261204-feature-knowledge-rag.md) | 特征口径多来源资料、独立集合、`/retrieve`、HTTP RAG、结构化生成与实测；脱敏样例已过真实 Milvus/qwen-flash/Driver，真实内部资料与 Session/渠道端到端待验收 |
| [20261204-agent-runtime-review2-fixes.md](../discuss/20261204-agent-runtime-review2-fixes.md) | 复审 T1–T7：固定状态模板与 claim-only 渲染、source_type 校验、outbox attempts fencing、生产占位密钥/签发校验、共享 claims 模块、事件总字节上限与 payload 校验 |
| [20261204-agent-runtime-fix-task-card.md](../discuss/20261204-agent-runtime-fix-task-card.md) | 交接给开发会话的修复任务卡：T1–T8、启动提示词、回归测试要求、明确不做事项与 DoD；优先修自由文本模板、source_type 长度、outbox fencing、生产配置 |
| [20261204-agent-runtime-full-review.md](../discuss/20261204-agent-runtime-full-review.md) | 2026-12-04 方案与代码完整度复审：分阶段完成度、方案自身问题、R1–R9 代码问题、业务/上线门禁缺口与验收顺序 |
| [20261204-retrieval-scope-filter.md](../discuss/20261204-retrieval-scope-filter.md) | 检索范围过滤：`domain/resource_id` 可选、scope 非空 fail closed、scope 为空不限制；Session 配置注入与 fail-closed 测试 |
| [20261204-jwt-identity.md](../discuss/20261204-jwt-identity.md) | JWT（HS256）身份：Bearer 解码 `sub`、本地签发端点、生产密钥 fail-closed；不含角色/资源 ACL |
| [20261204-agent-runtime-review-fixes.md](../discuss/20261204-agent-runtime-review-fixes.md) | 按独立评审修复：AI-Service 全前缀导入边界、权限/来源/证据版本与可见性门禁、协议错误不可重试结算、迟到事件拒绝、租约过期终态事件、取消诊断事件、Run 行锁、emit_many 前缀重试、lifespan fail-closed、输入快照/历史角色、execute 入口归属预校验；补 golden schema、NDJSON 边界、finish 分支与迁移往返测试 |
| [20261203-agent-runtime-implementation.md](../discuss/20261203-agent-runtime-implementation.md) | Agent Runtime：独立 AI-Service（NDJSON 事件、durable ack、租约检查、Bearer 鉴权）、契约真源、Worker 客户端、Phase Driver、Claim 校验、`run_events`/claims/`handoff_outbox`、`finish_attempt` 与 HANDOFF outbox |
| [20261202-ticket-group-binding.md](../discuss/20261202-ticket-group-binding.md) | 工单群绑定 Phase 1–3：绑定字段与迁移、回调 HMAC 鉴权、群事件/首条消息收敛、owner/@ 触发、空闲单卡关单、删除手工建单与文字关单 |
| [20261129-reminder-delay-and-resolve-command.md](../discuss/20261129-reminder-delay-and-resolve-command.md) | 首次提醒改为默认 3 小时、最低 2 小时；支持显式「解决」命令立即确认解决并评价 |
| [20261129-feishu-reaction-typing.md](../discuss/20261129-feishu-reaction-typing.md) | 飞书消息回执改用合法 `Typing` 表情，统一客户端默认值并补请求体回归测试 |
| [20261128-bug-review-fixes.md](../discuss/20261128-bug-review-fixes.md) | 缺陷审查修复：租约、投递事务与恢复、结算竞态、转人工告知、加密事件、Alembic 版本校验 |
| [20261128-project-tempdir.md](../discuss/20261128-project-tempdir.md) | Python 临时目录固定到项目 `qoder/tmp`，避免沙箱回退到根目录；新增启动钩子与回归测试 |
| [20261128-compose-db-seccomp.md](../discuss/20261128-compose-db-seccomp.md) | compose 的 db 服务内置 `seccomp:unconfined`，修复 CentOS 7 下 PostgreSQL 容器无法启动；随包发布 |
| [20261127-csat-card-in-place.md](../discuss/20261127-csat-card-in-place.md) | 卡片点击原地更新：已解决变成评分卡、评分后变静态卡，不再新发满意度卡片；版本 0.2.2 |
| [20261127-feishu-event-diagnostics.md](../discuss/20261127-feishu-event-diagnostics.md) | 飞书事件诊断日志：到达、解析过滤、触发拒绝、入队、生成、投递逐段定位；版本 0.2.1 |
| [20261127-simplify-docker-update.md](../discuss/20261127-simplify-docker-update.md) | 精简部署：`deploy.sh`、compose 内置构建参数、PG bind mount、覆盖式更新 3 步 |
| [20261127-runtime-version-and-logs.md](../discuss/20261127-runtime-version-and-logs.md) | 版本号 0.2.0、`/healthz` 字段与启动/事件链路日志；如何确认代码已更新 |
| [20261127-feishu-long-connection.md](../discuss/20261127-feishu-long-connection.md) | 飞书长连接事件入口：WebSocket 主动外连、无需公网 Request URL、事件还原与限制 |
| [20261127-remove-feishu-chat-whitelist.md](../discuss/20261127-remove-feishu-chat-whitelist.md) | 移除固定群白名单：按机器人所在群工作、任意群首条免 @、动态工单群说明 |
| [20261127-vm-docker-deployment.md](../discuss/20261127-vm-docker-deployment.md) | 虚拟机 Docker Compose 部署包：版本矩阵、包结构、部署/备份步骤与待确认配置 |
| [20261127-feishu-experience-refinements.md](../discuss/20261127-feishu-experience-refinements.md) | 👀 回执、折叠摘要、引用编号、发起人 reply、姓名、指标与 trace |
| [20261127-feishu-lifecycle-experience.md](../discuss/20261127-feishu-lifecycle-experience.md) | 撤回、转人工暂停、图片桥接、领取顺序、回执/失败提示/反馈按钮、指标与 trace |
| [20261127-turn-input-snapshot.md](../discuss/20261127-turn-input-snapshot.md) | Turn 输入消息快照：`turn_messages` 表、API、飞书回复摘要与 reply 目标 |
| [20261127-postgresql-only-runtime.md](../discuss/20261127-postgresql-only-runtime.md) | 运行时统一切换 PostgreSQL：默认连接串、依赖、启动迁移与待验证项 |
| [20261127-concurrency-hardening.md](../discuss/20261127-concurrency-hardening.md) | 幂等冲突、转人工告知、RESOLVED 桥接、CLOSED 提示、CAS 抢占、SENDING 投递、web 行锁、event_time 与非文本消息 |
| [20261126-consistency-hardening.md](../discuss/20261126-consistency-hardening.md) | 失败自动转人工、收集窗口原子封口、飞书事件落库后 ACK、作废回答拦截与上下文继承 |
| [20261126-handoff-csat-reminder-implementation.md](../discuss/20261126-handoff-csat-reminder-implementation.md) | 网页转人工 + 飞书双向桥接 + 两段式超时 + 满意度：迁移、接口、状态机、限制与实测 |
| [20261126-docker-deploy.md](../discuss/20261126-docker-deploy.md) | Docker Compose + PostgreSQL 生产部署：镜像、迁移、反代、飞书配置、备份升级与排障 |
| [20261126-thread-session-window.md](../discuss/20261126-thread-session-window.md) | 工单群线程级 session window：白名单发起人免 @、其他人仅 @、30 秒静默窗口、`/收集` 与 `/结束`、多人标注 |
| [20261126-hybrid-trigger.md](../discuss/20261126-hybrid-trigger.md) | 历史：飞书混合触发（10 分钟追问窗口），触发策略已被上一行取代，保留问题记录 |
| [20261126-code-cleanup.md](../discuss/20261126-code-cleanup.md) | 代码整理：合并轮次关闭逻辑、删除无用字段、引入 ruff 基线，无行为变更 |
| [20261126-feishu-channel-and-delivery.md](../discuss/20261126-feishu-channel-and-delivery.md) | 飞书事件接入、回复投递与重试、会话生命周期、模型 provider（触发判定已被 session window 取代） |
| [20261126-model-trim-to-six.md](../discuss/20261126-model-trim-to-six.md) | 模型精简：10 表 -> 6 表，删除预留表的理由与后续新增触发条件 |
| [20261126-data-model-v2-implementation.md](../discuss/20261126-data-model-v2-implementation.md) | 模型 v2 落库：迁移、服务/worker 改造、实现取舍与测试 |
| [20261126-alembic-and-tests.md](../discuss/20261126-alembic-and-tests.md) | 引入 Alembic、移除启动 create_all、首版测试（当时 16 个用例） |

## 4. 维护约定

- 现行文档放 `docs/`，原地更新到与代码一致；历史变更、实验与调研放 `discuss/`，只追加不改写。
- 每次代码变更在 `discuss/` 新增独立文档（`YYYYMMDD_topic.md`），并在本索引登记一行。
- 行为、接口、启动方式变化必须同步更新 `README.md` 与 `docs/HANDOFF.md`；设计取舍变化更新 `docs/DESIGN.md`。
- 变更记录不改写历史事实；当前状态以 README / DESIGN / HANDOFF 为准。
- 新增迁移时在 `migrations/versions/` 生成 revision，不修改已发布的历史 revision；
  上线前的基线重建是唯一例外（模型 v2 已重建一次，旧库需删除）。
- `alembic.ini` 保持纯 ASCII；提交前执行 `python -m ruff check feature_assistant ai_service tests` 与 `python -m pytest`。
