# Agent Runtime 实施契约评审

> 状态：设计评审反馈，不是实施基线。
> 日期：2026-12-03
> 评审对象：[20261203-agent-runtime-implementation-contract.md](20261203-agent-runtime-implementation-contract.md)
> 对照文档：[20261203-agent-runtime-final-review.md](20261203-agent-runtime-final-review.md)、[20261203-agent-runtime-final-decision.md](20261203-agent-runtime-final-decision.md)
> 评审基线：当前仓库 `main`（`69aab62`）；本次评审按当前工作区代码逐项核对。
> 核验口径：本机读取代码与文档，执行 `git status` / `git log`；未安装或运行外部项目，未做性能压测。

## 1. 结论

**可以作为“实施契约草案 / 下一轮冻结基线”，但还不能作为“已冻结的实施基线”直接开工。**

上一轮列出的 7 个 P0 中：

- **3 项基本闭合**：唯一契约、事务边界、Coverage/query_feature 方向；
- **4 项部分闭合**：EventSink 与事件表、claim/evidence 落库、AgentResult→finish、具名 Tool 认证。

本契约相比上一版有明确进步：

- 把 MVP 收窄为“文档口径问答”，明确不做权威特征存在性判断；
- 禁用 `business_query`，不允许 Router 选中未启用的 workflow；
- 用 5 类 `TaskIntent` + 3 类 `FeatureRoute` 解决了上一版的枚举重叠；
- 明确要整体替换当前宽松引用校验，取消 warning 放行；
- 明确“进度事件短事务 + finish 短事务，不宣称全局原子”；
- 定义了事件幂等、seq、`after_seq`、迟到事件拒收；
- 定义了 Coverage 的 6 个缺口判定条件；
- 明确 `gap_candidate` 不自动建单。

但契约文首自认“没有重新 clone、运行测试或逐文件复核业务代码”（第 8 行）。按当前代码核对后，仍有 5 处代码级 P0 未闭合，直接开工会在事件键、结果落库、claim 证据类型和 finish 映射上返工。

## 2. 上一轮 P0 七项逐条核对

| 上一轮 P0 | 本契约对应 | 状态 | 剩余问题 |
| --- | --- | --- | --- |
| 1. 唯一契约 | 第 3 节、文档优先级 | 基本闭合 | `Phase` 枚举与完整转移表、`Decision` 字段、各 `RunEvent` 的 payload schema 尚未冻结 |
| 2. EventSink 与事件表 | 第 4 节 | 部分闭合 | `run_id` / `attempt_no` / `seq` 与当前 attempt 级 Run 模型冲突；`EventSink.emit` 的 ack/背压、事件 payload schema 未定义 |
| 3. 事务边界 | 4.1 | 闭合 | 明确“进度事件短事务 + finish 短事务，不宣称全局原子”，与当前 worker 结构一致 |
| 4. claim/evidence 落库与旧校验替换 | 第 5 节 | 部分闭合 | citations 表扩展仍列为待确认；claim 与 evidence 类型兼容矩阵缺失；answer 与 claim 对齐规则缺失；模型结构化输出能力未确认 |
| 5. Coverage 与 query_feature | 3.4、3.6 | 基本闭合 | `Coverage` 字段和 6 个条件已定义；但 `query_feature` / `search_knowledge` 的具体 I/O schema、`Coverage.scope` 类型未冻结 |
| 6. AgentResult→finish | 第 7 节 | 部分闭合 | 没有新的 finish 签名/结果类型；`reply_type`、`handoff_reason`、`diagnostics` 没有落库列；HANDOFF 空 answer 与当前 `AssistantReply` 冲突；DEGRADED 的重试/提醒语义未定义 |
| 7. 具名 Tool 契约与认证 | 3.5 | 部分闭合 | ToolSpec/ToolResult/allowlist 已定义；但 `auth_mode` 仍是 TBD，缺 `ToolContext`、`required_permissions`、HTTP 状态码→ToolStatus 映射、响应超限行为 |

结论：**没有 7/7 全闭**；3 项基本闭合，4 项仍有代码级缺口。

## 3. 与仓库现状的硬冲突

### 3.1 `run_id` / `attempt_no` / `seq` 的作用域冲突（最严重）

契约把 `run_id` 当作 Session Service 的 run 标识，并要求“run 级 seq 跨 attempt 递增”（第 253–269 行）。但当前仓库的 `runs` 是 attempt 级：

- `runs.id` 每次 attempt 新建；
- `(turn_id, attempt_no)` 唯一；
- `RunService._create_run()` 每次创建新的 `Run`；
- `ClaimedRun` 同时带 `run_id` 和 `attempt_no`。

证据：[models.py](../feature_assistant/models/models.py#L247-L280)、[run_service.py](../feature_assistant/services/run_service.py#L57-L64)、[run_service.py](../feature_assistant/services/run_service.py#L687-L698)。

这意味着：

- 按现契约建 `run_events` 外键与 `(run_id, seq)` 唯一索引，会把每次重试当成新的 run；
- “run 级 seq 跨 attempt 递增”在这个模型下不可能成立；
- `after_seq` 断线重放无法跨 attempt 恢复。

修正方案二选一：

- **A（推荐）**：引入 `execution_id`（或直接用 `turn_id`）作为跨 attempt 的事件流键；`run_id` 仍表示 attempt；事件表存 `execution_id + run_id + attempt_no`；`seq` 按 execution 分配。
- **B**：`seq` 改成 attempt 级，`after_seq` 也按 attempt；用户可见 SSE 用 `turn_id` 聚合多个 attempt，再按 `attempt_no + client_seq` 排序。

### 3.2 `ReplyType` / `handoff_reason` / `diagnostics` 没有落库位置

契约第 7 节要求 finish 记录 `reply_type`、handoff reason、DEGRADED 错误码和诊断。但当前：

- `Run` 只有 `last_error`、`provider`、`model`、token 字段，没有 `reply_type`、`handoff_reason`、`diagnostics`；
- `Message` 只有 `content_type`（TEXT/CARD），没有 `reply_type`；
- `RunStatus` 没有 `DEGRADED` / `HANDOFF`，`TurnStatus` 没有 `WAITING_USER`。

证据：[models.py](../feature_assistant/models/models.py#L262-L280)、[models.py](../feature_assistant/models/models.py#L182-L213)、[enums.py](../feature_assistant/models/enums.py#L57-L73)。

因此第 7 节目前只有行为表，没有字段与状态映射。至少需要：

- `runs.reply_type`、`runs.handoff_reason`、`runs.diagnostics`（JSON）；
- 明确 `ANSWER → COMPLETED`、`CLARIFY → COMPLETED`、`HANDOFF → FAILED/自定义`、`DEGRADED → FAILED/SUCCEEDED` 的选择；
- 明确 DEGRADED 是否消耗 attempt、是否触发重试、是否启动提醒/CSAT。

### 3.3 HANDOFF 空 answer 与当前 `AssistantReply` 冲突

契约说 HANDOFF 的 `answer` 可以为空（第 227 行）。但当前：

```python
class AssistantReply(BaseModel):
    answer: str = Field(min_length=1)
```

证据：[schemas.py](../feature_assistant/schemas.py#L40-L45)。

不能直接把 `AgentResult` 映射成 `AssistantReply`。需要新增 `AgentOutcome` / `RunResult`，或放宽 `AssistantReply` 并增加 `reply_type`。否则 HANDOFF 结果会在 schema 校验处被拒。

### 3.4 `citations` 表不足以承载 Evidence

契约选择复用 `citations` 表，并新增 `answer_claims` / `claim_citations`（第 5.1 节）。但当前 `citations` 只有：

`run_id, source_type, source_id, title, doc_version, snippet, url, rank, score, created_at`。

没有 `visibility`、`trust`、`observed_at`、`evidence_kind` 或 `tool_call_id`。

证据：[models.py](../feature_assistant/models/models.py#L351-L370)。

契约把“citations 能否承载这些字段”列为待确认（第 516 行），这很诚实，但也意味着 **P0 #4 还没有真正冻结**。如果不在 P0 决定迁移，P2 实现 claim/evidence 时必然返工。

### 3.5 结构化 claim 输出依赖未确认的模型能力

契约要求模型输出 `AnswerClaim[]` + `evidence_ids`，服务端只渲染引用（第 205–217、338 行）。但当前 `OpenAICompatibleChatModel` 只发：

```python
json={"model": ..., "messages": ..., "temperature": 0.2}
```

没有 `tools`、`response_format` 或 JSON schema。

证据：[model_client.py](../feature_assistant/infrastructure/model_client.py#L109-L118)。

契约说“第一版由服务端按 Workflow 静态映射工具，不依赖模型发起 tool call”（第 162 行），这解决了工具选择；但没有解决 claim 结构化输出。如果模型网关不支持 JSON schema，claim 级 grounding 无法可靠落地。必须二选一：

- 把“模型网关支持结构化输出”列为 P0 硬前提；
- 或定义降级路径：文本 + 引用校验，claim 级 grounding 延后。

### 3.6 当前旧校验确实需要整体替换

契约第 5.2 节明确要替换“回答非空 + 引用子集”校验，并取消 warning 放行。这一点和仓库现状对得上：当前 `_validate` 不要求至少一条引用，`_select_cited` 在无 `[S#]` 时只 warning。

证据：[answer_service.py](../feature_assistant/services/answer_service.py#L47-L58)、[model_client.py](../feature_assistant/infrastructure/model_client.py#L131-L138)。

这是本契约做得最到位的一处，应保留。

## 4. 剩余缺口（按优先级）

### P0：开工前必须冻结

1. **`run_id` / `attempt_no` / `seq` 的作用域**：按 3.1 的 A/B 方案二选一，并同步修改事件表外键、唯一索引、`after_seq` 语义。
2. **结果落库与状态映射**：新增 `reply_type`、`handoff_reason`、`diagnostics` 字段；定义 `AgentOutcome`；明确 ReplyType → RunStatus/TurnStatus；明确 DEGRADED 的重试、提醒、CSAT 语义。
3. **claim 与 evidence 的兼容矩阵**：当前 `Evidence.kind` 包含 `RAG_CHUNK`、`CATALOG_RECORD`、`HTTP_RECORD`、`USER_INPUT`，但没有规定“哪类 claim 只能用哪类 evidence”。如果不限制，RAG chunk 或用户原话都能给“特征存在”做 FACT 证据，claim 级 grounding 会被绕过。建议增加 `claim_kind`（definition/unit/source/lookup/lineage/existence）和 `claim_kind × evidence.kind` 矩阵。
4. **citations/evidence schema 迁移**：决定是扩展 `citations`，还是新增 `agent_evidence`；把 `visibility/trust/observed_at/evidence_kind` 的落库位置定下来。
5. **`query_feature` / `search_knowledge` 的具体 I/O schema**：ToolSpec 目前只有泛型字段；`Coverage.scope` 还是 `object`。没有具体 schema，Fake adapter 和真实工具都无法实现。
6. **Tool 认证与权限上下文**：`auth_mode` 仍是 TBD；缺 `ToolContext`、`required_permissions`、用户 principal 透传、HTTP 状态码→ToolStatus 映射、超大响应处理。
7. **EventSink 的 ack/背压与事件 payload schema**：`emit` 是 fire-and-forget 还是等持久化？断连后 AI-Service 是否继续执行？每个 event_type 的 payload 字段是什么？这些不冻结，事件表只能存一个不透明的 JSON。

### P1：进入联调前必须补齐

8. **Phase 枚举与完整转移表**：契约只写了主流程和终止分支，没有列出每条合法边；`PhaseHandler` / `Transition` 接口也未定义。
9. **answer 与 claim 的对齐规则**：`AgentResult.answer` 是模型单独生成，还是由 `AnswerClaim[]` 渲染？如果是后者，要明确 `answer = render(claims)`；如果是前者，要定义如何把 answer 中的事实段落映射到 claim，否则第 5.2 节第 6 步无法确定性执行。
10. **事件乱序与用户可见投影**：`seq` 按接收顺序分配，`client_seq` 保留生产顺序；但 SSE/用户进度按哪个排序？建议按 `(attempt_no, client_seq)` 投影，或缓冲到连续后再投影。
11. **取消与 attempt 失效通道**：契约承认传输方式 TBD（第 420 行）；需要定义 AI-Service 如何检查 attempt 是否仍有效（回调、共享状态还是取消端点）。
12. **单 worker 吞吐与事件写入成本**：每事件短事务 + 单 worker 串行，可能放大延迟；契约已列 TBD，建议在 P1 就做基准测量。
13. **`gap_candidate` 的持久化与用户确认**：契约说只展示、不建单；但候选草案存在哪里、用户确认后如何找回，没有定义。
14. **单一 KB 的 ingestion/版本/ACL 归属**：契约已把“单一 KB”修正为“逻辑入口 + 多来源分区”，方向正确；但来源登记、增量同步、版本映射、权限过滤 owner 还未定义。
15. **评测门槛**：指标定义已列，数值仍 TBD；上线前必须由业务 owner 填。

## 5. 最终判断

- **可以作为下一轮修订的基线**：不建议再重写一份；在这份契约上补 P0 的 7 项即可。
- **不能称为“已冻结实施基线”**：`run_id`/attempt/seq、结果落库、claim-evidence 矩阵、citations 迁移、Tool 认证这五处是代码级阻塞，不修直接开工一定返工。
- **最应该先做的三件事**：
  1. 定 `execution_id`/`turn_id` 与 `run_id` 的关系，改事件表；
  2. 定 `AgentOutcome` 与 `reply_type`/状态映射，改 `finish`；
  3. 定 `claim_kind × evidence.kind` 矩阵与模型结构化输出前提。

一句话：**这份契约已经把“架构方向”补齐了，但还没有把“代码落点”补齐；它是很好的实施契约草案，不是可以直接开工的冻结版。**

## 6. 评审依据

- 实施契约：`discuss/20261203-agent-runtime-implementation-contract.md` 第 8、34、154–162、189–234、236–308、310–338、369–387、389–432、512–525 行。
- 当前代码：`models/models.py`、`models/enums.py`、`services/run_service.py`、`services/answer_service.py`、`infrastructure/model_client.py`、`schemas.py`、`settings.py`、`worker/run_worker.py`。
- 仓库状态：`main` 最新提交 `69aab62`；工作区干净。
- 外部项目：本轮未重新 clone 或运行；外部结论以现有设计文档为准，不在本评审中新增。
