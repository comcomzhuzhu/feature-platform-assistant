# Agent Runtime 实施契约（评审收敛版）

> 状态：实施规格（设计稿，尚未实现）；本文件是 Agent Runtime 开发时唯一的契约依据。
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
| `reply_type` | ReplyType |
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

1. 校验 AgentResult schema 与 reply_type；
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
| CLARIFY | assistant message + reply_type=CLARIFY + run terminal state | 只问一个最关键问题；等待用户新 Turn | 无 |
| HANDOFF | 记录结构化 handoff reason 和终态；若既有工单流程要求则调用对应 Session Service 服务 | 告知已转人工/需要人工处理；不得声称尚未发生的转派已成功 | 仅 Session Service 执行；按 run_id 幂等 |
| DEGRADED | 记录错误码、依赖状态、可安全展示的部分结果和终态 | 明确说明暂时无法核实/部分能力不可用 | 不自动建单、不伪装成成功 |
| DECLINE | assistant message + reply_type=DECLINE + run terminal state | 说明不支持的范围 | 无 |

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
