# Agent Run 可观测性与排障 API - 实施计划

## Task 1: 扩展事件契约与隐私安全遥测基础

- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Description**:
  - 在 `ai_service/contracts/agent.py` 增加 `VALIDATION_FINISHED`、`MODEL_CALL_FINISHED`、`RAG_RETRIEVAL_FINISHED` 事件类型；保持既有事件不变。
  - 在 `RunEventService._PAYLOAD_RULES` 登记必需字段，允许各事件携带调用索引、repair、耗时、错误码、usage 和候选摘要。
  - 定义共享的稳定 result/status/disposition 字符串约定及候选摘要最大长度；确保 payload JSON 可序列化、无密钥和完整证据正文。
  - 增加契约与 payload 校验测试，确认旧事件兼容、新事件缺字段会被拒绝。
- **Acceptance Criteria Addressed**: AC-3、AC-4、AC-5、AC-6
- **Test Requirements**:
  - `rule` TR-1.1: 三类新事件可通过 Pydantic 与 Session payload 校验，缺少必需 `check_name/result` 或 `status/duration_ms` 时返回明确校验错误。
  - `rule` TR-1.2: 既有六类事件和旧客户端无需新增字段仍可反序列化；候选列表最多 10 条且不含 `snippet` 原文。
- **Notes**: 不新增 ORM 字段或迁移。具体必填规则可按事件类型区分，避免把不适用的 claim_id/evidence_ids 设为全局必填。
- **Completion Evidence**:
  - 新增 `VALIDATION_FINISHED`、`MODEL_CALL_FINISHED`、`RAG_RETRIEVAL_FINISHED`，并在 `_PAYLOAD_RULES` 校验非负整数、result 枚举和最多 10 条候选。
  - 2026-12-05 执行 `pytest --noconftest tests/test_agent_contracts.py -q`：16 passed；新增三类 payload 与旧事件兼容用例。

## Task 2: 采集模型调用耗时、usage 与 trace 上下文

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 为 DraftBuilder 增加可选调用结果元数据兼容层；真实 OpenAI 客户端解析模型名、prompt/contract 版本、prompt/completion tokens 和响应 usage。
  - 在 Driver 中按每次 build 发出 `MODEL_CALL_FINISHED`，记录 call_index、repair_index、duration_ms、status、error_code 和可用 usage；假 Builder 无 usage 时仍记录 null。
  - 模型成功、无效输出、超时、HTTP 错误和响应过大均覆盖；异常路径不得遗漏结束事件。
  - 为模型 HTTP 请求增加 trace headers，日志统一带 run 上下文，不记录 Authorization、prompt 或原始响应正文。
- **Acceptance Criteria Addressed**: AC-4、AC-6
- **Test Requirements**:
  - `rule` TR-2.1: 标准 OpenAI usage 与 input/output token 别名均可解析；缺失 usage 为 null，不断言为 0。
  - `rule` TR-2.2: 成功和至少一类模型失败均产生一次结束事件，duration_ms 非负，call_index 递增，repair_index 正确。
  - `rule` TR-2.3: MockTransport 断言 trace headers；日志/事件 negative assertion 不含测试 API key 和完整 prompt。
  - `rule` TR-2.4: 既有 Good/Bad/NullDraftBuilder 测试不修改其 build 签名即可运行。
- **Completion Evidence**:
  - 新增 `ai_service/telemetry.py`：ContextVar trace 上下文、统一日志字段、模型版本与 usage 元数据。
  - OpenAI 客户端支持 `build_with_metadata`，解析 prompt/completion 或 input/output tokens；缺失为 None；请求传播四个 X-* trace header。
  - Driver 对每次实际 build 发 `MODEL_CALL_FINISHED`，包含 call/repair index、duration、status/error 和 usage；假 Builder 无需改签名。
  - 2026-12-05 执行 `pytest --noconftest tests/test_structured_draft_builder.py tests/test_agent_driver.py -q`：44 passed，含 usage 正负例、失败调用事件和 header 断言。

## Task 3: 采集 RAG 命中、过滤、coverage 与候选处置

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 扩展 RAG 检索结果对象，保留 citations、coverage、hit score、上游数量及必要的 response/trace 元数据；保持 `RetrievalProvider` 测试替身可通过轻量兼容方式返回旧列表。
  - 在 SearchKnowledgeAdapter 中统计 source/domain/resource/visibility 过滤、最终返回、空结果、top scores 和最多 10 条候选处置，并生成 snippet 长度与内容哈希。
  - 将耗时、error_code、retryable、coverage 和候选摘要写入 `RAG_RETRIEVAL_FINISHED` 或既有 `TOOL_FINISHED` 的稳定扩展字段；不改变 Evidence 与最终回答规则。
  - HttpRagRetrieval 传播 `X-Trace-ID/X-Run-ID/X-Turn-ID/X-Attempt-No`，由 Adapter/ToolContext 传入；异常路径保留稳定错误。
- **Acceptance Criteria Addressed**: AC-5、AC-6
- **Test Requirements**:
  - `rule` TR-3.1: 构造至少四条候选，分别因 source/domain/resource/visibility 被过滤，断言计数、首个处置原因和 returned 数量一致。
  - `rule` TR-3.2: 空 hits 产生 EMPTY 与零候选摘要；RAG 超时/500 保持 TIMEOUT/FAILED 和原 error_code，不转为空结果。
  - `rule` TR-3.3: 候选摘要包含 source/version/score/disposition/snippet_chars/hash，不包含完整 snippet，最多 10 条。
  - `rule` TR-3.4: RAG 请求包含 trace headers；既有 HTTP 契约测试和 scope 安全过滤测试通过。
- **Completion Evidence**:
  - `RetrievalBatch` 保留 citations/coverage/upstream_count/trace_id 与 hit score；旧列表 Provider 自动兼容。
  - Adapter 按 source/domain/resource/visibility 固定优先级生成 disposition 和计数，最多 10 条来源摘要，只保留 snippet 字符数与 SHA-256 前 16 位。
  - Driver 新增 `RAG_RETRIEVAL_FINISHED` 和统一上下文日志；异常继续使用原错误码，不转为空结果。
  - 2026-12-05 执行 `pytest --noconftest tests/test_http_rag_retrieval.py tests/test_agent_tools.py tests/test_agent_driver.py -q`：62 passed。期间发现并修复 RAG 事件误用未定义 request 的真实缺陷。

## Task 4: 贯通校验失败、修复成功与最终降级事件

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 在 Driver 的模型解析失败、ClaimVerifier 首次失败、repair 成功、第二次失败和无预算降级路径发出 `VALIDATION_FINISHED`。
  - 记录 check_name、error_code、claim_id/evidence_ids（可从 ClaimVerificationError 提取时）、attempt_no、repair_index、result 和 duration_ms。
  - 区分 `FAIL`、`REPAIRED`、`DEGRADED`，确保 repair 调用失败或第二次校验失败不会误记为 REPAIRED。
  - Session `finish_attempt` 复验失败时，在结算事务内追加 `VALIDATION_FINISHED/DEGRADED`，再走既有失败结算；保留现有 CLAIM_VERIFIED/PASS。
- **Acceptance Criteria Addressed**: AC-3、AC-7
- **Test Requirements**:
  - `rule` TR-4.1: EVIDENCE_NOT_FOUND 首次失败产生 FAIL，repair 后合法回答产生 REPAIRED；repair 调用失败只产生 FAIL/DEGRADED。
  - `rule` TR-4.2: 第二次校验失败和无 repair 预算均产生 DEGRADED，最终 diagnostics.error_code 与事件一致。
  - `rule` TR-4.3: Session 复验失败产生带 `side=session_settlement` 的事件且 run 进入既有失败/重试分支；不重复写入成功 claim/citation。
  - `rule` TR-4.4: 事件 seq/client_seq 保持连续，既有事件顺序测试按新增事件更新后仍验证单调与幂等。
- **Completion Evidence**:
  - `test_validation_failures_and_successful_repair_are_ordered`、`test_second_validation_failure_is_degraded_not_repaired`、`test_no_repair_budget_emits_degraded_without_second_call` 通过，断言 FAIL/REPAIRED/DEGRADED、claim/evidence 和 repair index。
  - 模型 JSON 失败与修复也记录 VALIDATION_FINISHED；`ClaimVerificationError` 携带 claim/evidence 上下文。
  - `test_session_settlement_validation_failure_is_recorded` 在内存 SQLite 通过；`test_agent_finish.py` 因 Alembic 沙箱错误未执行，未宣称该文件通过。

## Task 5: 实现内部 run 诊断查询服务与 API

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1、Task 4
- **Description**:
  - 新增只读诊断查询模块和 Pydantic 响应模型，按 run_id 找到 turn/trace，或按 trace_id 经 `runs.trace_id` 与历史 `turn_id` 兼容查询全部 attempt。
  - 批量加载 runs、events、claims、claim_citations、citations 和 answer message，按 attempt/seq/position/rank 组装；限制合理返回上界。
  - 汇总 repair 记录、最终错误、diagnostics、outcome digest 和最终答案；缺失数据使用空集合/null。
  - 在 `internal_agent.py` 增加 GET `/runs/{run_id}/diagnostics` 与 GET `/traces/{trace_id}/diagnostics`（或等价单一查询端点），复用内部 token，实现 400/401/404。
  - 保持查询不提交业务变更，不调用任何外部服务。
- **Acceptance Criteria Addressed**: AC-1、AC-2、NFR-1、NFR-2
- **Test Requirements**:
  - `rule` TR-5.1: 正确 token 下 run 查询返回同一 trace 的两个 attempt，事件按 seq 排序；trace 查询结果一致；错误/缺失 token 为 401，非法参数为 400，不存在为 404。
  - `rule` TR-5.2: 两条 claim 分别关联正确 citation，响应含 doc_version/trust/visibility、最终答案、digest、repair 次数和原因。
  - `rule` TR-5.3: 失败/取消/无 answer 的 run 返回空 claims/citations/events 中已有部分和 null answer，不抛 500。
  - `rule` TR-5.4: 只读测试比较查询前后 run 状态、事件数和消息数不变；不允许普通用户 JWT 代替内部 token。
- **Completion Evidence**:
  - 新增 `feature_assistant/services/run_diagnostics.py`、`feature_assistant/schemas/diagnostics.py` 和 `GET /internal/v1/agent/diagnostics`。
  - `tests/test_run_diagnostics.py` 3 passed：跨 attempt/claims/citations、400/401/404、只读计数、历史 turn_id 回退；使用独立内存 SQLite，不连接 PostgreSQL。
  - 未额外实现普通用户 JWT 诊断入口；内部路由只接受共享 token。

## Issue RV-1: 修复预算耗尽误报 REPAIRED

- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - 首次模型非法输出占用 repair 预算后，若 model call budget 已耗尽，第二次 `_build_draft` 返回 None；当前 else 仍发 REPAIRED，最终却是 NO_STRUCTURED_DRAFT。
- **Acceptance Criteria Addressed**: AC-3
- **Test Requirements**:
  - `rule` TR-RV-1.1: `agent_max_model_calls=1` 时只产生 FAIL/DEGRADED，不出现 REPAIRED，结果为 NO_STRUCTURED_DRAFT。
- **Completion Evidence**: `test_model_repair_budget_exhausted_does_not_emit_repaired` 通过；先判 None 并立即 DEGRADED，不再进入 REPAIRED 分支。

## Issue RV-2: repair_count 漏计失败的第二次校验

- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - 诊断仅统计 REPAIRED 事件，导致 repair_index=1 后仍 DEGRADED 的 run repair_count=0。
- **Acceptance Criteria Addressed**: AC-2
- **Test Requirements**:
  - `rule` TR-RV-2.1: 不同非零 repair_index 的 FAIL/REPAIRED/DEGRADED 均计入次数，重复事件不重复计数。
- **Completion Evidence**: `test_failed_repair_still_counts_as_one_attempt` 通过；按非零 repair_index 集合去重计数。

## Issue RV-3: 上游 trace/超长字段可撑爆事件上限

- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - RAG 响应 trace_id、模型名等可选字符串未限长，可能产生超过 64 KiB 的事件并触发 EventSinkFailure。
- **Acceptance Criteria Addressed**: AC-5、AC-6
- **Test Requirements**:
  - `rule` TR-RV-3.1: 70,000 字符 upstream trace 被截断，事件 JSON 有界且不含完整长字符串；正常短 trace 保留。
- **Completion Evidence**: `test_upstream_trace_id_is_bounded` 通过，70,000 字符截为 128；模型响应名同样限长 128。

## Issue RV-4: 跨 turn trace 查询与 truncated 不严谨

- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - run 查询固定当前 turn；trace 查询先限 run 再取 turn，可能漏掉同 trace 跨 turn 的 run，截断标记也可能回落为 false。
- **Acceptance Criteria Addressed**: AC-1、AC-2、NFR-2
- **Test Requirements**:
  - `rule` TR-RV-4.1: run 查询按有效 trace_id 覆盖跨 turn attempt；构造两个 turn 同 trace 均返回。
  - `rule` TR-RV-4.2: 超过 100 run 时 truncated 保持 true，且不加载越界 run。
- **Completion Evidence**: `test_run_query_covers_same_trace_across_turns` 通过；查询直接按有效 trace 过滤 run，先取 MAX_RUNS+1 再裁剪并设置 truncated。超过 100 run 的边界仅由代码审查支持，未单独构造 101 行测试。

## Issue RV-5: 诊断参数校验先于 token 返回 422

- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - 超长 query 参数在 handler 手动鉴权前被 FastAPI 422 拒绝，错误 token 时泄露参数校验行为，不符合统一 401 口径。
- **Acceptance Criteria Addressed**: AC-1
- **Test Requirements**:
  - `rule` TR-RV-5.1: 缺失/错误 token 且参数超长时仍为 401；正确 token 超长参数为 422/400。
- **Completion Evidence**: API 测试断言无 token + 100 字符 run_id 返回 401，正确 token 返回 422；鉴权改为路由 dependencies。

## Issue RV-6: 诊断 ORM selectin 加载无关全文

- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - Turn.messages/input_messages/runs 与 Run.citations 为 lazy=selectin，诊断查询会额外加载无关消息 raw_payload 和 citation 全文。
- **Acceptance Criteria Addressed**: AC-2、NFR-2、AC-6
- **Test Requirements**:
  - `rule` TR-RV-6.1: 查询使用 noload 关闭无关关系，SQL/身份映射证据表明未加载 Turn.messages 与 Run.citations；显式 citation 查询仍只组装摘要。
- **Completion Evidence**: 使用 `lazyload` 关闭 Turn.messages/input_messages/runs 与 Run.citations 的 selectin；`test_diagnostics_do_not_load_unrelated_relationship_tables` 通过 SQL 监听确认无 turn_messages 查询、citations 仅显式查询一次，answer message 按 ID 读取。

## Issue RV-7: RAG 超量分支计数口径不一致

- **Status**: `completed`
- **Priority**: low
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - 21 条候选全通过 scope 但超过 20 条上限时，returned=0/filtered=0，与 upstream=21 和候选 RETURNED 不一致。
- **Acceptance Criteria Addressed**: AC-5
- **Test Requirements**:
  - `rule` TR-RV-7.1: 超量分支单列 over_limit/rejected_count，不把上限拒绝伪装成 scope 过滤；文档同步口径。
- **Completion Evidence**: `test_rag_over_limit_is_reported_separately_from_scope_filters` 通过；事件新增 over_limit/rejected_count，filtered_count 只含四类 scope/visibility 首因。

## Issue RV2-1: 事件出口缺少统一字节预算

- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R2
- **Description**:
  - 模型可返回 70,000 字符 evidence id，ClaimVerificationError 会把它带入事件；RAG coverage/候选也需要统一上限。仅截断 upstream_trace/model 不能保证 NDJSON 单行不超过 64 KiB。
- **Acceptance Criteria Addressed**: AC-3、AC-5、AC-6
- **Test Requirements**:
  - `rule` TR-RV2-1.1: 70,000 字符 evidence id 经 Driver 校验失败/降级后，所有事件序列化均低于 Session 单行上限，不发生 EventSinkFailure。
  - `rule` TR-RV2-1.2: 大体积可选 coverage/candidates 被有界裁剪，必需字段保留；事件 payload 有明确截断标记。
- **Completion Evidence**: `bound_event_payload` 在 Driver 出口按 32 KiB 预算裁剪可选明细并标记 payload_truncated；Session 增加 evidence id 长度/数量校验。70,000 字符 evidence id 的 Driver 测试通过，所有事件 <64 KiB。

## Issue RV2-2: 全局 LIMIT 导致单 run 截断不可见

- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R2
- **Description**:
  - 事件和 claim 查询使用跨 run 全局 LIMIT；单 run 超过 1000/100 条时可能漏掉尾部且顶层 truncated=false。
- **Acceptance Criteria Addressed**: AC-2、NFR-2
- **Test Requirements**:
  - `rule` TR-RV2-2.1: 单 run 构造 MAX+1 事件/claim 时只返回上限数量，顶层 truncated=true，并标记对应 run；其他 run 数据不被全局配额挤掉。
- **Completion Evidence**: `test_per_run_event_and_claim_limits_mark_truncated` 构造 1001 事件/101 claims，断言返回 1000/100、两个 run 级标记和顶层 truncated 均为 true；查询改为逐 run MAX+1。

## Issue RV3-1: 中长 evidence id 与 Session 结算旁路未统一规范化

- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R3
- **Description**:
  - 257–4000 字符 evidence id 不触发总字节裁剪，但超过 Session 单项 256 限制；Session 自己的 append_session_event 也未走 AI 出口裁剪。
  - ClaimVerificationError 消息可能携带超长 ID，进入 ExecutionFailure.message 的 2000 字符约束。
- **Acceptance Criteria Addressed**: AC-3、AC-6、AC-7
- **Test Requirements**:
  - `rule` TR-RV3-1.1: 1000 字符 ID 在 Driver 出口规范为 256 并通过 validate_event_payload；70,000 字符 ID 的 Session finish 事件同样限长，run 正常进入 FAILED。
- **Completion Evidence**: `test_medium_evidence_id_is_normalized_before_session_validation`、`test_session_settlement_bounds_long_evidence_id` 通过；`ClaimVerificationError` 消息截为 500 字符。

## Issue RV3-2: 极端嵌套 payload 的通用裁剪兜底

- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R3
- **Description**:
  - 仅递归一轮的裁剪对超深/循环结构不够，序列化本身也可能 RecursionError。当前固定事件形状不可达，但共享出口需要安全兜底。
- **Acceptance Criteria Addressed**: AC-6、NFR-4
- **Test Requirements**:
  - `rule` TR-RV3-2.1: 循环/不可序列化 diagnostics 经 bound_event_payload 后保留必需标量、设置 payload_truncated，不向 Driver 抛异常。
- **Completion Evidence**: `_json_size` 捕获序列化异常，递归收缩捕获 RecursionError，最终 `_emergency_payload` 只保留浅层标量/必要列表；`test_event_payload_budget_handles_deep_or_cyclic_values` 通过。

## Task 6: 文档、回归与独立评审整改

- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Task 2、Task 3、Task 4、Task 5
- **Description**:
  - 新增 `discuss/20261205-run-observability.md`，记录范围、API、事件字段、usage 缺失语义、候选过滤口径、隐私边界、无迁移结论和实测状态。
  - 更新 `docs/DESIGN.md` 的可观测/事件章节、`docs/HANDOFF.md` 的 P2 待办与已知限制、`docs/CODE_GUIDE.md` 索引；必要时同步 README 的内部接口说明。
  - 运行 Ruff 与可行的定向/全量 pytest；记录沙箱限制和未执行项。
  - 实现队列排空后进行一次独立只读评审，按证据处理 actionable findings。
- **Acceptance Criteria Addressed**: AC-7 及全部 AC 的独立复核
- **Test Requirements**:
  - `rule` TR-6.1: 文档中的端点、字段、事件名和配置与实际代码一致；CODE_GUIDE 只增加链接索引，变更文档说明未做 OTel/质量评测。
  - `rule` TR-6.2: `python -m ruff check feature_assistant ai_service tests` 通过；新增及受影响测试通过。完整 pytest 若受沙箱限制，保留原始失败阶段与未验证清单。
  - `rule` TR-6.3: `migrations/versions` 无新增或修改，依赖文件无变化；diff 不含密钥、真实群 ID/open_id 或无关重构。
  - `rubric` TR-6.4: 排障信息可用性；scale 1-5；1 = 仍需直接查多张表且无法定位校验失败，3 = API 能还原主要事件和引用但缺少部分上下文，5 = 一次查询即可定位 attempt、阶段、失败码、repair、模型/RAG 摘要及 claim—evidence；阈值 >= 4；证据为脱敏样例响应和独立评审。
- **Completion Evidence**:
  - 新增 `discuss/20261205-run-observability.md`，更新 DESIGN/HANDOFF/README/CODE_GUIDE；记录接口、事件、隐私、无迁移和真实测试限制。
  - 2026-12-05 Ruff 全量通过；R3 整改后最终定向回归 **160 passed**，R4 独立评审复跑同为 160 passed。完整 `pytest -q` 为 357 setup errors，均在 Alembic 初始迁移 SQLite DDL，未宣称通过。
  - `migrations/` 与 `requirements*.txt/pyproject.toml` 本轮未改；工作区已有依赖改动不归因于本任务。
  - 自评 TR-6.4 = 4/5：内部一次查询可定位 attempt、事件、错误码、repair、模型/RAG 摘要和 claim—citation；扣分项是没有前端视图、跨 run 搜索与聚合指标，符合本期非目标。
  - Review R1 的 RV-1～RV-7、R2 的 RV2-1/RV2-2、R3 的 RV3-1/RV3-2 均已修复；R4 独立评审 pass，无 actionable finding。
