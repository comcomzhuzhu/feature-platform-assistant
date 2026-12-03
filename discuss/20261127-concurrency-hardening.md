# 并发加固：幂等冲突、转人工告知、CAS 抢占与事件时间

> 日期：2026-11-27
> 状态：已实现，`ruff` 全绿、`pytest` 70 passed；迁移 `c4a8e1f9d2b7` 往返与 `alembic check` 通过。
> 设计依据：[20261126-consistency-hardening.md](20261126-consistency-hardening.md)、
> [DESIGN.md §3.4 / §5.3 / §5.4 / §6](../docs/DESIGN.md)。

## 1. 范围

按上一轮并发分析落地 P0 / P1 / P2 共 10 项：

**P0（会丢消息的路径）**

1. 会话/消息插入捕获 `IntegrityError`：并发首条消息撞唯一索引时回滚 SAVEPOINT，
   回退查询已创建的会话/消息并返回幂等结果，不再依赖客户端重试。
2. 转人工取消排队轮次时补告知：每个被取消且已有入站消息的 Turn 发一条 BOT 消息
   （web `SENT`，飞书 `PENDING` 回复到该轮首条消息）。
3. `relay_group_message` 放宽到 `ACTIVE` / `RESOLVED`：网页会话确认解决后，
   飞书线程里的人工回复仍能写回。
4. `CLOSED` 会话拒绝时落库原消息 + BOT 提示，并把渠道层从 500 改为 200：
   飞书不再无意义重试，用户能看到「会话已关闭，请在新线程重新提问」。

**P1（覆盖与重复）**

5. `expire_stale_runs` 改为条件 UPDATE 抢占：只处理仍为 `RUNNING` 且租约过期的 run，
   不再覆盖已 `SUCCEEDED` 的 run / 已 `COMPLETED` 的 turn。
6. `ReminderService.run_once` 改为条件 UPDATE 抢占（`next_reminder_at` 等于到期值），
   用户刚有新活动时不会收到过时的 T1/T2 卡片或被 `ASSUMED_TIMEOUT`。
7. `deliver_pending` 增加 `SENDING` 状态 + 2 分钟租约：发送前用条件 UPDATE 领取，
   多实例不重复发送；发送前再次检查轮次未作废。
8. web `ask` 在 supersede 前对会话行执行一次条件 UPDATE 获取行锁，
   SQLite / PostgreSQL 通用，并发 web 提问真正串行，latest-wins 不再退化为「两个都答」。

**P2（事件语义）**

9. `messages.event_time`（迁移 `c4a8e1f9d2b7`）：解析飞书 `message.create_time`，
   COLLECTING 合并按 `coalesce(event_time, created_at)` 排序，乱序到达也能还原真实顺序。
10. 非文本消息（图片/文件/富文本等）不再静默丢弃：按触发条件落库一条入站消息，
    回复「目前只支持文本消息」，不创建 Turn。

## 2. 公开接口与数据契约

- 接口签名无变化；行为变化：
  - `POST /api/v1/channels/feishu/events` 对 `CLOSED` 会话返回 200（落提示），不再 500。
  - 非文本飞书事件返回 200，并产生一条入站消息与一条 BOT 回复（`PENDING`）。
- `messages` 新增 `event_time`（nullable DateTime）；无索引，仅用于合并排序。
- `MessageStatus` 新增 `SENDING`（发送中，带租约）；列仍为字符串，无迁移。
- 迁移 `c4a8e1f9d2b7`：`messages.event_time`，`upgrade -> downgrade -1 -> upgrade` 已验证。

## 3. 实现要点

### 3.1 幂等冲突

- `_create_conversation`：SAVEPOINT 内 INSERT，冲突后按 `(channel, external_ref)` 或
  web `(owner, ACTIVE)` 重新查询；两次仍冲突抛 409。
- `ask`：把 supersede / Turn+Message+Run 的创建包在 SAVEPOINT 内；
  `IntegrityError` 时回滚本次插入并重新 `_find_duplicate`，命中即返回既有结果。
- 重复请求不会触发 supersede（SAVEPOINT 会一并回滚），不会误伤其他轮次。

### 3.2 转人工告知

`_apply_handoff` 先取消未完成轮次并拿到列表，再为每个**已有入站消息**的轮次插入
BOT 告知（含工单号）。空收集窗口不打扰；自动转人工失败的那一轮已在 `finish` 单独告知。

### 3.3 CAS 抢占

- run / conversation / message 三处都是「条件 UPDATE，`rowcount==1` 才继续」，
  抢占后 `populate_existing` 重新读取，避免 ORM 旧快照覆盖。
- delivery 抢占后先提交释放行锁，再调用飞书；发送结果单独提交。
  崩溃遗留的 `SENDING` 在 2 分钟租约后重新进入候选（至少一次语义）。
- 单实例内另加**按会话的 asyncio 锁**（key 为 `external_ref` 或 `web:owner`）：
  SQLite 下避免两个读事务同时升级写锁导致 `database is locked`；
  多实例仍由 DB 行锁 / 条件 UPDATE 兜底。SQLite 连接同时设置 `busy_timeout=5000`。

### 3.4 事件时间与多类型消息

- `parse_message_event` 不再拒绝非文本；`FeishuMessageEvent` 增加 `message_type` /
  `event_time`，`AskRequest.event_time` 落库到 `messages.event_time`。
- 合并排序：`order_by(coalesce(event_time, created_at), created_at)`；
  `first/last_message_at` 同样取事件时间。
- 非文本按与文本一致的触发判定（@ / 白名单首条 / 发起人），
  落库后直接回复「暂不支持」，不进入 AI 链路。

## 4. 限制

- 进程内会话锁只在单实例有效；多实例仍依赖 DB 行锁，SQLite 跨会话高并发可能
  `database is locked`（已设 5 秒 busy timeout），生产建议 PostgreSQL。
- 飞书线程里的非文本消息不会桥接到网页人工会话，只回复「暂不支持」。
- `SENDING` 租约固定 2 分钟，长于该时间的发送会被视为超时并可能重复发送一次。
- 自动转人工只对网页暂停 AI；群聊仍可继续提问。
- `expire_stale_runs` 租约耗尽仍只置 `FAILED`，不自动转人工。

## 5. 实测

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant tests
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic downgrade -1
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic check
```

- `ruff` 全绿；`pytest` **70 passed**（新增 `tests/test_hardening.py` 10 个用例）。
- 覆盖：并发重复事件幂等、并发 web latest-wins、自动转人工告知、RESOLVED 后桥接、
  CLOSED 提示、投递不重复 / 退避、event_time 排序、非文本回复、租约回收幂等。
- 迁移 `c4a8e1f9d2b7` 往返成功，`alembic check` 输出 `No new upgrade operations detected`。
