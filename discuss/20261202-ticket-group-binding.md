# 飞书工单群绑定实施（Phase 1–3）

> 依据：[20261202-ticket-group-binding-design.md](20261202-ticket-group-binding-design.md)（设计，已拍板）
> 范围：数据模型与绑定服务、回调接口与鉴权、飞书工单群触发与关单。
> 不含：网页建群/转人工（P2）、CSAT 重启、群级触发收敛（P4）。

## 1. 范围与结论

- 工单群 = 工单 = 会话 1:1；工单只由绑定链路写入，不再提供对外手工建单/改状态接口。
- 三路信号（建群回调、群事件、首条消息）按 `chat_id` 收敛到同一张 `PENDING` 工单。
- 只有带 owner 的建群回调把工单推进到 `BOUND` 并创建 Conversation；无绑定群不建会话、不落消息。
- 工单群 `Conversation.external_ref = chat_id`，不再使用线程根；owner 所有消息都接收，其他成员必须 @。
- 关单只由空闲「是否解决」卡片点击触发；文字关单命令删除；群解散/助手被移出关闭工单与会话。

## 2. 数据契约

迁移：`b3e7d1c9a5f2_ticket_group_binding.py`（仅 DDL）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `tickets.chat_id` | String(128) NULL | 工单群 chat_id |
| `tickets.group_name` | String(200) NULL | 群名 |
| `tickets.bind_status` | String(20) NOT NULL default `PENDING` | `PENDING` / `BOUND` |
| `tickets.bind_source` | String(20) NULL | `CALLBACK` / `GROUP_EVENT` / `FIRST_MESSAGE` / `WEB_CREATE` |
| `tickets.bound_at` | DateTime NULL | 绑定时间 |
| `tickets.owner_user_id` | 改为可空 | PENDING 时为空，BOUND 后不可变 |

索引：部分唯一 `uq_tickets_chat_id (chat_id) WHERE chat_id IS NOT NULL`
（同时提供 `sqlite_where` 与 `postgresql_where`）。历史工单保留 `chat_id=NULL`，不参与群路由。

枚举新增：`TicketBindStatus`、`TicketBindSource`（`models/enums.py`）。

## 3. 服务与接口

### 3.1 TicketGroupService

文件：`feature_assistant/services/ticket_group_service.py`

- `ensure_pending_ticket(chat_id, source, group_name=None)`：按 `chat_id` 落/取 PENDING 工单；
  savepoint 捕获唯一冲突并回查；不创建会话、不写消息；`summary` 写占位「待绑定工单」，非空。
- `bind_ticket_group(chat_id, owner_open_id, source=CALLBACK, group_name=None)`：推进 BOUND，
  创建/复用 `Conversation(channel=feishu_group, external_ref=chat_id)`；重复绑定幂等；
  owner 冲突保留原 owner 并记日志。
- `close_by_card(conversation_id)`：工单 `RESOLVED`（`resolved_by` 记在会话）、会话 `CLOSED`、
  取消未执行轮次；不做假定解决。
- `close_ticket_group(chat_id, reason)`：群解散/助手被移出时关闭工单与会话。

### 3.2 回调接口

`POST /api/v1/internal/feishu/ticket-groups/bind`

请求头（服务间，不使用用户身份头）：

```
X-Service-Name / X-Service-Timestamp / X-Service-Nonce / X-Service-Signature
signature = hex(HMAC-SHA256(secret, timestamp + "\n" + nonce + "\n" + raw_body))
```

- `FEISHU_PLATFORM_CALLBACK_SECRET` 未配置直接 401；
- 时间戳偏差超过 `FEISHU_PLATFORM_CALLBACK_MAX_SKEW_SECONDS`（默认 300）拒绝；
- nonce 在 `FEISHU_PLATFORM_CALLBACK_NONCE_TTL_SECONDS`（默认 600）内重复拒绝；
- nonce 缓存为进程内字典，单实例约束；
- 签名比较使用 `hmac.compare_digest`。

请求体：`chat_id`、`initiator_open_id` 必填；`group_name`、`create_uuid`、`event_id` 可选。
响应：`ticket_id`、`conversation_id`、`bind_status`、`owner_user_id`。
重复回调、同一 owner 重复绑定均返回 200 且不新建工单。

### 3.3 工单查询

`GET /api/v1/tickets`、`GET /api/v1/tickets/{id}` 保留；只返回 `BOUND` 且属于当前用户的工单。
`POST /api/v1/tickets`、`PATCH /api/v1/tickets/{id}/status` 已删除。

## 4. 飞书触发与关单

文件：`channels/feishu/events.py`、`services/reminder_service.py`、`services/run_service.py`

- 群事件：`im.chat.member.bot.added_v1` 登记 PENDING；`im.chat.disbanded_v1`、
  `im.chat.member.bot.deleted_v1` 关闭工单与会话。群事件只落库，不调用外部接口。
- 群消息闸门：转人工桥接优先；其后按 `chat_id` 查工单：无工单 → 建 PENDING 后返回；
  PENDING → 忽略；BOUND → 正常进入触发判定。
- 触发：owner 消息全部接收，其他成员必须 @；`sender_type != user` 忽略；私聊保持直接触发。
- `/收集` 在群聊只恢复已有会话（`allow_create=False`），不再创建会话；文字关单命令删除。
- 空闲单卡：回答完成后按最后一条群消息时间排一次 `next_reminder_at`；
  每工单只发一次（`reminder_count` 0→1）；新消息重置计时但不重发；
  点击「已解决」走 `close_by_card`；无点击不自动关单，不做 T2/T3。
- 工单群满意度：`TICKET_GROUP_CSAT_ENABLED=false` 时关单不发起评分卡。
- 自动转人工：绑定群已存在工单，`HandoffService.escalate` 复用同一工单；群内不再重复发通知卡片。

新增配置（`.env.example` / `.env.production.example` 同步）：

```
FEISHU_PLATFORM_CALLBACK_SECRET=
FEISHU_PLATFORM_CALLBACK_MAX_SKEW_SECONDS=300
FEISHU_PLATFORM_CALLBACK_NONCE_TTL_SECONDS=600
FEISHU_TICKET_GROUP_ONCALL_OPEN_IDS=[]
FEISHU_TICKET_GROUP_NAME_PREFIX=工单-
TICKET_GROUP_REMINDER_ENABLED=true
TICKET_GROUP_CSAT_ENABLED=false
```

## 5. 限制与待确认

- nonce 缓存为进程内，多实例部署前需替换为共享缓存或粘性路由。
- 本阶段不校验 `create_uuid`/`event_id` 幂等（`chat_id` 唯一已足够）；字段先收下留作排查。
- 值班同学与 owner 角色区分未实现；`FEISHU_TICKET_GROUP_ONCALL_OPEN_IDS` 仅登记。
- 网页聊天窗、建群、转人工、CSAT 均在 P2，不在本次范围。
- 历史工单不迁移、不参与群路由。

## 6. 实测状态

- `ruff check feature_assistant tests`：通过。
- `pytest`：**111 passed**（新增工单群绑定/回调鉴权/群生命周期用例，更新原事件与提醒用例）。
- 未在真实租户联调回调签名、卡片渲染与 `contact` 权限；需在测试企业核验。
