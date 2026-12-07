# 多渠道工单群设计：平台机器人建群 + 绑定回调（已拍板）

> 日期：2026-12-02
> 性质：设计已拍板，待实施；本文是实施依据，不代表当前代码状态。
> 取代关系：本文取代 [20261129-multichannel-ticket-conversation-design.md](20261129-multichannel-ticket-conversation-design.md)（该文档已恢复原文并标注归档）。
> 范围：飞书值班群拉起工单群、网页 AI 会话转人工拉起工单群、回调绑定、工单群触发规则与数据模型。
> 2026-12-02 终审：关单仅空闲单卡；网页聊天窗与转人工整体 P2；删除首条消息兜底绑定；AI 助手只出现在工单群；迁移仅 DDL。
> 2026-12-05 增量：发起人身份以 `union_id` 为准；回调增加 requester 姓名、值班 union 名单与精确建群时间；值班同学仍需 @；消息、卡片与查询链路同步适配。冲突处见 [20261205-ticket-requester-union-identity.md](20261205-ticket-requester-union-identity.md)，本文保留原设计历史。

## 1. 结论摘要

1. **飞书路径不由本服务建群**：值班群的「特征平台机器人」只认 @，由它创建工单群（提问者、值班同学、特征 AI 助手），然后回调本服务，传入 `chat_id` 和 @ 它的提问者 `open_id`。
2. **本服务收到回调即绑定**：绑定工单群、Conversation、owner；群管理由建群方负责，本服务不参与群管理。
3. **网页路径（P2，本阶段不实施）**：调用飞书建群接口创建工单群，建完后走同一段绑定逻辑；具体同步/异步与轮询接口 P2 再定。
4. **工单群 = 工单 = 一个会话，1:1**。一个群只对应一个需求，不处理群内多话题。
5. **先落「待绑定」工单**：回调、群事件、首条消息任一条先到都按 `chat_id` 收敛到同一工单，不允许各建一个；首条消息只登记待绑定，不推断 owner。
6. **回调鉴权走服务间签名**：签名 + 时间戳 + nonce，不使用用户身份头；`chat_id` 唯一做幂等，重复调用只更新。
7. **没有工单绑定的群一律不建会话**：删除“任意顶层消息懒创建会话”和 `/收集` 在群聊新建会话的能力。
8. **工单群读全群消息**：提问者（绑定的 owner）所有消息都接收、不需要 @；其他成员必须 @ 才响应。
9. **飞书建群用 `uuid` 去重**：防止同一人在值班群连续 @ 建出多个群；网页建群同样使用确定性 `uuid`（P2）。
10. **关单入口（2026-12-02 终审）**：只保留空闲「是否解决」卡片。群内空闲满 N 小时（默认 3 小时、下限 2 小时）发一次卡片，点击「已解决」即关单；不保留 owner 文字命令关单。CSAT 本阶段关闭；不做 T2/T3 两段式与假定解决。
11. **不做兜底绑定（2026-12-02 拍板）**：特征 AI 助手只会被拉入工单群（由建群方保证），不会出现在非工单群；owner 只来自回调或网页登录身份，不从群消息推断。

## 2. 两条业务路径

### 2.1 飞书路径

```text
用户在值班群 @ 特征平台机器人
→ 特征平台机器人创建工单群
   ├─ 群名：创建时定稿
   ├─ 成员：提问者 + 值班同学 + 特征 AI 助手
   └─ 群管理：特征平台机器人（建群方）
→ 特征平台机器人回调本服务：
   POST /api/v1/internal/feishu/ticket-groups/bind
   { chat_id, initiator_open_id, group_name, create_uuid, event_id }
→ 本服务按 chat_id 绑定 Ticket + Conversation + owner
→ 工单群内 AI 先答，值班同学人工兜底
```

约束：

- 值班群与本服务没有直接关系；本服务不接收值班群消息，也不在值班群建会话。
- 建群、拉人、群管理由特征平台机器人负责；本服务只接收回调和工单群消息。
- 本服务是工单群里的「特征 AI 助手」后端，不参与群管理。
- **特征 AI 助手只会被拉入工单群**；这是建群方保证的部署前提，本服务不做非工单群识别与兜底。
- 一个工单群只服务一个需求；群内出现多个话题时不拆分，由值班同学人工处理或另起新需求。

### 2.2 网页路径（P2，本阶段不实施）

```text
用户登录内部网页（必须已登录，且持有飞书 open_id）
→ AI 阶段：只创建 web 会话，不创建工单
→ 用户点“转人工”
→ 本服务调用飞书建群接口创建工单群（提问者、值班同学、特征 AI 助手）
→ 建群返回 chat_id 后，走与飞书路径相同的绑定逻辑
→ AI 总结网页对话，作为开场消息先发进群
→ 网页会话终止，显示“已转入工单群 XXX”，并提供可点击群链接
→ 用户后续在工单群内继续沟通，网页不做消息回流
```

约束：

- 不允许匿名；未登录或没有飞书 `open_id` 时要求登录，不进入 AI 会话。
- 网页 AI 阶段没有工单；`/api/v1/tickets` 不再是网页建单入口。
- 转人工成功后，网页会话不再接收新消息，也不把群消息桥接回网页。
- 每次转人工都新开群；不复用旧工单群，不因同一用户已有工单而拒绝。
- 网页路径创建的群，本服务是建群方；群管理不在本设计范围内，业务只依赖收发消息。
- 群链接必须可点击，按 `openChatId` 拼 applink：`https://applink.feishu.cn/client/chat/open?openChatId={chat_id}`；不能只显示群名。
- 本阶段只记录方向，不实现网页转人工；同步/异步建群、状态机与轮询接口 P2 再定。

### 2.3 同构关系

```text
飞书值班群 @平台机器人
      │
      └─ 平台机器人建群 ──回调──┐
                                ├─ bind_ticket_group(chat_id, owner_open_id)
网页 AI 会话 → 点转人工 ────────┘   → Ticket(bind_status=BOUND)
      │                             → Conversation(feishu_group, external_ref=chat_id, owner=owner_open_id)
      └─ 本服务建群 ────────────────┘
```

## 3. 绑定模型

### 3.1 两种状态

`Ticket.bind_status`：

| 状态 | 含义 | 是否建 Conversation |
| --- | --- | --- |
| `PENDING` | 已知 `chat_id`，但 owner 未确定/回调未到 | 否 |
| `BOUND` | owner 已确定，工单群已绑定 | 是 |

`PENDING` 工单只有 `chat_id`、`group_name`、`bind_source` 等基础信息；`owner_user_id`、`conversation_id` 为空。`Ticket.summary` 保持 `NOT NULL`，`PENDING` 时写占位值（群名或「待绑定工单」），绑定后按真实摘要覆盖（有真实摘要时）。

**PENDING 期间指什么**：从「本服务第一次知道这个群」（bot 被拉入的群事件、或首条消息到达）到「回调带着 owner 到达」之间的窗口。正常情况下平台机器人建群后立即回调，窗口为秒级。窗口内收到的群消息不落库、不进入 AI、不回复，仅记录日志；回调到达绑定后，从后续消息开始处理。窗口实测时长列入联调（§14）；若回调延迟显著，再评估「绑定后回拉群最近消息」，第一版不做。

### 3.2 三个绑定信号

任一信号先到，都先按 `chat_id` 落/找同一张 Ticket：

| 信号 | 触发 | 处理 |
| --- | --- | --- |
| 回调 | 特征平台机器人建群后调用本服务 | 有 owner，直接绑定；无 Ticket 则先建后绑 |
| 群事件 | 特征 AI 助手被拉入工单群（`im.chat.member.bot.added_v1`） | 建 `PENDING` 工单，不建 Conversation |
| 首条消息 | 工单群出现消息且无 Ticket | 只建 `PENDING` 工单登记；**不推断 owner、不绑定** |

收敛规则：

- 所有入口都调用同一个 `ensure_pending_ticket(chat_id)`；绑定只由 `bind_ticket_group(chat_id, owner_open_id)` 完成。
- `UNIQUE(tickets.chat_id)` 保证并发/重复信号只产生一张工单。
- 任一信号先到都只会有一条 Ticket；后续信号只更新/绑定，不新建。
- `PENDING` 阶段不建 Conversation、不落消息；绑定完成后从后续消息开始处理。
- 回调缺失时工单保持 `PENDING`，等待回调重试；不做 owner 兜底推断。

### 3.3 绑定步骤

`bind_ticket_group(chat_id, owner_open_id, source)`：

1. 按 `chat_id` 查 Ticket；不存在则创建 `PENDING`。
2. 若 Ticket 已 `BOUND`：
   - owner 相同：返回现有工单；
   - owner 不同：保留原 owner，记录冲突告警，返回现有工单，不覆盖。
3. 创建 Conversation：`channel=feishu_group`、`external_ref=chat_id`、`owner_user_id=owner_open_id`、`status=ACTIVE`。
4. 写 Ticket：`owner_user_id=owner_open_id`、`conversation_id=conversation.id`、`bind_status=BOUND`、`bind_source=source`、`bound_at=now`；有真实摘要时覆盖 `summary`，否则保留占位值。
5. 唯一冲突按 `chat_id` 回退查询，返回已存在工单。

`ensure_pending_ticket(chat_id, source)`：

1. 按 `chat_id` 查 Ticket；已存在直接返回。
2. 不存在则创建 `PENDING`：`status=OPEN`、`bind_status=PENDING`、`bind_source=source`、`group_name` 可空、`summary=group_name or "待绑定工单"`（满足 `NOT NULL`）。
3. 不创建 Conversation、不写 Message。

### 3.4 无绑定不建会话

硬规则：

- 没有 Ticket 的群：收到消息只允许 `ensure_pending_ticket`，不创建 Conversation。
- `PENDING` 工单：不创建 Conversation，不进入 AI，不落消息。
- 只有 `BOUND` 工单群才有 Conversation 和 AI 处理。
- 删除“任意顶层消息懒创建会话”和 `/收集` 在群聊新建会话的能力。

### 3.5 Owner 口径

| 路径 | owner 来源 |
| --- | --- |
| 飞书路径 | 回调传入的 `initiator_open_id`（@ 平台机器人的提问者） |
| 网页路径 | 当前登录用户的 `feishu_open_id` |

规则：

- owner 在绑定时写入 `Conversation.owner_user_id` 和 `Ticket.owner_user_id`，之后不可变。
- **不从群消息推断 owner**：无回调兜底、无首条 @ 兜底；回调未达则保持 `PENDING`。
- 绑定后群内 owner 变化不自动覆盖，仍以落库 owner 为准。

### 3.6 `uuid` 去重

- **飞书路径**：由特征平台机器人建群时使用 `uuid`；同一 `uuid` 10 小时内只成功创建一个群。
  - 建议 `uuid = hash(duty_chat_id + sender_open_id + floor(now / 60s))`；
  - 60 秒内同一人连续 @ 只建一个群；超过窗口后允许新需求建新群；
  - 固定窗口存在边界（如 59s/61s 两次 @ 落入不同窗口），是否改滑动窗口由平台机器人侧联调确认；
  - 本服务不控制平台机器人建群，但回调契约要求其提供 `create_uuid` 用于追踪。
- **网页路径**：本服务建群使用 `uuid = "web_handoff:" + conversation_id`；同一网页会话重复点击只建一个群。

## 4. 工单群触发与关单规则

### 4.1 触发

- 工单群必须已 `BOUND`；`PENDING` 群不进入 AI。
- 读全群所有消息：`im:message.group_msg` 已具备并实测可用。
- 提问者（`Conversation.owner_user_id`）的所有消息都接收，不需要 @。
- 其他成员只有 @特征 AI 助手 才响应。
- 机器人自身消息不进入 AI。
- 不再使用 `thread_start` 判断；整个工单群就是一个会话。
- 值班群与本服务无关：不接收值班群消息、不在值班群建会话、不在值班群做触发判定。
- `/收集` 只允许恢复已有会话；群聊中不允许创建新会话。

### 4.2 关单入口（2026-12-02 终审）

1. **空闲单卡**：最后一条群消息之后空闲满 N 小时（默认 180 分钟、硬下限 120 分钟，复用 `CONVERSATION_REMINDER_MINUTES`）：
   - 每个工单只发一次「是否解决」卡片；
   - 点击「已解决」才关单：Ticket 置 `RESOLVED`（`resolved_by=card`），Conversation 置 `CLOSED`；
   - 取消未执行轮次；群不解散（本服务不参与群管理）；
   - 新消息重置空闲计时，但不重发卡片；
   - 无点击不自动关单；后续是否补二次提醒待确认（§14）。
2. **群生命周期**：群解散、AI 助手被移出群，关工单与会话。
3. CSAT 开关关闭：关单不发起评分卡。
4. 复用 `conversations` 现有 `reminder_count/last_reminded_at/next_reminder_at` 字段承载空闲单卡状态，不迁移到 Ticket（工单群 1:1，语义等价）。
5. **不保留文字命令关单**：删除 owner 发送文字命令的解析路径及对应测试；关单只由卡片点击触发。

## 5. 网页转人工（P2，不在本阶段范围）

- 方向：网页 AI 阶段只建 web 会话；用户点「转人工」后由本服务建群并绑定；网页会话终止，不做消息回流。
- 前置：网页必须登录且持有 `feishu_open_id`；不允许匿名。
- 群链接：网页端「已转入工单群 XXX」必须提供可点击链接，按 `openChatId` 拼 applink：`https://applink.feishu.cn/client/chat/open?openChatId={chat_id}`；不能只显示群名。
- 建群同步/异步、返回码与轮询、状态机与失败重试等实现细节，P2 启动时再定；本阶段不实现、不承诺接口形态。
- `handoff_*` 数据字段与相关 API 只作 P2 预留，不进入本次迁移和本阶段测试。

## 6. 回调接口

### 6.1 接口

```http
POST /api/v1/internal/feishu/ticket-groups/bind
Content-Type: application/json

{
  "chat_id": "oc_xxx",
  "initiator_open_id": "ou_xxx",
  "group_name": "工单-...",
  "create_uuid": "uuid-from-platform-bot",
  "event_id": "evt_xxx"
}
```

回调只传定位信息（`chat_id`、提问者 `open_id`、群名等），**不传问题内容**。用户进群后自己提问，AI 监听全群消息。

### 6.2 鉴权

服务间签名，不使用用户身份头：

| Header | 说明 |
| --- | --- |
| `X-Service-Name` | 调用方，例如 `feature-platform-bot` |
| `X-Service-Timestamp` | Unix 秒 |
| `X-Service-Nonce` | 随机串，防重放 |
| `X-Service-Signature` | `HMAC-SHA256(secret, timestamp + "\n" + nonce + "\n" + raw_body)` |

规则：

- 共享密钥 `FEISHU_PLATFORM_CALLBACK_SECRET`，只放环境变量。
- 时间戳与服务器时间偏差超过 300 秒拒绝。
- nonce 缓存 600 秒，重复 nonce 拒绝（进程内缓存，与单实例约束一致）。
- 签名使用常量时间比较；签名覆盖原始请求体，实现时先读 raw body 再解析 JSON。
- 该路由必须绕过 `dev_header` 用户身份校验，改用服务鉴权依赖。
- 可选叠加调用方 IP 白名单。

### 6.3 幂等与冲突

- `UNIQUE(tickets.chat_id)`；重复回调只更新同一工单。
- Ticket 不存在：创建后直接绑定。
- Ticket `PENDING`：补 owner 并绑定。
- Ticket `BOUND` 且 owner 相同：返回现有工单。
- Ticket `BOUND` 且 owner 不同：保留原 owner，记录冲突告警，返回现有工单，不覆盖。
- 回调缺失：工单保持 `PENDING`，等待平台机器人重试回调；不做 owner 兜底推断。

### 6.4 响应

```json
{
  "ticket_id": "ticket_xxx",
  "conversation_id": "conv_xxx",
  "bind_status": "BOUND",
  "owner_user_id": "ou_xxx"
}
```

- 成功 200。
- 参数错误 400；签名/时间戳/nonce 错误 401；其他冲突按现有错误规范返回。

## 7. 数据模型变更

现有 6 张表不新增表；提醒/CSAT 字段不迁移。

### 7.1 tickets

新增：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `chat_id` | str? | 工单群 `chat_id`，新工单必填 |
| `group_name` | str? | 群名展示 |
| `bind_status` | str | `PENDING` / `BOUND`，默认 `PENDING` |
| `bind_source` | str? | `CALLBACK` / `GROUP_EVENT` / `FIRST_MESSAGE` / `WEB_CREATE` |
| `bound_at` | datetime? | 绑定完成时间 |

变更：

- `UNIQUE(tickets.chat_id) WHERE chat_id IS NOT NULL`。
- `PENDING` 工单允许 `owner_user_id`、`conversation_id` 为空；`BOUND` 后必须补齐。
- `owner_user_id` 需改为可空，以支持待绑定状态；绑定后不可变。
- `summary` 保持 `NOT NULL`：`PENDING` 写占位值（群名或「待绑定工单」）；有真实摘要时覆盖。
- 不新增“同一用户唯一未关闭工单”约束。

### 7.2 conversations（P2 预留）

> 以下 handoff 字段与 `HANDED_OFF` 状态属于网页转人工 P2，不进入本次迁移；P2 启动时再落库。

新增：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `handoff_status` | str? | `CREATING` / `CREATED` / `FAILED` |
| `handoff_completed_at` | datetime? | 转人工成功时间 |
| `handoff_ticket_id` | str? | 目标工单 |
| `handoff_chat_id` | str? | 目标工单群 `chat_id` |
| `handoff_group_name` | str? | 群名展示 |
| `handoff_error` | text? | 失败原因 |

变更：

- `ConversationStatus` 增加 `HANDED_OFF`，作为网页会话终态。
- 工单群 Conversation 的 `external_ref = chat_id`，不再使用 `chat_id:thread_root`。
- `owner_user_id` 在绑定时写入，之后不可变；群内成员变化不覆盖。
- `handoff_ref` 标记为废弃，实施完成后删除；不再用于消息回流。
- 群链接不落库，由 `handoff_chat_id` 按 applink 派生：`https://applink.feishu.cn/client/chat/open?openChatId={chat_id}`。
- 提醒/CSAT 字段继续保留在 `conversations`，不迁移到 `tickets`；提醒字段承载 §4.2 空闲单卡。

### 7.3 messages / turns / runs

- 不新增字段。
- `messages.external_message_id` 幂等规则不变。
- `turns` 的 COLLECTING 窗口按 Conversation（即工单群）维护。
- `runs` 的 attempt/租约/作废逻辑不变。

### 7.4 迁移（仅 DDL）

生产库无历史工单，迁移只做 DDL。

新增 Alembic revision：

1. `tickets` 增加 `chat_id`、`group_name`、`bind_status`、`bind_source`、`bound_at`；`owner_user_id` 改为可空。
2. `tickets.summary` 保持 `NOT NULL`，不改可空性；`PENDING` 由应用写占位值。
3. 创建 `uq_tickets_chat_id` 部分唯一索引（同时提供 `sqlite_where` 与 `postgresql_where`）。
4. 不按 `external_ref` / `handoff_ref` 推导 `chat_id`，不做冲突处理，不写历史状态。
5. 不新增 `conversations` handoff 字段；该部分属于 P2，P2 再迁移。

残留数据处理：

- 若库中存在残留工单行，`chat_id` 保持 `NULL`，不参与路由，不补建 Conversation。
- 残留行不自动绑定、不自动关单、不出现在工单群绑定链路中。

迁移测试：

- 模型与迁移后的表/列/索引一致。
- `chat_id` 部分唯一索引生效。
- `chat_id IS NULL` 的残留行不被绑定逻辑选中。
- `summary` 非空约束保持。

### 7.5 迁移时要改的位置

| 位置 | 现状 | 迁移改动 |
| --- | --- | --- |
| `channels/feishu/events.py`：`FeishuMessageEvent`、`_parse_message_event` | 只取 `sender.sender_id.open_id`，不记录发送者类型 | 增加 `sender_type`/是否机器人字段，用于忽略机器人消息 |
| `channels/feishu/events.py`：`_process_event` | 首条消息/线程消息走 `service.ask`，缺失会话时懒创建 | 先按 `chat_id` 查 Ticket；无 Ticket 只建 `PENDING`；`PENDING` 不进入 AI；`BOUND` 才处理 |
| `channels/feishu/events.py`：`_should_handle_event` | `thread_start=True` 直接允许处理并创建会话 | 删除“任意顶层消息建会话”；只按 `BOUND` owner、@ 规则判定 |
| `channels/feishu/events.py`：`/收集` 分支 | `allow_create = channel != group or thread_start` | 群聊不再允许 `/收集` 创建会话；仅已有会话可恢复 |
| `channels/feishu/events.py`：文字命令关单分支 | 现有 owner 文字命令解析路径 | 删除解析与测试；关单只保留空闲卡片点击 |
| `services/conversation_service.py`：`_resolve_conversation`、`_create_conversation` | 群聊缺会话时用消息发送者懒创建 | 飞书群聊不再创建；无 Ticket 时只建 `PENDING`；网页仍创建，owner 为登录用户 |
| `services/conversation_service.py`：`start_session` | 可创建会话，`owner_user_id=user_id` | 飞书群聊禁止创建；只允许已有会话且 owner 匹配 |
| `services/conversation_service.py`：`record_unsupported_message` | 走 `_resolve_conversation` 懒创建 | 群聊无绑定时不落消息；`BOUND` 后才记录 |
| `services/conversation_service.py`：`_reactivate` | RESOLVED 可重开 | 排除 `HANDED_OFF` 终态，禁止复活 |
| `services/run_service.py`：回答后排提醒（约 L575） | 回答成功后按 `effective_conversation_reminder_minutes` 排 T1 | 改为空闲单卡语义：按最后群消息时间排一次「是否解决」；接 `TICKET_GROUP_REMINDER_ENABLED` |
| `services/run_service.py`：失败自动转人工（约 L639 `HandoffService.escalate`） | 重试耗尽自动建工单、置 `handoff_at`、通知固定群 | 接入新转人工状态机；是否自动建群待拍板（§14），默认建议仅提示可手动转人工 |
| `services/reminder_service.py` | T1/T2/T3 两段式扫描 | 收敛为空闲单卡：每工单一次、点击关单、无点击不自动关单；接开关 |
| `services/csat_service.py` 与卡片回调 | 解决后发起评分 | 接 `TICKET_GROUP_CSAT_ENABLED=false`，不发起；提交接口保留返回未启用 |
| 新增 `services/ticket_group_service.py` | 不存在 | 实现 `ensure_pending_ticket`、`bind_ticket_group`、回调幂等 |
| 新增 `routers/internal_feishu.py` | 不存在 | 实现回调路由与服务间签名鉴权 |
| `services/handoff_service.py`：`create`、`_active_ticket`、`relay_group_message` | 网页转人工建工单并桥接消息 | P2：改为本服务建群 + `bind_ticket_group`；删除旧工单复用与消息回流；本阶段不实施 |
| `services/ticket_service.py`：`create` | 手工建单，`owner_user_id=user_id` | 删除对外手工建单；工单只由 `ensure_pending_ticket`/`bind_ticket_group` 写入 |
| `routers/tickets.py` | `POST /tickets`、`PATCH /tickets/{id}/status` | 删除建单入口；状态更新本阶段不作为业务入口 |
| `routers/chat.py` | handoff 同步返回、消息回流接口 | P2：handoff 接口形态与轮询再定；删除回流接口；本阶段不实施 |
| `channels/feishu/delivery.py`：`_resolve_target` | 用 `Conversation.owner_user_id` 选择 reply 目标 | 继续用绑定时写入的 owner；需验证绑定后 owner 正确 |
| `models/models.py`：`Ticket` | `owner_user_id` 非空、无绑定状态、`summary` 非空 | 增加 `bind_status`/`bind_source`/`bound_at`；`owner_user_id` 可空；`summary` 保持非空，PENDING 写占位值 |
| `models/models.py`：`Conversation` | 无 HANDED_OFF | P2：增加 `HANDED_OFF` 状态；owner 绑定时写入 |
| `migrations/` | 无绑定字段 | 仅 DDL：tickets 绑定字段、owner 可空、chat_id 部分唯一索引；不处理历史数据 |
| `tests/test_feishu_events.py`、`tests/test_feishu_lifecycle.py`、`tests/test_feishu_longconn.py`、`tests/test_ownership.py` | 依赖 `thread_start` 懒创建/首条发送者 owner/文字命令关单 | 改为待绑定/绑定模型；删除文字命令关单测试；补空闲卡关单、PENDING summary 占位等测试 |

## 8. API 变更

### 8.1 新增内部回调

- `POST /api/v1/internal/feishu/ticket-groups/bind`
- 服务间签名鉴权，不使用用户身份头。
- 请求/响应见第 6 节。

### 8.2 保留（网页相关端点归 P2）

- `POST /api/v1/chat/messages`：网页 AI 阶段提问；要求登录且带 `feishu_open_id`。P2 实施。
- `GET /api/v1/chat/conversations/{id}`：增加 handoff 状态与工单群信息。P2 实施。
- `GET /api/v1/chat/turns/{id}`：轮次查询不变。
- `GET /api/v1/chat/traces/{message_id}`：追溯不变。
- `GET /api/v1/tickets`、`GET /api/v1/tickets/{id}`：只读查询；`PENDING` 工单默认不对外展示。

### 8.3 网页转人工接口（P2，本阶段不实施）

- 同步/异步建群、返回码与轮询、状态机与失败重试 P2 启动时再定；本阶段不实现、不承诺返回码。
- 网页端需要展示可点击群链接：`https://applink.feishu.cn/client/chat/open?openChatId={chat_id}`，由 `chat_id` 派生，不落库。
- 具体接口形态以 P2 设计为准，本文不承诺具体返回码或调用形态。

### 8.4 删除/停用

- `POST /api/v1/chat/conversations/{id}/messages`：消息回流删除；保留 410 提示或直接移除。
- `POST /api/v1/tickets`：对外手工建单删除；工单只由绑定链路创建。
- `PATCH /api/v1/tickets/{id}/status`：本阶段不作为业务入口；工单状态由空闲卡关单与群生命周期驱动。
- 文字命令关单：删除 owner 文字命令的解析入口与测试；仅保留卡片回调。
- CSAT 卡片与提交：开关关闭时不发起；提交接口保留但返回“未启用”。空闲「是否解决」卡片与点击回调保留。

### 8.5 飞书事件

| 事件 | 用途 |
| --- | --- |
| `im.chat.member.bot.added_v1` | 特征 AI 助手被拉入工单群；按 `chat_id` 建 `PENDING` 工单 |
| `im.chat.disbanded_v1` | 工单群解散，关工单与会话 |
| `im.chat.member.bot.deleted_v1` | 特征 AI 助手被移出群，关工单与会话 |

说明：

- 飞书路径的主入口是特征平台机器人回调；群事件和首条消息只做待绑定登记，不推断 owner。
- 事件入口仍要求 3 秒内 ACK；ACK 前只做本地落库/排队，不调用外部接口。
- 群事件或首条消息先到时只建 `PENDING`，不建 Conversation；回调到达后绑定。

### 8.6 配置变更

新增：

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `FEISHU_PLATFORM_CALLBACK_SECRET` | 空 | 服务间回调签名密钥 |
| `FEISHU_PLATFORM_CALLBACK_MAX_SKEW_SECONDS` | `300` | 时间戳允许偏差 |
| `FEISHU_PLATFORM_CALLBACK_NONCE_TTL_SECONDS` | `600` | nonce 防重放缓存 |
| `FEISHU_TICKET_GROUP_ONCALL_OPEN_IDS` | 空 | 值班同学 `open_id` 列表（本阶段仅登记，角色区分留到后续）**【2026-12-05 标注：该配置已删除，值班名单改为工单级 `oncall_union_ids`；本行仅保留历史设计】** |
| `FEISHU_TICKET_GROUP_NAME_PREFIX` | `工单-` | 网页建群名称前缀 |
| `TICKET_GROUP_REMINDER_ENABLED` | `true` | 空闲「是否解决」单卡开关（仅此一卡，无 T2/T3） |
| `TICKET_GROUP_CSAT_ENABLED` | `false` | 工单群满意度总开关 |

复用：

- `CONVERSATION_REMINDER_MINUTES`：空闲单卡延迟，默认 180 分钟、硬下限 120 分钟（沿用现有 `effective_conversation_reminder_minutes`）。
- `FEISHU_APP_ID`：网页建群 `bot_id_list` 使用。
- `FEISHU_BOT_OPEN_ID`：识别特征 AI 助手自身消息；未配置时群内 @ 不触发。
- `FEISHU_HANDOFF_CHAT_ID` 废弃：不再用于网页转人工通知；动态建群替代后保留只读兼容，实施完成后删除。

## 9. 并发、幂等与外部调用

1. **待绑定幂等**：`UNIQUE(tickets.chat_id)`；`ensure_pending_ticket` 并发冲突回退查询。
2. **绑定幂等**：`bind_ticket_group` 以 `chat_id` 唯一；重复回调/重复群事件/重复首条消息只更新同一工单。
3. **网页转人工幂等（P2）**：会话级条件 UPDATE 抢占 `handoff_status`；同一会话只有一个请求进入 `CREATING`。
4. **外部调用不占事务**：飞书建群、模型总结、发消息都在数据库事务外执行；短事务只做状态抢占与结果落库。
5. **崩溃恢复**：建群成功但绑定失败，按 `chat_id` 补绑定；不重复建群。
6. **群关闭与执行并发**：关群/关单时取消未执行轮次；投递前检查轮次与会话状态，作废回答不发送。
7. **飞书事件顺序**：群事件/首条消息/回调可能乱序；`PENDING` 先落、`BOUND` 后补，三者收敛到同一 `chat_id`。
8. **空闲单卡抢占**：发卡用条件 UPDATE 抢占 `next_reminder_at`，沿用现有 ReminderService 防重入语义；每工单一次。

## 10. 飞书应用权限清单

> 应用权限配置页 `https://open.feishu.cn/app/cli_ab8d69d50e395c0d/auth` 需要登录，本次无法读取实际已开通列表。以下 scope 依据飞书开放平台官方 API 文档整理，最终以应用后台为准。

### 10.1 本服务必需

| 能力 | 接口/事件 | Scope key | 核验状态 |
| --- | --- | --- | --- |
| 网页路径创建群（P2） | `POST /open-apis/im/v1/chats` | `im:chat:create` 或 `im:chat` | P2 再申请/核对 |
| 拉人入群（P2，创建时已在 `user_id_list`，作为兜底） | `POST /open-apis/im/v1/chats/:chat_id/members` | `im:chat.members:write_only` 或 `im:chat` | P2 再申请/核对 |
| 发消息 | `POST /open-apis/im/v1/messages` | `im:message:send_as_bot` | 官方文档已核验 |
| 读取工单群所有消息 | 事件订阅 | `im:message.group_msg` | 已具备并实测可用 |
| 接收群内 @机器人 消息 | 事件订阅 | `im:message.group_at_msg:readonly` | 官方文档已核验 |
| 查询用户姓名 | `contact:user.base:readonly` | 现有项目在用 | 项目现有配置 |
| 表情回执 | `im:message.reaction` | 现有项目在用 | 项目现有配置 |

### 10.2 本服务不需要

| 能力 | 说明 |
| --- | --- |
| 更新群信息 | 群名由建群方在创建时定稿；本服务不改群信息 |
| 设置/更新群公告 | 本设计不使用 |
| 移出群成员/解散群 | 群管理由建群方负责；本服务只处理解散/被移出事件 |

> 特征平台机器人是独立应用，它的建群、拉人、@ 接收权限由它自己配置，不在本服务 scope 清单内。本服务只要求被拉入工单群后能收发消息、读取全群消息。

## 11. 实施阶段

### Phase 1：数据模型与绑定服务

- 新增迁移：仅 DDL，`tickets.chat_id/group_name/bind_status/bind_source/bound_at`，`tickets.owner_user_id` 可空，`chat_id` 部分唯一索引；不处理历史数据、不改 `summary` 可空性。
- 实现 `ensure_pending_ticket`、`bind_ticket_group` 与并发/幂等测试；PENDING 写 `summary` 占位值。
- 删除对外手工建单接口。

### Phase 2：回调接口与鉴权

- 新增 `POST /api/v1/internal/feishu/ticket-groups/bind`。
- 实现 HMAC + 时间戳 + nonce 鉴权、重放缓存、错误码。
- 回调、群事件、首条消息三路收敛测试。
- 回调不传问题内容；用户进群后自己提问。

### Phase 3：飞书工单群触发与关单

- 事件解析增加 `sender_type`/机器人判定。
- `im.chat.member.bot.added_v1` 建 `PENDING`；`PENDING` 不建会话、不进入 AI。
- 删除 `thread_start` 懒创建；群聊 `/收集` 不再创建会话。
- 工单群触发规则：owner 全收、其他成员 @ 才响应、机器人消息忽略。
- 关单：仅空闲「是否解决」卡片，点击「已解决」关单；删除文字命令关单及测试；群解散/被移出关闭工单与会话。

### Phase 4：清理与收口

- CSAT 默认开关关闭；提醒收敛为空闲单卡。
- 删除文字命令关单解析路径与测试。
- 清理旧的手工建单/状态更新入口。
- 更新 `docs/` 与 README。

### P2（后续）：网页聊天窗与转人工

- 本阶段不实施；P2 启动时再定同步/异步建群、状态机与轮询接口。
- 网页端展示可点击群链接：`https://applink.feishu.cn/client/chat/open?openChatId={chat_id}`。

每个 Phase 落代码时，按 AGENTS 新增独立 `discuss/YYYYMMDD_topic.md`，并在 `docs/CODE_GUIDE.md` 登记。

## 12. 文档与测试影响

### 12.1 代码落库时必须同步更新

- `docs/DESIGN.md`：§4 渠道协议、§5.4 转人工、§5.5 提醒/CSAT 开关、§6 数据模型与状态机、§10 已知限制、§12 路线。
- `README.md`：当前状态、API 表、数据模型与状态机、已知限制。
- `docs/HANDOFF.md`：已定结论、待办、替换点、已知坑、关键文件索引。
- `docs/CODE_GUIDE.md`：索引与变更记录。
- `.env.example` / `.env.production.example`：回调密钥、值班成员、开关配置。

### 12.2 本阶段必须覆盖的测试

- `ensure_pending_ticket`：群事件、首条消息、回调三路并发只建一张工单。
- `bind_ticket_group`：PENDING 补 owner、重复回调幂等、owner 冲突保留原 owner。
- 回调鉴权：签名、时间戳、nonce 重放、错误密钥。
- 无 Ticket/PENDING 群不建 Conversation、不进入 AI、不落消息；首条消息不推断 owner。
- `BOUND` 后 owner 所有消息接收、其他成员仅 @ 响应、机器人消息忽略。
- PENDING `summary` 非空占位；绑定后有真实摘要时覆盖。
- 空闲单卡：每工单只发一次；点击「已解决」关单置 Ticket `RESOLVED` + Conversation `CLOSED`；新消息重置计时但不重发；无点击不自动关单；开关关闭不发卡。
- 建群成功但绑定失败后的恢复路径。
- 群解散/被移出后工单与会话关闭，未执行轮次取消。
- CSAT 开关关闭时不发评分卡。
- 迁移仅 DDL：表/列/索引一致；`chat_id` 部分唯一索引生效；`chat_id IS NULL` 残留行不参与路由；`summary` 非空约束保持。
- 同一用户多个工单群可并存。
- 删除 `thread_start` 懒创建与群聊 `/收集` 创建后的回归测试。

### 12.3 P2 启动时补测

- 网页转人工建群/绑定、同步或异步返回、重复点击幂等、失败重试。
- 网页端群链接 applink 可点击打开。
- 网页对话总结与开场消息。

## 13. 明确不做

1. 不做匿名网页入口，不做 `ticket_token` 公开接口。
2. 不按 thread_id 建会话；工单群本身就是一个会话。
3. 不处理群内多话题拆分。
4. 不复用工单群，不重开已关闭群。
5. 不做网页与工单群之间的消息回流。
6. 本阶段不启用 CSAT；提醒仅空闲「是否解决」单卡，不做 T2/T3 与假定解决，不做发起人/值班角色区分。
7. 不保留对外手工建单入口，不新增“同一用户唯一未关闭工单”约束。
8. 不把提醒/CSAT 字段迁移到 Ticket。
9. 本服务不参与工单群管理：不改群名、不改公告、不移人、不解散；只收发消息。
10. 不做首条消息/群成员兜底绑定 owner；AI 助手只出现在工单群是部署前提。
11. 不做 owner 文字命令关单；关单只保留空闲卡片点击。
12. 网页聊天窗与转人工整体归 P2，本阶段不实施。

## 14. 待联调确认

1. 特征平台机器人建群 `uuid` 去重窗口（建议 60 秒）与 10 小时去重行为；固定窗口边界是否可接受。
2. 回调签名算法、Header 名称、密钥分发方式与调用方 IP。
3. `im.chat.member.bot.added_v1` 在特征 AI 助手被拉入工单群时是否稳定触发。
4. 建群到回调到达的 PENDING 窗口实测时长；期间消息丢弃是否可接受（若延迟显著再评估绑定后回拉最近消息）。
5. 群解散、特征 AI 助手被移出事件的真实字段与顺序。
6. `im:message.group_msg` 已具备并实测可用；联调只确认全群消息事件范围与重复投递。
7. 值班同学名单配置项命名与来源。
8. （P2）网页对话总结的模型、长度上限与失败兜底。
9. 应用权限配置页的实际已开通 scope 与本清单的差异（需登录核对）。
10. （P2）失败自动转人工（重试耗尽）是否自动建群；默认建议仅提示可手动转人工，需拍板。
11. 空闲单卡无点击后的后续策略（是否补二次提醒）；第一版不自动关单。
12. （P2）网页端群链接 applink 格式与 `openChatId` 取值，确保点击可直接打开工单群。

## 15. 核验状态

- 本文已按 2026-12-02 终审口径更新：P0 只保留飞书工单群模型；网页聊天窗与转人工整体 P2。
- 关单只保留空闲「是否解决」卡片点击；删除 owner 文字命令关单路径与测试。
- 迁移仅 DDL，不处理历史工单、不做冲突处理、不写历史状态；生产库无历史工单。
- `Ticket.summary` 保持 `NOT NULL`，PENDING 写占位值，绑定后有真实摘要再覆盖。
- 飞书回调不传问题内容；用户进群后自己提问，AI 监听全群消息。
- `im:message.group_msg` 已具备并实测可用。
- 未改代码、数据库或迁移；本文是实施依据，不是当前态说明。
- 已核对当前代码：飞书会话键仍为 `chat_id:thread_root`；`events.py` 从 `sender.sender_id.open_id` 取发送者，`conversation_service._resolve_conversation`/`_create_conversation` 在缺失会话时用发送者懒创建；提醒/CSAT 字段在 `conversations`；工单当前由转人工/自动升级/接口创建；文字命令关单路径仍存在，实施时删除。实施时按本文第 11 节替换。**【2026-12-05 标注：本条为实施前快照，实施后已失效——会话键、懒创建与文字命令关单均已按本文第 11 节替换，勿据此判断当前代码】**
- 飞书权限清单依据官方 API 文档整理；应用权限配置页需登录，未能读取实际已开通列表，最终以应用后台为准。

## 16. 参考

- [创建群](https://open.feishu.cn/document/server-docs/group/chat/create?lang=zh-CN)
- [将用户或机器人拉入群聊](https://open.feishu.cn/document/server-docs/group/chat-member/create?lang=zh-CN)
- [群组概述](https://open.feishu.cn/document/server-docs/group/overview?lang=zh-CN)
- [API 权限列表](https://open.feishu.cn/document/ukTMukTMukTM/uYTM5UjL2ETO14iNxkTN/scope-list?lang=zh-CN)