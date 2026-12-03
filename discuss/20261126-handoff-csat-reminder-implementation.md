# 网页转人工 + 双向桥接 + 两段式超时 + 满意度：实现记录

> 日期：2026-11-26
> 状态：已实现，单元与集成测试通过；**未做飞书测试企业联调**。
> 设计依据：[20261126-csat-handoff-timeout-research.md](20261126-csat-handoff-timeout-research.md)
> （Chatwoot / Zammad / FreeScout 源码调研）。

## 1. 范围

本次新增：

1. 网页会话转人工：创建工单、通知飞书工单群、暂停 AI。
2. 双向桥接：网页消息转投飞书线程；线程内人工回复写回网页会话；发起人消息也回写。
3. 两段式超时：T1 提醒（不改状态）→ T2 关闭确认 → T3 假定解决。
4. 满意度：解决后 1–5 分；群聊卡片、网页接口；重新打开允许再次评价。
5. 飞书交互卡片：发送/回复卡片、`card.action.trigger` 回调、仅发起人可操作。

不改：检索、模型 provider、既有轮次/run 状态机、工单五状态机。

## 2. 数据契约（迁移 `9a3c7f1b2d4e`）

`conversations` 新增：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| resolution | str? | `USER_CONFIRMED` / `AGENT_CONFIRMED` / `ASSUMED_TIMEOUT` |
| resolved_at / resolved_by | datetime? / str? | 解决时点与操作者（open_id / user id / system） |
| handoff_at / handoff_ref | datetime? / str? | 转人工时间；桥接线程 `chat_id:message_id` |
| reminder_count | int | 已发提醒次数，0–2 |
| last_reminded_at / next_reminder_at | datetime? | 提醒时点与下次扫描 |
| csat_requested_at | datetime? | 调查发起时间；解决周期内幂等 |
| csat_score / csat_comment / csat_submitted_at | int? / text? / datetime? | 评分 1–5 与反馈 |

`messages` 新增：

| 字段 | 说明 |
| --- | --- |
| reply_external_message_id | 回复某条飞书消息；用于提醒卡片、线程追问、桥接 |
| delivery_chat_id | 主动发送到某个群；用于网页转人工通知 |

索引：`(status, next_reminder_at)`。

不变式未变：6 张表、消息幂等、同会话唯一 COLLECTING/RUNNING、单轮次唯一未完结 run、
同会话唯一未关闭工单。

## 3. 公开接口

| 方法 | 路径 | 输入 | 输出 |
| --- | --- | --- | --- |
| POST | `/api/v1/chat/conversations/{id}/handoff` | `{reason?, category?, priority?}` | 201 `{conversation_id,ticket_id,handoff_at,status}` |
| POST | `/api/v1/chat/conversations/{id}/messages` | `{content}` | 201 `MessageDetail`（OUTBOUND/PENDING，转投线程） |
| POST | `/api/v1/chat/conversations/{id}/resolve` | `{csat_score?, csat_comment?, close_ticket?}` | 200 `ConversationSummary` |
| POST | `/api/v1/chat/conversations/{id}/csat` | `{score, comment?}` | 200 `ConversationSummary` |
| POST | `/api/v1/channels/feishu/events` | 消息事件或 `card.action.trigger` | 200 `{code:0}` |

`ConversationSummary` 新增 `resolution / resolved_at / handoff_at / reminder_count /
next_reminder_at / csat_requested_at / csat_score / csat_comment / csat_submitted_at`。

卡片动作 `value`：

```json
{"action": "resolve_confirm|need_help|close_confirm|snooze|csat_submit",
 "conversation_id": "conv_...", "score": 1}
```

只有 `conversation.owner_user_id == operator.open_id` 时执行；其他人忽略并记日志。

## 4. 状态与时序

```text
网页 handoff:
  ACTIVE web + 无未关闭工单
  -> ticket OPEN + conversation.handoff_at
  -> 发转人工卡片到 FEISHU_HANDOFF_CHAT_ID（默认工单群白名单第一个）
  -> 卡片发送返回 message_id -> handoff_ref = chat_id:message_id
  -> web ask() 返回 409；网页消息走 /messages 转投线程

桥接:
  线程内非发起人消息 -> outbound HUMAN, status SENT（网页直接读）
  线程内发起人消息   -> inbound USER, status RECEIVED
  重复 external_message_id 直接返回，不重复落库

解决:
  发起人 resolve / 卡片已解决 -> RESOLVED + USER_CONFIRMED -> 关工单 -> 发起 CSAT
  值班工单 RESOLVED          -> 会话 RESOLVED + AGENT_CONFIRMED -> 发起 CSAT
  T3 到期                    -> RESOLVED + ASSUMED_TIMEOUT -> 只关会话，工单不动

超时:
  T0 回答成功（群聊）: next_reminder_at = +REMINDER_MINUTES
  T1 到期: 提醒卡; reminder_count=1; next=+AUTO_CLOSE_HOURS
  T2 到期: 关闭确认卡; reminder_count=2; next=+CLOSE_GRACE_MINUTES
  T3 到期: ASSUMED_TIMEOUT
  工单 IN_PROGRESS 或会话 handoff_at 非空: 暂停提醒/自动关闭
```

重新打开（PATCH ACTIVE 或再次提问）：清空 `resolution / resolved_* / handoff_* / reminder_* /
csat_requested_at / csat_score / csat_comment / csat_submitted_at`，允许重新评价。

## 5. 配置

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `CONVERSATION_REMINDER_MINUTES` | 30 | T1 提醒 |
| `CONVERSATION_AUTO_CLOSE_HOURS` | 24 | T2 关闭确认 |
| `CONVERSATION_CLOSE_GRACE_MINUTES` | 120 | T3 前宽限 |
| `CSAT_ENABLED` | true | 满意度总开关 |
| `CSAT_MAX_AGE_DAYS` | 7 | 超过拒绝提交 |
| `FEISHU_HANDOFF_CHAT_ID` | 空 | 转人工通知群；空时取工单群白名单第一个 |

已同步 `.env.example` 与 `.env.production.example`。

## 6. 实现位置

| 文件 | 作用 |
| --- | --- |
| `feature_assistant/services/handoff_service.py` | 转人工、网页/线程双向桥接 |
| `feature_assistant/services/csat_service.py` | 发起/提交满意度 |
| `feature_assistant/services/reminder_service.py` | 两段式扫描与假定解决 |
| `feature_assistant/channels/feishu/cards.py` | 提醒/关闭/满意度/转人工卡片 JSON |
| `feature_assistant/channels/feishu/client.py` | `reply_card` / `send_card` |
| `feature_assistant/channels/feishu/delivery.py` | 卡片投递、线程根绑定、桥接目标 |
| `feature_assistant/channels/feishu/events.py` | 卡片动作、桥接入口 |
| `feature_assistant/services/conversation_service.py` | 解决归属、CSAT 接口、重开清理 |
| `feature_assistant/services/ticket_service.py` | 值班解决同步会话与 CSAT |
| `feature_assistant/services/run_service.py` | 回答成功后启动 T1 计时 |
| `feature_assistant/worker/run_worker.py` | 维护段调用 ReminderService |
| `feature_assistant/routers/chat.py`、`dependencies.py` | 新接口装配 |
| `migrations/versions/9a3c7f1b2d4e_*.py` | 新字段与索引 |

## 7. 限制

1. 飞书卡片 JSON 与 `card.action.trigger` 字段未联调；上线前必须在测试企业核对回调结构与
   卡片版本（v1/v2）。
2. 转人工通知发送失败时，工单已创建但 `handoff_ref` 为空，网页消息返回 409「线程尚未就绪」，
   需要人工重试或补发通知。
3. 满意度只保留最新一次；重新打开会清空上次评分，不保留历史评分明细。
4. 假定解决只关会话，不关工单；工单仍需值班处理。
5. 网页端没有前端，`csat_requested_at` 只提供数据，评价入口由后续前端实现。
6. 卡片回调的 toast/更新响应未实现，目前仅 ACK `{"code":0}`。

## 8. 实测状态

- `ruff check feature_assistant tests`：通过。
- `pytest`：**53 passed**（新增 12 个用例：转人工、桥接、满意度、超时、卡片权限、投递绑定）。
- `alembic upgrade head -> downgrade base -> upgrade head`：通过。
- `alembic check`：No new upgrade operations detected。
- 未实测：真实飞书租户的卡片渲染、按钮回调、转人工通知与线程回复链路。
