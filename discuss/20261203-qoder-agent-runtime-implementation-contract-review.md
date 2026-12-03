# Qoder 评审：Agent Runtime 实施契约（2026-12-03）

> 评审人：Qoder
> 评审对象：[20261203-agent-runtime-implementation-contract.md](20261203-agent-runtime-implementation-contract.md)
> 性质：设计评审反馈；未修改业务代码、数据库或迁移。
> 结论：有条件通过。契约主体方向正确，但进入 P1 编码前需闭合 7 个 P0 契约缺口。

## 1. 总体判断

实施契约已经把此前的架构冲突收敛为可实施规格，尤其以下部分判断正确：

1. Session Service 独占 Run Attempt 与事件持久化，AI-Service 只持有单次执行的进程内状态。
2. 事件引入 `event_id`、`attempt_no`、`client_seq` 与服务端 `seq`，具备幂等和乱序诊断基础。
3. MVP 禁用 `business_query`、虚拟 `query_feature` 和 `FEATURE_GAP/FEATURE_CHANGE`，避免把文档检索无命中误判为特征不存在。
4. `clarification` 不再作为 TaskIntent，避免与 `needs_clarification` 重复表达。
5. Claim/Evidence 落库与旧引用校验替换方向正确，符合特征口径场景对可追溯性的要求。

但当前版本仍属于“实施契约雏形”，不是可直接编码的冻结接口。以下 P0 会导致状态机、事件协议或事务边界无法实现。

## 2. P0：进入 P1 前必须闭合

### P0-1 `AgentRequest` 未定义

契约 §11 要求 P0 冻结 `AgentRequest`，但正文没有字段定义。没有请求契约，AI-Service 无法校验 attempt，事件也无法稳定关联一次执行。

必须至少包含：

- `request_id`、`trace_id`；
- `run_id`、`attempt_no`、`turn_id`、`conversation_id`；
- `question`、`history`、`inputs`；
- 已验证的 `principal/scope`；
- `locale`、执行 deadline 或取消关联。

### P0-2 同一 attempt 的 HTTP 重试与 `client_seq` 冲突

契约规定 `(run_id, attempt_no, client_seq)` 唯一，且新 attempt 的 `client_seq` 从 1 开始。但 AI-Service 无状态；若 Session 对同一 attempt 重发 HTTP 请求，AI-Service 会重新执行并生成新 `event_id`，`client_seq` 仍从 1 开始，从而触发唯一冲突。

必须二选一：

1. **MVP 推荐**：一个 attempt 只允许一次 HTTP 执行；连接断开即标记 attempt failed，由现有 Run Attempt 机制创建新 attempt。
2. 增加 `execution_id`，并为 AI-Service 建立最小幂等记录。

未明确前，事件幂等协议无法落地。

### P0-3 `ReplyType` 缺少 Run/Turn 状态与存储映射

契约要求扩展 `finish` 的成功/失败二分法，但未定义：

- `ANSWER/CLARIFY/HANDOFF/DEGRADED/DECLINE` 对应的 Run/Turn 状态；
- `reply_type` 保存在 `runs`、`messages` 还是新表；
- `DEGRADED` 是否触发 attempt retry 和自动转人工。

当前 `RunService.finish` 仍是 `reply/error` 二分，错误会重试并最终自动转人工。若直接把 `DEGRADED` 映射为 error，会产生非预期重试；若映射为 success，又会丢失结果分类。

必须冻结状态映射和 migration，并保证 `DEGRADED` 是可识别的终态业务结果，而不是瞬时错误。

### P0-4 `RUN_COMPLETED` 与 finish 事务顺序矛盾

契约明确进度事件与 finish 不是一个全局原子事务，但事件枚举又包含 `RUN_COMPLETED`。若 AI-Service 先发送 `RUN_COMPLETED`，随后 Session finish 回滚，会出现“事件显示完成、数据库未完成”。

建议：

- AI-Service 只发送 `EXECUTION_FINISHED`，表示本次执行产出结果；
- `RUN_COMPLETED/RUN_FAILED/RUN_CANCELLED` 必须由 Session Service 在 finish 事务提交后生成。

### P0-5 HANDOFF 副作用可能进入 finish 事务

契约 §7 写 HANDOFF 可调用 Session Service 的既有工单流程，同时要求 finish 事务原子完成结果落库。这与项目“外部调用不占数据库事务”的硬规则冲突。

必须明确：

1. finish 事务只写 Run、Message、Claim、Citation 和结果状态；
2. 事务提交后再执行 handoff；
3. handoff 按 `run_id` 幂等；
4. handoff 失败不得回滚已提交的 Run 结果。

### P0-6 `ToolSpec` 缺少权限元数据

ToolSpec 当前字段没有 `required_permissions`、资源级 policy 或 `risk_level`，但契约又要求执行器做工具级授权。缺少静态权限声明会导致授权逻辑只能硬编码，无法审计。

应补充：

- `required_permissions`；
- 资源级 policy 标识；
- `risk_level`（即使 MVP 全部只读）。

### P0-7 `answer` 与 `claims` 的生成关系未冻结

契约要求 answer 的事实段落可映射到 claims，但没有定义映射机制。模型仍可能同时自由生成 `answer` 和 `claims`，导致回答中的断言没有被 claim 覆盖。

必须选择一种：

- **推荐**：模型只输出 claims，answer 由服务端按 claim 和固定模板确定性渲染；
- 或 answer 的每个事实段落携带 `claim_ids`，由 verifier 检查覆盖。

未冻结前，Claim Verifier 无法自动判断回答是否完整受证据约束。

## 3. P1：重要但不阻塞 P0 冻结

| 问题 | 说明 | 建议 |
| --- | --- | --- |
| FeatureRoute 兼容矩阵含混 | `feature_consultation + potential_gap` 的合法条件实际上属于 `feature_requirement` | 禁止该组合；用户明确要求新增/变更时归 `feature_requirement` |
| 跨服务追踪字段缺失 | `AgentResult/RunEvent` 没有 `request_id/trace_id` | 补充追踪字段，便于串联 Session、AI-Service 与工具调用 |
| `seq` 分配算法未定义 | 只说明由 Session 分配 | 明确 per-run 行锁或原子计数器，保证并发下严格递增 |
| `EventSink.emit` 失败语义缺失 | 未说明写入失败是否终止执行 | 明确 fail-closed 或仅丢诊断事件，并说明背压策略 |
| Claim 表约束不完整 | `answer_claims/claim_citations` 未给 PK、唯一键、FK、索引 | 补完整数据库约束 |
| ToolResult 缺 usage/cost | 只有耗时，没有 token/成本 | 若预算按工具成本计费则补充 |
| HANDOFF/DEGRADED 消息模板缺失 | 未说明是否创建 assistant message 及投递状态 | 固定用户可见模板和消息落库规则 |

## 4. 代码事实核对

本评审核对以下当前代码事实：

1. `Citation` 已有 `source_type/source_id/doc_version/snippet/url/rank/score`，但没有 `visibility/trust/observed_at`。契约 §5.1 的扩展迁移是必要的。
2. `Message` 当前没有 `reply_type`。契约 §7 的结果分类需要新增字段或明确存放在 Run 侧。
3. `RunService.finish` 当前是 `reply/error` 二分；error 会按 attempt 重试，耗尽后自动转人工。
4. 当前模型客户端只发送 `model/messages/temperature`，没有 function calling 或 JSON schema。契约关于“模型结构化能力未确认”的判断准确。
5. 当前 worker 单进程串行执行。长 Agent 会延迟提醒、投递和后续 Run，契约 §8.4 的风险判断成立。

## 5. 验收建议

建议将本契约状态改为“评审中，P0 待补”。进入 P1 前需满足：

1. 补齐 `AgentRequest/AgentResult/RunEvent/ToolSpec/ToolResult` 完整 schema。
2. 明确一 attempt 一次 HTTP 执行，或增加 `execution_id` 幂等方案。
3. 冻结 `ReplyType → Run/Turn status + 存储字段 + retry 策略`。
4. 终端事件由 Session 在 finish 提交后生成。
5. HANDOFF 等副作用移到 finish 事务之后。
6. ToolSpec 增加权限与风险元数据。
7. 冻结 answer/claim 渲染或段落映射关系。

上述 7 项闭合后，本实施契约可通过 P0 冻结并进入 P1 Runtime 实现。
