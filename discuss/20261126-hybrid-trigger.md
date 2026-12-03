# 2026-11-26 变更：飞书混合触发策略

> **状态：已被取代**。触发策略现为「白名单工单群发起人免 @ + 其他人仅 @ + 线程级 session window
> （30 秒静默）」，见 [20261126-thread-session-window.md](20261126-thread-session-window.md)。
> 本文保留当时的问题记录（连续追问被丢弃）与结束指令设计，不再作为现行口径。
>
> 关联：[DESIGN.md](../docs/DESIGN.md) §4.2、[20261126-channel-iteration-design.md](20261126-channel-iteration-design.md) §5.1

## 决策

群内机器人采用**混合触发**，不做全量响应：

1. **@机器人**：始终触发；
2. **追问窗口**：同一线程、同一提问者（`conversation.owner_user_id`）、会话 ACTIVE，
   且机器人最近一次回答在 `GROUP_FOLLOWUP_MINUTES`（默认 10 分钟）内，免 @；
3. **其他参与者**：仍需 @，避免机器人介入同事讨论；
4. **结束指令**：提问者发送「结束 / 结束会话 / 不用了 / 停止」关闭追问窗口；
5. **监听 ≠ 响应**：是否接收全量群消息取决于敏感权限 `im:message.group_msg`，
   非触发消息不进入问答链路。

## 修复的问题

原 `is_follow_up` 要求「用户上一条消息早于机器人回答」，导致：

- 机器人回答后第一条追问通过；
- 第二条连续追问被判定为非追问而丢弃。

现改为只判断「会话 ACTIVE + 提问者匹配 + 机器人最近回答在窗口内」，
连续追问会正常进入同一个 COLLECTING 轮次。

## 实现

- `ConversationService.is_follow_up`：去掉上一条用户消息时间约束；增加会话状态与 owner 校验。
- `ConversationService.end_session`：结束指令置会话 `RESOLVED` 并取消 COLLECTING/QUEUED 轮次。
- `process_feishu_event`：结束指令优先处理；RESOLVED 后非 @ 不再触发；再次 @ 会重新开启。
- 新增测试：连续追问、其他参与者非 @ 忽略、结束指令与 @ 重开。

## 验证

- `python -m pytest`：**38 passed**。
- `python -m ruff check feature_assistant tests`：All checks passed。

## 未做

- 「回复机器人消息」按消息级 reply 精确识别：需要保存机器人回复的 Feishu message_id；
  当前由同线程 + 追问窗口覆盖。
- 追问窗口总时长上限：当前按机器人最近回答滑动续期，未设会话总时长上限。
