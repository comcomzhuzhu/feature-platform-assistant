# 移除飞书固定群白名单：按机器人所在群工作

> 日期：2026-11-27
> 状态：已实现，`ruff` 全绿、`pytest` 88 passed；无迁移。

## 1. 背景

原实现用 `FEISHU_WORK_ORDER_CHAT_IDS` 维护固定工单群白名单，只有白名单群才允许
“发起人首条免 @ + 后续免 @”。实际流程是：

```text
用户在大群 @ 机器人
  → 机器人创建工单群（群名 工单-XXX，每天大量、群 ID 动态）
  → 工单群里有 AI 小助手、用户、值班同学
```

固定群 ID 无法提前配置，白名单机制不适用。

## 2. 决策

1. **删除 `FEISHU_WORK_ORDER_CHAT_IDS`**：配置项、事件判断、转人工兜底全部移除。
2. **触发范围 = 机器人所在的所有群**：机器人只能收到自己所在群的事件，群成员关系本身
   就是范围控制。
3. **任意群线程首条免 @**：线程首个发言者成为发起人；首条消息即使不 @ 也创建会话，
   ACTIVE 期间发起人的后续消息持续收集。
4. **其他人仍仅 @**：避免机器人介入同事讨论。
5. **`/收集` 任意群新线程可创建**：用于显式重开工单群的 AI 会话。
6. **转人工通知**：群聊在当前群提示；`FEISHU_HANDOFF_CHAT_ID` 仅作为 web 会话的兜底通知群。

## 3. 行为变化与代价

- 机器人加入的**任意群**，新线程首条非 @ 消息都会创建会话。
- 因此机器人只应加入业务大群和动态工单群；不要加入无关闲聊群。
- 大群里用户首条不 @ 也可能触发 AI；这是去掉固定白名单的代价。
- `FEISHU_WORK_ORDER_CHAT_IDS` 旧配置可保留在 `.env.production`（pydantic `extra="ignore"`），
  但建议删除。
- 群聊转人工不再依赖固定工单群；未配置 `FEISHU_HANDOFF_CHAT_ID` 时，web 转人工只建工单、
  不发群卡片。

## 4. 未实现（需要另行开发）

当前项目**没有创建飞书工单群的 API 逻辑**。如果“大群 @ → 机器人创建工单群”由其他系统完成，
本项目在机器人被拉入新群后即可按上述规则工作。

若希望本项目负责建群，需要新增：

- 飞书 `POST /im/v1/chats` 建群、邀请用户/值班；
- 工单群与会话关联（动态登记的 chat_id，而不是固定白名单）；
- 机器人发欢迎消息并初始化会话；
- 大群原会话与新群会话的迁移/关联。

## 5. 代码落点

| 内容 | 位置 |
| --- | --- |
| 删除配置字段 | `feature_assistant/common/settings.py` |
| 任意群首条免 @ | `feature_assistant/channels/feishu/events.py` 的 `_should_handle_event` |
| `/收集` 任意群创建 | `events.py` 的 `allow_create` |
| 转人工兜底群 | `feature_assistant/services/handoff_service.py` 的 `_handoff_chat_id` |
| 测试 | `tests/test_feishu_events.py` 新增任意群首条用例；`tests/conftest.py` 改用 `FEISHU_HANDOFF_CHAT_ID` |

## 6. 实测

- `ruff` 全绿；`pytest` **88 passed**。
- 覆盖：任意群首条非 @ 创建会话；非首条未 @ 且无会话仍忽略；转人工卡片改用显式通知群。
- 无数据库迁移。
