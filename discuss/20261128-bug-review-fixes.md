# 2026-11-28 缺陷审查修复记录

> 日期：2026-11-28
> 状态：已实现，`ruff` 全绿、`pytest` **104 passed**；无数据库迁移。
> 对应审查：[qoder/20261128_progress_bug_review.md](../qoder/20261128_progress_bug_review.md)

## 1. 修复范围

| # | 审查问题 | 处理 | 关键位置 |
| --- | --- | --- | --- |
| 1 | 租约与模型超时同为 60s，慢调用可能被回收重跑 | **已修**：有效租约取 `max(RUN_LEASE_SECONDS, MODEL_TIMEOUT_SECONDS + 30)` | `settings.effective_run_lease_seconds`、`run_service.claim_next` |
| 2 | 投递在事务内发 HTTP，长时间占用连接 | **已修**：抢占、发前解析、发后回写各自短事务；HTTP 在事务外 | `delivery.py` |
| 3 | Web 身份可伪造；HTTP 事件可空 token、无签名/加密 | **部分**：新增 Encrypt Key 验签 + AES 解密；启动告警 dev_header/空 token。SSO/JWT 仍是 Phase 2 | `routers/channels.py`、`app.py` |
| 4 | 真实模型直接携带全部检索引用 | **已修**：来源用 `[S#]`、消息用 `[M#]`，只落回答实际标注的来源 | `model_client.py`、`run_service.load_inputs` |
| 5 | latest-wins 的 supersede/finish 无共享条件更新 | **已修**：两侧都条件 UPDATE `RUNNING`，只有一方成功 | `run_service.finish`、`conversation_service._close_turns` |
| 6 | 自动转人工告知绑定已取消 turn，会被投递作废 | **已修**：告知消息 `turn_id=None`，保留 reply 目标 | `handoff_service._notify_cancelled_turns` |
| 7 | 最后一次发送中崩溃，消息永久 SENDING | **已修**：租约到期且达到上限时统一置 `FAILED` | `delivery.deliver_pending` |
| 8 | 租约耗尽只置 FAILED，不转人工 | **已修**：复用 `_escalate_to_human` | `run_service.expire_stale_runs` |
| 9 | 姓名查询在 ACK 前可能超 3 秒 | **已修**：限时 1 秒，超时回退 open_id | `events._resolve_sender_name` |
| 10 | 启动只检查表名，不检查迁移版本 | **已修**：校验 `alembic_version` 与 head 一致 | `infrastructure/db.py` |
| 11 | 缺 PostgreSQL/多进程/SENDING 崩溃/并发回归 | **部分**：新增 SQLite 回归（结算条件抢占、SENDING 回收、租约耗尽转人工、加密事件）；PostgreSQL 与真实租户仍待联调 | `tests/test_review_fixes.py` |
| 12 | 文档漂移 | **已修**：README/DESIGN/HANDOFF 的加密、卡片、编号与用例数同步 | `README.md`、`docs/DESIGN.md`、`docs/HANDOFF.md` |

## 2. 行为变化

- 租约不再固定等于 `RUN_LEASE_SECONDS`；模型超时调大时租约自动抬高，避免执行中重复领取。
- 投递过程中不再长期持有数据库事务；发前检查轮次状态与目标，发后单独回写 `SENT/FAILED/CANCELLED`。
- `SENDING` 且投递次数已用尽的记录会在租约到期后置 `FAILED`，错误为“发送中进程退出，已达最大投递次数”。
- web 最新提问与旧执行结算并发时，旧执行结果为 `CANCELLED`，不会写回答或引用。
- 租约连续耗尽达到 `MAX_ATTEMPTS` 时自动建工单、置 `handoff_at` 并通知用户。
- 模型回答只保留实际标注 `[S序号]` 的来源；输入消息编号改为 `[M序号]`。
- HTTP 回调若配置 `FEISHU_ENCRYPT_KEY`：缺少签名头或签名不符返回 401；解密失败返回 400。
- 启动时若 `alembic_version` 落后于迁移 head，直接报错并提示 `alembic upgrade head`。

## 3. 兼容与限制

- 无数据库迁移；现有 `.env.production` 无需新增必填项。
- `FEISHU_ENCRYPT_KEY` 仅 HTTP 回调需要；长连接由 SDK 内置加密。
- 引用标记协议变化：历史回答中的 `[1]` 不再被当作来源编号；新回答使用 `[S1]`。
- 未实现：SSO/JWT 与角色、事件解密以外的信任层、真实 PostgreSQL 并发回归、真实租户卡片联调。
- 投递仍是至少一次语义；崩溃窗口可能重复发送一条。

## 4. 验证

- `ruff` 全绿；`pytest` **104 passed**。
- 新增用例：有效租约、租约耗尽转人工、结算只能成功一次、SENDING 崩溃回收、
  姓名查询超时、`[S#]` 引用筛选、HTTP 加密事件验签解密、Alembic 版本不一致拒绝启动。
