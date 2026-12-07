# Agent Run 可观测性与排障 API - 需求规格

## Overview

- **Summary**：在不引入外部观测平台、不新增数据库迁移的前提下，把现有 `runs / run_events / citations / answer_claims / claim_citations / messages` 组织成可按 `run_id` 或 `trace_id` 查询的诊断视图，并补齐校验失败、修复、模型调用与 RAG 检索的结构化遥测。
- **Purpose**：让值班和研发能够回答“这次回答经过哪些阶段、哪条校验拦截、修复是否成功、模型耗时和 token 是多少、RAG 召回了什么且为何被过滤、最终 claim 引用了哪个版本”，而不是只能查数据库各张表或阅读分散日志。
- **Target Users**：特征平台助手研发、值班同学、后续质量评测与运维看板建设者。

## Goals

1. 提供受内部服务 token 保护的只读诊断 API，按 run 或跨 attempt 的 trace 返回完整排障信息。
2. 将校验失败、修复成功和最终降级记录为有序事件，包含稳定错误码、检查名、repair index、耗时及适用的 claim/evidence id。
3. 从真实模型响应解析 usage，记录模型名、prompt/contract 版本、token、调用耗时、调用次序和错误码。
4. 记录 RAG 请求耗时、上游命中数、返回数、scope/visibility 过滤数量、coverage、top score 和候选来源处置摘要。
5. 在新模型/RAG 日志中统一携带 `trace_id/run_id/turn_id/attempt_no`，并向 RAG 传播 trace header。
6. 优先复用 `run_events.payload` 与 `runs.diagnostics`，不把高频遥测塞入回答正文，不新增未使用的平台依赖。

## Non-Goals

- 不接入 Prometheus、OpenTelemetry、LangSmith、Langfuse、Sentry 或 Grafana，不实现分布式 span/告警规则。
- 不建设完整离线质量评测集，不验收 Recall@5、引用正确率、误拒率等业务质量指标。
- 不增加 JEV 或其他同步语义检测、PII/注入检测；这些属于后续独立质量与安全任务。
- 不新增管理员角色、用户级文档 ACL 或面向普通用户的诊断页面。
- 不保存完整模型 prompt、模型隐藏思维链、API key、完整未引用资料正文或无关用户隐私。
- 不改变 Agent 的回答生成、证据判定、租约、重试、结算和渠道投递语义；观测事件仍沿用现有 durable ack 机制。
- 不修改 `knowledge_base` 的检索排序、导入逻辑或 Milvus 集合；如需返回 score，仅使用其 `/retrieve` 已有字段。

## Background & Context

- 当前已有 `run_events`，事件类型为 `PHASE_CHANGED / TOOL_STARTED / TOOL_FINISHED / CLAIM_VERIFIED / EXECUTION_FINISHED / EXECUTION_FAILED`，并由 Session 持久化、分配跨 attempt 的 `seq`。
- 当前只有 claim 校验通过后的 `CLAIM_VERIFIED/PASS`，没有统一的校验失败、修复成功和降级结果事件。
- `runs` 已有 `model / prompt_tokens / completion_tokens` 字段，但新结构化模型客户端没有解析响应 usage，也没有把这些字段写入 run；本轮先以模型调用事件作为真实明细来源。
- `HttpRagRetrieval` 已接收 hits 的 `score` 并校验，但映射为 `RetrievalCitation` 时丢弃 score；Adapter 的 source/domain/resource/visibility 过滤只返回最终 evidence，没有记录过滤数量和候选处置。
- 现有 `GET /api/v1/chat/traces/{message_id}` 只返回 message → turn → run ID 映射，并按当前用户归属过滤；`RunEventService.list_events` 没有运维 HTTP 查询入口。
- `GET /api/v1/metrics` 是单实例、重启清零的进程内指标。本轮不把它升级为聚合监控。
- 已确认本轮范围为“两项 P0 + P1 遥测”，诊断接口使用 `INTERNAL_SERVICE_TOKEN`，不新增 admin 角色。

## Functional Requirements

### FR-1：诊断查询入口与鉴权

- 提供一个内部只读 HTTP 端点，通过 `run_id` 或 `trace_id` 二选一查询；两个都缺省或同时提供时返回 400，找不到时返回 404。
- 端点复用 `/internal/v1/agent` 的 Bearer `INTERNAL_SERVICE_TOKEN` 校验；缺失或错误 token 返回 401，不暴露 run 是否存在。
- 按 `run_id` 查询时返回该 run 所属 trace 的全部 attempt；按 `trace_id` 查询时返回同一 trace 下全部 run。结果按 attempt_no、事件 seq 稳定排序。
- 响应包含 turn 标识与状态、每个 run 的 attempt/status/error/diagnostics/时间字段、outcome、provider/model 与已有 token 字段。

### FR-2：事件、claims、citations 与最终答案组装

- 每个 run 返回按 `seq` 排序的完整事件时间线，包含 event_id、client_seq、seq、event_type、payload、created_at。
- 返回该 run 的 answer claims、claim-citation 绑定及 citation 快照；citation 至少包含 source_id、title、doc_version、trust、visibility、evidence_kind、url、observed_at、rank。
- 返回 answer message 的 message_id、最终文本与 outcome digest；若 `EXECUTION_FINISHED` 已有 digest 则同时保留，若缺失则由服务端对最终文本计算同样的 SHA-256 前 16 位。
- 汇总 repair 次数、每次触发错误码、repair index 和结果；没有 repair 时返回空列表和 0，而不是省略字段。
- 对失败、取消、尚无答案或尚无 citation 的 run 返回空集合和 null，不伪造答案或引用。
- 响应应明确区分 `runs.diagnostics` 中的最终错误与事件中的每次中间校验失败。

### FR-3：统一校验结果事件

- 新增结构化校验事件，覆盖 ClaimVerifier 拒绝、模型结构化输出/解析失败、修复成功和最终降级。
- 每条记录至少包含 `check_name`、`error_code`、`result`、`repair_index`、`duration_ms`，并在适用时包含 `claim_id`、`evidence_ids`、`attempt_no`。
- `result` 使用稳定枚举值 `FAIL / REPAIRED / DEGRADED`；不得把“准备修复”误记为“已修复”。只有修复后的候选通过校验才能记录 `REPAIRED`。
- 首次失败且仍有修复预算时记录 `FAIL`；修复后通过记录 `REPAIRED`；不修复、修复失败或第二次校验仍失败时记录 `DEGRADED`，并保留最终 error_code。
- Session 结算侧再次校验失败时，也必须在同一结算事务留下可查询的失败记录；该路径不虚构 AI-Service 修复过程。
- 事件 payload 必须经过既有固定字段校验；新增事件类型需要同步规则与契约测试。

### FR-4：模型调用遥测与 usage

- OpenAI 兼容客户端从响应中解析 `usage.prompt_tokens / completion_tokens`（兼容可选的 `input_tokens / output_tokens` 命名）；缺失时为 null，不得填 0 冒充真实用量。
- 每次模型调用无论成功、无效输出、超时、HTTP 错误或响应过大，都产生 `MODEL_CALL_FINISHED` 事件，至少包含 status、error_code、duration_ms、call_index、repair_index、model、prompt_version、contract_version 和 token 字段。
- 测试用假 DraftBuilder 允许没有 usage；Driver 仍记录调用耗时和可用的模型元数据，不得因测试替身缺少 usage 而失败。
- 不把 API key、Authorization header、完整 prompt 或模型原始响应正文写入事件或日志。

### FR-5：RAG 召回、过滤与耗时遥测

- `HttpRagRetrieval` 保留 hit 的 score、coverage 和上游返回数量；响应 schema 对可选 score/coverage 扩展保持兼容。
- SearchKnowledgeAdapter 对每次成功响应统计：上游命中数、最终 evidence 数、source/domain/resource/visibility 各类过滤数、请求耗时、coverage、top scores 和候选处置列表。
- 候选列表最多保留 10 条，每条只含 source_id、source_type、title、doc_version、score、trust、visibility、disposition、snippet_chars 与 snippet SHA-256 前 16 位；不保存完整 snippet。
- `disposition` 至少区分 `RETURNED` 与具体过滤原因；同一候选被多个条件过滤时按固定优先级记录首个原因，同时保证各过滤计数口径可解释。
- RAG 异常继续使用既有稳定 ToolStatus/error_code，并在工具结果中保留请求耗时与失败阶段；401/403、超时、非法响应不得伪装为空结果。
- `TOOL_FINISHED` 或独立 RAG 事件携带上述摘要，诊断 API 可直接展示；不改变最终 evidence 与 answer claim 的生成规则。

### FR-6：trace 上下文与日志

- AI-Service 调用 RAG 时传播 `X-Trace-ID`，并尽可能同时传播 `X-Run-ID / X-Turn-ID / X-Attempt-No`；测试使用 MockTransport 断言请求头。
- 新增模型/RAG 日志使用统一的 `trace_id/run_id/turn_id/attempt_no` 前缀或结构化 key=value；不得记录 token、密钥、完整证据正文。
- Session 结算日志补充 trace_id，保持与 run_events 的关联。
- 不要求在本轮改造飞书入口、worker、数据库访问和所有第三方 SDK 的全部日志。

### FR-7：兼容、文档与验收

- 不新增数据库表或列，不修改已发布 Alembic revision；若实现发现必须迁移，应先更新规格并取得确认。
- 更新 `docs/DESIGN.md` 当前态、`docs/HANDOFF.md` 待办状态、`docs/CODE_GUIDE.md` 索引，并新增一份 `discuss/20261205-run-observability.md` 变更记录，写明接口、字段、口径、限制和实测状态。
- 新增或更新自动化测试，覆盖鉴权、查询组装、空 run、跨 attempt 排序、claim/citation 关联、校验事件、usage、RAG 过滤统计、trace header 和隐私边界。
- 运行可行的 Ruff 与 pytest；受本机沙箱 SQLite Alembic 限制未能运行的部分必须如实记录，不得宣称全量通过。

## Non-Functional Requirements

- **NFR-1**：诊断接口全部为只读查询，不触发 worker、重试、模型、RAG、事件写入或状态变更。
- **NFR-2**：诊断查询必须限制单次返回的 run/event/claim/citation 数量在现有数据契约的合理上界内；不得加载无关消息全文或跨 conversation 数据。
- **NFR-3**：新增外部调用字段均为可选或具备安全默认值，旧测试、旧事件和无 usage 的模型响应保持兼容。
- **NFR-4**：遥测失败仍遵循现有 EventSink 失败策略，不额外吞掉异常或改变回答安全边界；不为了“可观测”绕过事务和租约约束。
- **NFR-5**：新增代码使用类型注解、中文 docstring、稳定字符串枚举和现有时间工具；AI-Service 继续不得 import Session ORM。
- **NFR-6**：测试与文档不得包含真实 API key、群 ID、open_id、用户隐私或生产连接串。

## Constraints

- **Technical**：Python 3.12+、FastAPI、Pydantic v2、SQLAlchemy async、PostgreSQL 运行时、pytest 临时 SQLite；AI-Service 与 Session 通过 `ai_service.contracts.agent` 共享契约，不共享 ORM。
- **Environment**：当前沙箱的文件 SQLite Alembic DDL 可能报 `no such table`；完整迁移测试需在沙箱外补跑。不得把 `Base.metadata.create_all` 测试替代为迁移一致性结论。
- **Scope**：用户已明确选择 P0 + P1 遥测；完整质量评测、OTel/Prometheus 和语义安全检测不在本轮。
- **Workspace**：只修改当前任务相关文件，不回滚无关改动，不创建 Git commit。

## Assumptions

1. `trace_id` 由 Session 在同一 turn 的多次 attempt 间保持稳定；当前 `build_agent_request` 使用 `claimed.trace_id or claimed.turn_id`，历史数据可能为空。
2. 对 `runs.trace_id` 为空的历史 run，按 `turn_id` 作为兼容 trace 键查询；响应中的 trace_id 使用该有效值，但不回写历史行。
3. `run_events.payload` 是 JSON，足以承载本轮结构化摘要；暂不需要按 token/model/error 做跨 run SQL 聚合。
4. 诊断接口面向受信内部网络或运维网关，不直接暴露公网；现有 `INTERNAL_SERVICE_TOKEN` 足以证明服务调用方身份，不代表最终用户权限。
5. RAG 返回的 score 仅用于诊断排序观察，不据此改变现有融合、过滤和引用规则。

## Acceptance Criteria

### AC-1：内部诊断接口可按 run 或 trace 查询

- **Type**: `rule`
- **Given**: 一个或多个已存在的 run，以及正确/错误/缺失的内部 token
- **When**: 调用诊断端点并传入 run_id、trace_id 或非法参数组合
- **Then**: 正确 token 获得所属 trace 的全部 attempt；错误 token 返回 401；参数组合返回 400；不存在返回 404；GET 不改变任何业务表状态
- **Pass Condition**: API 集成或等价路由测试覆盖上述分支并通过
- **Evidence**: `tests/test_run_diagnostics.py`、测试命令输出、脱敏响应样例

### AC-2：诊断响应能还原事件、repair、claim—evidence 和最终答案

- **Type**: `rule`
- **Given**: 一个包含 phase/tool/validation 事件、answer claims、claim-citation 关联和最终回答的 run
- **When**: 按 run_id 和 trace_id 分别查询
- **Then**: 事件按 seq 排序；repair 次数和原因与事件一致；每条 claim 关联正确 citation 版本、trust、visibility；最终文本和 digest 可读取；失败/无答案 run 返回空集合或 null
- **Pass Condition**: 测试构造至少两个 attempt 和两条 claim，断言跨 attempt 顺序、关联 ID、空结果和 digest；全部通过
- **Evidence**: 诊断服务/API 测试与响应字段断言

### AC-3：校验失败与修复过程可统计

- **Type**: `rule`
- **Given**: 模型非法输出、首次 claim 校验失败后修复成功、第二次仍失败、无修复预算以及 Session 复验失败
- **When**: 执行 Driver 或 Session 结算
- **Then**: 产生带必需字段的 `FAIL / REPAIRED / DEGRADED` 事件；只有实际通过的修复记录为 `REPAIRED`；attempt_no/repair_index/error_code 正确；事件通过 payload 校验并按 seq 持久化
- **Pass Condition**: 五条路径均有回归断言，既有合法回答的 `CLAIM_VERIFIED/PASS` 不变
- **Evidence**: Driver、事件契约和 `finish_attempt` 测试

### AC-4：模型调用耗时、usage 与版本可追踪

- **Type**: `rule`
- **Given**: 模型响应包含或不包含 usage，以及模型成功、无效 JSON、超时/HTTP 失败和测试假 Builder
- **When**: 执行一次或多次模型调用
- **Then**: 每次调用均有 `MODEL_CALL_FINISHED`；真实 usage 被解析且缺失保持 null；model、prompt/contract 版本、call/repair index、duration、status/error 可查询；密钥和原始响应正文不出现
- **Pass Condition**: usage 正负例、失败路径和假 Builder 兼容测试通过
- **Evidence**: `test_structured_draft_builder.py`、`test_agent_driver.py` 或新增遥测测试

### AC-5：RAG 召回与过滤原因可诊断

- **Type**: `rule`
- **Given**: RAG 返回多条不同 score、来源、domain、resource 和 visibility 的 hits，其中部分会被过滤；另覆盖空 hits 和 RAG 异常
- **When**: 执行 SearchKnowledgeAdapter
- **Then**: 工具结果/事件包含耗时、上游数、返回数、各过滤数、coverage、top scores 与最多 10 条候选处置；候选不含完整 snippet；异常仍为稳定错误且不伪装 EMPTY
- **Pass Condition**: 至少覆盖 source/domain/resource/visibility 四类过滤、空结果和超时；断言计数之和与处置列表一致
- **Evidence**: `test_agent_tools.py`、`test_http_rag_retrieval.py` 及新增遥测断言

### AC-6：trace 上下文与隐私边界落实

- **Type**: `rule`
- **Given**: 一次带 trace/run/turn/attempt 的 AI-Service → RAG 调用，以及一条包含敏感标记的证据
- **When**: 检查出站请求头、日志和遥测 payload
- **Then**: RAG 请求含 `X-Trace-ID` 和可用的 run/turn/attempt header；新日志带齐上下文；事件不包含 Authorization、API key、完整 prompt 或完整未引用 snippet；不新增数据库迁移
- **Pass Condition**: MockTransport、日志或 payload 测试通过，Alembic revisions 无变化，代码审查未发现密钥泄露
- **Evidence**: 请求头断言、敏感字符串 negative assertion、迁移目录 diff

### AC-7：回归、文档和实测结论可信

- **Type**: `rule`
- **Given**: 完成实现后的工作区
- **When**: 运行 Ruff、可执行的 pytest 子集/全量测试并核对文档
- **Then**: 新代码通过 Ruff；可运行测试通过；若完整 pytest 受沙箱限制，明确记录失败阶段和未验收项；DESIGN/HANDOFF/CODE_GUIDE/discuss 与真实接口一致
- **Pass Condition**: 命令和结果被记录，无“全量通过”的不实声明；变更文档和索引齐全
- **Evidence**: 命令输出、`discuss/20261205-run-observability.md`、文档链接与任务 Completion Evidence
