# CSAT / 转人工 / 超时提醒：开源实现调研与落地设计

> 文档性质：**设计依据**（本次只做调研，未改代码）。
> 日期：2026-11-26。
> 结论先行：CSAT 采用 Chatwoot 的「resolved 即发、每会话一次、1–5 分」；超时采用 Zammad 的
> 「pending reminder 只提醒 / pending close 到期流转」两段式；解决口径采用 Intercom 的
> confirmed / assumed，并在本项目落为三种来源：`USER_CONFIRMED` / `AGENT_CONFIRMED` /
> `ASSUMED_TIMEOUT`。

## 1. 调研来源

参考仓库浅克隆在项目外目录 `d:\pyproject\_references`，只读分析，未纳入本仓库。

| 项目 | 版本/分支 | commit | 关注点 |
| --- | --- | --- | --- |
| Chatwoot | 当前 main | `73df3a6` | CSAT 时机与数据模型、自动解决、AI 不活跃解决与转人工 |
| Zammad | 7.4.x | `eaa41503` | pending reminder / pending close 两段式、提醒去重、聊天空闲关闭 |
| FreeScout | 当前 main | `1ffabc9` | 关闭归属字段（closed_by / closed_at） |

核验状态：以上均按本地克隆源码逐文件核对；未运行项目本体，未做联调。

## 2. Chatwoot：CSAT 与解决口径

### 2.1 触发时机

- 监听 `conversation_status_changed`，**仅当状态变为 `resolved`** 时调用 `CsatSurveyService`
  （`app/listeners/csat_survey_listener.rb:2-8`）。
- 发送是**立即**的，没有延迟队列；是否发送由四个条件共同决定
  （`app/services/csat_survey_service.rb:22-40`）：
  1. 会话已 resolved 且不是 tweet；
  2. inbox 开启 `csat_survey_enabled`；
  3. 该会话从未发过 `content_type=input_csat` 的消息（**每会话一次**）；
  4. 仍处于可回复窗口（`conversation.can_reply?`）。
- 另有标签规则 `survey_rules`（contains / does_not_contain）决定哪些会话发调查
  （同文件 `:42-56`）。
- 超出可回复窗口时不发调查，只记一条 activity message（同文件 `:171-180`）。

### 2.2 数据模型

`csat_survey_responses`（`app/models/csat_survey_response.rb:1-39`）：

| 字段 | 说明 |
| --- | --- |
| rating | 1–5，必填，模型层校验 |
| feedback_message | 文字反馈 |
| conversation_id / contact_id / message_id | 归属；`message_id` 唯一索引 |
| assigned_agent_id | **提交时快照**当前受理人，便于按人统计 |
| csat_review_notes / review_notes_updated_by_id | 后台复盘备注 |

提交路径：用户点击后写入调查消息的 `content_attributes.submitted_values.csat_survey_response`，
再由 `CsatSurveys::ResponseBuilder` 按 `message_id` upsert 到响应表
（`app/builders/csat_surveys/response_builder.rb:4-27`）。调查消息本身 `content_type=input_csat`，
`content_attributes.display_type` 为 `emoji` 或 `star`（`app/services/message_templates/template/csat_survey.rb:20-39`；
常量见 `app/javascript/shared/constants/messages.js:89-92`）。

提交入口有 14 天锁：调查消息创建超过 14 天后拒绝更新
（`app/controllers/public/api/v1/csat_survey_controller.rb:7-31`）。

### 2.3 解决与「assumed」语义

- 会话状态只有 `open / resolved / pending / snoozed`，`toggle_status` 在 open 与 resolved 间翻转
  （`app/models/conversation.rb:177-182`）。
- 公开 API 允许联系人自行把会话置为 resolved，并显式把 `Current.contact` 记为操作者，
  注释说明「否则系统会隐式成为解决者」（`app/controllers/public/api/v1/inboxes/conversations_controller.rb:15-27`）。
  这证明「谁解决的」需要显式归属，不能只看最终状态。
- 自动解决（assumed 的一种）：
  - 账号级 `auto_resolve_after`（分钟）+ 可选 `auto_resolve_ignore_waiting`；
  - 定时 job 扫描 `open` 且 `last_activity_at < now - auto_resolve_after` 的会话，跳过仍在等待客户的会话
    （`app/models/conversation.rb:101-109`、`app/jobs/conversations/resolution_job.rb:4-26`）；
  - 可先发一条 `auto_resolve_message` 再置 resolved。
- AI（Captain）不活跃解决更进一步（`enterprise/app/jobs/captain/inbox_pending_conversations_resolution_job.rb`）：
  - `pending` 且 `last_activity_at < now - inactivity_threshold_minutes` 才处理（`:11`、`:64-68`）；
  - 支持两种模式：纯时间（直接 resolved）或先让模型评估；
  - 评估结果三分支：`complete` → 解决；`waiting_on_customer` → 解决并标记等待客户；
    `needs a human agent` → **转人工**（`:45-55`）；
  - 解决/转人工都写内部 note，并发送面向用户的 resolution / handoff 消息（`:79-145`）。
- 会话重新打开会开启新的 outcome episode，CSAT 归属到对应 episode
  （`enterprise/app/services/captain/conversation_outcome_tracker.rb:29-63`）。

### 2.4 可吸收 / 不吸收

**吸收**

1. 触发点用「状态变为 resolved」而不是「AI 回答完成」，避免答完就问满意度。
2. 每会话只发一次调查，用「是否已存在调查消息」做幂等，简单可靠。
3. 响应表对 `message_id` 唯一，评分 1–5，受理人做快照。
4. 显式记录解决者，区分「用户自己确认」与「系统自动解决」。
5. `auto_resolve_ignore_waiting`：等待客户回复的会话不自动关闭，避免把球踢回客户时误关。

**不吸收**

1. 按 inbox 配置、WhatsApp/Twilio 模板审批、14 天可改等渠道细节，本项目管理面小，不需要。
2. 用 LLM 评估会话是否完成（Captain evaluation）：增加成本与时延，等检索和模型稳定后再评估。

## 3. Zammad：两段式超时

### 3.1 两个 pending 状态

`db/seeds/ticket_states.rb`：

- `pending reminder`（id=3）：仅提醒，没有 `next_state_id`（`:15-20`）。
- `pending close`（id=6）：属于 `pending action` 类型，`next_state_id = closed`（`:34-40`）。

到期处理在 `Ticket.process_pending`（`app/models/ticket.rb:147-205`）：

- **pending action**：`pending_time <= now` 时直接改为 `next_state_id`，即到期自动关闭（`:150-170`）。
- **pending reminder**：只触发 `reminder_reached` 通知，**不改状态**（`:172-202`）。

调度器每 15 分钟跑一次，批大小 500（`db/seeds/schedulers.rb:3-9`；`app/models/ticket.rb:160-161`）。

### 3.2 提醒去重

如果只提醒不改状态，15 分钟扫描会重复轰炸。Zammad 用 `Ticket::DailyEventLock` 做**按天去重**：
唯一键为 `(date, lock_type, lock_activator, ticket_id, related_object_type, related_object_id)`，
创建失败即表示当天已提醒过（`app/models/ticket/daily_event_lock.rb:12-41`）。
通知侧同时先删除旧的同类站内提醒，再写新的（`app/models/transaction/notification.rb:300-331`）。
因此 pending reminder 的实际语义是：**每天最多提醒一次，直到状态被人工改掉**。

### 3.3 状态切换与时间清理

- 离开 pending 状态时自动清空 `pending_time`（`app/models/ticket.rb:734-752`）。
- 新建文章时只有「new → open」的复位逻辑，未发现客户回复自动重开 closed 的统一规则
  （`app/models/ticket/article/resets_ticket_state.rb:13-45`）。这一点与常见印象不同，按源码为准。

### 3.4 网页聊天空闲关闭

`Chat.cleanup_close(diff = 5.minutes)`：非 closed 且 `updated_at < 5 分钟前`，并且**会话参与者都不在线**
才关闭，并广播 `chat_session_closed`（`app/models/chat.rb:610-646`）；调度器每 15 分钟执行
（`db/seeds/schedulers.rb:105-113`）。

### 3.5 可吸收 / 不吸收

**吸收**

1. 两段式：第一段只提醒、第二段才流转，避免一次超时就直接关闭。
2. 提醒必须去重；轻量实现可用 `last_reminded_at + reminder_count`，不必建锁表。
3. 到期自动关闭必须写明确的归属（system / 超时），不能与人工关闭混淆。
4. 网页聊天关闭同时看「空闲时长」与「是否有人在线」；没有在线态时至少要用空闲时长 + 明确的用户提示。

**不吸收**

1. 完整的 state / state_type / next_state / trigger / notification matrix，本项目管理面只有 5 个工单状态。
2. 邮件模板体系与每日锁表；单进程 worker 用字段即可。

## 4. FreeScout：关闭归属

FreeScout 会话状态为 active / pending / closed；关闭时写 `closed_by_user_id` 与 `closed_at`
（`app/Conversation.php:753-768`）。在 `app/` 内未发现内置的自动关闭扫描，自动关闭可能由模块提供，
本次未核验。可吸收点只有一条：**关闭动作必须留 `closed_by` 与 `closed_at`**，与 Chatwoot 的
「显式解决者」一致。

## 5. 三家对齐后的本项目口径

| 概念 | Chatwoot | Zammad | 本项目采用 |
| --- | --- | --- | --- |
| 什么时候问满意度 | resolved 后立即 | 无 CSAT | 用户确认解决后立即；超时关闭时在关闭卡片里顺带问 |
| 问几次 | 每会话一次 | — | 每个解决周期一次；MVP 每会话只保留最新一次 |
| 超时第一段 | 无提醒，直接按空闲自动解决 | pending reminder 只提醒 | T1：发「问题解决了吗」卡片，只提醒不改变状态 |
| 超时第二段 | — | pending close 到期自动关闭 | T2：发关闭确认卡片；宽限期后自动解决 |
| 提醒去重 | 无提醒 | 每日锁，一天一次 | `reminder_count` + `next_reminder_at`，最多两段 |
| 解决归属 | 联系人自解决 / 系统自动 | 无专门字段 | `USER_CONFIRMED` / `AGENT_CONFIRMED` / `ASSUMED_TIMEOUT` |
| 关闭归属 | 联系人 / 系统 | 状态变更人 | `resolved_by` + `resolved_at` |

## 6. 本项目落地设计

### 6.1 数据模型（新增迁移，仍为 6 张表）

`conversations` 新增：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| resolution | str? | `USER_CONFIRMED` / `AGENT_CONFIRMED` / `ASSUMED_TIMEOUT` |
| resolved_at | datetime? | 置 RESOLVED 的时间；重新打开时清空 |
| resolved_by | str? | 用户 open_id / 用户 id / `system` |
| handoff_at | datetime? | 网页转人工时间；非空表示 AI 暂停 |
| handoff_ref | str? | 转人工后桥接的飞书线程 `chat_id:thread_root` |
| reminder_count | int | 已发提醒次数，默认 0 |
| last_reminded_at | datetime? | 最近一次提醒 |
| next_reminder_at | datetime? | 下一次提醒/关闭扫描时间 |
| csat_requested_at | datetime? | 调查卡片发出时间，用于幂等与响应率 |
| csat_score | int? | 1–5 |
| csat_comment | text? | 文字反馈 |
| csat_submitted_at | datetime? | 提交时间；非空即已评价 |

索引：`(status, next_reminder_at)` 供扫描；`(csat_submitted_at)` 供报表。

**不把满意度放 tickets 的原因**：网页会话可能没有工单；满意度评价的是「这次会话体验」，
工单只是可能的转人工产物。工单详情通过 `conversation_id` 关联读取，避免双写与口径分裂。
`tickets.resolution` 继续只存人工填写的处理说明，不承担解决归属。

### 6.2 状态机与归属

```text
Conversation: ACTIVE --用户点击已解决/提交评价--> RESOLVED (USER_CONFIRMED)
              ACTIVE --值班在工单里解决------------> RESOLVED (AGENT_CONFIRMED)
              ACTIVE --T2 到期无响应---------------> RESOLVED (ASSUMED_TIMEOUT)
              RESOLVED --重新提问------------------> ACTIVE（清 resolved_*；保留 csat_score）
```

- 只有显式「已解决 / 关闭」才写 `USER_CONFIRMED`；**提交低分不等于已解决**。
- 值班把工单置 `RESOLVED` 时，同步写会话 `AGENT_CONFIRMED`、`resolved_by=assignee_ref`。
- 自动关闭写 `ASSUMED_TIMEOUT`、`resolved_by=system`，并取消未执行轮次。
- 重新打开时清空 `resolved_at / resolved_by / resolution / csat_requested_at / reminder_count /
  next_reminder_at`，保留上次 `csat_score` 作为历史；是否允许再次评价见 §8。

### 6.3 两段式时序

```text
T0  AI 回答已投递，会话 ACTIVE
    next_reminder_at = T0 + REMINDER_MINUTES（默认 30 分钟）
T1  发「问题解决了吗？」卡片（只提醒，不改状态）
    [已解决] [还需要帮助] [转人工]
    reminder_count=1, next_reminder_at = T1 + AUTO_CLOSE_HOURS（默认 24 小时）
T2  发「会话将自动关闭」卡片（宽限期默认 2 小时）
    [关闭并评价] [继续等待]
    宽限期到仍无响应 -> RESOLVED + ASSUMED_TIMEOUT，取消未执行轮次
用户点击已解决 -> RESOLVED + USER_CONFIRMED -> 立即发 CSAT 卡片
```

- T1 前用户有新提问或值班有回复：直接清空 `next_reminder_at`，重新从 T0 计时。
- 等待人工（`handoff_at` 非空或工单 `IN_PROGRESS`）时暂停自动提醒与自动关闭，
  与 Chatwoot `auto_resolve_ignore_waiting` 同理；人工解决后再进入 CSAT。
- 群聊与网页共用同一套字段；群聊卡片回复到线程根消息，网页通过轮询详情拿到提示。

### 6.4 接口

**网页（新增）**

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/chat/conversations/{id}/handoff` | 转人工：创建工单、通知飞书工单群、AI 暂停 |
| POST | `/api/v1/chat/conversations/{id}/resolve` | 用户确认已解决，可一并提交评分 |
| POST | `/api/v1/chat/conversations/{id}/csat` | 单独提交/更新满意度 |
| POST | `/api/v1/chat/conversations/{id}/reopen` | 重新开启（已有 PATCH status 可复用） |

`handoff` 请求：`{ "reason": str?, "category": TicketCategory?, "priority": TicketPriority? }`；
响应：`{ "conversation_id", "ticket_id", "handoff_at", "status": "WAITING_AGENT" }`。
仅 `channel=web` 且 `status=ACTIVE` 可调用；已有未关闭工单时返回 409 与现有 `ticket_id`。

`resolve` 请求：`{ "csat_score": 1..5?, "csat_comment": str? }`；
写 `USER_CONFIRMED` 后立即安排 CSAT 卡片（群聊）或返回 `csat_required=true`（网页）。

`csat` 请求：`{ "score": 1..5, "comment": str? }`；
同一会话 `csat_submitted_at` 非空时默认 409；是否允许 N 天内修改见 §8。

**飞书回调（扩展现有 events 接口）**

- 事件类型 `card.action.trigger`：取 `event.operator.open_id`、`event.action.value`、
  `event.context.open_message_id / open_chat_id`。
- `action.value` 统一为：
  `{ "action": "resolve_confirm|need_help|handoff|csat_submit|close_confirm|snooze", "conversation_id": "...", "score": 1..5 }`。
- 3 秒内返回 toast 或更新后的卡片；落库与投递走后台任务（与现有事件处理一致）。
- 飞书卡片回调的具体字段需按开放平台文档联调核验，本文只约定内部契约。

### 6.5 卡片

三张卡，均带 `conversation_id`：

1. `resolution_check`：标题「问题解决了吗？」；按钮「已解决」「还需要帮助」「转人工」。
2. `csat_survey`：1–5 五个按钮（emoji 或星标，二选一，默认 emoji）；可选输入框写反馈。
3. `close_confirm`：说明「X 小时后自动关闭」；按钮「关闭并评价」「继续等待」。

卡片消息仍走现有 `messages` 表：`content_type=CARD`，`content` 存卡片 JSON，
`raw_payload={"kind":"reminder","stage":1|2}` 用于排障与去重核对。

### 6.6 worker 与投递

- 在 `RunWorker.run_once` 的维护段新增 `ReminderService.run_once()`，与
  `close_collecting_turns` / `expire_stale_runs` 并列。
- `ReminderService` 只做短事务：选出到期的会话，更新 `reminder_count / next_reminder_at /
  last_reminded_at`，并写入一条 `PENDING` 出站消息；**不在事务内调用飞书**。
- 发送仍由 `DeliveryService` 完成；扩展 `ChannelSender` 为 `reply_text` + `reply_card` +
  `send_card(chat_id, card)`。失败按现有退避重试，达到上限保留 `FAILED` 供排查。
- 幂等：单 worker + `next_reminder_at` 条件更新；重启用「到期才处理」自然恢复，不重复发同一段。

### 6.7 新增配置

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `CONVERSATION_REMINDER_MINUTES` | 30 | T1 首次提醒 |
| `CONVERSATION_AUTO_CLOSE_HOURS` | 24 | T2 关闭确认 |
| `CONVERSATION_CLOSE_GRACE_MINUTES` | 120 | T2 卡片后的宽限 |
| `CSAT_ENABLED` | true | 总开关 |
| `CSAT_MAX_AGE_DAYS` | 7 | 超过后拒绝提交，参考 Chatwoot 的 14 天锁 |
| `FEISHU_HANDOFF_CHAT_ID` | 空 | 网页转人工通知群；为空时取工单群白名单第一个 |

### 6.8 指标

- CSAT：发出数、提交数、响应率、均分、1–2 分占比。
- 解决口径：confirmed（用户/值班）与 assumed（超时）占比，即 DESIGN §1.2 的截流率口径。
- 提醒效果：T1 后 24 小时内用户回复率、T2 自动关闭率。

## 7. 明确不吸收

1. Chatwoot 的 inbox 级 CSAT 配置、WhatsApp/Twilio 模板审批与 14 天可改窗口。
2. Captain 的 LLM 会话完成度评估（成本与时延不划算，先用显式按钮 + 超时）。
3. Zammad 的 state_type / next_state / trigger / notification matrix 与每日锁表。
4. 邮件通知体系；本项目通知渠道只有飞书卡片与网页轮询。
5. 为多坐席、多团队、SLA 计时预建表；当前只有单值班群。

## 8. 待确认

1. 网页转人工后，值班在飞书线程里的回复是否需要**自动回传**到网页会话？
   - 方案 A（MVP）：只建工单 + 群里通知，不自动回传，网页提示「人工处理中」。
   - 方案 B：用 `handoff_ref` 做双向桥接，网页消息转投线程、线程人工消息写回网页。
2. 重新打开后是否允许再次评价：MVP 建议允许，且覆盖 `csat_score`，保留 `csat_submitted_at` 历史需另表；若不建表则只保留最新一次。
3. T2 到期是「会话 RESOLVED」还是同时「工单 CLOSED」：建议仅会话 RESOLVED + `ASSUMED_TIMEOUT`，工单仍需值班确认，避免误关真实问题。
4. 群聊里「已解决」按钮由谁点：发起人、值班同学还是两者都可？权限不同会影响卡片可见范围与审计字段。
