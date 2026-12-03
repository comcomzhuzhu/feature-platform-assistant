# Turn 输入消息快照：告知用户这次回答覆盖了哪几条消息

> 日期：2026-11-27
> 状态：已实现，`ruff` 全绿、`pytest` 74 passed；迁移 `d8f2a4c6b1e9` 往返与 `alembic check` 通过。

## 1. 背景与目标

群聊粘性窗口会把多条碎片消息合并成一个 Turn。此前数据上可以通过
`messages.turn_id` 还原，但用户侧只看到一条 reply，不知道这次回答具体针对哪几条。

本次把“输入消息集合”固化成 Turn 的不可变快照：

- 数据：新增 `turn_messages` 关联表，记录顺序、发送者与摘要；
- API：`TurnDetail.input_messages` 直接返回；
- 飞书：回答正文前展示“回复你的消息 / 已综合你的 N 条消息”摘要；
- reply 目标从第一条入站消息改为**最后一条**，更符合聊天习惯，线程根不变。

## 2. 数据契约（迁移 `d8f2a4c6b1e9`）

`turn_messages`：

| 字段 | 说明 |
| --- | --- |
| id | `tm_...` |
| turn_id | FK `turns.id`，`ON DELETE CASCADE`，索引 |
| message_id | FK `messages.id`，`ON DELETE CASCADE`，索引 |
| position | 本轮内顺序，从 1 开始 |
| sender_ref / sender_name | 发送者（多人同窗时用于标注） |
| excerpt | 封口时截断的摘要（80 字 + `…`） |
| created_at | naive UTC |

唯一：`UNIQUE(turn_id, message_id)`。

不变式：封口时与 `merged_question` 使用**同一份非空入站消息列表**，顺序一致；
一条消息在同一 Turn 内只出现一次。`messages.turn_id` 保留作为反向索引，
`turn_messages` 是快照，不随消息后续变化。

## 3. 公开接口与行为

- `GET /api/v1/chat/turns/{id}`、`GET /api/v1/chat/conversations/{id}`：
  Turn 增加 `input_messages: [{message_id, position, sender_ref, sender_name, excerpt}]`。
- 飞书回答投递文本：

```text
已综合你的 3 条消息：
1. 请问 user_gender 是什么
2. 它的单位是什么
3. 离线表里也有吗

【回答正文】
引用：
- ...
```

- 单条消息：`回复你的消息：` + 1 条摘要。
- 多人同窗：每条摘要前加 `{sender_name 或 sender_ref}：`。
- 最多展示 5 条，其余写 `……等共 N 条`。
- 只有 AI 回答（存在对应 run）才加摘要；转人工告知、提醒、卡片消息保持原样。
- 飞书 reply 目标改为该 Turn 最后一条入站消息（按 `event_time` 回退 `created_at`）。

## 4. 代码落点

| 内容 | 位置 |
| --- | --- |
| 表定义 | `feature_assistant/models/models.py` 的 `TurnMessage` |
| 封口写快照 | `RunService.close_collecting_turns` |
| API 契约 | `feature_assistant/schemas.py` 的 `TurnInputMessage` / `TurnDetail` |
| 飞书渲染 | `feature_assistant/channels/feishu/delivery.py` 的 `_render_input_summary` / `_render_text` |
| reply 目标 | `DeliveryService.deliver_pending` |

## 5. 限制

- 只对**新封口**的 Turn 写入快照；历史 Turn 没有 `turn_messages`，不会回溯补写。
- `excerpt` 截断到 80 字，长消息在回复摘要里只展示开头。
- 超过 5 条只列前 5 条，总数仍显示。
- `turn_messages` 与 `messages.turn_id` 冗余；前者是快照，后者是反向索引，二者用途不同。
- reply 到最后一入站消息后，飞书线程根仍由 `root_id` 维护，会话归属不变。

## 6. 实测

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant tests
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic downgrade -1
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic check
```

- `ruff` 全绿；`pytest` **74 passed**（新增 `tests/test_turn_messages.py` 4 个用例）。
- 覆盖：封口快照顺序、多人发送者标注、摘要截断、API 暴露、飞书摘要渲染、reply 最后一条。
- 迁移往返成功，`alembic check` 输出 `No new upgrade operations detected`。
