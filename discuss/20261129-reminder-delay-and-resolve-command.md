# 提醒延迟调整与显式解决命令

> 日期：2026-11-29
> 状态：已实现；`ruff` 全绿，`pytest` **108 passed**；无数据库迁移。
> 生产依据：日志中 `resolve_confirm` 与 `csat_submit` 均正常到达后端，确认不是飞书漏回执；原「回答后 30 分钟提醒」口径过早。

## 1. 范围

1. 群聊首次「问题解决了吗？」提醒从回答后 30 分钟改为默认 180 分钟（3 小时）。
2. 增加 120 分钟（2 小时）硬下限，避免旧环境配置 30 分钟时仍然过早提醒。
3. 新增显式解决命令：`/解决`、`@机器人 解决`、`@机器人 已解决`。
4. 不改数据库表、公开 HTTP API、卡片回调协议与后续 T2/T3 时序。

## 2. 行为契约

### 自动提醒

- AI 回答成功后，仅对 `ACTIVE` 且未转人工的群聊会话设置首次提醒时间。
- 实际延迟为 `max(120, CONVERSATION_REMINDER_MINUTES)` 分钟。
- 默认 `CONVERSATION_REMINDER_MINUTES=180`；旧环境显式配置 30 时实际按 120 执行。
- T2 仍在首次提醒后 `CONVERSATION_AUTO_CLOSE_HOURS`（默认 24 小时）触发，T3 宽限期不变。

### 显式解决

- 群聊中 `/解决` 可直接执行；自然语言「解决 / 已解决」必须 @ 机器人，避免普通讨论误关会话。
- 私聊中 `/解决`、`解决`、`已解决` 均可执行。
- 仅会话发起人且会话处于 `ACTIVE` 时生效。
- 执行后：会话置 `RESOLVED`、清空 `next_reminder_at`、取消未执行轮次、发起满意度；不创建新问题轮次。

## 3. 实现要点

- `Settings.effective_conversation_reminder_minutes` 统一约束首次提醒下限。
- `RunService.finish` 使用该有效值设置 `next_reminder_at`。
- 飞书事件入口复用 `ConversationService.end_session` 处理显式解决，确保证据、归属与 CSAT 行为和卡片「已解决」一致。

## 4. 限制与生产注意

- 旧 `.env.production` 不会被发布包覆盖；建议显式改为 `CONVERSATION_REMINDER_MINUTES=180`。
- 即使忘记修改，代码也会把旧值 30 提升到 120 分钟。
- 用户解决后再次 @ 机器人提问，仍按现有设计重新打开会话并启动新一轮计时。
- 既有 `dist/feature-assistant-deploy-20261129.zip` 不包含本轮改动，部署前需重新生成发布包。

## 5. 实测状态

- 新增用例验证默认 180 分钟与最低 120 分钟约束。
- 新增用例验证 `@机器人 解决` 后会话 `RESOLVED`、提醒清空、CSAT 已发起且不新增轮次。
- `.venv/Scripts/python.exe -m ruff check feature_assistant tests`：通过。
- `.venv/Scripts/python.exe -m pytest -q`：**108 passed, 2 warnings**；警告来自 `lark_oapi` 弃用提示。
- 尚未在真实飞书租户复测新命令；部署后发送 `@特征平台AI小助手 解决` 验证即可。
