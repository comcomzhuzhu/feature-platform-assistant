# 2026-12-05：工单发起人改用 union_id 识别

> 范围：飞书建群回调、工单/会话身份字段、群消息免 @、卡片与工单只读查询。
> 依据：[20261202-ticket-group-binding-design.md](20261202-ticket-group-binding-design.md) 的增量修正。
> 不含：网页转人工（P2）、值班同学免 @、群主/首条消息推断发起人、历史身份回填。

## 1. 背景与决策

平台机器人 bot1 与工单群 AI 助手 bot2 可能是不同飞书应用。同一用户在不同应用中的 `open_id` 不同，
仅比较回调 `initiator_open_id` 与消息 `sender.open_id` 会导致发起人免 @ 和卡片鉴权失效。

本次确定：

1. `union_id` 是同一应用服务商主体下跨应用识别发起人的权威标识；`open_id` 保留用于审计与兼容。
2. bot1 建群成功后通过签名回调写入：`chat_id`、requester `union_id/open_id/name`、
   值班同学 `union_id` 列表、群名与精确建群时间。
3. `chat_id` 是 bot1 与 bot2 关联同一工单群的键。
4. 值班同学名单只存储、审计和展示，**不享有免 @**；值班同学与其他成员一样必须 @ 机器人。
5. 不查询群主、不转让群主，也不从首条消息推断发起人。
6. 历史数据不回填：历史 Ticket/Conversation 的 `*_union_id` 为 NULL 时回退原 open_id 比较。

前置条件：bot1、bot2 必须属于同一应用服务商主体，`union_id` 才一致；若不属于，需要改用同租户
`user_id` 或统一账号映射。真实租户的跨应用 ID 与 `chat_id` 一致性仍需联调确认。

## 2. 公开接口

`POST /api/v1/internal/feishu/ticket-groups/bind`

请求字段：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `chat_id` | 是 | 工单群唯一 ID |
| `initiator_union_id` | 是 | 发起人 union_id，最长 64 |
| `initiator_open_id` | 是 | 发起人的 bot1 应用内 open_id，保留审计/兼容 |
| `requester_name` | 否 | 发起人姓名，仅存储/展示 |
| `oncall_union_ids` | 否 | 值班同学 union_id 列表；服务端去空白、去重，最多 100 项 |
| `group_name` | 否 | 群名；存在时同步覆盖 Ticket.summary |
| `group_created_at` | 是 | bot1 建群时间；带时区输入统一转 naive UTC |
| `create_uuid` / `event_id` | 否 | 追踪字段，沿用原契约 |

响应新增 `requester_union_id`；原有 `ticket_id`、`conversation_id`、`bind_status`、`owner_user_id` 不变。

回调仍使用 HMAC-SHA256 + timestamp + nonce。重复回调幂等：

- 原 requester union 与新值冲突：保留原值并记录告警；
- 历史 BOUND 工单缺少 union：允许同一回调补全 Ticket 与 Conversation；
- `requester_name`、`oncall_union_ids`、`group_created_at` 可用后续回调补全/刷新；
- 不修改会话的 open_id owner，不改变工单归属。

工单只读接口 `GET /api/v1/tickets`、`GET /api/v1/tickets/{id}` 的 `X-User-Id`/JWT `sub`
可匹配 `owner_user_id` 或 `requester_union_id`。

## 3. 数据契约

新增迁移：`f6b7c8d9e0a1_ticket_requester_union_identity`（down revision `e1a2b3c4d5f6`），仅 DDL：

- `conversations.owner_union_id String(64) NULL` + 普通索引；
- `tickets.requester_union_id String(64) NULL`；
- `tickets.requester_name String(128) NULL`；
- `tickets.oncall_union_ids JSON NULL`；
- `tickets.group_created_at DateTime NULL`；
- `messages.sender_union_id String(64) NULL` + 普通索引；
- `turn_messages.sender_union_id String(64) NULL`。

不修改已发布历史 revision，不做数据回填。新绑定由回调写入完整身份；旧记录在缺少 union 时按
`owner_user_id/sender_ref` 的 open_id 回退。

## 4. 行为变化

消息事件解析 `event.sender.sender_id.union_id`，卡片操作解析 `event.operator.union_id`。
`AskRequest`、`MessageDetail`、`TurnInputMessage`、`ConversationSummary`、`TicketDetail`
增加对应 union 字段；入站消息与输入快照持久化 `sender_union_id`。

群聊非 @ 触发：

```text
if mentioned_bot:
    collect
elif conversation.status == ACTIVE and is_owner:
    collect
else:
    ignore
```

`is_owner`：会话与事件都有 union_id 时比较 union；任一缺失时回退 open_id。
`Ticket.oncall_union_ids` 不参与触发判断。

同步适配：`/收集`、文本问答、非文本提示、CLOSED/HANDOFF 提示、卡片解决与 CSAT、
旧网页—飞书桥接的发起人识别，以及回复目标“优先发起人最后一条消息”的排序。

删除未被使用的全局配置 `FEISHU_TICKET_GROUP_ONCALL_OPEN_IDS`；值班名单改为工单级 union 字段。

## 5. 限制

- 未做真实飞书租户联调；需确认两个机器人的 union_id 属于同一主体、消息和卡片事件均返回该字段。
- `union_id` 缺失时回退 open_id，只适用于同应用或历史数据；跨应用新事件必须携带 union_id。
- 工单查询的 union 匹配只是身份字符串匹配，不构成完整 SSO/角色 ACL。
- 值班同学仍需 @ 机器人；值班角色权限、工单分派和管理接口未实现。
- PostgreSQL 下新 JSON 字段与索引尚未做真实实例验证。

## 6. 实测状态（2026-12-05）

- `ruff check feature_assistant tests`：通过。
- 内存 SQLite 执行完整 `alembic upgrade head -> downgrade base -> upgrade head`：通过。
- 工单绑定、飞书事件、生命周期、桥接/CSAT、工单查询与迁移一致性：最终一轮 **56 passed / 2 failed**；
  2 个失败均为既有的 `RunDetail.diagnostics` 不接受 ORM `NULL`（`test_recalled_message_excluded_from_merge`、
  `test_retry_notice_created`），与本次身份改动无关，未在本轮扩大修复。此前临时接受 `None` 时，
  相关生命周期/收集用例曾全部通过。
- 全量测试（排除文件库迁移往返）：**351 passed / 51 failed**；失败集中在既有 Agent 工具与模型
  deadline 测试（`DEADLINE_EXCEEDED` / `MODEL_DEADLINE_EXCEEDED`），与本次改动路径无关，未在本轮修复。
- 当前沙箱对文件 SQLite 的最小“建表后建索引”即可复现 `no such table`，因此常规文件库 pytest 与
  文件库迁移往返需在沙箱外执行；本轮使用共享内存 SQLite 完成上述验证。

## 7. 增量（2026-12-05 Qoder 评审整改）

评审原文：[review/20261205-qoder-union-identity-and-disambiguation-review.md](../review/20261205-qoder-union-identity-and-disambiguation-review.md)；
逐条核对与整改：[20261205-qoder-review-remediation.md](20261205-qoder-review-remediation.md)。本节只追加，不改写上文。

本文件相关条目的处置：

- **绑定并发与冲突覆盖（原 A-P1-1）**：`bind_ticket_group` 改为 `SELECT ... FOR UPDATE` + `populate_existing`；
  重复回调只补空值，不再覆盖 `group_name / summary / requester_name / oncall_union_ids / group_created_at`；
  历史 BOUND 工单补 `requester_union_id`（及会话 `owner_union_id`）只允许同一 `open_id` 的回调。
- **发起人优先排序（原 A-P2-1/A-P2-2）**：`delivery.py`、`reminder_service._reply_target`、
  `handoff_service` 两处回复目标都改为「发起人优先」，且只对非空身份生成比较条件
  （`owner_union_id` 为 NULL 时不再编译成 `IS NULL`）。
- **长度校验（原 A-P2-3）**：`AskRequest.sender_ref` / `sender_union_id` 增加 `max_length=64`。
- **索引（原 A-P2-4）**：新迁移 `a1c2d3e4f5b6` 为 `tickets.requester_union_id` 建普通索引。
- **§5 限制补充**：
  - 事件入口信任假设未收紧：明文事件不做签名校验、`FEISHU_VERIFICATION_TOKEN` 为空即跳过校验；
    `union_id` 不是凭证且会经 `TicketDetail.requester_union_id` / `MessageDetail.sender_union_id` 回显，
    因此「谁能冒充发起人」仍取决于入口可信（是否公网暴露、是否配置 token/encrypt key）。
  - 绑定并发只在 PostgreSQL 上有行锁保证；SQLite 忽略 `FOR UPDATE`。
  - 工单只读接口在默认 `auth_mode=dev_header` 下，调用方填入目标 `union_id` 即可列出其已绑定工单；
    切到 `jwt` 也没有映射能证明 `sub` 就是 union_id。
- **§6 实测数字已过期**：本轮在沙箱外跑通完整 `pytest`（420 passed / 0 failed），
  上文「56 passed / 2 failed」「351 passed / 51 failed」的失败已全部归因并修复，详见整改文档 §4。
