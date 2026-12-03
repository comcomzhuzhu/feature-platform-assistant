# 飞书生命周期与体验加固：撤回、暂停、回执、反馈、指标

> 日期：2026-11-27
> 状态：已实现，`ruff` 全绿、`pytest` 83 passed；迁移 `f1a3b5c7d9e2` 往返与 `alembic check` 通过。
> 飞书官方字段依据：
> [撤回消息事件](https://open.feishu.cn/document/server-docs/im-v1/message/events/recalled)、
> [添加消息表情回复](https://open.feishu.cn/document/server-docs/im-v1/message-reaction/create)。

## 1. 范围

按优先级落地 7 项：

1. **BOT_OPEN_ID 未配置不再误触发**：只有 mention 的 open_id 等于配置值才算 @ 机器人；
   未配置时任何 @ 都不触发，避免群里 @ 同事被 AI 抢答。
2. **撤回事件**：订阅 `im.message.recalled_v1`，把对应入站消息置 `RECALLED`；
   未封口 Turn 合并时跳过，全部撤回则 Turn 取消。编辑事件飞书未提供公开订阅，**暂不处理**。
3. **转人工图片桥接**：非文本消息先尝试 `relay_group_message`，命中转人工线程时
   以 `[图片]/[文件]/[语音]/...` 占位写回网页，不再只回“暂不支持”。
4. **自动转人工后暂停群聊 AI**：`ConversationHandedOffError`；飞书入口落库原消息 +
   “会话已转人工，发送 /收集 可恢复 AI”提示并返回 200；`/收集` 清空 `handoff_at`。
5. **多 Turn 领取按 `first_message_at`**：`claim_next` 排序改为
   `coalesce(turn.first_message_at, turn.created_at)`，事件乱序到达仍按用户真实顺序执行。
6. **回执、失败提示、反馈按钮**：
   - 收到消息异步加 `OK` 表情回执（`POST /im/v1/messages/{id}/reactions`），失败静默；
   - 第一次生成失败且还会重试时发一条“正在重试”提示；
   - AI 回答改为卡片：摘要 + 正文 + 引用 + “有帮助/没帮助”按钮；
   - 新增 `messages.feedback`（迁移 `f1a3b5c7d9e2`），卡片回调写回 UP/DOWN。
7. **指标与 trace**：`/api/v1/metrics` 返回进程内计数；`finish` 记录
   run/turn/attempt/耗时日志；关键事件、投递、转人工、失败的计数点已接入。

## 2. 数据契约

- `MessageStatus` 新增 `RECALLED`（字符串枚举，无迁移）。
- `messages.feedback`：`String(20)` 可空，取值 `UP` / `DOWN`；迁移 `f1a3b5c7d9e2`。
- `Turn.first_message_at` 继续使用飞书 `event_time`，本次只改领取排序。
- `turn_messages` 不变；撤回消息不写入快照。

## 3. 行为与配置

| 项 | 行为 |
| --- | --- |
| 未配置 `FEISHU_BOT_OPEN_ID` | 群聊 @ 不触发；仅白名单新线程首条、发起人非 @ 可触发 |
| 撤回 | 入站消息 `status=RECALLED`；未封口 Turn 合并时跳过 |
| 转人工线程非文本 | 写回网页占位文本，`sender_type=HUMAN`（发起人则为 USER） |
| 自动转人工 | 群聊暂停 AI；`/收集` 清 `handoff_at` 并恢复 |
| 回执 | 默认开启；`FEISHU_RECEIPT_REACTION_ENABLED=false` 可关闭；需要表情回复权限 |
| 失败提示 | 只在第 1 次失败且还会重试时发一次 |
| 反馈 | 仅会话发起人可点；写入回答消息 `feedback` |
| 指标 | `/api/v1/metrics`，单实例、重启清零 |

## 4. 限制

- 飞书没有公开的“消息编辑”事件（只有编辑 API），编辑内容无法实时同步；
  如需处理只能定时拉取或忽略。
- 回执依赖 `POST /im/v1/messages/{id}/reactions` 权限，未授权时静默失败。
- 多人姓名仍优先 `sender_name`；飞书事件默认不带姓名，未接通讯录时显示 open_id。
- 指标为进程内计数，多实例各自统计，不聚合；生产接 Prometheus 时替换 `common/metrics.py`。
- 卡片回答正文截断 4000 字、引用 1500 字，超出部分仍以数据库全文为准。
- 撤回只影响未封口 Turn；已生成/已投递的回答不会追溯修改。

## 5. 实测

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant tests
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic downgrade -1
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic check
```

- `ruff` 全绿；`pytest` **83 passed**（新增 `tests/test_feishu_lifecycle.py` 9 个用例）。
- 覆盖：未配置 BOT_OPEN_ID、撤回过滤/全部撤回、图片桥接、转人工暂停与 `/收集` 恢复、
  按 `first_message_at` 领取、重试提示、反馈卡片与回调、指标端点。
- 迁移 `f1a3b5c7d9e2` 往返成功，`alembic check` 输出 `No new upgrade operations detected`。
