# Agent Runtime 实施契约（评审收敛版）

> 状态：实施规格（设计稿，尚未实现）；已吸收第二轮评审及 Qoder 第三轮评审。Qoder 提出的 7 项 P0 已在契约语义层闭合；进入 P1 编码前仍须完成第 13.11/14.8 节列出的 schema、migration 与接口设计评审。本文件是 Agent Runtime 开发时唯一的契约依据。
> 日期：2026-12-03
> 上位决策：[20261203-agent-runtime-final-decision.md](20261203-agent-runtime-final-decision.md)
> 评审输入：[20261203-agent-runtime-final-review.md](20261203-agent-runtime-final-review.md)
> 被取代的提案：[20261203-agent-runtime-design.md](20261203-agent-runtime-design.md)、[20261203-agent-routing-research.md](20261203-agent-routing-research.md) 中与本文件冲突的部分仍保留为历史资料。
> 核验声明：本文件依据仓库设计文档及评审稿编写；评审稿记录了对当前代码的本机检查。本次整理本身通过 GitHub 远程读取和写入完成，没有重新 clone、运行测试或逐文件复核业务代码。本文是规格，不代表实现已经存在。

## 1. 目的与优先级

本文件把最终架构裁决补充为可实施的数据契约、事件协议、结果映射和 MVP 能力边界。

文档优先级：

1. 本文件：实施契约，定义字段、语义、不变式和验收条件；
2. `20261203-agent-runtime-final-decision.md`：架构方向与取舍记录；
3. `20261203-agent-runtime-final-review.md`：评审问题与理由；
4. 更早的 Runtime / Routing 提案：历史讨论，冲突部分不再作为实现依据。

若实现中发现本文与当前代码事实不符，先更新契约和 `docs/CODE_GUIDE.md`，再实现；不得静默按旧提案补接口。

## 2. 冻结的总体架构

采用：

**分层意图 + 静态 Workflow Registry + 类型化 Phase Driver + EventSink + Evidence Ledger + Claim Verifier + 有界只读工具调用。**

- Session Service 拥有 Conversation、Turn、Run、Attempt 和事件持久化。
- AI-Service 只执行单次 attempt，持有进程内 RunState，不自建 Run 生命周期表、EventStore 或业务 outbox。
- MVP 不引入 Multi-Agent、自由 ReAct 全局控制器、LangGraph / Temporal 等通用编排依赖。
- 外部能力必须是固定注册的具名工具；模型不能决定 URL、SQL、Python 或任意函数。
- MVP 只做文档口径知识问答、澄清和需求草拟；没有权威特征目录时不承诺特征存在性查询，不得确认特征缺口。
- 当前 worker 是单进程串行执行；MVP 不通过增加 worker 或自建调度器解决吞吐问题。

## 3. 领域契约

### 3.1 IntentResult：正交意图，不允许矛盾组合

字段：

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `task_intent` | TaskIntent | 必填 |
| `feature_route` | FeatureRoute | null | 仅特征相关任务可填 |
| `aspects` | list[Aspect] | 可空，多选 |
| `feature_ref` | string | null | 用户提及的名称、ID 或别名；保留原始表述 |
| `scope` | string | null | 域、表、业务范围 |
| `as_of` | string | null | 用户指定的日期或版本 |
| `confidence` | float | 0–1；仅作路由参考，不作为业务事实 |
| `provenance` | enum | rule / dictionary / embedding / llm |
| `needs_clarification` | bool | 是否缺少影响执行的关键信息 |
| `clarification_question` | string | null | needs_clarification=true 时提供一个最关键问题 |

TaskIntent：

- `feature_consultation`：咨询特征定义、单位、来源、版本、用法、血缘或质量；
- `feature_requirement`：提出新增、变更或扩展需求；
- `knowledge_qa`：询问平台规则、流程、概念或知识库文档；
- `smalltalk`：问候和轻量闲聊；
- `unsupported`：超出 MVP 能力范围。

MVP 不启用 `business_query`。该类请求归为 `unsupported`，不允许 Router 选中一个未启用的 workflow 后继续执行。未来注册真实业务 API 后，再单独启用该 TaskIntent。

FeatureRoute（只用于特征相关任务）：

- `existing`：用户主要在咨询现有特征；
- `potential_gap`：用户表达新增/变更诉求，尚待取证；
- `unsure`：特征目标或检索方向不明确。

不再定义 `out_of_scope`；职责外请求由 `task_intent=unsupported` 表达。是否需要追问只由 `needs_clarification` 表达，不再增加 `task_intent=clarification`。因此不存在 `clarification + needs_clarification` 或 `unsupported + out_of_scope` 的双重语义。

兼容矩阵：

| TaskIntent | FeatureRoute | 规则 |
| --- | --- | --- |
| feature_consultation | existing / unsure | 合法；potential_gap 只在用户明确提出新增/变更意图时使用 |
| feature_requirement | potential_gap / existing / unsure | 合法；existing 表示先核对已有能力，不能据此判定变更 |
| knowledge_qa | null | 必须为空 |
| smalltalk | null | 必须为空 |
| unsupported | null | 必须为空 |

任何不在矩阵内的组合均视为结构化输出无效，走一次受限修复；仍无效则 DEGRADED，不得猜测纠正后继续调用工具。

### 3.2 Aspect

允许值：`definition`、`unit`、`source`、`version`、`lookup`、`usage`、`lineage`、`quality`。

只收集会改变检索范围或最终结论的 slots。缺少非关键 slot 不应阻塞回答。

### 3.3 Decision 与 ReplyType

MVP 的最终 Decision / ReplyType：

- `ANSWER`
- `CLARIFY`
- `HANDOFF`
- `DEGRADED`
- `DECLINE`

`FEATURE_GAP`、`FEATURE_CHANGE` 是未来权威目录接通后的业务判定，不是当前 MVP 可输出的确定结果。当前可以记录内部 `gap_candidate`，但对用户只允许表达“当前资料未能核实”或提出澄清，不得说“平台没有该特征”。

`Decision` 是业务判定；`ReplyType` 是面向上游的结果分类。MVP 中二者使用相同枚举值，避免出现无法映射的状态。Phase 与 ReplyType 必须保持独立。

### 3.4 ToolStatus 与 ToolResult

ToolStatus：

- `OK`：调用成功且返回有效数据；
- `EMPTY`：调用成功，结果集为空；
- `FAILED`：超时、网络、服务端错误或输出解析失败；
- `NOT_IMPLEMENTED`：能力尚未接入；
- `DENIED`：认证或授权拒绝；
- `INVALID_INPUT`：参数不符合工具 schema。

ToolResult 必须包含：

| 字段 | 说明 |
| --- | --- |
| `tool_name`、`tool_version` | 注册表中的稳定身份 |
| `status` | ToolStatus |
| `data` | 成功时的类型化结果；其他状态为空 |
| `error_code` | 稳定内部错误码，不含密钥或原始敏感响应 |
| `retryable` | 由工具执行器判定，不由模型决定 |
| `duration_ms` | 实际耗时 |
| `coverage` | 仅适用于需要判断查询覆盖度的目录查询 |
| `evidence_ids` | 归一化后生成的证据 ID 列表 |

禁止把 `EMPTY`、`FAILED`、`NOT_IMPLEMENTED`、`DENIED` 或 `INVALID_INPUT` 归一化成同一个空列表。

### 3.5 ToolSpec

每个工具必须静态注册以下元数据：

| 字段 | 说明 |
| --- | --- |
| `name`、`version` | 稳定名称和契约版本 |
| `effect` | MVP 仅允许 `READ` |
| `input_model`、`output_model` | Pydantic 输入/输出 schema |
| `endpoint_id` | 服务端 allowlist 中的端点标识，不接受模型提供 URL |
| `method` | 固定 HTTP method |
| `timeout_s` | 单次调用超时上限 |
| `max_output_bytes` | 响应体硬上限 |
| `idempotent` | 是否幂等 |
| `requires_approval` | MVP 所有写操作均禁用；只读工具按权限策略执行 |
| `max_calls_per_run` | 每次 attempt 的最大调用次数 |
| `enabled` | 未实现或未获准的工具必须为 false |
| `auth_mode` | 服务端配置的身份模式；模型永远不可见 token |

认证具体采用 delegation 还是服务身份，必须在工具接入设计中按目标 API 的授权语义确认；不得在本契约中假定某一种凭据已可用。执行器须在调用前做工具级授权校验，并在目标系统可用时传递最小权限身份。禁止把 token 放进 prompt、模型响应、事件或日志。

工具执行器还必须实施 endpoint allowlist、禁止重定向到非 allowlist 主机、限制响应大小、连接/读取超时和安全日志。不得提供万能 HTTP proxy。

MVP 注册表：

| Tool | enabled | 行为 |
| --- | --- | --- |
| `search_knowledge` | 接入真实 RAG 前为 false；可用 Fake Adapter 做契约测试 | 只读检索，输出统一 Evidence |
| `query_feature` | false | 返回 NOT_IMPLEMENTED，不得伪造目录数据 |
| 业务状态查询工具 | 不注册 | `business_query` 归入 unsupported |

模型客户端当前不具备已确认的 function calling / JSON schema 能力。第一版由服务端按 Workflow 静态映射工具，不依赖模型发起任意 tool call。只有验证模型网关支持结构化输出后，才允许把模型用于受限的工具选择建议；最终执行权始终在服务端 Registry。

### 3.6 Coverage：区分“没找到”与“没查全”

Coverage 用于权威目录查询，不用于把普通 RAG 无命中包装成“全量查询”。

字段：

- `queried_sources: list[str]`
- `matched: bool`
- `truncated: bool`
- `permissions_ok: bool`
- `complete: bool`
- `scope: object`：本次查询覆盖的域、表、版本或其他边界
- `limitations: list[str]`

只有同时满足以下条件，目录 EMPTY 才能成为缺口判定的必要证据：

1. ToolStatus 为 OK 或明确的 EMPTY；
2. `permissions_ok=true`；
3. `truncated=false`；
4. `complete=true`；
5. 查询 scope 覆盖用户所问范围；
6. 权威目录的 owner 明确承诺该查询接口在该 scope 下具备完整性。

任一条件不满足，结论只能是“无法核实”，不能推出不存在。

### 3.7 Evidence 与 AnswerClaim

Evidence 是一次工具观察的不可变快照，至少包含：

- `evidence_id`
- `kind`：RAG_CHUNK / CATALOG_RECORD / HTTP_RECORD / USER_INPUT
- `source_type`、`source_id`
- `source_version`（允许显式的 immutable hash / snapshot id；不得用伪造版本填充）
- `title`、`snippet`、`url`
- `visibility`、`trust`
- `observed_at`
- `tool_call_id`

统一知识库每个可引用 chunk 必须提供 `source_type`、`source_id`、`doc_version`、`visibility`、`trust`。缺少必要元数据的 chunk 不得作为正式引用。不同来源可以共享一个逻辑检索入口，但必须按来源类型、权限、域和版本做服务端强制过滤；不能依赖模型自行选择 ACL filter。

AnswerClaim：

- `claim_id`
- `text`
- `claim_type`：FACT / OPINION / PROCESS
- `evidence_ids: list[str]`

规则：

- FACT 至少关联一个有效 Evidence；
- OPINION 必须明确表达为观点/建议，不能伪装成客观事实；
- PROCESS 仅用于澄清问题和流程提示；若包含事实断言，必须拆成 FACT；
- Evidence 必须属于当前 run 的证据集合，且可见范围不超过当前用户权限；
- 引用由服务端根据 Evidence 元数据渲染，模型不得生成引用编号、source id 或 URL。

### 3.8 AgentResult

必需字段：

| 字段 | 说明 |
| --- | --- |
| `run_id`、`attempt_no` | 对应上游执行尝试 |
| `outcome_type` | ReplyType |
| `answer` | 用户可见回答；HANDOFF 等可为空 |
| `claims` | AnswerClaim 列表 |
| `evidence` | 本次执行使用的 Evidence 快照 |
| `gap_candidate` | 可空；只表示候选，不是确定缺口 |
| `diagnostics` | 稳定错误码、工具状态、预算摘要；不得含思维链或密钥 |
| `usage` | token、模型调用次数、工具调用次数、耗时和成本估算 |

`gap_candidate` 至少包含用户需求摘要、已查资料范围、未解决问题和置信说明；MVP 只供展示/用户确认，不直接创建工单。

## 4. EventSink 与持久化协议

### 4.1 所有权与事务边界

- Session Service 是事件唯一持久化所有者。
- AI-Service 通过 `EventSink.emit(event)` 输出事件；本地只维护单次执行的 RunState。
- 不使用 AI-Service EventStore.load/append，不承诺跨进程 checkpoint/resume。
- Agent 进度事件按单条或小批次短事务持久化；不持有数据库事务等待模型或 HTTP。
- 最终回答、claims、citations 和最终 Run 状态由 `RunService.finish` 在一个短事务中结算。
- 进度事件与 finish 不是一个全局原子事务。崩溃可能留下已记录的部分进度事件但没有最终回答；上游依靠 attempt 状态和租约处理重试。
- MVP 不在 AI-Service 建业务 outbox。若未来需要可靠副作用，必须由实际副作用所有者在同库事务内写入业务状态和 outbox。

### 4.2 RunEvent 字段

| 字段 | 说明 |
| --- | --- |
| `event_id` | UUID；发送端生成，幂等去重键 |
| `run_id` | Session Service 的 run 标识 |
| `attempt_no` | attempt 序号；不可省略 |
| `client_seq` | AI-Service 在本 attempt 内从 1 单调递增 |
| `seq` | Session Service 持久化后分配的 run 级单调递增序号 |
| `event_type` | 固定事件枚举 |
| `visibility` | INTERNAL / PROGRESS / USER |
| `redaction_level` | PUBLIC_SAFE / REDACTED / INTERNAL_ONLY |
| `occurred_at` | AI-Service 事件时间 |
| `payload` | 对应 event_type 的版本化结构化 payload |
| `schema_version` | 事件 schema 版本 |

约束：

- `event_id` 全局唯一；重复上报同一 event_id 返回原持久化结果，不重复插入。
- `(run_id, attempt_no, client_seq)` 唯一；同一 client_seq 携带不同 event_id 或不同 payload 属协议错误。
- `(run_id, seq)` 唯一；seq 由 Session Service 在短事务内分配，客户端不得指定。
- 新 attempt 的 client_seq 从 1 重新开始；run 级 seq 跨 attempt 递增。
- 事件到达乱序时，服务端按接收顺序分配 seq，同时保留 client_seq；诊断时可识别缺口，不能假装客户端顺序已完整。
- 重连使用 `run_id + after_seq` 读取持久化事件；只返回 seq 大于 after_seq 的可见事件。断线重放允许重复，消费端按 seq 去重。
- attempt 已失效或 run 已终结时，迟到事件拒收或记录为内部诊断，不得改变终态。

### 4.3 MVP 事件类型

- `RUN_STARTED`
- `PHASE_CHANGED`
- `INTENT_CLASSIFIED`
- `TOOL_CALL_STARTED`
- `TOOL_CALL_FINISHED`
- `EVIDENCE_ADDED`
- `CLAIM_VERIFIED`
- `BUDGET_UPDATED`
- `RUN_COMPLETED`
- `RUN_FAILED`
- `RUN_CANCELLED`

每种事件有独立 payload schema。不得将完整 prompt、隐藏思维链、访问 token、原始凭据或未经脱敏的外部响应写入 payload。USER / PROGRESS 投影必须由 Session Service 白名单转换，不得直接把 INTERNAL 事件透传给用户。

### 4.4 事件表逻辑结构

Session Service 新增 `run_events`（具体 ORM 命名可遵循项目既有命名风格），至少包含第 4.2 节全部持久化字段及数据库约束：

- 主键：内部 event row id；
- 唯一索引：event_id；
- 唯一索引：run_id + seq；
- 唯一索引：run_id + attempt_no + client_seq；
- 查询索引：run_id + seq；
- 外键：run_id 指向现有 Run；
- JSON payload 必须有 schema_version。

本表是追加式审计/进度记录，不是第二套 Run 状态机。Run 的权威状态仍由现有 Run / Attempt 模型维护。保留期、归档与清理策略在 P2 上线前确定。

### 4.5 传输

AI-Service 到 Session Service 的事件流采用 NDJSON 作为候选传输编码：每行一个版本化 RunEvent，流结束由 HTTP 响应结束表达，不把传输断开解释为成功或取消。Session Service 边读边短事务写入事件，不持有长事务。

NDJSON 是内部执行协议的编码约定，不冻结公网 API、SSE 或 SSO 细节。若实现阶段发现现有 HTTP client / worker 模式更适合批量事件提交，可改为有界批次，但必须保留 event_id 幂等、client_seq、服务端 seq 和 after_seq 语义。

## 5. Claim / Evidence 持久化与校验

### 5.1 持久化选择

MVP 复用现有 citations 表保存可引用来源元数据，并新增：

- `answer_claims`：一条记录对应一条 AnswerClaim，关联最终 assistant message；
- `claim_citations`：Claim 与现有 citation 记录的多对多关系。

`answer_claims` 至少存储 claim_id、message_id、claim_type、claim_text、created_at；`claim_citations` 至少存储 claim_id、citation_id，并建立唯一约束。若实现前确认 citations 表无法表达 Evidence 的来源类型、来源版本、权限或观测时间，则先扩展 citations schema / migration，不得丢失这些字段或通过不可靠 URL 拼接代替。

Evidence 的运行时完整快照可以随 AgentResult 传输；最终落库只保留用户回答所需的引用元数据和 claim 映射。诊断事件不复制完整文档正文。

### 5.2 替换旧校验

当前 AnswerService 的“回答非空 + 引用集合是检索集合子集”校验必须被新校验完整替换，不得继续允许零引用的事实回答通过。当前模型客户端对缺少引用标记只 warning 的行为，也必须改为结构化校验失败。

校验步骤：

1. 校验 AgentResult schema 与 outcome_type；
2. 校验每个 FACT claim 至少有一个 evidence_id；
3. 校验 evidence_id 均存在于本次执行 Evidence Ledger；
4. 校验引用来源可见性、版本和 URL 等字段；
5. 校验模型没有引用未检索到的 source；
6. 校验 answer 中的事实性段落可映射到 claims；不能映射的事实断言拒绝通过；
7. 服务端生成 citations 与 claim_citations；
8. 校验失败最多进入一次 REPAIR；再次失败转 DEGRADED，不得通过 warning 放行。

模型只输出结构化 claims 和 evidence ids，不输出可被信任的 citation URL。服务端负责渲染引用。

## 6. Workflow 与 MVP 能力边界

### 6.1 MVP Workflow Registry

| Workflow | enabled | MVP 能力 |
| --- | --- | --- |
| knowledge_qa | 真实 RAG 接入后启用 | 单一逻辑检索入口，多来源分区，文档口径回答 |
| feature_consultation | 部分启用 | 只回答文档中有证据支持的定义、单位、来源说明等；不得确认特征存在性 |
| feature_requirement | 启用 | 检索已有文档、整理需求草案、指出待补信息；不确认 FEATURE_GAP |
| smalltalk | 启用 | 无工具轻量回复 |
| unsupported | 启用 | 明确说明 MVP 暂不支持 |
| business_query | 禁用 | 业务状态查询请求映射为 unsupported |

统一 KB 的定义是“一个逻辑检索入口 + 多来源分区”，不是要求所有来源进入同一物理索引。RAG 检索必须由服务端根据 Workflow 和用户权限注入 metadata filter，至少覆盖 source_type、domain/scope、version、visibility。模型不能放宽过滤条件。

RAG-only 回答必须使用明确措辞，例如“根据当前知识文档……”；不能将“文档没有提到”改写为“平台不存在”。

### 6.2 特征存在性与缺口

没有真实权威目录时：

- 不开放 query_feature；
- 不输出 FEATURE_GAP / FEATURE_CHANGE；
- RAG 命中只能证明某份文档有相关描述，不足以证明当前线上目录状态；
- RAG 无命中只说明本次文档检索未找到，不代表特征不存在；
- feature_requirement 只能生成 gap_candidate 草案并提示需目录核实。

接入权威目录后，必须先实现 Coverage，并通过完整性、权限、scope 的验收，再开放缺口判定。

### 6.3 GapCandidate 与工单

MVP 的 gap_candidate 只是一份候选需求草案，不自动创建工单。用户明确确认后，由 Session Service 的既有工单流程创建；创建动作按 run_id 或稳定 request key 幂等，避免重试重复建单。AI-Service 不直接写 Ticket，不直接发送飞书或渠道消息。

## 7. AgentResult 到 RunService.finish 的映射

Session Service 的 finish 契约必须从当前的成功/失败二分法扩展为显式结果类型。不能把所有非 ANSWER 结果都压成 error，也不能把业务判定只塞进 answer 文本。

| ReplyType | 结果持久化 | 用户可见行为 | 工单/副作用 |
| --- | --- | --- | --- |
| ANSWER | assistant message + claims + citations + run terminal state，同一 finish 事务 | 正常回答与引用 | 无 |
| CLARIFY | assistant message + outcome_type=CLARIFY + run terminal state | 只问一个最关键问题；等待用户新 Turn | 无 |
| HANDOFF | 记录结构化 handoff reason 和终态；若既有工单流程要求则调用对应 Session Service 服务 | 告知已转人工/需要人工处理；不得声称尚未发生的转派已成功 | 仅 Session Service 执行；按 run_id 幂等 |
| DEGRADED | 记录错误码、依赖状态、可安全展示的部分结果和终态 | 明确说明暂时无法核实/部分能力不可用 | 不自动建单、不伪装成成功 |
| DECLINE | assistant message + outcome_type=DECLINE + run terminal state | 说明不支持的范围 | 无 |

MVP 暂不允许 FEATURE_GAP / FEATURE_CHANGE 进入 finish。未来启用后必须增加独立映射，并要求权威目录证据。若引入用户确认建单，确认动作属于后续独立 Turn / 命令，不在生成回答的 finish 事务中隐式执行。

finish 事务应原子完成：最终 assistant message、claim 记录、claim-citation 关系、citation 元数据、Run / Attempt 结算状态。若数据库事务失败，整体回滚；事件表中先前已提交的进度事件保留，并由 attempt 恢复机制处理。

## 8. Phase Driver、预算、取消与 worker 吞吐

### 8.1 状态机

主流程：

`RECEIVED → UNDERSTAND → ROUTE → GATHER → DECIDE → VERIFY → FINALIZE → DONE`

有限回路：

- `GATHER → GATHER`：最多一轮追加规划，且受工具调用总预算限制；
- `VERIFY → REPAIR → VERIFY`：最多修复一次。

终止分支：

`CLARIFY / HANDOFF / DEGRADED / DECLINE → DONE`。

所有状态必须有合法入边和出边；启动时验证图可达性；未捕获异常映射 DEGRADED；所有路径最终 DONE。

### 8.2 时间与成本预算

不把 25s、0.05 USD 等评审参数写成领域常量。每次外部调用前计算：

`call_timeout = min(tool_or_model_timeout, remaining_run_budget - safety_margin)`

若剩余预算不足以安全发起调用，则停止调用并进入 DEGRADED。Run 总预算必须小于上游 lease 剩余时间并留出结果提交余量。Attempt 重试次数、单次 attempt 预算和跨 attempt 累计成本上限分别配置，不能只限制单次调用。

模型调用、工具调用、修复次数、总耗时、token 和估算成本均有硬上限。只对可重试的瞬时能力错误有限重试；权限、参数、schema、未实现错误不重试。禁止重跑整个 Agent 来代替能力级重试。

### 8.3 取消与失效 attempt

MVP 不依赖 HTTP 断连自动取消。Driver 在每个 Phase 边界及每次外部调用前后检查上游 attempt 是否仍有效；收到取消或 lease 失效后停止后续工具/模型调用，发出 RUN_CANCELLED（若事件通道仍可用），不提交最终成功结果。取消检查的具体传输方式由 Session Service 与 AI-Service 内部接入设计确定；在该通道实现前，不得宣称支持即时取消。

### 8.4 单 worker 吞吐约束

当前 worker 单进程串行领取和执行 run。MVP 保持该约束，不引入并发 worker；因此 Agent 长循环会增加同进程提醒、投递和后续 run 的排队延迟。

上线前必须测量并设定：
- run 执行时长 p50 / p95；
- run 队列等待时长 p50 / p95；
- 提醒与渠道投递最大延迟；
- 单 worker 稳态吞吐和峰值积压恢复时间。

这些目标数值需基于真实负载测量后填写，当前标记 TBD。若达不到既有渠道 SLA，先缩短预算、减少调用或调整执行隔离设计；不得未经评估直接启用多 worker 或自建调度器。

## 9. 安全、可观测与版本

P0 必须满足：
- 工具 allowlist、输入/输出 schema 校验、超时、响应大小限制；
- 用户权限在检索入口和工具执行器中强制校验；
- RAG 文档和 HTTP 响应均作为不可信数据，不能覆盖系统策略、提示词或工具权限；
- 日志和事件不包含 token、密钥、隐藏思维链或未脱敏 PII；
- 用户可见事件只从白名单 payload 投影。

P1 必须补齐：
- prompt_version、model_id/model_version、tool_version、KB/index version 写入 Run 元数据或事件；
- Evidence 保留 source version / snapshot id，支持评测归因；
- 明确事件与证据保留期、删除/归档策略。

安全测试至少覆盖 prompt injection、越权检索、跨用户引用泄漏、恶意 URL/重定向、超大响应、事件 payload 敏感字段扫描。

## 10. 评测门禁

先建立 50–100 条匿名化样本，标注 TaskIntent、FeatureRoute、slots、Workflow、允许/禁止工具、期望 ReplyType、关键 claims/evidence 和澄清条件。

必须分项统计：
- TaskIntent 与 FeatureRoute 准确率及混淆矩阵；
- Workflow / Tool 选择准确率；
- FACT claim 证据覆盖率、引用正确率；
- ToolStatus 映射与失败降级正确率；
- FEATURE_GAP 误报率（权威目录接通后才评估）；
- p50 / p95 延迟、成本、预算耗尽率和队列等待。

数值门槛当前为 TBD，不得编造。P0 先冻结指标定义、样本标注规范和计算脚本；进入灰度前由业务 owner 基于样本集确定门槛。FEATURE_GAP 的安全门槛应以误报为重点，未经批准不得以总体准确率掩盖误报。

## 11. 实施顺序与阻塞条件

### P0：契约冻结（开工前）

1. 冻结 IntentResult、兼容矩阵、AgentResult、ReplyType、Evidence、AnswerClaim、ToolSpec、ToolResult、Coverage、RunEvent。
2. 冻结 EventSink / NDJSON 语义、事件表唯一约束、断线重放规则。
3. 冻结 claim / citation 持久化结构和 finish 事务映射。
4. 冻结当前 MVP 能力声明：RAG 文档问答，不做权威目录存在性判断；business_query 禁用。
5. 建立 50–100 条标注集和评测指标定义。
6. 检查模型网关结构化输出能力；在确认前使用服务端静态工具映射。

### P1：纯 Runtime 与事件协议

1. 实现 Phase、转移表、Driver、状态不变式和错误终止；
2. 实现内存 EventSink 与 Fake Tool Ports；
3. 在 Session Service 定义事件表迁移、幂等写入、seq 分配和 after_seq 查询；
4. 做乱序、重复、迟到事件和 attempt 失效测试。

### P2：RAG、Evidence 与 Claim

1. 建立逻辑统一检索入口和多来源 metadata filter；
2. 定义来源版本、visibility、trust 的映射；
3. 实现 Evidence Ledger、AnswerClaim 与 claim-citation 落库；
4. 替换 AnswerService 旧的宽松引用校验；
5. 测试零引用事实回答、伪造 evidence id、越权引用和版本缺失。

### P3：Workflow / Decision

1. 实现意图兼容矩阵和静态 Workflow Registry；
2. 明确未启用 workflow 的拒绝行为；
3. 实现 ReplyType 与 finish 映射；
4. business_query 保持禁用。

### P4：只读工具接入

1. 实现 ToolSpec / ToolResult / Coverage；
2. query_feature 先以 NOT_IMPLEMENTED Fake Adapter 验证契约；
3. 只有权威目录 API 与 Coverage 完整性经确认后，才开放 query_feature；
4. 其他业务 API 逐个注册，不提供通用代理。

### P5：端到端接入与上线门禁

1. 完成 AgentExecutionClient、事件短事务写入和最终 finish 事务；
2. 完成取消/attempt 失效检查与预算联调；
3. 故障注入：模型超时、RAG 失败、工具拒绝、事件重复、finish 回滚、租约过期；
4. 测量单 worker 队列延迟与渠道维护延迟；
5. 达到评测门槛后再灰度。

## 12. 实施前待确认项

以下事项不允许由实现者猜测：

1. 当前 citations 表的实际字段能否承载 source_type、source_id、doc_version、visibility、trust、observed_at；若不能，迁移如何扩展。
2. Session Service 现有 Run / Attempt 状态和 finish 事务的准确扩展点。
3. 内部 NDJSON 客户端、连接断开和 attempt 取消之间的实际语义。
4. RAG 平台的 metadata filter、来源版本和权限过滤能力。
5. 权威特征目录 owner、scope、完整性承诺与认证方式。
6. 模型网关是否支持 function calling / JSON schema。
7. 事件、Evidence、PII 的保留期和删除策略。
8. 单 worker 真实负载下的延迟目标。

这些确认应通过读取当前代码、接口文档或联调证据完成；不能以本文的设计字段冒充已存在的数据库列或 API。

---

**实施结论：从本文件 P0 开始。完成 P0 契约冻结后，才允许进入 P1 Runtime 实现；在 P0 完成前，不把最终裁决稿当作可直接编码的接口规格。**

---

# 13. 第二轮评审修订：冻结的代码级契约

> 本节为 2026-12-03 第二轮评审后的规范性修订。与前文冲突时，以本节为准。本节关闭评审稿列出的 7 项 P0，并冻结进入 P1 前必须具备的接口语义。文件顶部的核验声明仍然有效：本轮是远程文档修订，未重新运行代码或测试。

## 13.1 Run、Attempt 与事件流身份

**决定：使用 `turn_id` 作为跨 attempt 的 `execution_id`，不新增 execution 表，也不改变现有 Run 模型。**

现有模型事实：`Turn` 表示一次用户问题；`Run` 是该 Turn 下的一次执行尝试，`(turn_id, attempt_no)` 唯一。每次重试创建新的 `runs.id`。因此术语和键的作用域冻结如下：

- `turn_id`：一次逻辑执行（execution）的稳定 ID，跨 attempt 不变；
- `run_id`：一次 attempt 的 ID，重试时变化；
- `attempt_no`：该 Turn 下从 1 开始递增；
- `client_seq`：AI-Service 在单个 attempt 内从 1 递增；
- `seq`：Session Service 在一个 `turn_id` 范围内分配的持久化事件序号，跨 attempt 单调递增。

RunEvent 主键与唯一约束：

- `event_id` 全局唯一；
- `(turn_id, seq)` 唯一；
- `(run_id, client_seq)` 唯一；
- `run_id` 外键指向 `runs.id`，`turn_id` 外键指向 `turns.id`；
- 写入时校验 `runs.turn_id == event.turn_id` 且 `runs.attempt_no == event.attempt_no`。

`after_seq` 必须以 `turn_id` 为范围，表示读取该 Turn 下所有 attempt 的事件。用户可见事件按 Session Service 分配的 `seq` 排序；不按客户端时间戳或 attempt_no 重排。每条事件同时保留 `attempt_no/client_seq` 供诊断。迟到的旧 attempt 事件不得改变 Turn/Run 终态；允许写入 INTERNAL 诊断记录，但不得进入用户可见事件流。

事件表逻辑结构修订为：

- `turn_id`：必填，execution 聚合键；
- `run_id`：必填，attempt 外键；
- `attempt_no`、`client_seq`、`seq`：必填；
- 其余字段沿用第 4.2 节；
- 索引：唯一 `event_id`、唯一 `(turn_id, seq)`、唯一 `(run_id, client_seq)`，普通索引 `(turn_id, seq)` 与 `(run_id, client_seq)`。

不采用评审方案 B（attempt 级 seq），因为重试后用户侧进度回放需要一个稳定游标；也不新增 execution 表，因为当前 Turn 已经具备这一稳定生命周期。

## 13.2 AgentOutcome 与 finish 状态映射

**决定：新增独立的 `AgentOutcome`，不放宽现有 `AssistantReply`。** `AssistantReply` 继续作为当前 AnswerService 的兼容结果类型；Agent Runtime 结果不直接强转为它。

AgentOutcome 字段冻结：

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `outcome_type` | ANSWER / CLARIFY / HANDOFF / DEGRADED / DECLINE | 必填 |
| `display_text` | string | 必填且非空；HANDOFF 也必须有用户可见说明 |
| `claims` | list[AnswerClaim] | 可空；事实性回答必须有 FACT claims |
| `evidence` | list[Evidence] | 可空 |
| `handoff_reason` | string | null | 仅 HANDOFF 必填 |
| `diagnostics` | object | 默认空对象；仅稳定错误码和依赖状态，不含 prompt/思维链/凭据 |
| `usage` | Usage | 必填；无数据时用 0 |
| `gap_candidate` | GapCandidate | null | 仅候选草案，不是缺口结论 |

`run_id`、`turn_id`、`attempt_no` 由 worker 的 ClaimedRun 注入，不由模型输出，防止伪造执行归属。

结果分类与当前状态机映射：

| AgentOutcome.outcome_type | Run.status | Turn.status | assistant message | 自动重试 |
| --- | --- | --- | --- | --- |
| ANSWER | SUCCEEDED | COMPLETED | 保存 display_text | 否 |
| CLARIFY | SUCCEEDED | COMPLETED | 保存一个最关键澄清问题 | 否；用户新消息形成后续 Turn |
| HANDOFF | SUCCEEDED | COMPLETED | 保存说明及 handoff_reason | 否；不代表转人工副作用已成功 |
| DEGRADED | SUCCEEDED | COMPLETED | 保存“当前无法核实/部分能力不可用”的安全说明 | 否；仅依赖调用层可重试错误可在预算内重试 |
| DECLINE | SUCCEEDED | COMPLETED | 保存拒绝/能力边界说明 | 否 |

关键语义：

1. `RunStatus` 表示执行尝试是否正常完成，不承担回答业务类别；以上五类都是一次正常结束的 AgentOutcome，因此 Run 均为 SUCCEEDED。
2. 只有未能产出合法 AgentOutcome 的执行故障才进入现有 `RunStatus.FAILED` 与 RunService 既有 attempt retry/backoff；耗尽后沿用现有 Turn FAILED 语义。
3. MVP 不新增 `TurnStatus.WAITING_USER`，CLARIFY 的 Turn 正常 COMPLETED；用户回复创建后续 Turn。
4. HANDOFF 是 Agent 的升级建议，不等于工单已创建、人工已接单或会话已进入人工模式。AI-Service 不执行转人工；若未来需要自动转人工，必须由 Session Service 在 outcome 落库后调用现有 HandoffService，并用稳定幂等键执行，成功后才可对用户声称已转派。
5. DEGRADED 是可安全交付的降级结果，不触发 Run 级重试、提醒或 CSAT。提醒/CSAT 仍由现有 Conversation 生命周期决定，不由 AgentOutcome 直接触发。

数据库落点冻结：

- `runs.outcome_type`：nullable String(20)，记录该 attempt 的结果类型；
- `runs.handoff_reason`：nullable Text；
- `runs.diagnostics`：nullable JSON；
- `runs.answer_message_id` 继续关联最终 assistant message；
- 不新增 `messages.outcome_type`；结果类别属于执行记录，不是消息内容类型；
- 不新增 `TurnStatus.WAITING_USER` 或 `RunStatus.DEGRADED/HANDOFF`。

`RunService.finish` 的领域签名升级为接收 `AgentOutcome | None` 和 `error`（两者必须且只能有一个有效）：Outcome 存在时按上表结算；Outcome 不存在时执行现有失败/重试策略。finish 在一个数据库事务内写 assistant message、citations、claims、claim-citation 关系、Run 结果字段和 Run/Turn 状态。事务失败整体回滚。

## 13.3 ClaimKind × EvidenceKind 证据兼容矩阵

**决定：Evidence 必须声明 `evidence_kind`；AnswerClaim 必须声明 `claim_kind`。不能仅用通用 FACT 标签。**

ClaimKind：

- `definition`：定义、含义、业务口径；
- `unit`：单位、量纲、取值范围；
- `source`：数据来源、上游表/系统；
- `version`：版本、生效时间；
- `usage`：使用方式、调用说明；
- `lineage`：血缘、依赖关系；
- `quality`：质量、延迟、完整性等指标；
- `lookup`：查询方式、查询样例；
- `existence`：某特征/字段/能力是否真实存在；
- `user_requirement`：用户提出的目标、约束和需求原文。

EvidenceKind：

- `RAG_CHUNK`
- `CATALOG_RECORD`
- `HTTP_RECORD`
- `USER_INPUT`

允许矩阵：

| ClaimKind | RAG_CHUNK | CATALOG_RECORD | HTTP_RECORD | USER_INPUT |
| --- | --- | --- | --- | --- |
| definition / unit / source / version / usage / lineage / quality / lookup | 允许，必须是可信且版本化的知识来源 | 允许 | 仅当 endpoint 的 owner 被登记为该事实的权威来源 | 禁止作为外部事实证据 |
| existence | **禁止** | 仅权威目录完整查询允许 | 仅经登记的权威系统、且 Coverage 满足要求时允许 | 禁止 |
| user_requirement | 禁止作为用户意图证据 | 禁止 | 禁止 | 允许，仅证明用户表达过该需求 |

额外约束：

- 普通 RAG 文档可证明“文档写了什么”，不能证明当前线上目录中“存在/不存在什么”。
- `USER_INPUT` 只能支撑“用户要求/表示/提供了……”的转述，不能支撑任何外部事实。
- `HTTP_RECORD` 默认不具备权威性；只有工具注册元数据声明 authority_scope，且实际响应在该 scope 内，才可支撑对应 ClaimKind。
- existence Claim 必须绑定 CATALOG_RECORD 或具备权威标记的 HTTP_RECORD，并同时满足第 3.6 节 Coverage 全部条件。
- 一个 claim 绑定多个 Evidence 时，必须全部通过权限和类型校验；至少一个兼容且充分的权威 Evidence 才能使该 claim 通过。
- 不能满足矩阵的 claim 必须删除、改写为不确定表述或转 DEGRADED；不得通过补一个无关 citation 规避。

AnswerClaim 增加必填 `claim_kind`。Claim 的 `claim_type=OPINION/PROCESS` 仍遵循第 3.7 节规则；其中包含外部事实时必须拆出 FACT claim 并按矩阵校验。

## 13.4 Evidence 持久化：扩展 citations，不新增 agent_evidence

**决定：MVP 扩展现有 `citations` 表，不新增 `agent_evidence` 表。**

理由：当前 Citation 已按 `run_id` 保存来源快照；每个 Run 就是一个 attempt。Evidence 只需保存最终回答实际引用的证据快照，进度过程中的临时检索结果留在 AI-Service 内存和受控事件摘要中，不需要独立长期实体。

`citations` 新增列：

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `evidence_kind` | String(30) | NOT NULL；迁移旧数据时用可识别的 LEGACY 值，不得伪装为 RAG_CHUNK |
| `visibility` | String(30) | NOT NULL；旧数据使用 LEGACY_UNKNOWN，不能推定公开 |
| `trust` | String(20) | NOT NULL；旧数据使用 UNVERIFIED |
| `observed_at` | DateTime | NOT NULL；旧数据回填原 created_at |
| `tool_call_id` | String(64) nullable | 对应本次工具调用；用户输入可为空 |

原有 `source_type/source_id/title/doc_version/snippet/url/rank/score/created_at` 保留。新增 `answer_claims` 和 `claim_citations`：

- `answer_claims`: id, run_id, message_id, claim_kind, claim_type, claim_text, created_at；
- `claim_citations`: id, claim_id, citation_id, unique(claim_id, citation_id)；
- 外键按项目既有删除策略设置；回答与其 claims/citations 同属 finish 事务。

不建立 `agent_evidence`，不把运行时所有检索候选都写进 citations。只有最终答案实际引用的 Evidence 才持久化为 Citation。评测所需的未引用检索候选仅保存脱敏统计，不保存整段文档正文。

## 13.5 具名工具的具体 I/O Schema

工具 schema 冻结为以下逻辑 Pydantic 契约。字段名和语义不可随意更改；Python 模块位置由实现阶段遵循现有项目结构决定。

### SearchKnowledgeInput

- `query: str`，长度 1–2000；
- `source_types: list[str] | null`，可选白名单过滤；
- `scope: KnowledgeScope | null`；
- `version: str | null`；
- `top_k: int`，默认 5，范围 1–10。

KnowledgeScope：

- `domain: str | null`
- `project: str | null`
- `feature_ref: str | null`

用户权限过滤不属于模型输入字段，必须由服务端 ToolContext 注入；模型不能传 visibility、owner、tenant ACL 或任意 metadata filter。

### SearchKnowledgeOutput

- `status: ToolStatus`
- `items: list[KnowledgeHit]`，仅 status=OK 时可非空；
- `error_code: str | null`
- `retryable: bool`
- `duration_ms: int`

KnowledgeHit：

- `source_type`、`source_id`、`title`、`doc_version`
- `snippet`、`url`、`score`
- `visibility`、`trust`
- `section`（可空）

`items=[]` 且 status=EMPTY 才表示检索成功但无命中；失败、拒绝、未实现不能返回 EMPTY。

### QueryFeatureInput（仅定义契约，MVP disabled）

- `feature_ref: str`，长度 1–255；
- `scope: FeatureScope`；
- `as_of: str | null`。

FeatureScope：

- `domain: str`；
- `project: str | null`；
- `table: str | null`；
- `version: str | null`。

### QueryFeatureOutput（仅定义契约，MVP disabled）

- `status: ToolStatus`；
- `records: list[FeatureRecord]`；
- `coverage: Coverage | null`；
- `error_code: str | null`；
- `retryable: bool`；
- `duration_ms: int`。

FeatureRecord：

- `feature_id`、`canonical_name`、`display_name`；
- `domain`、`project`、`table`；
- `definition`、`unit`、`version`；
- `effective_from`、`effective_to`；
- `owner`、`record_version`。

Coverage.scope 不再使用任意 object，改为 FeatureScope；Coverage 保留 queried_sources、matched、truncated、permissions_ok、complete、limitations。只有权威目录 owner 对具体 FeatureScope 做完整性承诺后，才可使用 complete=true。

## 13.6 ToolContext、权限与 HTTP 错误映射

**决定：工具执行采用用户上下文授权；目标系统支持用户委托时使用用户委托，不支持时只能使用受限服务身份，并在本服务完成等价授权检查。** 不把 SSO/JWT 的具体登录接入纳入本轮讨论，也不允许因为下游 API 只支持服务身份就跳过用户级授权。

ToolContext（服务端创建，模型不可写）：

- `user_id: str`
- `conversation_id: str`
- `turn_id: str`
- `run_id: str`
- `attempt_no: int`
- `permissions: frozenset[str]`
- `request_id: str`
- `delegated_credential_ref: str | null`（仅凭据管理层引用，不是 token）
- `tenant_scope: str | null`

ToolSpec 增加：

- `required_permissions: list[str]`
- `authority_scope: list[ClaimKind]`，默认空；空表示该工具不能为外部事实提供权威证据；
- `principal_mode: USER_DELEGATION | SERVICE_IDENTITY`；
- `allowed_hosts: list[str]`，由部署配置解析，不接受模型输入。

执行前必须验证用户具备全部 required_permissions。USER_DELEGATION 模式向凭据管理层请求当前用户对目标 API 的委托凭据；SERVICE_IDENTITY 模式必须额外通过本服务 ACL 授权，服务身份不能扩大用户权限。凭据只存在于 HTTP transport 层内存，不进入 ToolContext 序列化、模型上下文、事件或日志。

HTTP 状态码与 ToolStatus 映射：

| HTTP / 传输结果 | ToolStatus | retryable | 处理 |
| --- | --- | --- | --- |
| 2xx + schema 校验成功 + 有记录 | OK | false | 归一化数据 |
| 2xx + schema 校验成功 + 明确空结果 | EMPTY | false | 保留 Coverage（若适用） |
| 400 / 422 | INVALID_INPUT | false | 不重试，记录稳定错误码 |
| 401 | DENIED | false | 凭据失效/缺失，禁止降级成空结果 |
| 403 | DENIED | false | 权限不足，禁止降级成空结果 |
| 404 | FAILED（除非工具契约明确将该业务码定义为空） | false | endpoint/resource 不存在不能默认等于无匹配记录 |
| 408 / 429 | FAILED | true | 尊重 Retry-After，仍受总预算约束 |
| 5xx | FAILED | true | 有界退避重试 |
| DNS / connect / read timeout | FAILED | true | 有界重试 |
| TLS / host allowlist / redirect 拒绝 | DENIED | false | 安全失败，不重试 |
| 响应超过 max_output_bytes | FAILED | false | ERROR_RESPONSE_TOO_LARGE，不截断后继续当作完整结果 |
| 响应 JSON / schema 不合法 | FAILED | false | ERROR_INVALID_TOOL_RESPONSE |

所有 HTTP 调用必须固定 endpoint_id → 服务端 URL 映射、校验 host allowlist、默认禁止跨 host redirect、设置连接/读取超时和 max_output_bytes。模型不能提供 URL、method、header 或任意 query 参数。

## 13.7 EventSink ack、背压与 payload schema

**决定：`EventSink.emit` 是 awaitable、持久化确认后才返回；不是 fire-and-forget。**

接口语义：

- `await emit(event) -> EventAck`；
- EventAck 包含 `event_id`、`turn_id`、`seq`、`persisted_at`、`duplicate`；
- Session Service 已确认持久化或确认该 event_id 已存在，才返回成功；
- 网络超时后使用同一 event_id 重试；禁止重新生成 event_id 导致重复事件；
- EventSink 使用有界内存队列（上限由配置定义），队列满时 await 背压，不丢弃事件；
- 持久化失败时，Driver 停止后续模型/工具调用并终止为执行故障；不能继续消耗预算后再假装事件已记录；
- 只有 RUN_CANCELLED 等终止通知可 best-effort；失败需由 Session Service 的 lease/attempt 状态识别，不把断连当取消。

固定事件 payload：

| event_type | 必需 payload 字段 |
| --- | --- |
| RUN_STARTED | `workflow_id`, `phase` |
| PHASE_CHANGED | `from_phase`, `to_phase`, `reason_code` |
| INTENT_CLASSIFIED | `task_intent`, `feature_route`, `confidence`, `provenance`, `needs_clarification` |
| TOOL_CALL_STARTED | `tool_call_id`, `tool_name`, `tool_version`, `input_summary`（脱敏） |
| TOOL_CALL_FINISHED | `tool_call_id`, `status`, `error_code`, `duration_ms`, `result_count` |
| EVIDENCE_ADDED | `evidence_id`, `evidence_kind`, `source_type`, `source_id`, `source_version` |
| CLAIM_VERIFIED | `claim_id`, `claim_kind`, `result`, `evidence_ids`, `reason_code` |
| BUDGET_UPDATED | `elapsed_ms`, `remaining_ms`, `model_calls`, `tool_calls`, `tokens_used` |
| RUN_COMPLETED | `outcome_type`, `answer_message_pending` |
| RUN_FAILED | `error_code`, `retryable` |
| RUN_CANCELLED | `reason_code` |

Event payload 不包含完整用户问题、完整文档 chunk、完整模型 prompt、隐藏思维链、原始 HTTP body、token 或凭据。需要排障时记录稳定 ID 和脱敏摘要，通过受权限保护的业务数据追查。

事件乱序规则：持久化 seq 是唯一用户投影顺序；AI-Service 的 client_seq 只用于检测 attempt 内缺口。Session Service 不缓冲等待缺失 client_seq，也不重新排序已持久化事件。若 client_seq 出现缺口，写入诊断指标；用户投影仍按 seq 发送，重连仍按 after_seq 续读。

## 13.8 Phase 与 Transition 冻结

Phase 枚举：

`RECEIVED`, `UNDERSTAND`, `ROUTE`, `GATHER`, `DECIDE`, `VERIFY`, `REPAIR`, `FINALIZE`, `DONE`。

Outcome terminal branch 不作为 Phase，统一由 DECIDE / VERIFY 产出 AgentOutcome 后进入 FINALIZE，再进入 DONE。避免 CLARIFY/HANDOFF 等 Phase 与 ReplyType 重复建模。

合法转移表：

| From | To | 条件 |
| --- | --- | --- |
| RECEIVED | UNDERSTAND | attempt 已领取且输入有效 |
| UNDERSTAND | ROUTE | IntentResult 通过 schema 与兼容矩阵校验 |
| ROUTE | GATHER | workflow 已启用且所需 slots 足够 |
| ROUTE | FINALIZE | unsupported / smalltalk / clarification outcome 可直接构造 |
| GATHER | GATHER | 仍有预算且允许一次追加检索/工具计划 |
| GATHER | DECIDE | 证据收集结束或预算/工具边界到达 |
| DECIDE | VERIFY | 已构造候选 AgentOutcome |
| VERIFY | REPAIR | 首次校验失败且修复预算可用 |
| REPAIR | VERIFY | 仅一次修复完成 |
| VERIFY | FINALIZE | 校验通过，或二次失败后转 DEGRADED |
| FINALIZE | DONE | AgentOutcome 已提交给 Session Service finish |
| 任意非 DONE Phase | FINALIZE | 可安全构造 DEGRADED/DECLINE 的受控错误分支 |
| DONE | 无 | 终态 |

全局不变式：

- GATHER 自环最多一次；每次工具调用还受 ToolSpec.max_calls_per_run 限制；
- REPAIR 最多一次；
- DONE 不允许任何出边；
- 未捕获异常先转换为稳定错误码；若能构造安全 DEGRADED outcome 则 FINALIZE，否则由 worker 走失败/重试；
- 启动时校验所有 Phase 可达性、无非法边、所有可达非 DONE 状态存在到 DONE 的路径。

## 13.9 Answer 与 Claims 的确定性对齐

**决定：最终用户可见答案由结构化 claims 渲染，不允许模型分别生成一份无法验证的自由文本 answer。**

- 模型输出结构化 `AnswerDraft`：claims 列表、每条 claim 的 claim_kind/claim_type/evidence_ids，以及可选的段落顺序/标题元数据。
- 服务端验证 Claim × Evidence 兼容矩阵后，使用确定性 renderer 生成 display_text 和 citations。
- 不允许模型额外输出一段不受 claims 覆盖的事实性正文。
- 澄清问题、能力边界说明等 PROCESS 内容可作为无证据 claim，但必须标记 PROCESS；其中任何外部事实断言必须拆为 FACT。
- renderer 负责将 citation marker 附着到对应 claim；模型不能输出 [S#] 或任意 URL。

模型网关能力门禁：不要求供应商必须实现特定的 JSON Schema API，但在启用 RAG/claim workflow 前，必须通过真实模型端到端契约测试：模型能稳定输出符合 AnswerDraft schema 的 JSON；非法输出可检测；最多一次修复后仍失败则 DEGRADED。仅在 prompt 中要求 JSON、但没有解析/校验/失败关闭，不算支持。若当前模型网关不能通过该门禁，则保持 placeholder 或禁用 claim-grounded RAG workflow，不回退到无 claim 的宽松引用模式。

## 13.10 P1 联调前补齐项的处理

以下问题不阻塞 P0 契约冻结，但在对应能力启用前必须完成：

1. **取消通道**：复用 Session Service 现有 Run 租约作为权威有效性；AI-Service 在 Phase 边界和每次外部调用前检查 attempt 是否仍为 RUNNING 且 lease 未过期。MVP 暂不承诺即时中断正在进行的模型 HTTP 请求；后续可增加取消端点。检查失败即停止后续调用。
2. **用户可见事件投影**：按第 13.1 节的 turn seq 顺序；只对白名单事件做投影，默认只投影 PHASE_CHANGED 的安全文案和最终结果，不向用户展示内部 tool/evidence 事件。
3. **GapCandidate 生命周期**：MVP 随 AgentOutcome 存在最终 answer 的结构化 metadata（Run.diagnostics 不存正文）；用户确认前不创建工单。若需要跨会话持久化候选，新增独立需求草稿实体后再启用，不复用 Ticket 占位。
4. **KB ingestion 与 ACL owner**：知识源同步、版本生成和 ACL 映射归 Knowledge/RAG Adapter 负责；Session Service 只传递已认证的 ToolContext，不维护索引。来源未提供稳定 source_id/doc_version/visibility/trust 时，不得进入正式引用结果。
5. **单 worker 基准**：在真实 RAG 接入前完成基准；记录 run p50/p95、队列等待 p50/p95、维护任务最大延迟、吞吐和积压恢复时间。阈值由现有渠道 SLA 反推；未测量前不宣称可承载生产负载。
6. **评测门槛**：P0 冻结指标定义与样本标注 schema；灰度前由业务 owner 在匿名样本集上签署具体阈值。特征存在性在权威目录未接入前不参与能力宣传或评测准确率统计。

## 13.11 更新后的 P0 冻结清单

进入 Runtime P1 编码前，必须提交并评审以下 schema / migration 设计产物：

1. Pydantic：IntentResult、AgentOutcome、AnswerDraft、AnswerClaim、Evidence、ToolSpec、ToolContext、SearchKnowledgeInput/Output、QueryFeatureInput/Output、Coverage、RunEvent、EventAck。
2. DB migration：runs 增加 outcome_type/handoff_reason/diagnostics；citations 增加 evidence_kind/visibility/trust/observed_at/tool_call_id；新增 answer_claims/claim_citations/run_events。
3. RunEvent 约束：turn_id 作为 execution 聚合键；run_id 指向 attempt；seq 按 turn_id 分配。
4. finish：Outcome 与 error 二选一；Outcome 事务内保存回答、claims、citations 和状态。
5. EventSink：await durable ack、同 event_id 幂等重试、有界背压、持久化失败停止执行。
6. 证据矩阵：ClaimKind × EvidenceKind 已冻结，existence 只接受权威目录/权威 HTTP 证据及完整 Coverage。
7. 模型门禁：AnswerDraft JSON 输出通过真实模型契约测试，否则不启用 RAG claim workflow。
8. 工具安全：ToolContext 与权限检查、endpoint allowlist、HTTP 状态映射、响应超限策略均有测试。

**冻结结论：完成以上 8 项 schema/migration/API 设计评审后，实施契约可视为 P0 冻结。实现阶段可以决定 Python 文件组织和 ORM 关系写法，但不得改变这里的键语义、事务边界、结果映射、证据兼容矩阵和工具权限模型。**


# 14. 第三轮评审修订：Qoder P0/P1 闭环

> 本节依据 `20261203-qoder-agent-runtime-implementation-contract-review.md` 追加。与前文存在冲突时，以本节为准；未冲突的既有条款继续有效。Qoder 评审中与第 13 节重复且已解决的内容不重复定义。本轮通过 GitHub 远程读取和写入完成，未重新 clone、运行代码或测试。

## 14.1 Qoder 七项 P0 逐项处置

| Qoder P0 | 处置 | 本节/既有依据 |
| --- | --- | --- |
| P0-1 AgentRequest 未定义 | **本轮补齐** | §14.2 |
| P0-2 同一 attempt HTTP 重试与 client_seq 冲突 | **本轮补齐；选择一 attempt 一次执行** | §14.3 |
| P0-3 ReplyType 到 Run/Turn 状态及存储映射 | **已解决，不重复定义** | §13.2 已冻结 outcome_type 落在 runs、五类 outcome 均 SUCCEEDED/COMPLETED、DEGRADED 不触发 Run 级重试 |
| P0-4 RUN_COMPLETED 与 finish 事务顺序矛盾 | **本轮修正** | §14.4 |
| P0-5 HANDOFF 副作用可能进入 finish 事务 | **本轮补齐事务边界** | §14.5 |
| P0-6 ToolSpec 缺权限元数据 | **本轮补齐** | §14.6 |
| P0-7 answer 与 claims 的生成关系未冻结 | **已解决，不重复定义** | §13.9 已规定模型只输出 AnswerDraft/claims，由服务端确定性渲染答案 |

因此，Qoder 的七项 P0 在本契约的设计语义层均已闭合。此结论不等于 Pydantic、数据库 migration 或 API 已实现，也不免除 §13.11 和 §14.8 所列的设计产物评审。

## 14.2 AgentRequest 请求契约

**决定：AI-Service 的单次执行入口必须接收完整、不可由模型伪造的 AgentRequest。** Session Service 在创建/领取 attempt 后构造请求；AI-Service 先校验请求与执行上下文，再进入 RECEIVED → UNDERSTAND。

AgentRequest 字段：

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `request_id` | string/UUID | 必填；一次 attempt 执行请求的稳定标识；同一请求的传输层重试不得生成新值 |
| `trace_id` | string | 必填；跨 Session、AI-Service、模型和工具调用的追踪标识 |
| `turn_id` | UUID | 必填；逻辑执行聚合键，跨 attempt 稳定 |
| `run_id` | UUID | 必填；当前 attempt 的唯一 ID |
| `attempt_no` | int | 必填，从 1 开始；必须与 run_id 对应的 Run 记录一致 |
| `conversation_id` | UUID | 必填；所属会话 |
| `question` | string | 必填；本轮用户问题的规范化文本，不得为空 |
| `history` | list[HistoryMessage] | 必填，可为空；仅包含本轮回答所需的有限历史消息 |
| `inputs` | object | 必填，默认空对象；受版本化 schema 约束的业务输入，不接受任意工具参数或执行代码 |
| `principal` | PrincipalContext | 必填；由 Session Service 认证并传递的用户主体与租户上下文 |
| `scope` | RequestScope | 必填；当前用户可访问的业务域/资源范围，不得由模型扩大 |
| `locale` | string | 必填；语言/地区标识，默认值由 Session Service 明确填入 |
| `deadline_at` | datetime | 必填；UTC 绝对截止时间，AI-Service 不得超过该 deadline 继续启动新调用 |
| `cancellation_ref` | string | 必填；关联 Session Service Run lease/有效性检查的引用，不是取消凭据 |

子结构：

- `HistoryMessage`: `role`（system/developer/user/assistant 中经服务端允许的子集）、`content`、可选 `message_id`；历史中不得混入未授权会话或其他用户的数据。
- `PrincipalContext`: `user_id`、可选 `tenant_id`、`principal_type`；仅承载已验证身份标识，不承载明文 access token。
- `RequestScope`: `permissions: list[str]`、`resource_scopes: list[str]`；内容由 Session Service 授权层生成，AI-Service 只能收窄，不能自行扩张。

校验不变式：

1. `run_id` 对应的 Run 必须属于 `turn_id` 和 `conversation_id`，且其 `attempt_no` 与请求一致。
2. 请求只能用于当前有效、未终结且 lease 未过期的 attempt；校验失败不得调用模型或工具。
3. `request_id`、`trace_id` 必须进入 AgentResult、RunEvent 和工具调用诊断上下文；不得把 question、history 或 principal 中的敏感内容写入普通诊断日志。
4. `principal/scope` 是服务间传递的已验证上下文，不等于本契约对 SSO、登录或公网鉴权方式作出新的决定。
5. deadline 到达或 cancellation_ref 检查失败后，不再启动新的模型/工具调用；正在进行的 HTTP 请求按 §13.10 的取消能力边界处理。

## 14.3 同一 attempt 的执行次数与请求重试语义

**决定：MVP 采用“一 attempt 只允许一次 AI-Service 执行”，不为 AI-Service 增加跨进程 execution 幂等表。**

这是 Qoder P0-2 的推荐方案，原因是当前 Session Service 已以每次新建 Run 表达 attempt；复用同一 attempt 重放整个 Agent 会造成事件序号、工具调用和预算重复，且 AI-Service 不持有持久化执行状态。

具体规则：

1. Session Service 对一个 `run_id` 最多发起一次执行请求；HTTP 客户端不得在请求结果不确定时自动重放同一 attempt。
2. AI-Service 可在进程内维护活动 attempt 注册表，拒绝同一 `run_id` 的并发重复进入；重复请求返回稳定的 `ATTEMPT_ALREADY_EXECUTING` / 冲突结果，不启动第二个 Driver。
3. AI-Service 不承诺进程重启后识别已执行过但未返回响应的 run_id。因此，Session Service 必须是防止重复调度的权威方：请求超时、连接中断或执行结果不确定时，将该 attempt 按失败/租约失效路径收敛，不得再次投递同一个 run_id。
4. 若需要重试，Session Service 创建新的 Run：新的 `run_id`、递增的 `attempt_no`；新的 attempt 的 `client_seq` 从 1 开始。旧 attempt 的迟到事件按 §13.1 处理。
5. 传输层对同一请求做有限重连时，只允许重试事件写入（复用原 `event_id`），不允许重放 AgentRequest 以重新执行 Agent。
6. `request_id` 用于关联请求和追踪，不作为允许重复执行的授权凭证；`(run_id, client_seq)` 唯一约束保持不变。

由此，原先“同 attempt HTTP 重试后重新生成 event_id/client_seq 冲突”的问题通过禁止同 attempt 再执行来消除，而不是在 AI-Service 增加第二套持久化幂等状态。

## 14.4 执行完成事件与 Run 终态事件分离

**决定：AI-Service 不得发送 `RUN_COMPLETED`、`RUN_FAILED` 或 `RUN_CANCELLED` 作为权威 Run/Turn 终态事件。** 终态由 Session Service 根据数据库状态生成。

事件职责调整：

- AI-Service 在产生合法 AgentOutcome 后，只发送 `EXECUTION_FINISHED`，表示 Driver 已完成计算并提交结果候选；该事件不代表 Run 或 Turn 已完成。
- AI-Service 执行失败时可发送非权威诊断事件 `EXECUTION_FAILED`；它不直接把 Run 标记为 FAILED。
- 取消只通过 Session Service 的 Run/lease 状态表达；AI-Service 不发送可被解释为已持久化取消的权威终态事件。
- Session Service 在 finish / 取消事务内，依据本次状态变更写入 `RUN_COMPLETED`、`RUN_FAILED` 或 `RUN_CANCELLED`；事务提交后才允许将这些事件发布给订阅者或纳入用户可见投影。
- 终态事件记录与对应 Run/Turn 状态更新必须处于同一个 Session Service 数据库事务中；事务回滚时，终态事件也不得存在。提交后发布失败时，依靠已持久化事件重放，不重新执行 finish。

第 4.3 节的 MVP 事件枚举及第 13.7 节事件 payload 表，均按本节定义替换；旧枚举中 AI-Service 直接生产 RUN_COMPLETED / RUN_FAILED / RUN_CANCELLED 的语义废止：

| event_type | 必需 payload 字段 | 生产者与语义 |
| --- | --- | --- |
| `EXECUTION_FINISHED` | `outcome_type`, `outcome_digest` | AI-Service；仅表示已产生候选结果，不宣称 Run 已完成 |
| `EXECUTION_FAILED` | `error_code`, `retryable` | AI-Service；诊断事件，不改变 Session 状态 |
| `RUN_COMPLETED` | `outcome_type`, `answer_message_id` | Session Service；finish 事务提交后的权威终态事件 |
| `RUN_FAILED` | `error_code`, `attempt_no`, `will_retry` | Session Service；失败/重试状态提交后的权威事件 |
| `RUN_CANCELLED` | `reason_code`, `attempt_no` | Session Service；取消状态提交后的权威事件 |

原第 13.7 节中 `RUN_COMPLETED` 的 `answer_message_pending` 字段废止；AI-Service 不再生产该事件。事件消费者只把 Session Service 生产的终态事件视为 Run/Turn 结果事实。

## 14.5 HANDOFF 副作用与 finish 事务隔离

**决定：finish 事务只结算 AgentOutcome，不在事务内调用工单、Handoff、渠道或其他外部副作用。**

事务顺序冻结为：

1. Session Service 开启短数据库事务。
2. 写入 assistant message、outcome_type、handoff_reason、diagnostics、claims、citations、claim_citations。
3. 更新 Run 与 Turn 的结果状态；HANDOFF 在此阶段仍只是已保存的升级建议，Run/Turn 状态按 §13.2 正常完成。
4. 在同一事务中写入 finish 后待执行的副作用意图记录（仅当系统需要自动执行 handoff；该记录由 Session Service 自己的可靠任务机制承载，不由 AI-Service 创建 outbox）。
5. 提交事务，并在提交后才执行 HandoffService/工单流程。
6. 副作用使用稳定幂等键 `handoff:{run_id}`；重复投递不得创建重复工单或重复转派。
7. 外部副作用失败不得回滚已提交的 RunOutcome；记录可重试的副作用失败状态并由 Session Service 自身恢复机制重试。未成功前，用户可见文案只能说“建议转人工/已提交转人工请求（若确已提交）”，不得说“人工已接手”。

若当前 MVP 不启用自动 handoff，则不创建副作用意图、不调用 HandoffService，只保存 HANDOFF 类型和安全说明。未来启用自动 handoff 时，必须先确认 Session Service 现有可靠任务/副作用恢复机制；不得为了本功能把外部调用塞进数据库事务，也不得由 AI-Service 直接创建工单或发送渠道消息。

## 14.6 ToolSpec 权限与风险元数据补齐

在第 3.5、13.6 节既有字段上，ToolSpec 必须再包含：

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| `required_permissions` | list[str] | 必填；调用前用户主体必须具备的权限集合，可为空但必须显式声明 |
| `resource_policy_id` | string | 必填；服务端资源级授权策略标识；无资源策略的工具使用显式的 `NONE`，不得省略 |
| `risk_level` | LOW / MEDIUM / HIGH | 必填；MVP 所有启用工具必须为 LOW 且 READ-only；MEDIUM/HIGH 工具保持 disabled，直至另行评审 |
| `authority_scope` | list[ClaimKind] | 沿用 §13.6；声明该工具可以作为哪些事实类型的权威来源 |
| `principal_mode` | USER_DELEGATION / SERVICE_IDENTITY | 沿用 §13.6；服务身份仍须执行等价用户 ACL 检查 |

执行前的授权顺序：

1. 校验 ToolSpec.enabled、effect、risk_level 和 endpoint allowlist。
2. 校验 ToolContext.permissions 覆盖全部 required_permissions。
3. 按 resource_policy_id 对具体资源和 scope 做资源级授权；不得只做粗粒度角色检查。
4. 再按 principal_mode 获取委托凭据或受限服务身份。
5. 任一授权失败返回 DENIED，不重试、不转成 EMPTY，不调用下游。

ToolSpec 的权限元数据由服务端注册表维护，模型只能提出已注册工具的受限调用建议，不能修改 required_permissions、resource_policy_id、risk_level、authority_scope 或 principal_mode。

## 14.7 Qoder P1 问题的补齐与归属

以下项目不再作为未定义语义留给实现阶段；其中性能阈值、外部 owner 承诺等必须通过真实环境验证的内容仍需在能力启用前确认。

### 14.7.1 跨服务追踪字段

- AgentRequest、AgentOutcome、RunEvent、ToolCall diagnostic 均携带 `request_id`、`trace_id`。
- `request_id` 关联一次 attempt 请求；`trace_id` 可跨 attempt 保持同一逻辑请求链路，也允许由 Session Service 的 trace 策略决定是否每 attempt 新建 span。
- 两者均由 Session Service 生成或透传，AI-Service 不从用户文本推导。
- 日志只记录标识和脱敏摘要，不记录 token、完整 prompt、原始敏感响应。

### 14.7.2 turn seq 分配算法

Session Service 写入 RunEvent 时必须在同一数据库事务内：

1. 对所属 Turn 行执行 `SELECT ... FOR UPDATE`（或项目数据库支持的等价行级互斥）。
2. 在锁内读取该 `turn_id` 当前最大 seq，计算 `next_seq = max(seq) + 1`；空集合从 1 开始。
3. 插入 RunEvent，并提交事务；唯一约束 `(turn_id, seq)` 作为最终并发保护。
4. event_id 重复时先按幂等规则返回原 EventAck，不分配新 seq。
5. 锁冲突/唯一冲突按有限事务重试处理；不得返回两个相同 seq，也不得以客户端 client_seq 代替服务端 seq。

实现可使用 Turn 上的专用 last_event_seq 原子计数列替代 max 查询，但必须保持同一事务锁定、跨 attempt 单调递增和幂等语义；具体采用哪种 SQL 写法属于实现选择。

### 14.7.3 EventSink 失败语义与背压

本项已由 §13.7 基本解决，本轮确认其为强制契约：

- emit 必须 await durable ack；
- 同 event_id 重试；
- 有界队列，队列满时背压；
- 持久化失败立即停止后续 Agent 工作，按执行故障收敛；
- 不允许静默丢弃用户可见或审计必需事件。
- 若确需丢弃低价值诊断指标，必须与 RunEvent 分离，使用独立 best-effort telemetry，不得复用 EventSink。

### 14.7.4 Claim 表数据库约束

在 §13.4 的逻辑结构上补充以下数据库约束：

- `answer_claims.id` 为主键；`run_id` 外键指向 runs.id；`message_id` 外键指向 messages.id；`(message_id, claim_id)` 不需要额外唯一性，因为 claim_id 已全局唯一。
- `claim_citations.id` 为主键；`claim_id` 外键指向 answer_claims.id；`citation_id` 外键指向 citations.id；唯一约束 `(claim_id, citation_id)`。
- 对 `answer_claims(message_id)`、`answer_claims(run_id)`、`claim_citations(claim_id)`、`claim_citations(citation_id)` 建立查询索引。
- finish 事务写入时校验 claim.run_id 与 citation.run_id 一致，且 claim.message_id 是该 run 的最终 assistant message；禁止跨 run 关联。
- 删除策略遵循现有消息/Run 数据保留策略；不得因删除单条 citation 造成静默孤儿 claim，迁移评审时明确 CASCADE/RESTRICT 行为。

### 14.7.5 ToolResult usage/cost

ToolResult 增加可选 `usage`：

- `request_bytes`、`response_bytes`；
- `records_returned`；
- `provider_cost_micros`（仅在下游提供可信成本时填写，否则 null）；
- `billing_currency`（与 provider_cost_micros 同时存在）。

工具成本不是模型估算出来的权威金额；缺少可信计费数据时只记录调用次数、字节数和耗时。预算是否纳入工具成本由 Budget policy 明确配置，不得将未知成本当作 0 成本。

### 14.7.6 HANDOFF / DEGRADED 用户消息规则

- 所有 AgentOutcome 必须按 §13.2 的 display_text 非空约束创建 assistant message。
- HANDOFF 模板必须表达“建议/请求转人工”的真实状态；自动 handoff 未成功前不得声称已转派或人工已接手。
- DEGRADED 模板必须说明当前无法核实或部分能力不可用，并给出可行的下一步；不得把失败伪装成“无结果”或“特征不存在”。
- 模板由 Session Service 的服务端 renderer 管理，AI-Service 不负责触发工单或渠道副作用。
- 模板文案可本地化，但语义和状态断言不得由模型自由改写。

## 14.8 更新后的 P0 进入 P1 门禁

Qoder 七项 P0 的契约语义已按 §14.1 闭合。进入 P1 Runtime 编码前仍须完成以下设计产物评审：

1. Pydantic schema：AgentRequest、PrincipalContext、RequestScope、HistoryMessage、AgentOutcome、AnswerDraft、AnswerClaim、Evidence、ToolSpec、ToolContext、ToolResult、SearchKnowledgeInput/Output、QueryFeatureInput/Output、Coverage、RunEvent、EventAck。
2. AgentRequest/AgentResult/RunEvent 的 request_id、trace_id 贯通及字段校验测试。
3. 同 attempt 不重放的 Session 调度策略、超时收敛策略和 AI-Service 进程内重复进入保护测试。
4. RunEvent 数据库 migration：turn_id、run_id、attempt_no、client_seq、seq、event_id 的外键、唯一约束和索引；turn seq 行锁/计数器方案评审。
5. 终态事件由 Session Service 在 finish/取消事务提交时写入；AI-Service 只发送 EXECUTION_FINISHED/EXECUTION_FAILED 的事件协议测试。
6. HANDOFF 副作用事务外执行、handoff:{run_id} 幂等和失败恢复设计；若 MVP 不启用自动 handoff，则明确保持 disabled。
7. ToolSpec 权限元数据、资源级 policy、risk_level、HTTP 状态映射与响应超限行为的测试。
8. answer_claims/claim_citations 的 PK/FK/唯一键/索引、同 run 约束和删除策略 migration 评审。
9. citations 扩展字段与旧数据 LEGACY 迁移策略。
10. AnswerDraft 真实模型端到端结构化输出门禁；不通过则不启用 claim-grounded RAG。
11. 单 worker p50/p95、队列等待、维护任务最大延迟和积压恢复基准；在真实 RAG 接入前完成。
12. 评测样本 schema 与灰度前由业务 owner 签署的质量阈值。

**冻结结论：Qoder 提出的七项 P0 已完成契约层闭环；P1 可按已冻结语义开展实现准备，但在上述 schema/migration/API 设计产物评审通过前，不宣称 P0 数据库与接口规格已全部冻结，也不应启动依赖这些契约的 Runtime 实现。**

---

## 14.9 修订记录

| 日期 | 内容 |
| --- | --- |
| 2026-12-03 | 吸收 Qoder 第三轮评审：补齐 AgentRequest、单 attempt 单次执行语义、终态事件生产者与事务顺序、HANDOFF 事务外副作用、ToolSpec 权限风险元数据；补齐 P1 追踪、seq 分配、Claim 表约束、ToolResult usage/cost 与消息模板规则。 |
| 2026-12-03 | 成功类型字段已统一为 `outcome_type`：`AgentOutcome.outcome_type` 与 `runs.outcome_type` 同名，原 `reply_type` 写法废止；`ReplyType` 枚举名保留。 |
| 2026-12-03 | A0 补齐 §15.11：固定跨服务端点、NDJSON 帧与逐条 ack、服务间 Bearer 鉴权、超时/故障映射、租约取消通道、契约真源与导入边界、旧链路删除范围及对应验收条款。 |



# 15. 第四轮定稿：Runtime 代码级 Schema、Migration、结算与工具契约

> 状态：设计定稿，供 P1/P2 实现；不是已实现代码。依据 2026-12-03 远程读取的现有 models.py、schemas.py、RunService、HandoffService、DESIGN.md 与 AGENTS.md。现有 RunService.finish 仍使用 AssistantReply；下文是目标接口，实施时替换旧接口，不保留双轨兼容层。

## 15.1 统一约定

1. Session Service 是唯一 Run/Turn/RunEvent/消息/工单事实源；AI-Service 只执行一次 AgentRequest 并回传 AgentEvent 与 AgentOutcome。
2. execution_id 等于 turn_id；run_id 是一次 attempt 的唯一 ID；attempt_no 在 turn 内从 1 递增。
3. request_id 等于 run_id；trace_id 在 turn 创建时生成，所有 attempt 继承。
4. 时间为 naive UTC；枚举以字符串存储；JSON 使用 SQLAlchemy JSON。
5. 模型、RAG、HTTP 调用均在事务外；领取、事件落库、结算和 outbox 使用短事务。
6. 不改变现有 Conversation/Message/Turn/Run 状态枚举，不新增 AI-Service 执行数据库。

## 15.2 Pydantic v2 最终 Schema

目标模块：AI-Service 的 ai_service/contracts/agent.py；Session Service 的 feature_assistant/schemas/agent_runtime.py。两边使用同一版本化契约，所有模型 extra='forbid'。

~~~python
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TaskIntent(StrEnum):
    FEATURE_CONSULTATION = "feature_consultation"
    FEATURE_REQUIREMENT = "feature_requirement"
    KNOWLEDGE_QA = "knowledge_qa"
    BUSINESS_QUERY = "business_query"
    SMALLTALK = "smalltalk"
    CLARIFICATION = "clarification"
    UNSUPPORTED = "unsupported"


class FeatureRoute(StrEnum):
    EXISTING = "existing"
    POTENTIAL_GAP = "potential_gap"
    UNSURE = "unsure"
    OUT_OF_SCOPE = "out_of_scope"


class Aspect(StrEnum):
    DEFINITION = "definition"
    UNIT = "unit"
    SOURCE = "source"
    VERSION = "version"
    LOOKUP = "lookup"
    USAGE = "usage"
    LINEAGE = "lineage"
    QUALITY = "quality"


class HistoryMessage(ContractModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)
    turn_id: str | None = Field(default=None, max_length=64)


class PrincipalContext(ContractModel):
    principal_id: str = Field(min_length=1, max_length=128)
    principal_type: Literal["user", "service"]
    tenant_id: str | None = Field(default=None, max_length=128)
    permission_codes: list[str] = Field(default_factory=list, max_length=100)
    delegation_ref: str | None = Field(default=None, max_length=512)
    credential_ref: str | None = Field(default=None, max_length=512)


class RequestScope(ContractModel):
    feature_domains: list[str] = Field(default_factory=list, max_length=50)
    resource_ids: list[str] = Field(default_factory=list, max_length=100)
    allowed_source_types: list[str] = Field(default_factory=list, max_length=20)
    as_of: datetime | None = None


class AgentRequest(ContractModel):
    request_id: str = Field(min_length=1, max_length=64)
    trace_id: str = Field(min_length=1, max_length=64)
    turn_id: str = Field(min_length=1, max_length=64)
    run_id: str = Field(min_length=1, max_length=64)
    attempt_no: int = Field(ge=1)
    conversation_id: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=1, max_length=4000)
    history: list[HistoryMessage] = Field(default_factory=list, max_length=20)
    inputs: list[str] = Field(default_factory=list, max_length=100)
    principal: PrincipalContext
    scope: RequestScope = Field(default_factory=RequestScope)
    locale: str = Field(default="zh-CN", min_length=2, max_length=20)
    deadline_at: datetime
    cancellation_ref: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def check_identity(self):
        if self.request_id != self.run_id:
            raise ValueError("request_id 必须等于 run_id")
        return self


class IntentResult(ContractModel):
    task_intent: TaskIntent
    feature_route: FeatureRoute | None = None
    aspects: list[Aspect] = Field(default_factory=list, max_length=8)
    feature_ref: str | None = Field(default=None, max_length=256)
    scope: str | None = Field(default=None, max_length=256)
    as_of: str | None = Field(default=None, max_length=64)
    confidence: float = Field(ge=0, le=1)
    provenance: Literal["rule", "dictionary", "embedding", "llm"]
    signals: list[str] = Field(default_factory=list, max_length=20)
    needs_clarification: bool = False
    clarification_question: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def check_clarification(self):
        if self.needs_clarification and not self.clarification_question:
            raise ValueError("需要澄清时必须提供 clarification_question")
        return self


class ToolStatus(StrEnum):
    OK = "OK"
    EMPTY = "EMPTY"
    FAILED = "FAILED"
    DENIED = "DENIED"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
    INVALID_INPUT = "INVALID_INPUT"
    TIMEOUT = "TIMEOUT"
    RESPONSE_TOO_LARGE = "RESPONSE_TOO_LARGE"


class Coverage(ContractModel):
    complete: bool
    queried_scope: dict[str, Any] = Field(default_factory=dict)
    missing_partitions: list[str] = Field(default_factory=list, max_length=100)
    next_cursor: str | None = Field(default=None, max_length=1024)


class EvidenceKind(StrEnum):
    RAG_CHUNK = "RAG_CHUNK"
    CATALOG_RECORD = "CATALOG_RECORD"
    HTTP_RECORD = "HTTP_RECORD"
    USER_INPUT = "USER_INPUT"


class Evidence(ContractModel):
    evidence_id: str = Field(min_length=1, max_length=64)
    kind: EvidenceKind
    source_id: str = Field(min_length=1, max_length=255)
    source_version: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    snippet: str | None = Field(default=None, max_length=12000)
    url: str | None = Field(default=None, max_length=1024)
    source_type: str | None = Field(default=None, max_length=30)
    visibility: Literal["PUBLIC", "INTERNAL", "RESTRICTED"] = "INTERNAL"
    observed_at: datetime
    tool_call_id: str | None = Field(default=None, max_length=64)
    trust: Literal["authoritative", "trusted", "unverified"]


class SearchKnowledgeInput(ContractModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    filters: dict[str, str | list[str]] = Field(default_factory=dict)


class SearchKnowledgeOutput(ContractModel):
    status: ToolStatus
    items: list[Evidence] = Field(default_factory=list, max_length=20)
    coverage: Coverage
    error_code: str | None = Field(default=None, max_length=80)


class QueryFeatureInput(ContractModel):
    feature_ref: str = Field(min_length=1, max_length=256)
    scope: str | None = Field(default=None, max_length=256)
    as_of: datetime | None = None


class QueryFeatureOutput(ContractModel):
    status: ToolStatus
    items: list[Evidence] = Field(default_factory=list, max_length=20)
    coverage: Coverage
    error_code: str | None = Field(default=None, max_length=80)


class ClaimKind(StrEnum):
    DEFINITION = "definition"
    UNIT = "unit"
    SOURCE = "source"
    VERSION = "version"
    USAGE = "usage"
    LINEAGE = "lineage"
    QUALITY = "quality"
    LOOKUP = "lookup"
    EXISTENCE = "existence"
    USER_REQUIREMENT = "user_requirement"


class AnswerClaim(ContractModel):
    claim_id: str = Field(min_length=1, max_length=64)
    kind: ClaimKind
    text: str = Field(min_length=1, max_length=4000)
    evidence_ids: list[str] = Field(min_length=1, max_length=20)


class AnswerDraft(ContractModel):
    claims: list[AnswerClaim] = Field(min_length=1, max_length=50)
    closing: str | None = Field(default=None, max_length=1000)


class ReplyType(StrEnum):
    ANSWER = "ANSWER"
    CLARIFY = "CLARIFY"
    FEATURE_GAP = "FEATURE_GAP"
    FEATURE_CHANGE = "FEATURE_CHANGE"
    HANDOFF = "HANDOFF"
    DEGRADED = "DEGRADED"
    DECLINE = "DECLINE"


class AgentOutcome(ContractModel):
    outcome_type: ReplyType
    intent: IntentResult
    draft: AnswerDraft | None = None
    evidence: list[Evidence] = Field(default_factory=list, max_length=100)
    handoff_reason: str | None = Field(default=None, max_length=1000)
    diagnostics: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_shape(self):
        factual = (ReplyType.ANSWER, ReplyType.FEATURE_GAP, ReplyType.FEATURE_CHANGE)
        if self.outcome_type in factual and self.draft is None:
            raise ValueError("事实型结果必须提供 AnswerDraft")
        if self.outcome_type == ReplyType.HANDOFF and not self.handoff_reason:
            raise ValueError("HANDOFF 必须说明原因")
        return self


class ExecutionFailure(ContractModel):
    code: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1, max_length=2000)
    retryable: bool
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class ToolRiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class ToolSpec(ContractModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    version: str = Field(min_length=1, max_length=32)
    input_schema_ref: str = Field(min_length=1, max_length=128)
    output_schema_ref: str = Field(min_length=1, max_length=128)
    required_permissions: list[str] = Field(default_factory=list, max_length=50)
    resource_policy_id: str = Field(min_length=1, max_length=128)
    risk_level: ToolRiskLevel
    authority_scope: list[str] = Field(default_factory=list, max_length=20)
    principal_mode: Literal["delegated_user", "service"]
    allowed_hosts: list[str] = Field(default_factory=list, max_length=20)
    enabled: bool = False


class ToolContext(ContractModel):
    request_id: str
    trace_id: str
    turn_id: str
    run_id: str
    attempt_no: int = Field(ge=1)
    principal: PrincipalContext
    cancellation_ref: str
    deadline_at: datetime


class ToolUsage(ContractModel):
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost_microusd: int | None = Field(default=None, ge=0)
    duration_ms: int = Field(ge=0)


class ToolResult(ContractModel):
    tool_call_id: str
    tool_name: str
    status: ToolStatus
    output: dict[str, Any] = Field(default_factory=dict)
    evidence: list[Evidence] = Field(default_factory=list, max_length=100)
    coverage: Coverage | None = None
    usage: ToolUsage | None = None
    error_code: str | None = Field(default=None, max_length=80)
    retryable: bool = False


class AgentEventType(StrEnum):
    PHASE_CHANGED = "PHASE_CHANGED"
    TOOL_STARTED = "TOOL_STARTED"
    TOOL_FINISHED = "TOOL_FINISHED"
    CLAIM_VERIFIED = "CLAIM_VERIFIED"
    EXECUTION_FINISHED = "EXECUTION_FINISHED"
    EXECUTION_FAILED = "EXECUTION_FAILED"


class AgentEvent(ContractModel):
    event_id: str = Field(min_length=1, max_length=64)
    request_id: str
    trace_id: str
    turn_id: str
    run_id: str
    attempt_no: int = Field(ge=1)
    client_seq: int = Field(ge=1)
    event_type: AgentEventType
    occurred_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class RunEvent(ContractModel):
    event_id: str
    turn_id: str
    run_id: str
    attempt_no: int = Field(ge=1)
    client_seq: int = Field(ge=1)
    seq: int = Field(ge=1)
    event_type: str = Field(min_length=1, max_length=40)
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class EventAck(ContractModel):
    event_id: str
    accepted: bool
    duplicate: bool = False
    turn_id: str
    run_id: str
    client_seq: int
    seq: int
    persisted_at: datetime
~~~

### 15.2.1 交叉字段与证据门禁

- AgentRequest 的 request_id 必须等于 run_id；turn_id、run_id、attempt_no、conversation_id 必须匹配当前 RUNNING attempt。principal 和 scope 由 Session Service 构造，模型不能扩大权限。
- CLARIFY 的澄清问题放在 diagnostics.clarification_question；DEGRADED/DECLINE 可不带事实 claims。ANSWER/FEATURE_GAP/FEATURE_CHANGE 必须有 AnswerDraft。
- AnswerClaim.evidence_ids 必须全部存在于同一 AgentOutcome.evidence；USER_REQUIREMENT 只能绑定 USER_INPUT；EXISTENCE 只允许权威 CATALOG_RECORD 或权威 HTTP_RECORD 且 Coverage.complete=true；RAG_CHUNK 不能证明存在或不存在。
- HANDOFF 是建议；只有 Session Service 完成 outbox 副作用后才能向用户声称“已转人工”。
- MVP 只允许 enabled=true、risk_level=LOW、只读工具；MEDIUM/HIGH 不得启用。
- Evidence 的来源元数据以本节为准：`source_type` 与 `visibility` 是 §15.2 的最终字段；事实型 claim 引用的 Evidence 必须提供非空 `source_version`，且 `visibility=RESTRICTED` 不得进入最终回答。Session Service 落库时按 `source_type/visibility/source_version/evidence_kind/trust` 原样写入 `citations`，不得用 `UNVERSIONED` 或固定 `INTERNAL` 填充。
- 字段消歧（取代早期条款）：§4.4 的 `schema_version` 不单独新增，统一由 `Evidence.source_version` 承载；§13.4 的 `claim_type` 不落库，由 `AnswerClaim.kind`（ClaimKind）与 claim 文本表达；§14.7.4 要求的 `answer_claims.message_id` 外键不新增，改由 `answer_claims.run_id` + finish 事务内的 assistant message 保证同 run 绑定（表结构以 §15.3.C 为准）。
- 检索范围过滤：`RequestScope.allowed_source_types`、`feature_domains`、`resource_ids` 为空表示不限制；非空时 Driver 注入检索 filters，Adapter 必须丢弃缺少或不匹配对应元数据的命中（fail closed）。`as_of` 仅透传给检索 provider，命中侧不强制。
- 渲染安全：ANSWER 只输出已验证 claims；`AnswerDraft.closing` 仅接受服务端白名单固定文案，其余忽略。CLARIFY 只输出结构化澄清问题。DEGRADED/DECLINE/HANDOFF 使用服务端固定模板，忽略 `diagnostics.message`。模型文本中的 `[S#]` 与 URL 必须被移除，引用标记只由 renderer 生成。
- 来源类型：`Evidence.source_type` 必须是既有 `KnowledgeSourceType` 且不超过 `citations.source_type` 列宽（20）；非法值按不可重试证据校验失败处理，不得写入 DB 后再回滚。缺省 `source_type` 仍按 `EvidenceKind` 映射。
- 共享校验/渲染：纯数据、无 IO 的 claim 校验与渲染统一放在 `ai_service/contracts/claims.py`；AI-Service 执行侧与 Session 结算侧共同依赖，禁止复制两份规则。

## 15.3 数据库 Migration 定稿

新增一个 Alembic revision，不修改已发布 revision。沿用 String(64) ID、字符串枚举、naive UTC、JSON。

### A. runs 增量字段

| 字段 | 类型 | 空值/默认 | 用途 |
|---|---|---|---|
| trace_id | VARCHAR(64) | nullable，历史回填 | 跨 attempt 追踪 |
| execution_dispatched_at | DATETIME | nullable | 网络调用前写入，作为不重放闸门 |
| execution_request_id | VARCHAR(64) | nullable | 新数据必须等于 run.id |
| lease_token | VARCHAR(64) | nullable | 每次 claim 新生成，finish fencing |
| outcome_type | VARCHAR(24) | nullable | 成功 ReplyType 快照 |

索引：trace_id 普通索引；execution_request_id 唯一索引（仅非 NULL 行）。

### B. run_events

| 字段 | 类型 | 约束 |
|---|---|---|
| event_id | VARCHAR(64) | PK |
| turn_id | VARCHAR(64) | FK turns.id ON DELETE CASCADE |
| run_id | VARCHAR(64) | FK runs.id ON DELETE CASCADE |
| attempt_no | INTEGER | NOT NULL |
| client_seq | INTEGER | NOT NULL |
| seq | INTEGER | NOT NULL，turn 范围全局递增 |
| event_type | VARCHAR(40) | NOT NULL |
| payload | JSON | NOT NULL，默认空对象 |
| created_at | DATETIME | NOT NULL |

唯一：UNIQUE(run_id, client_seq)、UNIQUE(turn_id, seq)。索引：(turn_id, seq)、(run_id, client_seq)、(event_type, created_at)。event_id 主键实现幂等。相同 event_id 且内容一致返回原 ack；相同 event_id 内容不一致或同 run/client_seq 对应不同 event_id 返回 409。

### C. answer_claims

字段：id VARCHAR(64) PK；run_id VARCHAR(64) FK runs.id ON DELETE CASCADE；claim_id VARCHAR(64)；kind VARCHAR(32)；text TEXT；position INTEGER；created_at DATETIME。全部 NOT NULL。
唯一：UNIQUE(run_id, claim_id)、UNIQUE(run_id, position)。索引：(run_id, position)、(kind)。

### D. claim_citations

字段：id VARCHAR(64) PK；answer_claim_id VARCHAR(64) FK answer_claims.id ON DELETE CASCADE；citation_id VARCHAR(64) FK citations.id ON DELETE CASCADE；created_at DATETIME。全部 NOT NULL。
唯一：UNIQUE(answer_claim_id, citation_id)。索引：(citation_id)。应用层在同一事务校验 answer_claims.run_id == citations.run_id，禁止跨 run 绑定。citations 继续作为证据快照主表，不新增 agent_evidence 表；EvidenceId 映射到 citations.id。

### E. handoff_outbox

字段：id VARCHAR(64) PK；idempotency_key VARCHAR(160) NOT NULL UNIQUE（固定 handoff:{run_id}）；run_id VARCHAR(64) FK runs.id ON DELETE CASCADE UNIQUE；turn_id VARCHAR(64) FK turns.id ON DELETE CASCADE；conversation_id VARCHAR(64) FK conversations.id ON DELETE CASCADE；payload JSON NOT NULL；status VARCHAR(16) NOT NULL（PENDING/PROCESSING/SUCCEEDED/FAILED）；attempts INTEGER NOT NULL DEFAULT 0；available_at DATETIME NOT NULL；locked_until DATETIME nullable；ticket_id VARCHAR(64) nullable；last_error TEXT nullable；created_at/updated_at DATETIME NOT NULL。
索引：(status, available_at)、(status, locked_until)、(conversation_id, created_at)。MVP handoff_enabled=false 时只保存建议，不插入 outbox。

### F. 历史数据与迁移顺序

1. runs.trace_id 历史回填为所属 turn.id；新数据使用 turn.id 作为稳定 trace_id，不新增 turns 字段。
2. 新增的 dispatch/lease/outcome 字段历史保持 NULL，不推断历史 attempt 是否已投递。
3. 新表从空表开始；旧 citations 不伪造 AnswerClaim。历史回答继续按旧 citations 展示；新回答必须写 claims。
4. upgrade 顺序：runs 加列和回填 → run_events → answer_claims → claim_citations → handoff_outbox → 索引约束；downgrade 逆序删除。
5. 新增部分唯一索引时必须同时写 sqlite_where 与 postgresql_where；本节定义的唯一约束均为完整唯一约束。
6. Migration 必须在 PostgreSQL 实例与 pytest 临时 SQLite 两条路径验证；本轮仅冻结 DDL 设计，未运行迁移。

## 15.4 RunService.finish 新签名与事务契约

目标签名：

~~~python
async def finish(
    self,
    *,
    run_id: str,
    attempt_no: int,
    lease_token: str,
    outcome: AgentOutcome | None = None,
    execution_failure: ExecutionFailure | None = None,
) -> FinishResult:
    ...
~~~

FinishDisposition：APPLIED / STALE / ALREADY_FINISHED。
FinishResult 字段：disposition、run_id、turn_id、run_status、turn_status、next_run_id（可空）、handoff_effect_id（可空）。

outcome 与 execution_failure 必须且只能提供一个。AgentOutcome.DEGRADED 是正常完成，不是执行故障。

事务内固定步骤：

1. SELECT Run FOR UPDATE；校验 run_id、attempt_no、status=RUNNING、lease_token 一致且 locked_until > now。不匹配返回 STALE，不写业务结果。
2. 锁 Turn；若 Turn 已 SUPERSEDED/CANCELLED/FAILED，则 Run 置 CANCELLED、清 lease 字段并提交，不落回答、claim、citation、handoff。
3. outcome 路径：校验 claim/evidence；服务端 renderer 生成 answer；插入 outbound Message、Citation 快照、AnswerClaim、ClaimCitation；Run 置 SUCCEEDED，写 outcome_type/answer_message_id/finished_at；Turn 置 COMPLETED。HANDOFF 且开关开启时同事务插入 handoff_outbox。
4. execution_failure 路径：Run 置 FAILED 并记录 last_error；若 retryable 且未达 max_attempts，Turn 置 QUEUED 并插入 attempt_no+1 的新 Run；否则 Turn 置 FAILED。失败耗尽需要转人工时也只在本事务插入 handoff_outbox，不调用 HandoffService。
5. 在同一事务插入 Session Service 权威终态事件 RUN_COMPLETED 或 RUN_FAILED。AI-Service 的 EXECUTION_FINISHED/EXECUTION_FAILED 只是执行端报告。终态事件与 Run/Turn/消息/claim/outbox 原子提交。
6. COMMIT 后才发布已持久化事件；发布失败依靠 run_events 重放，不重新执行 finish。返回 APPLIED。
7. 已终结 Run 重复调用返回 ALREADY_FINISHED，不重复写消息、citation、claim、outbox 或终态事件。

并发与故障规则：

- 事务短；禁止在事务中请求模型、RAG、HTTP 或飞书。
- lease_token 是 fencing token；每次 claim 生成新随机值，旧 worker 晚到也不能结算。
- DB 提交失败整体回滚；不得伪造成功 ack。
- retryable=false 或达到 max_attempts 时不创建新 Run。
- ANSWER/CLARIFY/FEATURE_GAP/FEATURE_CHANGE/HANDOFF/DEGRADED/DECLINE 均 Run SUCCEEDED、Turn COMPLETED；HANDOFF 副作用状态独立于 RunOutcome。
- 当前旧 finish 的失败路径直接调用 HandoffService；实现时必须移除并改为 outbox。

## 15.5 EventSink / EventAck 接口

~~~python
from typing import Protocol


class EventSink(Protocol):
    async def emit(self, event: AgentEvent) -> EventAck:
        """持久化成功后返回 ack；未持久化不得 accepted=True。"""
        ...

    async def emit_many(self, events: list[AgentEvent]) -> list[EventAck]:
        """按输入顺序逐条持久化；失败即停止后续 Agent 执行。"""
        ...
~~~

协议规则：

1. AgentEvent.client_seq 在一个 run 内从 1 严格递增；event_id 首次创建后固定。
2. 网络重试原样复用 event_id、client_seq、payload；不得重新构造新事件。
3. Session Service 在 DB 事务中锁 Turn 行并分配 seq=max(seq)+1；同 turn 不同 attempt 共用 seq 空间。
4. 同 event_id、同 payload、同身份字段：返回 accepted=true、duplicate=true 和原 seq，不递增 seq。
5. 同 event_id 不同 payload，或同 run/client_seq 对应不同 event_id：返回 409 契约冲突。
6. EventAck 只能在 run_events 事务 COMMIT 后返回；DB 失败、超时、背压超限不得 accepted=true。
7. 按顺序 await；每 attempt 最多一个未确认事件。重试有界并复用原事件；耗尽后停止 Agent，不再调用工具/模型，由租约机制收敛。
8. emit_many 不提供跨事件原子性；已成功事件保留，失败事件及后续事件不确认，重试从首个未 ack 事件继续。
9. AI-Service 只发送 PHASE_CHANGED、TOOL_STARTED、TOOL_FINISHED、CLAIM_VERIFIED、EXECUTION_FINISHED、EXECUTION_FAILED。RUN_COMPLETED/RUN_FAILED/RUN_CANCELLED 只由 Session Service 写入。
10. payload 使用固定 event_type schema；不得写 chain-of-thought、密钥、原始凭据或未经脱敏的隐私数据。

## 15.6 同 attempt 不重放的调度策略

1. Run claim 后，Session Worker 在发 HTTP 前先用短事务检查 execution_dispatched_at。若 NULL，写 execution_dispatched_at=now、execution_request_id=run.id 并提交；非 NULL 则禁止发送。
2. marker 提交成功后才发起一次 AgentRequest；request_id 固定等于 run_id。
3. HTTP 超时、连接断开或响应不确定，不在同 run_id 重发；等待事件/finish 或租约超时。
4. 参数/权限 4xx 作为不可重试执行故障；5xx/连接故障也不重发该 attempt，租约到期后创建新 Run。
5. Worker 重启时：RUNNING 且 marker 为空可执行一次；marker 非空且无权威终态则禁止重发，租约到期置 EXPIRED 并创建新 attempt；已收到 EXECUTION_FINISHED 但 finish 未提交，若执行进程丢失也按租约到期新建 attempt。
6. marker 与跨服务网络请求无法原子提交，因此冻结 at-most-once dispatch per attempt，而非 exactly-once。marker 写入后、请求发出前崩溃会损失该 attempt，由新 attempt 恢复。
7. 新 Run 使用新 run_id/request_id、attempt_no+1、空 marker、新 lease_token；旧 Run 保留 EXPIRED/FAILED 轨迹。

## 15.7 HANDOFF 副作用恢复机制

1. HANDOFF outcome 且开关开启时，finish 事务插入唯一 idempotency_key=handoff:{run_id} 的 PENDING outbox。
2. 现有单实例 worker 维护阶段增加 outbox poller；按 available_at 领取，短事务锁行（PostgreSQL 使用 FOR UPDATE SKIP LOCKED；SQLite 测试用条件 UPDATE），置 PROCESSING、locked_until、attempts+1 后提交。
3. 独立短事务调用 HandoffService.apply_agent_handoff(idempotency_key, conversation_id, turn_id, reason, summary)。先按 idempotency_key 查已有成功结果；没有时在同一事务创建/复用 Ticket、设置 conversation.handoff_at、写 handoff_notice Message，并把 outbox 置 SUCCEEDED、回填 ticket_id。
4. Ticket/Conversation/Message/outbox SUCCEEDED 在同一 DB 事务提交。外部飞书 API 不在事务内；通知先落为 Message.PENDING，由现有 DeliveryService 投递。
5. 事务提交前崩溃则回滚，PROCESSING 租约到期后重试；提交成功但 worker 未收到确认，重试看到 SUCCEEDED 后跳过，不重复建单或通知。
6. 达最大尝试次数置 FAILED 并保留 last_error；人工重放复用原 idempotency_key，不插入第二条 effect。
7. finish 后、outbox 成功前只能说“建议转人工/正在安排人工跟进”；outbox SUCCEEDED 后才说“已转人工跟进”。MVP handoff_enabled=false 时不创建 outbox/Ticket，只表达建议。
8. outbox 所有权 fencing：每次领取以 `status=PROCESSING + attempts=<本次领取值>` 作为版本；成功写入 SUCCEEDED 与失败回写 PENDING/FAILED 都必须带同一条件，rowcount != 1 时放弃 outbox 更新并记录 warning。副作用可能已写入 Ticket/Conversation/Message 时不得回滚或删除业务数据，重复执行依赖 `handoff:{run_id}` 与活跃工单复用保证幂等。
8. 当前 HandoffService.escalate 会直接建单并 enqueue 通知；需拆出幂等 apply_agent_handoff。手动网页 handoff 入口保持独立语义。

## 15.8 Fake Tool Adapter 契约测试

~~~python
class ToolAdapter(Protocol):
    spec: ToolSpec

    async def execute(self, tool_input: BaseModel, context: ToolContext) -> ToolResult:
        ...


class FakeSearchKnowledgeAdapter:
    spec = ToolSpec(
        name="search_knowledge",
        version="1",
        input_schema_ref="SearchKnowledgeInput",
        output_schema_ref="SearchKnowledgeOutput",
        required_permissions=["knowledge:read"],
        resource_policy_id="kb_read_v1",
        risk_level=ToolRiskLevel.LOW,
        authority_scope=["knowledge_base"],
        principal_mode="delegated_user",
        allowed_hosts=[],
        enabled=True,
    )

    async def execute(self, tool_input, context) -> ToolResult:
        # 测试按 query/filter 返回固定 Evidence，不访问网络或真实 KB。
        ...
~~~

每项独立 pytest 用例：

| 编号 | 场景 | 断言 |
|---|---|---|
| FT-01 | 合法命中 | OK；Evidence 完整；tool_call_id/run_id 关联正确 |
| FT-02 | 合法无命中 | EMPTY、items=[]；不能推导特征不存在 |
| FT-03 | 输入 schema 非法 | INVALID_INPUT；fake handler 未执行 |
| FT-04 | 缺 required_permissions | DENIED；handler 调用次数为 0 |
| FT-05 | resource_policy 拒绝 | DENIED；模型不能绕过 policy |
| FT-06 | ToolSpec disabled | Registry 拒绝调用；handler 调用次数为 0 |
| FT-07 | MEDIUM/HIGH 风险 | MVP 注册门禁拒绝启用 |
| FT-08 | scope 越权 | 拒绝越界 filter/resource，不扩大 scope |
| FT-09 | 下游超时 | TIMEOUT；retryable 按固定错误映射 |
| FT-10 | 响应超限 | RESPONSE_TOO_LARGE；不能伪装完整 Coverage |
| FT-11 | HTTP 状态映射 | 401/403→DENIED；404 仅 API 明确 not-found 才 EMPTY；429/5xx→FAILED；不确定 404 不可当 EMPTY |
| FT-12 | cancellation 已触发 | 调用前拒绝；执行中停止后续处理 |
| FT-13 | deadline 已过 | 不发请求，返回 TIMEOUT |
| FT-14 | Evidence ID 重复 | 拒绝重复 evidence_id |
| FT-15 | Coverage 不完整 | complete=false；不得支持 FEATURE_GAP/EXISTENCE |
| FT-16 | RAG 支持 existence claim | Verifier 拒绝 RAG_CHUNK 作为存在性证据 |
| FT-17 | 用户需求 claim | USER_REQUIREMENT 只能绑定 USER_INPUT |
| FT-18 | ToolUsage 计量 | token/cost/duration 非负；缺失 usage 不伪造为 0 |
| FT-19 | 同 attempt 重复执行 | 同 run_id 第二次 AgentRequest 被拒绝；事件重传复用 event_id |
| FT-20 | Fake/Real 一致性 | 相同输入、权限、取消状态使用相同 ToolResult schema 和状态语义 |

固定 fixtures：权威 CATALOG_RECORD、RAG_CHUNK、USER_INPUT、完整空结果、不完整结果、权限拒绝、超时、超限、下游失败。使用固定时钟和可控 cancellation token；禁止真实网络、sleep 和真实密钥。

## 15.9 验收门禁

1. Pydantic 正反向 schema tests 通过；覆盖 extra 拒绝、长度边界和交叉校验。
2. Migration 在 PostgreSQL upgrade/downgrade/upgrade 成功；SQLite 临时库唯一约束测试成功。
3. run_events event_id 幂等、client_seq 冲突、turn seq 并发分配测试通过。
4. finish 覆盖成功、DEGRADED、CLARIFY、HANDOFF 建议、失败重试/耗尽、过期 lease、旧 lease_token、Turn 作废、重复 finish、DB rollback。
5. 终态事件与 Run/Turn 同事务；提交后发布失败可重放，不重跑 Agent。
6. dispatch marker 证明一个 run_id 最多一次 AgentRequest；重启不重发已标记 attempt。
7. handoff_outbox 崩溃恢复、重复消费、提交后确认丢失、最大重试、开关关闭测试通过。
8. Fake Adapter FT-01 至 FT-20 通过；真实 Adapter 复用同一 contract suite。
9. Ruff 与完整 pytest 通过，并记录实际运行结果。

## 15.10 本轮状态

本节冻结 schema 字段、RunEvent 表、claim/citation 关系、handoff_outbox、finish 签名、EventSink ack、at-most-once 调度策略和 Fake Adapter 测试清单。本轮没有修改业务 Python、ORM、Alembic migration 或测试代码，也没有运行 Ruff、pytest 或 PostgreSQL migration。这是可进入实现的设计定稿，不代表代码或迁移已经完成。

## 15.11 跨服务接入协议补丁（A0）

本节补齐 §4.5、§8.3、§13.7、§14.3、§15.1、§15.5、§15.6 未冻结的跨服务细节；与既有条款冲突时以本节为准。所有成功类型字段统一使用 `outcome_type`。

### 15.11.1 服务方向与固定端点

1. Session Worker 是调用方，AI-Service 是被调用方；AI-Service 不反向调用 Session Worker 执行业务。
2. AI-Service 固定入口：`POST /v1/agent/execute`，请求体为 `AgentRequest` JSON，响应体为 `AgentExecutionResult` JSON。
3. `AgentExecutionResult` 字段：`outcome: AgentOutcome | null`、`failure: ExecutionFailure | null`；两者必须恰好一个非空，`extra="forbid"`。
4. Session Service 固定内部入口：
   - `POST /internal/v1/agent/events`：接收 AI-Service 的 NDJSON 事件批次并返回 NDJSON ack；
   - `GET /internal/v1/agent/runs/{run_id}/lease`：返回该 Run 当前是否仍有效；
   - 两个服务均提供 `GET /healthz`，不得要求数据库或模型凭据即可返回存活状态。
5. AI-Service 不建 Run/Turn/RunEvent 表，不读写 Session Service 数据库，不创建工单或渠道消息。

### 15.11.2 NDJSON 事件帧与 ack

1. 事件请求编码固定为 `application/x-ndjson`：每行一个紧凑 JSON `AgentEvent`，单行不超过 64 KiB，单批不超过 100 条，单批总字节不超过 `100 × (64 KiB + 1)`；空行忽略。Session Service 必须先检查 Content-Length，chunked 请求按块累计，超限返回 `400 EVENT_INVALID`。
2. Session Service 按行顺序处理：每行一个短事务调用 `RunEventService.append`，`COMMIT` 成功后才写对应 ack；不得先写 ack 后落库。
3. 成功响应为 `200 application/x-ndjson`：每行一个 `EventAck`，行数与输入事件行数一致且顺序一致。
4. 同 `event_id` 且身份字段和 payload 一致：返回 `accepted=true`、`duplicate=true` 和原 `seq`，不递增 seq。
5. 同 `event_id` 不同 payload，或同 `run_id/client_seq` 对应不同 `event_id`：立即停止本批处理，返回 `409`，body 为 `{"error_code":"EVENT_CONFLICT","event_id":"...","acks":[...]}`；`acks` 只包含此前已提交的 ack。
6. 非法 JSON、缺少字段或超过单行/单批上限：停止本批处理，返回 `400`，body 为 `{"error_code":"EVENT_INVALID","line":N,"acks":[...]}`。
7. 数据库失败：停止本批处理，返回 `503`，body 为 `{"error_code":"EVENT_STORE_UNAVAILABLE","acks":[...]}`；不得返回 `accepted=true`。
8. 断线、超时或响应不确定：AI-Service 必须复用同一 `event_id`、`client_seq` 和 payload 重试；不得重新生成事件。每批最多重试 2 次（总计 3 次尝试），仍失败则抛 `EventSinkFailure` 并停止 Driver，不再调用工具或模型。
9. `emit_many` 不具备跨事件原子性；AI-Service 只从首个未 ack 的事件开始重试，已 ack 事件不得重发。

### 15.11.3 服务间鉴权

1. 所有 `/internal/v1/**` 与 `/v1/agent/**` 请求必须携带 `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>`。
2. 两个服务使用同一环境变量 `INTERNAL_SERVICE_TOKEN`；使用常量时间比较；缺失或不匹配返回 `401 {"error_code":"UNAUTHORIZED"}`。
3. 非测试环境启动时 token 为空必须拒绝启动；测试环境允许显式注入固定 token，但不得把 token 写入日志、事件 payload 或异常信息。
4. 服务间鉴权只证明调用方是内部服务，不替代 `AgentRequest.principal/scope` 的用户授权上下文；AI-Service 不得自行扩大权限。

### 15.11.4 超时、deadline 与故障映射

1. Worker → AI-Service：连接超时 3 秒；读取超时取 `max(5, ceil(deadline_at - now) + 5)` 秒，且不超过 `AI_SERVICE_REQUEST_TIMEOUT_SECONDS`（默认 30 秒）。
2. `execute` 返回 `200` 时，Worker 必须把 `outcome` 或 `failure` 交给 `finish_attempt`；恰好一个非空，否则按不可重试执行故障处理。
3. `execute` 返回 `422`（请求非法）或 `401/403`（鉴权/权限）：按不可重试 `ExecutionFailure` 结算；不得重发同一 run。
4. `execute` 返回 `409 ATTEMPT_ALREADY_EXECUTING`：Worker 记录指标后放弃本次 attempt，不重发；由租约机制收敛。
5. `execute` 连接失败、超时、`5xx` 或响应无法解析：Worker 不得重发同一 `run_id`，不得伪造 outcome；保持 Run 为 RUNNING，等待租约到期后由 `expire_stale_runs` 创建新 attempt。
6. AI-Service → Session 事件端点：连接超时 2 秒、读取超时 5 秒、总超时 10 秒；重试规则见 15.11.2 第 8 条。
7. AI-Service → Session 租约端点：连接超时 1 秒、读取超时 2 秒；超时或不可用视为“无法确认有效”，按 15.11.5 停止执行。
8. AI-Service 内部模型/工具调用仍受 `AgentRequest.deadline_at` 与 §8.2 预算约束；deadline 到期后不得启动新的模型或工具调用。

### 15.11.5 取消与租约有效性通道

1. `GET /internal/v1/agent/runs/{run_id}/lease` 响应字段：`run_id`、`turn_id`、`conversation_id`、`attempt_no`、`active`、`status`、`locked_until`；`active=true` 当且仅当 Run 状态为 RUNNING 且 `locked_until > now`。
2. Run 不存在返回 `404 {"error_code":"RUN_NOT_FOUND"}`；鉴权失败按 15.11.3。
3. AI-Service 必须在每个 Phase 转换前、每次模型调用前、每次工具调用前检查租约。
4. `active=false`：停止后续模型/工具调用，不提交成功结果；事件通道可用时只发送非权威 `EXECUTION_FAILED`（`error_code=LEASE_INVALID`，`retryable=true`），不得发送 `RUN_CANCELLED`。
5. 租约端点超时或不可用：停止后续调用并返回 `ExecutionFailure(code="LEASE_CHECK_UNAVAILABLE", retryable=true)`；不得把无法确认当成有效。
6. 事件通道同时不可用时，AI-Service 直接停止并返回失败；Session Service 通过租约过期与 attempt 重建收敛。
7. 在 15.11.5 通道实现前，不得在文档或 UI 宣称支持即时取消。
8. AI-Service 在 `/v1/agent/execute` 入口先获取租约快照，核对 `run_id/turn_id/conversation_id/attempt_no` 与请求一致；不一致返回 `422 {"error_code":"REQUEST_IDENTITY_MISMATCH"}`，不进入 Driver。`active=false` 返回 `ExecutionFailure(code="LEASE_INVALID", retryable=true)` 并只发非权威 `EXECUTION_FAILED`；端点不可用返回 `LEASE_CHECK_UNAVAILABLE`。两类失败都不得调用模型或工具。

### 15.11.6 契约真源与导入边界

1. 唯一契约真源为 `ai_service/contracts/agent.py`，包含 `CONTRACT_VERSION = "2026-12-03"`；`feature_assistant/schemas/agent_runtime.py` 只允许导入并原样重导出同一批类，不得复制定义。
2. 两侧必须通过同一 golden fixture 的序列化/反序列化测试，且 `model_json_schema()` 完全一致。
3. `ai_service` 不得导入任何 `feature_assistant.*` 模块（原列出的 models/services/infrastructure.db/worker 是最低禁止集，导入检查按全前缀执行）。
4. `feature_assistant.worker` 不得导入 `feature_assistant.agent.driver`、`ai_service.runtime` 或任何 AI-Service 执行实现；只允许依赖契约与 HTTP 客户端。
5. 导入边界用测试静态检查，违反即失败。

### 15.11.7 旧链路去留

1. A7 完成后删除 `RunService.finish(run_id, AssistantReply, error)` 旧结算入口，唯一结算入口为 `finish_attempt`。
2. 删除 Worker 的 AnswerService 执行分支与 `agent_runtime_enabled` 运行时开关；Worker 对所有 attempt 统一调用 AI-Service。
3. 旧链路测试改为 Fake AI-Service（进程内 ASGI 或本地假 HTTP 服务），不得直接调用 `AgentDriver`、不得直接写 `run_events`。
4. 手动网页 HANDOFF、飞书渠道、Delivery、Reminder 等既有语义不变；仅替换 Agent 执行与结算入口。

### 15.11.8 本节验收条款

1. `execute`：合法请求、`422`、`401`、重复并发 `run_id` 的 `409`、deadline 到期、outcome/failure 恰好一个非空。
2. 事件端点：ack 顺序与 commit 顺序一致、同 event_id 幂等、payload 冲突 `409`、非法行 `400`、DB 失败 `503` 且无 accepted、单批上限。
3. EventSink 客户端：同 event_id 有界重试、重试耗尽抛 `EventSinkFailure`、断线/超时不产生新 event_id。
4. Worker：marker 证明同 run 最多一次请求；超时/5xx 不重发；`4xx` 走不可重试结算；Worker 源码无 `AgentDriver`/`RunEventService` 导入。
5. 租约：`active=false` 停止新调用且不发送 `RUN_CANCELLED`；租约端点不可用按失败收敛。
6. 契约：双端 schema 一致、golden fixture 通过、导入边界测试通过。
7. 全量 `ruff check feature_assistant tests` 与 `pytest` 通过。
8. execute 归属预校验：租约快照的 `run_id/turn_id/conversation_id/attempt_no` 与请求不一致返回 `422 REQUEST_IDENTITY_MISMATCH`；`active=false` 返回 `LEASE_INVALID`；租约端点不可用返回 `LEASE_CHECK_UNAVAILABLE`；三种情况均不进入 Driver。

### 15.11.9 修订记录

| 日期 | 内容 |
| --- | --- |
| 2026-12-04 | 按独立评审闭合实现缺口：§15.2 Evidence 补 `source_type/visibility`；§15.2.1 增加证据版本/可见性门禁与 `message_id/claim_type/schema_version` 消歧；§15.11.6.3 导入边界收紧为任何 `feature_assistant.*`；AI-Service 自有 settings/utils/retrieval，不再依赖 Session 包。 |
| 2026-12-04 | 闭合评审 P1-4：租约响应增加 `turn_id/conversation_id/attempt_no`；execute 入口预校验执行归属，不一致 `422 REQUEST_IDENTITY_MISMATCH`，不匹配/不可用按 §15.11.5 收敛；客户端解析 4xx 的 `error_code` 并保留到失败结算。 |
| 2026-12-04 | 检索范围过滤：RetrievalCitation 增可选 `domain/resource_id`；`RequestScope` 的来源/域/资源列表非空时 fail closed，空表示不限制；Session 通过 `AGENT_FEATURE_DOMAINS`/`AGENT_RESOURCE_IDS` 注入默认范围。 |
| 2026-12-04 | 复审修复：ANSWER 忽略非白名单 closing；DEGRADED/DECLINE/HANDOFF 固定模板并移除模型文本中的 `[S#]`/URL；finish 前校验 `source_type` 枚举与列宽；outbox 以 attempts 做所有权 fencing；claim 校验/渲染迁移到 `ai_service/contracts/claims.py`；事件端点增加总字节上限与 payload 字段校验；生产启动拒绝占位密钥并禁止 JWT 匿名签发。 |

