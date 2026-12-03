> **取代关系（2026-12-02 标注）**：本文已被 [20261202-ticket-group-binding-design.md](20261202-ticket-group-binding-design.md) 取代。
> 以下为 2026-11-29 原始设计讨论全文，按 discuss/ append-only 规范恢复存档，不再作为实施依据。

# 多渠道工单与会话模型设计：飞书话题群 + 非粘性网页端

> 日期：2026-11-29
> 性质：设计讨论，尚未改代码或数据库。
> 主参考：Chatwoot `73df3a610359a4c12e754ac254f98d36bafe6d09`。
> 辅助参考：Zammad `eaa41503`、FreeScout `1ffabc9`、ai_rag `e65acc2`、EcommerceAssistant `0540781`。
> 目标：生产飞书话题群保持“一个话题一个工单”，未来网页端可在无粘性客户端状态下继续同一工单。

## 1. 背景与当前问题

当前项目的关系是：

```text
Ticket.conversation_id → 一个 Conversation
Conversation.channel  → feishu_group / web
Conversation.external_ref → chat_id:thread_root_message_id
```

这带来三个限制：

1. 一个 Ticket 只能属于一个 Conversation，无法同时承载飞书话题与网页会话。
2. 飞书使用根消息 `message_id` 作为外部键，没有使用真正的 `thread_id`。
3. Web 端依赖“每个 owner 唯一 ACTIVE Conversation”恢复上下文，用户有多个工单时无法消除歧义。
4. 提醒、CSAT、人工接管状态挂在 Conversation，无法保证“一个工单只提醒一次”。

生产环境已确认是飞书话题形式群，因此目标模型应保持：

```text
1 个 thread_id → 1 个 Feishu Conversation → 1 个 Ticket
```

同时允许同一 Ticket 下新增 Web Conversation。

## 2. 当时下载的参考仓库盘点

本地共发现 18 个 Git 仓库。与客服、会话、RAG 直接相关的主要有：

| 仓库 | 地址 | 本地 commit | 用途 |
| --- | --- | --- | --- |
| Chatwoot | `github.com/chatwoot/chatwoot` | `73df3a6` | 全渠道客服、网页 Widget、Contact/Inbox/Conversation/Message、人工接管 |
| Zammad | `github.com/zammad/zammad` | `eaa4150` | Ticket/Article 工单聚合、多渠道消息、状态与提醒 |
| FreeScout | `github.com/freescout-help-desk/freescout` | `1ffabc9` | Conversation/Thread、Mailbox、CustomerChannel 多渠道身份 |
| ai_rag | `gitee.com/XingMingZ/ai_rag` | `e65acc2` | RAG 编排、引用、流式输出、会话历史 |
| EcommerceAssistant | `gitee.com/XingMingZ/ecommerce-assistant` | `0540781` | 旧电商客服原型、Turn/Message/Handoff 雏形 |
| knowledge_base | `gitee.com/XingMingZ/knowledge_base` | `4432642` | 文档 RAG 应用，非渠道/工单模型参考 |

其余仓库主要是模型训练、强化学习、游戏或课程资料，不作为本设计主参考。

## 3. 主参考选择：Chatwoot

### 3.1 选择理由

Chatwoot 是唯一同时覆盖以下能力的仓库：

- 多渠道 Inbox 与渠道适配；
- Contact 与渠道身份分离；
- Web Widget 无 thread_id 身份恢复；
- Conversation/Message 生命周期；
- 人工分配、AI/人工互斥、handoff；
- CSAT、自动解决、审计与执行轨迹。

### 3.2 核心模型证据

Chatwoot 的关系是：

```text
Account 1:N Contact
Contact N:M Inbox through ContactInbox
Inbox N:1 Channel
Contact 1:N Conversation
ContactInbox 1:N Conversation
Conversation 1:N Message
Inbox 1:N Message
```

关键源码：

- `app/models/contact.rb:50-63`：Contact 属于 Account，并有多个渠道身份与会话。
- `app/models/contact_inbox.rb:5-34`：ContactInbox 保存 `source_id`，`(inbox_id, source_id)` 唯一。
- `app/models/conversation.rb:119-134`：Conversation 同时属于 Contact、ContactInbox、Inbox。
- `app/models/message.rb:137-143`：Message 属于 Inbox、Conversation 和多态 Sender。
- `app/models/inbox.rb:59-79`：Inbox 绑定一个渠道实例，管理成员、会话与 CSAT 配置。

### 3.3 Web Widget 的非粘性恢复机制

Chatwoot 不依赖 thread_id 恢复网页会话：

1. Web Widget 首次加载时创建或查找 ContactInbox；未提供 `source_id` 时生成 UUID，见 `app/builders/contact_inbox_builder.rb:14-25`。
2. 签发包含 `source_id + inbox_id` 的 JWT，默认 180 天，见 `app/services/widget/token_service.rb:1-25`。
3. SDK 将令牌写入 `cw_conversation` Cookie，见 `app/javascript/sdk/IFrameHelper.js:39-42`。
4. 请求通过 `X-Auth-Token` 解码，按 `(inbox, source_id)` 恢复 ContactInbox，见 `app/controllers/concerns/website_token_helper.rb:2-18`。
5. 当前会话取该 ContactInbox 的 `conversations.last`，没有则发送消息时创建，见 `app/controllers/api/v1/widget/base_controller.rb:10-24`。
6. 登录态可通过 HMAC 校验 identifier 并绑定/合并 Contact，见 `app/controllers/api/v1/widget/contacts_controller.rb:61-78`。

本项目不照搬“当前会话等于最后一条”，但吸收其**稳定渠道身份 + 签名令牌 + 服务端恢复**的思路。

### 3.4 人工接管与 AI handoff

- Conversation 同时支持人工 assignee 与 AI assignee，见 `app/models/conversation.rb:119-129`。
- 分配给人工时清除 AI assignee；分配给 AI 时清除人工并置 pending，见 `app/services/conversations/assignment_service.rb:16-45`。
- Captain handoff 使用行锁、检查是否有更新用户消息、写私有备注、清 AI assignee、置 open 并派发事件，见 `enterprise/lib/captain/tools/handoff_tool.rb:35-66`。
- 每次 Agent 执行保存模型、引用、工具、结果等审计信息，见 `enterprise/app/models/captain/agent_session.rb:3-48`。

## 4. 其他仓库的补充价值

### 4.1 Zammad：Ticket 聚合与 Article 模型

- Ticket 拥有多个 Article，见 `app/models/ticket.rb:116`。
- Article 独立记录 Type、Sender、OriginBy，见 `app/models/ticket/article.rb:36-40`。
- 状态、负责人、客户、提醒都在 Ticket 层，见 `app/models/ticket.rb:113-127`。
- Web 表单每次直接新建 Ticket，再创建 web Article，见 `app/controllers/form_controller.rb:206-228`。
- Telegram 按 Customer + Channel + 未关闭 Ticket 查找会话，见 `lib/telegram_helper.rb:341-356`。

借鉴 Ticket/Article 分离和工单级状态；不照搬“网页表单每次新建”，也不把 Customer + Channel 作为飞书唯一键，必须再加 thread_id。

### 4.2 FreeScout：消息三轴与多渠道身份

- Conversation 属于 Mailbox 和 Customer，并记录来源，见 `database/migrations/2018_07_11_010333_create_conversations_table.php:47-65`。
- Thread 用 `source_via` 区分客户/客服，用 `source_type` 区分 email/web/api，用 `type` 区分消息、备注、状态事件，见 `app/Thread.php:20-63`。
- `customer_channel(channel, channel_id)` 保存外部渠道身份且唯一，见 `database/migrations/2023_08_19_010101_create_customer_channel_table.php:19-24`。

借鉴消息来源三轴；不照搬 Mailbox/IMAP/SMTP 体系。

### 4.3 ai_rag：只作为 RAG 层参考

- 会话历史支持最近窗口、回放和删除，见 `src/ai_rag/adapters/mongo_session_repo.py:40-64`。
- 引用自动生成 `[n]`，并保留标题路径、分段和 URL，见 `src/ai_rag/domain/citations.py:11-35`。
- SSE 事件顺序为 `resolution → retrieval → citations → token → answer → done`，见 `src/ai_rag/api/controllers/query_controller.py:59-90`。

ai_rag 缺少渠道、工单、发送者、幂等和权限归属，不能作为主会话模型。

### 4.4 EcommerceAssistant：只作为旧工程对照

- 具备单用户单活跃 Conversation、Message 幂等、COLLECTING/RUNNING 单轮次约束，见 `customer-service/shizhuang/app/models/models.py:16-58`。
- 缺少 channel/inbox/thread、发送者、团队与完整工单状态机。
- 启动使用 `drop_all/create_all`，不能作为生产范式。

本项目已在数据模型重设计中明确不再以 EcommerceAssistant 为主参考。

## 5. 最终设计原则

1. **Ticket 是业务工单聚合**：状态、负责人、提醒、CSAT、优先级属于 Ticket。
2. **Conversation 是渠道会话**：一个 Conversation 只属于一个渠道，但必须归属一个 Ticket。
3. **Message 是渠道消息**：记录来源渠道、内外向、发送者、消息类型和外部 ID。
4. **Turn/Run 保持执行模型**：Turn 属于 Conversation，Run 是 Turn 的 attempt。
5. **身份与会话分离**：内部用户可有多个渠道身份；渠道身份可有多个历史会话。
6. **网页客户端无粘性**：上下文由签名令牌、URL 或登录身份维持，不依赖浏览器本地状态。
7. **默认渠道上下文隔离**：飞书与网页可以并行，但 AI 历史不自动混合。
8. **人工接管是 Ticket 级状态**：Ticket 等待人工时，其下所有 Conversation 暂停 AI。

## 6. 目标数据模型

```text
Ticket 1 ─── N Conversation
Conversation 1 ─── N Message
Conversation 1 ─── N Turn 1 ─── N Run
Ticket 1 ─── N TicketEvent（状态/分配/提醒审计）
User 1 ─── N UserIdentity（feishu open_id / web subject / visitor id）
```

### 6.1 Ticket

保留现有业务字段，新增/迁入：

```text
status
owner_user_id
assignee_ref
priority
reminder_count
last_reminded_at
next_reminder_at
csat_requested_at
csat_score
csat_comment
csat_submitted_at
resolved_at
resolved_by
resolution
```

Ticket 状态是唯一业务状态来源。

### 6.2 Conversation

继续作为渠道会话，但改为归属 Ticket：

```text
id
ticket_id
channel
owner_user_id
external_id          # Feishu: thread_id；Web: visitor/session id
chat_id              # 飞书群
root_message_id      # 仅用于飞书 reply
visitor_token_hash   # 网页非粘性恢复令牌哈希，可空
status               # 目标态仅表示渠道会话 ACTIVE/ARCHIVED
created_at
last_active_at
```

约束：

- `(channel, external_id)` 唯一；
- 每个 Ticket 最多一个 Feishu Conversation；
- 每个 Ticket 每个 Web 用户最多一个活跃 Web Conversation；
- 不再用 `parent_id` 推断线程根。

### 6.3 Message

在现有字段上增加：

```text
source_channel
channel_conversation_id
message_type       # TEXT / CARD / NOTE / STATUS_EVENT
sender_type        # USER / BOT / HUMAN / SYSTEM
external_message_id
client_request_id
delivery_status
```

幂等规则：

- 飞书：`(conversation_id, external_message_id)` 唯一；
- 网页：`(conversation_id, client_request_id)` 唯一；
- 工单时间线按 Ticket 聚合所有 Conversation 的 Message。

### 6.4 Turn / Run

保持现有结构：

```text
Turn.conversation_id
Run.turn_id
Run.attempt_no
```

Turn 的上下文边界仍是 Conversation。默认不跨渠道共享 AI 历史。

## 7. 飞书话题流程

```text
收到飞书事件
→ 读取 thread_id / chat_id / root_message_id
→ 按 (channel=feishu_group, external_id=thread_id) 查 Conversation
→ 找到则取 conversation.ticket_id
→ 找不到则创建 Ticket + Feishu Conversation
→ 写入 Message / Turn
```

规则：

- 新话题创建新 Ticket；
- 同话题追问复用同一 Feishu Conversation；
- `root_message_id` 只用于回复投递；
- 飞书 Turn 保持 30 秒 COLLECTING 合并与 FIFO。

## 8. 网页非粘性流程

### 8.1 推荐入口

飞书卡片或网页链接携带签名 `ticket_token`：

```text
/support/tickets/{ticket_token}
```

令牌内容建议包含：

```text
ticket_id
user_id 或 visitor_id
exp
nonce
```

服务端保存令牌哈希或使用签名校验，不暴露内部自增 ID。

### 8.2 网页请求

```http
GET /api/v1/public/tickets/{ticket_token}
POST /api/v1/public/tickets/{ticket_token}/messages
GET /api/v1/public/tickets/{ticket_token}/turns/{turn_id}
```

服务端流程：

1. 校验 ticket_token 签名、有效期和权限；
2. 找到 Ticket；
3. 查找该 Ticket 下当前用户的 Web Conversation；
4. 没有则创建；
5. 使用 `Idempotency-Key` 创建 Turn/Run；
6. 返回 turn_id，网页轮询或 SSE 获取结果。

### 8.3 无令牌降级

- 已登录：`GET /api/v1/chat/active` 返回活跃工单；
- 多个活跃工单：必须让用户选择；
- 无活跃工单：明确新建；
- 禁止仅凭邮箱、昵称或 IP 自动合并工单。

## 9. 并行与上下文语义

| 范围 | 规则 |
| --- | --- |
| Feishu Conversation | COLLECTING 30 秒合并，FIFO |
| Web Conversation | 立即 QUEUED，latest-wins |
| 同一 Ticket 的飞书与网页 | 可并行生成，互不 supersede |
| 人工接管 | Ticket 级暂停所有渠道 AI |
| AI 历史 | 默认按 Conversation 隔离 |
| 工单时间线 | 聚合所有渠道 Message |

若未来需要跨渠道共享 AI 上下文，再增加 `context_scope_id`，按 Ticket 加载历史；第一版不实现。

## 10. 人工接管、提醒与 CSAT

### 人工接管

- Ticket 状态变为 `WAITING_AGENT`；
- 记录 source conversation、reason、last turn 摘要；
- 所有渠道暂停新 AI Turn；
- 客服回复选择目标渠道 Conversation；
- 可选择镜像到另一渠道，但默认不自动镜像。

### 提醒

- 提醒状态迁到 Ticket；
- 默认回答后 3 小时，最低 2 小时；
- 同一 Ticket 的 T1/T2/T3 只执行一轮；
- 新问题不重置 Ticket 提醒状态；
- 人工处理中暂停提醒。

### CSAT

- 迁到 Ticket；
- Ticket 确认解决后发起；
- 同一解决周期只发一次；
- 网页与飞书共用同一份评分。

## 11. API 草案

```http
POST /api/v1/widget/session
GET  /api/v1/widget/tickets/{ticket_token}
POST /api/v1/widget/tickets/{ticket_token}/messages
GET  /api/v1/widget/tickets/{ticket_token}/turns/{turn_id}
GET  /api/v1/tickets/{ticket_id}/timeline?after={cursor}
POST /api/v1/tickets/{ticket_id}/handoff
POST /api/v1/tickets/{ticket_id}/resolve
POST /api/v1/tickets/{ticket_id}/csat
```

旧 `/api/v1/chat/*` 接口在迁移期保留，内部转换为 Ticket + Conversation 模型。

## 12. 迁移与实施阶段

### Phase 1：Ticket 聚合

- `conversations` 增加 `ticket_id`；
- 从现有 `tickets.conversation_id` 回填；
- 一个 Ticket 可关联多个 Conversation；
- 保留旧字段过渡。

### Phase 2：飞书 thread_id

- Conversation 增加 `thread_id/chat_id/root_message_id`；
- 新事件使用 thread_id；
- 旧数据保留 root_message_id 作为 legacy external_ref；
- 删除 parent_id 兜底。

### Phase 3：消息与身份

- Message 增加来源渠道、消息类型、channel_conversation_id；
- 新增 UserIdentity；
- 工单时间线聚合多渠道消息。

### Phase 4：Ticket 级状态

- 提醒、CSAT、人工接管状态迁到 Ticket；
- Conversation 状态收敛为渠道会话生命周期；
- 更新 ReminderService、CSAT、HandoffService。

### Phase 5：网页非粘性入口

- 签名 ticket_token；
- Widget session/active/timeline API；
- SSO 接入；
- 网页轮询或 SSE。

### Phase 6：可选共享上下文

- 仅在明确需求后增加 `context_scope_id`；
- 默认仍保持渠道隔离。

## 13. 明确不采用

1. 不把 Chatwoot 的单一 Inbox Conversation 直接当工单。
2. 不照搬“当前会话 = 最后一条 Conversation”。
3. 不引入完整 Inbox/Team/Label/自动分配/SLA 体系。
4. 不照搬 Zammad 的可配置状态机、触发器、宏和工时体系。
5. 不照搬 FreeScout 的 Mailbox/IMAP/SMTP 模型。
6. 不让网页与飞书默认共享 AI 上下文。
7. 不用邮箱、昵称或 IP 自动合并用户/工单。
8. 不在第一版引入消息队列、分布式调度或多智能体。

## 14. 待确认问题

1. 一个 Ticket 是否严格只允许一个飞书话题？当前建议是。
2. 网页与飞书是否需要共享 AI 上下文？当前建议不共享。
3. 客服回复是否需要默认镜像到另一渠道？当前建议手动选择。
4. ticket_token 的有效期与重新签发流程。
5. 网页用户是否允许同时存在多个活跃工单。
6. 工单关闭后，同一飞书话题是否允许重开同一 Ticket，还是必须新建话题。

## 15. 核验状态

- 已阅读 Chatwoot、Zammad、FreeScout、ai_rag、EcommerceAssistant 的真实源码。
- 已核对 Chatwoot Web Widget 的非粘性身份恢复与 AI/人工 handoff。
- 已核对 Zammad Ticket/Article 与 FreeScout Thread 来源模型。
- 本文件只做设计，不改代码、数据库或发布包。
- 下一步需先确认第 14 节问题，再进入迁移方案与接口详细设计。