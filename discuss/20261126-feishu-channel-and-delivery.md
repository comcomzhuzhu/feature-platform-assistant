# 2026-11-26 变更：飞书渠道接入、出站投递与会话生命周期

> **注**：本文的触发判定（`GROUP_FOLLOWUP_MINUTES` 10 分钟追问窗口）已被
> [20261126-thread-session-window.md](20261126-thread-session-window.md) 取代；
> 事件接入、投递重试与会话生命周期部分仍然有效。
>
> 关联：[DESIGN.md](../docs/DESIGN.md)、[20261126-channel-iteration-design.md](20261126-channel-iteration-design.md)
> 迁移：`cd2bb5bb5ef4_add_message_delivery_fields.py`（追加 messages 投递字段）

## 背景

模型 v2 落库后，后端已具备消息、轮次、attempt、引用与工单，但缺少渠道接入与投递闭环：
飞书事件进不来、机器人回答发不出去、会话没有生命周期接口、模型只有占位实现。
本次补齐这些不需要外部决策即可落地的部分。

## 变更内容

### 1. 飞书事件接入（新增 `channels/feishu`）

- `routers/channels.py`：`POST /api/v1/channels/feishu/events`
  - 支持 URL 校验（`challenge`）；
  - 配置 `FEISHU_VERIFICATION_TOKEN` 时校验 `header.token`；
  - 立即返回 200，业务处理放入 BackgroundTasks（满足 3 秒 ACK）；
  - 加密事件（`encrypt`）暂不支持，明确返回 400。
- `channels/feishu/events.py`：
  - 解析 `im.message.receive_v1`，只处理用户文本消息；
  - 去掉 @ 占位符，群聊 `external_ref = chat_id:thread_root`，私聊为 `chat_id`；
  - 触发条件：@机器人，或在 `GROUP_FOLLOWUP_MINUTES` 内且机器人刚回答过该用户（非 @ 追问）；
  - 以 `message_id` 作为入站幂等键，交给 `ConversationService.ask`。
- 权限前提：只收 @ 消息需常规权限；收非 @ 追问消息需要敏感权限 `im:message.group_msg`。

### 2. 出站投递与重试

- `channels/feishu/client.py`：`FeishuClient` 获取 tenant token 并调用
  `POST /im/v1/messages/{message_id}/reply`（文本消息）。
- `channels/feishu/delivery.py`：`DeliveryService`
  - 扫描 OUTBOUND `PENDING/FAILED` 且未达重试上限的消息；
  - 回复到该轮次第一条入站消息的线程；回答后附引用标题/版本/链接；
  - 成功置 `SENT`；失败累加 `delivery_attempts`，按 `DELIVERY_RETRY_DELAY_SECONDS` 退避；
  - `build_delivery_service` 在未配置飞书凭据时返回 None，worker 跳过投递。
- `RunWorker.run_once` 维护阶段新增投递尝试。
- messages 新增 `delivery_attempts` / `next_delivery_at` 字段与索引。

### 3. 会话生命周期

- `PATCH /api/v1/chat/conversations/{id}/status`：ACTIVE / RESOLVED / CLOSED。
- 允许流转：ACTIVE -> RESOLVED/CLOSED；RESOLVED -> ACTIVE/CLOSED；CLOSED 终态。
- 关闭会话时把 COLLECTING/QUEUED 轮次置 CANCELLED，并取消其 QUEUED run；RUNNING 由结算丢弃。

### 4. 真实模型装配（OpenAI 兼容）

- `OpenAICompatibleChatModel`：调用 `{MODEL_BASE_URL}/chat/completions`，
  注入系统提示、历史问答与引用上下文，返回 `AssistantReply`，引用仍为本次检索结果。
- `MODEL_PROVIDER=openai_compatible` 时必须配置 `MODEL_API_KEY`；否则启动装配报错。
- 检索仍为 placeholder；真实检索接入后保持同一 AnswerService 校验链路。

## 配置

新增：`GROUP_FOLLOWUP_MINUTES`、`MAX_DELIVERY_ATTEMPTS`、`DELIVERY_RETRY_DELAY_SECONDS`、
`FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_VERIFICATION_TOKEN`、`FEISHU_BOT_OPEN_ID`、
`FEISHU_API_BASE`、`MODEL_BASE_URL`、`MODEL_API_KEY`、`MODEL_NAME`、`MODEL_TIMEOUT_SECONDS`。

## 验证

- `python -m pytest`：**35 passed**。
- 新增用例：URL 校验、@ 触发入库、非 @ 忽略、追问窗口、事件幂等、投递成功/失败退避、
  会话生命周期与关闭取消、模型 provider 装配。
- 迁移 `upgrade -> downgrade base -> upgrade` 与 `alembic check` 通过。

## 仍缺

- 飞书事件加密（Encrypt Key）与签名校验；
- 交互卡片（引用卡片、反馈按钮、转工单按钮）与流式更新；
- 真实检索与知识源登记；
- 值班同学读取会话的角色权限；
- 指标、离线评测、信任层、SSO、前端。
