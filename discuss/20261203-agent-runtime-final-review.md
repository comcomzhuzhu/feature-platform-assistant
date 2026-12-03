# Agent Runtime 最终版交叉评审

> 状态：设计评审反馈，不是实施基线。
> 日期：2026-12-03
> 评审对象：[20261203-agent-runtime-final-decision.md](20261203-agent-runtime-final-decision.md)
> 对照文档：[20261203-agent-runtime-design.md](20261203-agent-runtime-design.md)、[20261203-agent-routing-research.md](20261203-agent-routing-research.md)、[20261203-ai-service-boundary-design.md](20261203-ai-service-boundary-design.md)
> 评审基线：当前仓库 `main`（`b2024bc`）；最近三个提交只改文档，业务代码未变。
> 核验口径：本机读取当前仓库代码与文档，执行 `git status` / `git log`；未安装或运行外部项目，未做性能压测。

## 1. 结论

**方向可行，可以作为“决策基线”，但不能直接作为“实施依据”。**

最终版正确修正了我们之前的两处硬伤，也做了一个我认可的边界裁决：

- 修正 `HANDOFF` 没有入边、`ReplyType` 缺少 `DEGRADED`；
- 裁决 MVP 由 Session Service 统一持久化 Agent 事件，AI-Service 保持无状态；
- 明确虚拟 `query_feature` 不得产生 `FEATURE_GAP` / `FEATURE_CHANGE`；
- 明确具名 HTTP Tool、禁止万能 HTTP proxy。

但它目前是**裁决记录**，不是**可执行规格**。直接照着写代码，会在事件持久化、claim 落库、工具契约、MVP 价值四块返工。至少要补齐第 6 节的 7 个 P0 契约，才能作为实施依据。

| 问题 | 结论 |
| --- | --- |
| 技术方向是否可行 | 可行，没有不可逾越的架构障碍 |
| 能否直接作为实施依据 | **不能**；缺事件协议、claim 落库、工具契约、结果映射 |
| 能否作为决策基线 | 可以；用于冻结方向与边界 |
| 当前最大风险 | 事件/claim 未落库、`query_feature` 虚拟但主 workflow 仍依赖它、单 worker 被长循环阻塞 |

## 2. 评审范围与核验

本次评审重点核对：

- 最终版的意图模型、Workflow、状态机、证据判定、工具边界、事件所有权、预算与落地顺序；
- 当前仓库的会话服务、Run / lease、RunWorker、AnswerService、RetrievalProvider、ChatModel、schemas、settings；
- 之前三份设计文档中与最终版冲突或需要被取代的部分。

核验事实：

- 当前仓库最新提交为 `b2024bc docs: fix markdown in agent runtime decision`；
- `02c4147`、`5a27c32`、`b2024bc` 三个提交只修改了 `discuss/20261203-agent-runtime-final-decision.md` 与 `docs/CODE_GUIDE.md`；
- 业务代码与迁移目录中没有 `run_events`、`agent_events`、`AgentResult`、`reply_type` 等符号；
- 当前仍是 6 张表，没有事件表或 claim 表。

## 3. 与仓库现状对照

| 仓库事实 | 证据 | 对最终版的影响 |
| --- | --- | --- |
| worker 单进程、单次只领取一个 run；维护、投递、领取、执行串行 | [run_worker.py](../feature_assistant/worker/run_worker.py#L65-L120) | 25s 的 Agent 循环会阻塞提醒、投递与后续会话；最终版未提吞吐与维护延迟 |
| 租约 `max(60, model_timeout + 30) = 90s`；模型超时 60s；attempt 最多 3 次 | [settings.py](../feature_assistant/common/settings.py#L40-L51)、[settings.py](../feature_assistant/common/settings.py#L102-L108) | 25s 预算必须落到每次模型/工具调用；否则单次模型调用就可能超过总预算 |
| 当前执行是 `AnswerService.answer` 一次检索 + 一次模型 + 一次校验 | [answer_service.py](../feature_assistant/services/answer_service.py#L29-L58) | 没有多步工具循环、没有 claim、没有 event sink |
| 检索只有 placeholder，`retrieval_provider` 只有 `placeholder` | [retrieval.py](../feature_assistant/infrastructure/retrieval.py#L13-L19)、[settings.py](../feature_assistant/common/settings.py#L108) | “统一 RAG 知识库”是从零新建，不是替换一个已有 provider |
| 模型客户端是普通 Chat Completions，没有 `tools` / `response_format` | [model_client.py](../feature_assistant/infrastructure/model_client.py#L109-L118) | 具名工具与 claim 级结构化输出都依赖模型网关支持 function calling 或 JSON schema |
| 当前校验只要求“回答非空 + 引用 ⊆ 检索”，不要求至少一条引用 | [answer_service.py](../feature_assistant/services/answer_service.py#L47-L58)、[model_client.py](../feature_assistant/infrastructure/model_client.py#L131-L138) | 最终版的 claim grounding 必须替换这段校验，不能叠加 |
| `AssistantReply` 只有 `answer/citations/generated_by` | [schemas.py](../feature_assistant/schemas.py#L40-L45) | 没有 `reply_type`、`claims`、`gap_candidate`、`diagnostics` |
| 现有 6 张表里没有 `run_events` / `agent_events` / claim 表 | [models.py](../feature_assistant/models/models.py#L1-L8)；全仓库 grep 无相关符号 | “Session Service 统一持久化事件”需要新表、迁移、客户端与 worker 改造 |
| `finish` 只写回答消息、citations、run 状态 | [run_service.py](../feature_assistant/services/run_service.py#L428-L584) | `HANDOFF`、`DEGRADED`、`FEATURE_GAP` 没有落点，需要扩展结算契约 |
| 已有 `TicketCategory.DEV_REQUEST`，`KnowledgeSourceType` 有 DOC/TICKET/CODE/SQL/MANUAL | [enums.py](../feature_assistant/models/enums.py#L107-L125) | `GapCandidate` 可以映射 `DEV_REQUEST`；统一 KB 可以复用 source_type 元数据 |

## 4. 三个指定点的判断

### 4.1 “事件持久化 MVP 由 Session Service 统一持久化”

**我同意这个裁决，但它与之前的 Runtime 设计有实质冲突，必须改口径。**

最终版说 Session Service 是唯一事实源，AI-Service 无状态（第 34、40–50 行）。这比之前“AI-Service 自持 `agent_events`”的方案更适合当前单进程 worker + PostgreSQL，避免双库双事实源。这个方向应采纳。

但必须同步修改：

1. Runtime 设计里的 `EventStore.load/append`、append 后再 outbox 的 event sourcing 语义，在 AI-Service 无状态后不再成立。应改为 `EventSink.emit(event)`，AI-Service 只保留内存 `RunState` 与本地 `evolve`，不再承诺进程级无损续跑。
2. 最终版第 36 行“Session Service 在同一事务内持久化事件及其待处理业务动作”与第 231 行“AI-Service Driver 产生有序 Agent Events；上游接收后负责持久化”存在张力。流式事件不可能和最终 `finish` 在同一事务里。必须在以下两者中选一个：
   - 推荐：事件按短事务逐条/分批落库；最终回答、citations、claims、工单在 `finish` 事务里落库；事件用于审计/SSE，不宣称与 `finish` 全局原子。
   - 或者：缓冲全部事件到 `finish` 一次落库，但牺牲实时进度与崩溃前可观测性。
3. 缺少事件协议：`event_id`（幂等）、`run_id`（attempt 级）、`attempt_no`、`client_seq`、服务端 `seq`、`visibility`、脱敏级别。最终版只说“序号由持久化所有者分配或校验”（第 232 行），没有定义怎么分配、怎么去重、断线重连怎么办。
4. 当前 worker 是同步调用 `answer_service.answer()`；改成流式后，需要 `AgentExecutionClient` 边读 NDJSON 边写事件，且不能持有长事务。最终版把“Session Service 接入”放到 P5（第 266 行），但事件契约必须在 P0/P1 就冻结，否则 P1–P4 的 EventSink 无法实现。

### 4.2 “具名 HTTP Tools”

**方向正确，但最终版只给了原则，没有给可实施契约。**

正确之处：固定 endpoint、method、参数模型、超时、输出大小、权限、重试，禁止万能 HTTP proxy（第 127 行）。这比自由 URL 工具安全得多。

缺失：

1. 没有 `ToolSpec` / `ToolResult` / `ToolStatus` 契约。至少要有 `name`、`version`、`effect`、`input_model`、`output_model`、`timeout_s`、`idempotent`、`requires_approval`、`max_calls_per_run`，以及 `OK/EMPTY/FAILED/NOT_IMPLEMENTED/DENIED` 状态。
2. 没有认证与授权边界。AI-Service 调业务 HTTP API 用什么身份？delegation JWT 还是服务身份？权限在工具执行器里怎么二次校验？模型不能接触 token。这些在边界文档里有，但最终版没有引用。
3. 当前模型客户端不会调用工具（[model_client.py](../feature_assistant/infrastructure/model_client.py#L109-L118) 只发 messages/temperature）。必须确认内部模型网关支持 function calling，或由服务端做“意图 → 具名工具”的确定性映射；否则具名工具只是纸面设计。
4. `business_query` workflow 在 MVP 没有真实 API（第 118 行），但 Router 仍可能选中它。必须显式禁用：在 Registry 里标记 `enabled=false`，命中时返回 `unsupported` / `DEGRADED`，不能返回空回答。
5. `query_feature` 本身就是一个具名只读 HTTP 工具，最终版没有明确它的 `Coverage` 契约；只说“只定义契约、返回 NOT_IMPLEMENTED”（第 136 行），但缺口判定需要“查过且覆盖完整”，必须有结构化覆盖信息。

### 4.3 “单一特征知识库”

**有条件成立，但“单库”只能是逻辑单库，不能是单一同质语料，更不能替代权威特征目录。**

最终版说“特征知识库是一个统一 RAG 知识库，通过 metadata filter 区分来源、文档类型、域、版本、可见范围”（第 125–129 行）。如果 RAG 平台支持这些过滤字段，作为 v1 是合理的；现有 `KnowledgeSourceType` 也正好有 DOC/TICKET/CODE/SQL/MANUAL（[enums.py](../feature_assistant/models/enums.py#L118-L125)）。

但必须补：

1. 当前 `Citation` 强制要求 `doc_version` 非空（[schemas.py](../feature_assistant/schemas.py#L32-L35)）。统一 KB 必须保证每个 chunk 都有 `source_type/source_id/doc_version/visibility/trust`，否则引用落库和审计会失真。最终版只说了 `source_version`，没有定义各来源的版本口径。
2. RAG 不能替代权威特征目录。用户最常问的“有没有这个特征、在哪个表”，如果 MVP 只有 RAG，答案只能是“文档里提到过/没提到”，不能确认存在或不存在。最终版也承认这一点（第 116、136、213 行），但仍把 `feature_consultation` 作为主 workflow。必须把 MVP 定位讲清楚：
   - 要么先接一个最小可用的权威特征目录（只读列表/导出即可）；
   - 要么明确 MVP 只做“文档口径问答”，不承诺“特征存在性查询”。
3. “单一”如果指单一物理索引，风险是 ACL、版本、更新频率不同的来源互相污染；如果指“一个检索入口 + 多来源分区 + 强制 metadata filter”，则可行。建议把措辞改成后者，并要求检索时按 workflow 强制过滤 `source_type`，不能只靠模型选 filter。

## 5. 其他实质冲突或遗漏

1. **意图模型与 Runtime 文档冲突**：最终版用 `TaskIntent`（7 类）+ `FeatureRoute`（4 类），Runtime 文档用 `RouteIntent`（4 类）。两份都被列为“设计提案”，没有唯一契约。最终版说冲突按它执行，但 Runtime 文档仍写着旧枚举与旧转移表，实施者会读错。
2. **意图字段语义重叠**：`TaskIntent=clarification` 与 `IntentResult.needs_clarification` 重叠；`FeatureRoute=unsure` 与 `needs_clarification` 也重叠；`FeatureRoute=out_of_scope` 与 `TaskIntent=unsupported` 重叠。必须给兼容矩阵，否则模型可能输出 `feature_consultation + out_of_scope` 这种矛盾组合。
3. **claim 级 grounding 没有落库方案**：最终版要求 `AnswerClaim` 绑定 `EvidenceId`（第 194–199 行），但当前只有 `citations` 表，没有 claim 表，也没有 `claim → evidence` 映射。需要新增 `answer_claims` 或 JSON 字段，否则 claim 级校验无法审计。
4. **当前校验的漏洞必须显式替换**：`_validate` 允许零引用通过，`_select_cited` 在没有 `[S#]` 时只打 warning（[answer_service.py](../feature_assistant/services/answer_service.py#L53-L58)、[model_client.py](../feature_assistant/infrastructure/model_client.py#L131-L138)）。最终版说“事实 claim 必须绑定证据”，但没有说旧校验要删除/替换。
5. **`FEATURE_GAP` 到工单的映射缺失**：`AgentResult.gap_candidate` 没有字段定义，也没有映射到 `TicketCategory.DEV_REQUEST`；更没定义是否自动建单。建议 MVP 只生成候选 + 用户确认，不自动建单；建单必须按 `run_id` 幂等，避免重试重复建单。
6. **`AgentResult` 到 `RunService.finish` 的映射缺失**：当前 `finish` 只接受 `AssistantReply | None` + `error`。`HANDOFF`、`DEGRADED`、`DECLINE`、`FEATURE_GAP` 怎么落库、怎么发消息、怎么转人工，没有定义。
7. **预算与租约没有联调**：25s 总预算、模型超时 60s、租约 90s、attempt 3 次，这四者需要联合约束。当前 `OpenAICompatibleChatModel` 默认 60s；AI-Service 必须每次调用传 `min(remaining, configured)`，否则 25s 只是口号。
8. **单 worker 吞吐**：`run_once` 一次只处理一个 run，且先做维护/投递。25s 的 Agent loop 会把提醒、投递和后续会话一起阻塞。低 QPS 可以接受，但必须在设计里写明吞吐上限与队列延迟目标，或后续在进程内做受控并发。
9. **取消信号没有落地**：最终版说支持取消（第 226 行），但当前 Session Service 与 AI-Service 之间没有取消通道。需要定义：HTTP 断连即取消、独立 cancel endpoint，还是 `run_id` 状态轮询。
10. **评测没有数字门槛**：50–100 条样本、混淆矩阵都对，但没有 `FEATURE_GAP` 误报率、引用正确率、降级正确率的验收阈值。至少要标 TBD 并写清校准方法。

## 6. 必须修正的具体条目（按优先级）

### P0：不修不能开工

| # | 修正项 | 理由 |
| --- | --- | --- |
| 1 | **合并成一份唯一契约**：统一 `IntentResult`（TaskIntent/FeatureRoute）、`AgentResult`、`Decision/ReplyType`、`Evidence/AnswerClaim`、`ToolSpec/ToolResult`、`RunEvent`；把 Runtime 文档标记为“被 final decision 取代的部分” | 现在两份文档都叫“设计提案/基线”，枚举名不一致，实施者无法判断以哪个为准 |
| 2 | **定义 EventSink 协议与事件表**：`event_id`、`run_id`、`attempt_no`、`client_seq`、服务端 `seq`、`visibility`、脱敏级别、幂等与断线重连；新增 `run_events` / `agent_events` 迁移 | 最终版选了 Session Service 统一持久化，但仓库里没有事件表、没有流式客户端；不定义就无法接 worker |
| 3 | **明确事件与 `finish` 的事务边界**：流式事件用短事务，最终回答/claims/citations/工单用 `finish` 事务；不要宣称跨流全局原子性 | 第 36 行的“同一事务”与第 231 行的流式上报冲突，必须二选一 |
| 4 | **定义 claim/evidence 落库**：`AnswerClaim`、`Evidence`、`claim → evidence` 映射；新增表或 JSON 字段；替换当前 `_validate` | 没有持久化，claim 级 grounding 无法审计，也无法评测 |
| 5 | **定义 `Coverage` 与 `query_feature` 契约**：`OK/EMPTY/FAILED/NOT_IMPLEMENTED/DENIED`、`queried_sources`、`matched`、`truncated`、`permissions_ok`、`complete`；虚拟工具返回 `NOT_IMPLEMENTED` | 第 207 行要求“覆盖完整”，但没有数据结构；没有 Coverage 就无法区分“没找到”和“没查过” |
| 6 | **定义 `AgentResult → RunService.finish` 映射**：ANSWER/CLARIFY/HANDOFF/DEGRADED/DECLINE/FEATURE_GAP/FEATURE_CHANGE 各自怎么落库、发消息、转人工、建单；建单按 `run_id` 幂等 | 当前 `finish` 只认识成功/失败，不扩展就无法接 Agent |
| 7 | **定义具名 HTTP Tool 契约与认证**：`ToolSpec`、endpoint allowlist、method、schema、timeout、max output、auth（delegation JWT/服务身份）、错误映射；`business_query` 在工具未注册前禁用 | 最终版只有原则；当前模型客户端也不支持 tool calling |

### P1：进入联调前必须完成

| # | 修正项 | 理由 |
| --- | --- | --- |
| 8 | **明确“单一 KB”是逻辑单库**：多来源分区 + 强制 metadata filter + 每 chunk 的 `doc_version/visibility/trust`；RAG-only 回答标注“文档参考，非权威” | 否则会与权威特征目录混淆，且现有 `Citation.doc_version` 无法满足 |
| 9 | **补意图兼容矩阵**：`TaskIntent × FeatureRoute` 允许组合；合并 `clarification/needs_clarification`、`unsupported/out_of_scope` 的重复语义；MVP 将 `business_query` 折叠为 `unsupported` | 当前 7+4 枚举会产出矛盾组合，增加误路由 |
| 10 | **预算/截止时间/取消联调**：每次模型/工具调用传 `min(remaining, configured)`；定义断连/取消；跨 attempt 成本上限 | 25s、60s、90s 三个数字目前没有约束关系 |
| 11 | **worker 吞吐与维护延迟**：明确单 worker 的 QPS/排队目标；必要时在进程内做受控并发 | 25s Agent loop 会阻塞提醒、投递和后续会话 |
| 12 | **评测数字门槛**：`FEATURE_GAP` 误报率、引用正确率、工具选择准确率、降级正确率 | 没有门槛就无法判断是否可上线 |

### P2：上线前完善

| # | 修正项 | 理由 |
| --- | --- | --- |
| 13 | 事件/日志脱敏与保留期；RAG/HTTP 的 prompt injection、SSRF、PII 防护 | 统一 KB + 具名 HTTP 会扩大攻击面 |
| 14 | prompt/model/tool/KB 版本写入事件，支持回放与 A/B | 没有版本，评测无法归因 |
| 15 | 文档状态清理：`CODE_GUIDE` 标注 final decision 与 runtime design 的取代关系；补 Chatwoot 核验路径/commit 或降级为“未本机核验” | 避免两份“基线”并存和核验口径不一致 |

## 7. 建议的落地顺序调整

最终版的 P0–P5 方向正确，但顺序需要调整：

1. **P0 契约与评测集**：在原计划上增加 EventSink、RunEvent、AnswerClaim、Coverage、ToolSpec、`AgentResult → finish` 映射。
2. **P1 纯状态机 + 事件契约**：先用内存 EventSink/Fake Ports；同时定义 Session Service 事件表与 NDJSON 协议，不要等到 P5。
3. **P2 RAG 工具 + 证据账本 + claim 校验**：替换当前 `_validate`，并补 claim/evidence 落库。
4. **P3 意图与判定**：先冻结 TaskIntent × FeatureRoute 兼容矩阵；`business_query` 先禁用。
5. **P4 具名 HTTP Tool**：先做 `query_feature` 的契约与 Fake adapter，再按真实 API 逐个注册。
6. **P5 Session Service 接入**：事件持久化、结果校验、引用映射、Run 结算；做端到端与故障注入测试。

## 8. 最终判断

- **可作为决策基线**：方向、边界、状态机可达性、虚拟工具不判缺口、Session Service 统一持久化，这些结论应保留。
- **不可直接作为实施依据**：缺 7 个 P0 契约，尤其是事件协议、claim 落库、`AgentResult → finish` 映射、Coverage、ToolSpec。
- **建议**：把最终版保留为“决策记录”，另建一份唯一的 `agent-runtime-contract.md` 作为实施契约；或者把 Runtime 设计文档更新为最终版的附录，并明确标注哪些章节被取代。

一句话：**修完 P0 的契约与事件/claim 落库后，最终版才可以作为实施基线；在此之前直接开工，事件持久化、claim 审计和结果结算都会返工。**

## 9. 评审依据

- 最终版：`discuss/20261203-agent-runtime-final-decision.md` 第 34、36、40–50、56–107、118、125–129、136、160–179、194–199、207、213、217–226、230–235、259–268、279–281、293 行。
- 当前代码：`run_worker.py`、`run_service.py`、`answer_service.py`、`retrieval.py`、`model_client.py`、`schemas.py`、`settings.py`、`models/enums.py`、`models/models.py`。
- 仓库状态：`main` 最新提交 `b2024bc`；`02c4147`、`5a27c32`、`b2024bc` 仅改文档。
- 外部项目：本轮未重新 clone 或运行；外部来源以最终版和此前调研文档为准，不在本评审中新增外部结论。
