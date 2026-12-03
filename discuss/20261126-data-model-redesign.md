# 数据与会话模型重新设计（v2 模型）

> 日期：2026-11-26
> 状态：**已落库（精简版 6 张表）**。Alembic 初始迁移 `52d84575eeb7`；
> 精简决定见 [20261126-model-trim-to-six.md](20261126-model-trim-to-six.md)，落地记录见
> [20261126-data-model-v2-implementation.md](20261126-data-model-v2-implementation.md)。
> 范围：完全重做数据模型与会话模型。**不再以 EcommerceAssistant 为参考**；依据厂商调研与以下公开实现：
> OpenAI Assistants、Temporal、Chatwoot、Intercom、Zammad、FastGPT。
> 字段与枚举的最终定义见 [DESIGN.md](../docs/DESIGN.md) 第 6 节；本文件记录设计依据、取舍与迁移方案。

## 1. 设计目标

1. **一条消息一条记录**：群聊碎片、人工插话、机器人回复、卡片都要可追溯，不能只存一个 `question`。
2. **会话内串行、可恢复**：同一会话同一时刻只有一个执行中的轮次；崩溃后能从消息与状态重建。
3. **执行与重试分离**：一次生成 = 一个 run；重试 = 新的 run attempt，历史不覆盖。
4. **工单是独立资源**：可关联会话/轮次/消息，状态机独立演进。
5. **引用可对账**：引用落独立表，关联知识文档版本，不用 JSON 承担统计与权限审计。
6. **保持轻量**：表数量增加，但运行时仍是单库 + 轮询 worker，不引入 MQ/向量库。

## 2. 参考实现与借鉴点

| 参考 | 公开模型 | 借鉴到本项目 |
| --- | --- | --- |
| **OpenAI Assistants** | Thread → Message → Run → RunStep；Run 状态 `queued / in_progress / requires_action / cancelling / cancelled / failed / completed / incomplete / expired`；RunStep 独立状态 | 会话-消息-执行三层；run 状态命名与终态；run_steps 步骤轨迹；同一 thread 不允许并发 run（我们落为唯一索引） |
| **Temporal** | Activity Execution 的 Retry Policy、Start-To-Close / Heartbeat Timeout；超时后按策略重试 | run = attempt；`available_at` 退避、`locked_until` 租约、超时置 `EXPIRED` 并生成下一次 attempt |
| **Chatwoot** | Conversation 状态 `open / pending / resolved / snoozed`；消息挂在会话下 | 会话状态语义（AI 处理中 = 进行中，转人工 = 待人工，解决/关闭分离）；会话与消息分离 |
| **Intercom** | Conversation + Conversation Parts（message / assignment / close 等 part）；state `open / closed / snoozed` | 「会话由多类 part 组成」→ 消息表带 direction/sender/type；关闭与转派是一等事件 |
| **Zammad** | Ticket 与 Article 分离，状态由独立 state 对象管理（可自定义 state_type） | 工单独立于消息；工单状态与工单内容（关联消息）分离 |
| **FastGPT** | Dataset（知识库）→ Collection（文件/文档）→ Data（q/a + indexes），推送后进入训练队列 | 知识源 → 文档版本 → 切片/向量 三段式；文档有处理状态 |

**明确不采用**：Chatwoot 的 inbox/team/label 全套、Zammad 的可配置状态对象、OpenAI 的 tool/requires_action、
Temporal 的持久化定时器与队列。当前业务不需要，保留为后续扩展点。

## 3. 模型总览

```text
conversations 1 ─── N messages ─────────────┐ (answer_message_id)
      │ 1                                   │
      ├────────── N turns 1 ─── N runs 1 ─── N citations
      │ 1
      └────────── N tickets

messages.turn_id ──► turns（同一轮收集的入站消息 + 机器人回答）
turns.superseded_by_turn_id ──► turns（自引用，仅存 id）
```

最终落库为 6 张表。设计初稿中的 `conversation_participants`、`run_steps`、
`knowledge_sources` / `knowledge_documents` 因暂无写入方而延后：参与者从 messages 派生，
步骤轨迹与知识源登记在对应功能落地时通过新迁移新增。

核心变化（相对旧四表）：

| 旧模型 | 新模型 | 原因 |
| --- | --- | --- |
| `turns.question` 单字段 | `messages` 表 + `turns.merged_question` 快照 | 群聊碎片/多参与方/人工插话需要逐条留痕；快照供 LLM 与展示 |
| 无消息投递状态 | `messages.status`（RECEIVED/PENDING/SENT/FAILED） | 「先落库后发送」；回复失败可重试，不丢 |
| `runs.attempt` 原地递增 | `runs` 1:N，每次重试新 run（`attempt_no`） | 历史 attempt 可审计；失败原因不覆盖 |
| `runs.answer` 文本 | `runs.answer_message_id` → `messages` | 回答也是消息，统一展示与引用 |
| `runs.citations` JSON | `citations` 表 | 文档版本对账、引用命中率统计、权限审计 |
| 参与者/步骤/知识源 | 暂不建表 | 无写入方，schema 会随检索/轨迹方案返工；按需迁移 |

## 4. 关键设计决策

### 4.1 为什么恢复 messages 表

旧设计「不建 messages 表」的前提是：一轮只有一条 `question`、单人 web 会话。
新需求打破了这个前提：群聊多个人的碎片消息、人工在群里插话、机器人回答、卡片、
知识库要沉淀历史群会话——必须逐条落库。消息表只存**与机器人相关**的消息（@ 触发、
追问窗口内、机器人回复、人工在 AI 线程内的回复），不存群内全部闲聊；这样既满足追溯，
又不把群聊全量数据灌进库（全量沉淀作为知识库的独立同步任务，不实时入库）。

### 4.2 为什么 turn 要 COLLECTING

静默合并窗口如果只存内存，重启即丢，且无法审计「用户到底问了什么」。
把窗口落成 `turns.status=COLLECTING` + `collect_until`，入站消息挂 `turn_id`；
窗口关闭后同一 turn 转 `QUEUED`。这同时天然支持多渠道（web 可不启用 COLLECTING，直接 QUEUED）。

### 4.3 为什么 runs 是 1:N

调研要求「可恢复轨迹」与「失败率/重试次数」可观测。原地递增 `attempt` 会覆盖历史错误，
无法回答「第 2 次为什么失败」。每次尝试一条 run：失败置 `FAILED`，下一次 `QUEUED`，
租约超时置 `EXPIRED`；turn 汇总最新状态。查询成本可忽略（单轮 attempt 通常 <3）。

### 4.4 会话串行化

- 唯一索引保证：同一 conversation 最多一个 `COLLECTING` turn、最多一个 `RUNNING` turn；
  `QUEUED` 可多个（FIFO 排队）。
- 这对应 OpenAI「同一 thread 不允许并发 run」与 Salesforce「423 busy」的公开语义；
  也解决群聊「生成期间新消息」默认排队的落地方式。
- web 的 latest-wins 仍保留：新提问把旧 `COLLECTING/QUEUED/RUNNING` turn 置 `SUPERSEDED`，
  这是产品语义，不违反串行（同一时刻仍只有一个 RUNNING）。

### 4.5 工单与消息分离

Zammad 的 Ticket/Article 分离证明：工单是流程对象，消息是内容对象。我们让工单引用
conversation/turn/message，不复制内容；工单状态（OPEN/IN_PROGRESS/WAITING_USER/RESOLVED/CLOSED）
独立演进，支持客服侧领取、回复、关闭与知识回流。

### 4.6 引用表

引用必须能回答：这条回答引用了哪份文档的哪个版本、命中片段是什么、是否仍有效。
JSON 无法建索引与关联；拆表后可做版本统计、失效检测、权限过滤与引用命中率。

## 5. 迁移方案

当前项目未上线，`data/` 只有开发验证数据。提供两条路径：

| 路径 | 做法 | 适用 |
| --- | --- | --- |
| A. 基线重建（推荐） | 新增 Alembic revision 直接建新表/改列；开发库 `downgrade base` 后 `upgrade head`，不保留旧数据 | 上线前 |
| B. 保留数据回填 | 新表建好后执行回填脚本：turns.question → 入站 message + merged_question；runs.answer → 出站 message + answer_message_id；runs.citations JSON → citations 行；attempt → attempt_no | 已有真实数据 |

回填顺序：conversations（补 channel/owner）→ turns（补快照）→ messages（入站/回答）→
runs（attempt_no、answer_message_id、状态映射）→ citations → tickets（补 priority/时间）。
旧状态映射：Turn `PENDING` → `QUEUED`；Run `PENDING` → `QUEUED`；`SUCCEEDED/FAILED/CANCELLED` 不变。

## 6. 不变式与索引

| 不变式 | 实现 |
| --- | --- |
| 入站消息幂等 | `UNIQUE(conversation_id, external_message_id)`（external 为空不约束） |
| 提交幂等 | `UNIQUE(conversation_id, client_request_id)`（client_request_id 为空不约束）；飞书复用消息幂等 |
| 同会话最多一个收集中的轮次 | 部分唯一索引 `WHERE status='COLLECTING'` |
| 同会话最多一个执行中的轮次 | 部分唯一索引 `WHERE status='RUNNING'` |
| 同轮次最多一个未完结 run | 部分唯一索引 `WHERE status IN ('QUEUED','RUNNING')` |
| run attempt 唯一 | `UNIQUE(turn_id, attempt_no)` |
| 同会话最多一个未关闭工单 | 部分唯一索引 `WHERE status IN ('OPEN','IN_PROGRESS','WAITING_USER')` |
| 引用顺序 | `UNIQUE(run_id, rank)` |

## 7. 未决问题

1. 群聊是否把「非 @ 的追问窗口消息」全部入库：入库（推荐，便于知识回流）还是只存触发消息。
2. 机器人回复是否支持流式卡片更新：Phase 1 先一次性回复，流式作为增强。
3. 值班同学读取会话的权限：需要时新增参与者表或按 messages 派生 + 角色规则。
4. 知识源/切片表：接入真实检索时按向量库选型迁移新增。

## 8. 参考来源

> 访问日期：2026-11-26。

- OpenAI Assistants deep dive（Run 状态与步骤）
  <https://developers.openai.com/api/docs/assistants/deep-dive/>
- OpenAI Runs API（queued/in_progress/requires_action/cancelling/cancelled/failed/completed/incomplete/expired）
  <https://platform.openai.com/docs/api-reference/runs>
- Temporal Activity Execution（超时与重试）
  <https://docs.temporal.io/activity-execution>
- Temporal Failure detection（Heartbeat Timeout）
  <https://docs.temporal.io/develop/typescript/failure-detection>
- Chatwoot Glossary（open/pending/resolved/snoozed）
  <https://chatwoot.help/hc/user-guide/articles/1677141565-chatwoot-glossary>
- Chatwoot Conversation API（状态枚举）
  <https://developers.chatwoot.com/api-reference/conversations/conversation-details>
- Intercom Conversation model / Conversation Parts
  <https://developers.intercom.com/docs/references/2.1/rest-api/conversations/conversation-model>
- Intercom Manage a conversation（open/closed/snoozed、conversation_parts）
  <https://developers.intercom.com/docs/references/2.9/rest-api/api.intercom.io/conversations/manageconversation>
- Zammad Ticket API（Ticket 与 Article 分离）
  <https://docs.zammad.org/en/latest/api/ticket/>
- Zammad States API（状态类型可配置）
  <https://docs.zammad.org/en/latest/api/ticket/states.html>
- FastGPT Dataset API（dataset / collection / data / indexes）
  <https://doc.fastgpt.cn/zh-CN/openapi/dataset>
