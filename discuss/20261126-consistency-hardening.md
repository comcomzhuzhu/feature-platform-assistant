# 一致性加固：失败自动转人工 + 原子封口 + 落库后 ACK + 作废回答拦截

> 日期：2026-11-26
> 状态：已实现，`ruff` 全绿、`pytest` 60 passed；**未做飞书测试企业联调**。
> 设计依据：[DESIGN.md §3.4 / §5.3 / §5.4](../docs/DESIGN.md)、
> [20261126-handoff-csat-reminder-implementation.md](20261126-handoff-csat-reminder-implementation.md)。

## 1. 范围

本次修复四类一致性缺口：

1. **重试耗尽自动转人工**：模型连续失败达到 `MAX_ATTEMPTS` 后，建工单、置转人工、通知工单群，
   并给用户一条告知消息。
2. **收集窗口原子封口**：关闭窗口与追加消息改为同一行上的条件 UPDATE，二者互斥。
3. **飞书事件先落库再 ACK**：落库失败返回 500，让飞书按至少一次语义重试；幂等不变。
4. **作废回答拦截 + 上下文继承**：投递前检查轮次状态；`SUPERSEDED` 的问题带入下一轮上下文。

不改：表结构（仅新增字符串枚举值 `MessageStatus.CANCELLED`）、run 状态机、检索与模型实现。

## 2. 公开接口与行为

接口无新增或签名变更，仅行为调整：

| 接口 | 变化 |
| --- | --- |
| `POST /api/v1/channels/feishu/events` | 校验后**同步**处理到落库再回 200；处理异常返回 500；不再使用 `BackgroundTasks` |
| 失败结算（worker 内部） | 第 `MAX_ATTEMPTS` 次失败后自动转人工；`web` 会话随后 `POST /messages` 返回 409 |
| 出站投递（worker 内部） | 轮次 `SUPERSEDED` / `CANCELLED` 的消息置 `CANCELLED`，不再发送 |

自动转人工产生的两条消息：

- 用户告知：`direction=OUTBOUND / sender_type=BOT`，内容含「已转人工」与工单号；
  `web` 直接 `SENT`；飞书 `PENDING` 并 `reply` 到该轮首条入站消息。
- 群通知：`content_type=CARD`，`delivery_chat_id=FEISHU_HANDOFF_CHAT_ID`（缺省取工单群白名单第一个）；
  会话本身就在该群时跳过，避免重复。

## 3. 实现要点

### 3.1 失败自动转人工

`RunService.finish` 的 `error` 分支在 `attempt_no >= max_attempts` 时调用
`HandoffService.escalate`（与手动 handoff 共用 `_apply_handoff`）：

- 复用同会话未关闭工单，否则新建 `category=OTHER / priority=HIGH`；
- 写 `conversation.handoff_at`，取消该会话其余 `COLLECTING / QUEUED` 轮次；
- 投递通知卡片；工单与告知消息在同一事务内提交。

### 3.2 收集窗口原子封口

- 封口：`UPDATE turns SET status='QUEUED', collect_until=NULL
  WHERE id=? AND status='COLLECTING' AND collect_until<=now`，`rowcount==1` 才读取消息合并。
- 追加：`UPDATE turns SET message_count=message_count+1, collect_until=? 
  WHERE id=? AND status='COLLECTING'`；失败说明窗口已封口，改为新建轮次。
- 新建遇到唯一索引冲突时用 SAVEPOINT 回滚并重试挂到并发创建出的窗口，不污染外层事务。

两种交错只有一方成功：追加先成功 → 封口条件不满足跳过；封口先成功 → 追加拿不到
`COLLECTING` 新建轮次。不会出现「消息挂在 turn 上但没进 merged_question」。

### 3.3 落库后 ACK

`routers/channels.py` 直接 `await process_feishu_event(...)`：一条消息的会话、轮次、入站消息
在返回 200 前已提交。异常转成 500，飞书重试；重复投递由
`UNIQUE(conversation_id, external_message_id)` 与 `_find_duplicate` 保证幂等。

### 3.4 作废回答与上下文

- `deliver_pending` 用 `outerjoin(turns)` 取 `turn.status`；`SUPERSEDED / CANCELLED` 的消息
  置 `CANCELLED` 并跳过发送。`FAILED` 轮次不拦截，保证自动转人工的告知消息能发出去。
- `load_history` 额外纳入 `SUPERSEDED` 轮次，只追加 `Q: 问题`，不带废弃回答；
  保证网页 latest-wins 后「那它的字段呢」这类追问有指代。

## 4. 限制

- 自动转人工后只有网页会话暂停 AI；群聊仍可继续提问，由值班在原线程接管。
- 未配置 `FEISHU_HANDOFF_CHAT_ID` / 工单群白名单时只建工单并告知用户，不发群通知卡片。
- `expire_stale_runs` 的租约过期耗尽仍只置 `FAILED`，不自动转人工（后续可复用 `escalate`）。
- 条件 UPDATE 的正确性依赖单写者语义；多实例并发仍需 PostgreSQL 下实测锁等待与死锁。

## 5. 实测

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant tests
.\.venv\Scripts\python.exe -m pytest
```

- `ruff` 全绿；`pytest` **60 passed**（新增 `tests/test_consistency.py` 7 个用例）：
  失败转人工（web / 群聊不重复发卡片）、封口后消息新建轮次、事件同步落库与重复幂等、
  处理失败返回 500、作废轮次消息不投递、`SUPERSEDED` 问题进入 history。
- 无新增迁移；`MessageStatus.CANCELLED` 仅为字符串枚举值，列类型不变。
