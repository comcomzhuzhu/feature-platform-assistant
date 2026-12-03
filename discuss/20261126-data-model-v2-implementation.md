# 2026-11-26 变更：数据模型 v2 落库

> 关联设计：[DESIGN.md](../docs/DESIGN.md) 第 6 节、[20261126-data-model-redesign.md](20261126-data-model-redesign.md)
> 迁移：`52d84575eeb7_initial_schema_v2_six_tables.py`（基线重建）
> 后续调整：同日已把 10 张表精简为 6 张，见 [20261126-model-trim-to-six.md](20261126-model-trim-to-six.md)；
> 本文记录最终 6 表版本的落库结果。

## 背景

设计文档 v3 已完成数据与会话模型重新设计（脱离 EcommerceAssistant，参考 OpenAI Assistants /
Temporal / Chatwoot / Intercom / Zammad / FastGPT），但代码仍是旧四表。本次把目标模型真正落库，
并同步改造服务、worker、路由、测试与文档。

## 变更内容

### 1. 数据模型（6 张表）

| 表 | 说明 |
| --- | --- |
| conversations | `channel` / `external_ref` / `owner_user_id` / ACTIVE-RESOLVED-CLOSED |
| messages | 逐条消息、`external_message_id` 幂等、投递状态 |
| turns | COLLECTING / QUEUED / RUNNING / …；`merged_question`、`collect_until`、`client_request_id` |
| runs | 1:N attempt；`available_at`、`locked_until`、`answer_message_id` |
| tickets | category / priority / status / resolution / 关联 conversation-turn-message |
| citations | 引用快照（来源、doc_version、snippet、rank） |

参与者从 messages 派生；`run_steps`、`knowledge_sources` / `knowledge_documents` 暂不建表，
功能落地时迁移新增（见精简文档）。

关键索引（部分唯一）：

- `(conversation_id, external_message_id)` 非空唯一：入站幂等；
- `(conversation_id, client_request_id)` 非空唯一：web 提交幂等；
- `(conversation_id) WHERE status='COLLECTING'`、`WHERE status='RUNNING'`：会话内串行；
- `(turn_id, attempt_no)` 唯一 + `(turn_id) WHERE status IN ('QUEUED','RUNNING')`：单活跃 attempt；
- `(conversation_id) WHERE status IN ('OPEN','IN_PROGRESS','WAITING_USER')`：单活跃工单。

### 2. 服务与 worker

- `ConversationService`：入站消息落库、web latest-wins 作废、群聊 COLLECTING 合并、会话/轮次查询。
- `RunService`：关闭到期 COLLECTING、回收过期 RUNNING（`EXPIRED` + 下一次 attempt）、
  CAS 领取（同会话唯一 RUNNING）、上下文组装（最近 10 轮完整问答）、结算（回答消息 + citations）。
- `AnswerService`：新增生成后校验——空回答、引用不在本次检索结果中都会抛错。
- `RunWorker.run_once`：维护（收集窗口/租约）→ 领取 → 生成 → 结算。
- `TicketService`：新字段、状态白名单、同会话唯一未关闭工单。
- `schemas`：`AskRequest` 支持 channel/external id/sender；`TurnDetail` 返回 messages/runs/citations。

### 3. 路由

- `POST /api/v1/chat/messages` 接受渠道字段；响应新增 `message_id`，`run_id` 在 COLLECTING 阶段为空。
- 轮次/会话详情返回逐条消息、全部 attempt 与引用。
- 工单接口适配 priority / assignee / resolution / message_id。

### 4. 迁移

- 旧初始 revision 已删除，改为基线重建 `52d84575eeb7_initial_schema_v2_six_tables.py`。
- 项目尚未上线，`data/` 仅有验证数据；**升级前删除旧开发库**（或 `downgrade base` 后重新 upgrade）。
- `alembic upgrade head` -> `downgrade base` -> `upgrade head` 与 `alembic check` 均已验证。

## 实现取舍与偏差

1. **提交幂等键落在 turns**：`UNIQUE(conversation_id, client_request_id)`（设计原文写 owner，
   实现按会话维度更直接；web 一个用户一个活跃会话，效果等价）。
2. **COLLECTING 提交后的 run 立即可领取**：`available_at` 使用真实当前时间，
   避免补扫传入未来时间导致 run 不可领取。
3. **出站投递状态**：web 直接 `SENT`；飞书 `PENDING`，由后续新增的投递服务发送后置 `SENT`
   （渠道层已在同日后续变更中补齐，见 feishu-channel-and-delivery）。
4. **run_steps / 知识源表**：不预建；做步骤轨迹或真实检索时通过新迁移新增。
5. **参与者**：从 messages 的 `sender_type` / `sender_ref` 派生，不单独建表；值班同学读取权限待做。

## 验证

- `python -m pytest`：**22 passed**。
- 覆盖：消息幂等、COLLECTING 合并、会话串行、attempt 重试/退避、租约 EXPIRED、web 作废、
  引用校验/落库、工单状态机与唯一性、归属、迁移一致性、CORS。
- 启动冒烟：web 提问 -> `COMPLETED`（2 消息 / 1 run）；飞书入参 -> `COLLECTING` -> 窗口到期 -> `COMPLETED`。

## 涉及文件

- 重写：`models/enums.py`、`models/models.py`、`schemas.py`、`services/conversation_service.py`、
  `services/run_service.py`、`services/answer_service.py`、`services/ticket_service.py`、
  `worker/run_worker.py`、`tests/conftest.py` 及全部测试文件。
- 新增：`migrations/versions/52d84575eeb7_initial_schema_v2_six_tables.py`、`tests/test_feishu_collect.py`、
  `tests/test_run_attempts.py`、`tests/test_citations.py`、`tests/test_tickets.py`。
- 删除：旧 `migrations/versions/74ad38db1b9a_initial_schema.py`、`tests/test_worker_resilience.py`。
- 配置：`GROUP_COLLECT_SECONDS` 新增（默认 30）。
