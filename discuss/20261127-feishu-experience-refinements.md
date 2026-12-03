# 飞书体验细化：👀 回执、折叠摘要、引用编号、trace 与指标

> 日期：2026-11-27
> 状态：已实现，`ruff` 全绿、`pytest` 87 passed；无新增迁移。
> 前置：[20261127-feishu-lifecycle-experience.md](20261127-feishu-lifecycle-experience.md)。
> 飞书字段依据：
> [表情枚举](https://open.feishu.cn/document/docs/docs/data-structure/emoji)、
> [折叠面板](https://open.feishu.cn/document/feishu-cards/card-json-v2-components/containers/collapsible-panel)、
> [获取用户信息](https://open.feishu.cn/document/server-docs/contact-v3/user/get)。

## 1. 范围

1. **👀 回执**：收到消息后的 reaction 从 `OK` 改为 `EYES`（👀），仍异步、失败静默。
2. **重试文案**：改为「第一次生成失败，正在重试（第 2/N 次），请稍候」。
3. **输入摘要折叠**：AI 回答卡片把“已综合 N 条消息”放进 `collapsible_panel`，
   默认折叠；单条消息不展示摘要（reply 已定位）。
4. **引用消息序号**：`RunService.load_inputs` 把 `turn_messages` 格式化为
   `1. 发送者：摘要` 传给模型；system prompt 要求用 `[序号]` 标注依据。
   折叠面板中的编号与模型看到的一致。
5. **多人 reply 发起人**：投递时优先 reply `conversation.owner_user_id` 的最后一条
   （`case` 排序），没有发起人消息时回退全局最后一条。
6. **发送者姓名**：新增 `FeishuClient.get_user_name`（通讯录 `contact/v3/users`），
   进程内缓存；未授权/失败回退 open_id。姓名用于 `messages.sender_name` 与摘要标注。
7. **长回答分段 + 引用链接**：回答卡片按空行拆成 ≤2000 字的多个元素；
   引用渲染为 `[标题](URL)` 可点击链接。**流式更新未实现**（模型当前非流式）。
8. **指标**：`feishu_ack_ms`、`collect_seconds`、`queue_seconds`、`generate_seconds`、
   `csat_score`、`turns_created` 等；`/api/v1/metrics` 返回 counters/timings/ratios
   （运行成功率、投递成功率、转人工率）。
9. **trace**：`GET /api/v1/chat/traces/{message_id}`，支持飞书 `message_id` 或内部消息 id，
   返回 `message → conversation → turn → run_ids → answer_message_id → input_message_ids`。

## 2. 公开接口

| 接口 | 变化 |
| --- | --- |
| `GET /api/v1/metrics` | 顶层返回 `counters` / `timings` / `ratios` |
| `GET /api/v1/chat/traces/{message_id}` | 新增，按消息追溯轮次与执行 |
| 飞书回答 | 卡片：折叠摘要 + 分段正文 + 引用链接 + 反馈按钮 |
| 飞书回执 | `EYES` 表情；`FEISHU_RECEIPT_REACTION_ENABLED=false` 可关 |

## 3. 实现要点

- `_schedule_receipt` 使用 `emoji_type="EYES"`；`add_reaction` 失败只记日志。
- `answer_card` 用 1.0 卡片 `collapsible_panel`（`expanded=false`），标题
  “已综合你的 N 条消息”，明细最多 1500 字；单条 `summary=""` 时不渲染。
- `_split_text` 按空行分段，单段超过 2000 字再硬切；引用最多 1500 字。
- `RunService.load_inputs` 与 `turn_messages.position` 对齐；`OpenAICompatibleChatModel`
  的 system prompt 要求用 `[序号]` 标注，禁止编造编号。
- 投递 target 排序：`case((sender_ref == owner, 0), else_=1)` 优先发起人，
  再按 `event_time/created_at` 倒序。
- `FeishuClient.get_user_name` 查询 `contact/v3/users/{open_id}?user_id_type=open_id`，
  读取 `data.user.name`；`events._resolve_sender_name` 缓存并回退。
- 指标样本用 `metrics.observe`；比率在 `snapshot()` 中计算，避免调用方重复实现。
- trace 只允许会话 owner 查询，跨用户 404。

## 4. 权限与配置

- `im:message.reaction`（或“发送、删除消息表情回复”）：👀 回执。
- `contact:user.base:readonly`（或“获取用户基本信息”）：姓名查询；未授权时显示 open_id。
- `FEISHU_RECEIPT_REACTION_ENABLED`：回执开关，默认 true。

## 5. 限制

- 流式更新卡片未实现：模型客户端仍是一次性返回；卡片在生成完成后一次发送。
- 姓名查询是事件处理链路中的一次外部调用；缓存后可忽略，首次可能增加几十毫秒。
- 指标为进程内计数，单实例、重启清零；多实例需换 Prometheus/外部分析。
- 折叠面板使用 1.0 卡片结构，需在测试企业核验渲染；如不支持可退回普通 `div`。
- `EYES` 表情需 reaction 权限；未授权时回执静默失败。

## 6. 实测

- `ruff` 全绿；`pytest` **87 passed**（新增 4 个：多人 reply 发起人、单条无摘要、
  输入编号、trace 端点；指标断言扩展到 timings/ratios）。
- 无新增迁移。
