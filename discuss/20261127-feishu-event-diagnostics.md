# 飞书事件诊断日志补强

> 日期：2026-11-27
> 状态：已实现；版本 **0.2.1**；`ruff` 全绿、`pytest` **92 passed**；无迁移

## 1. 背景

长连接已握手成功，但 @ 机器人后无响应；现有日志只能看到「处理飞书事件」和启动行，
无法区分问题发生在哪一段：

1. 事件根本没到达 SDK；
2. 到达但被解析/触发规则静默过滤；
3. 已入队但 worker 没领取或生成失败；
4. 已生成但投递失败或没有投递目标。

## 2. 变更（只加日志，不改行为）

| 位置 | 新增日志 |
| --- | --- |
| `channels/feishu/longconn.py` | `长连接收到事件：type=... event_id=... message_id=...`；序列化失败 warning |
| `app.py` | `[启动]` 增加 `bot_open_id=已配置/未配置` 与 `worker=on/off` |
| `channels/feishu/events.py` | 非用户发送、缺关键字段、文本为空、@ 的不是机器人、未配置 `FEISHU_BOT_OPEN_ID` |
| `channels/feishu/events.py` | 群消息未触发原因（未 @、非线程首条、非会话发起人） |
| `channels/feishu/events.py` | 结束指令、`/收集`、非文本消息、转人工桥接、`飞书提问已入队`（含 turn/run/status） |
| `worker/run_worker.py` | `worker 领取执行`、`轮次生成完成`（引用数/字数）、`未生成回答` |
| `channels/feishu/delivery.py` | `飞书消息已投递`、缺少投递目标、投递失败均带 message id |

## 3. 排障顺序

```bash
docker compose logs -f app | grep -E "长连接收到事件|飞书消息进入链路|群消息未触发|飞书提问已入队|worker 领取执行|生成完成|飞书消息已投递|ERROR"
```

| 最后出现的日志 | 结论 |
| --- | --- |
| 没有 `长连接收到事件` | 事件没到 SDK：查飞书后台订阅方式（长连接）、事件订阅、应用权限、机器人是否在群 |
| 有 `长连接收到事件`，没有 `飞书消息进入链路` | 被解析过滤：看 `忽略飞书消息` / `消息 @ 的不是机器人` / `未配置 FEISHU_BOT_OPEN_ID` |
| 有 `飞书消息进入链路`，没有 `飞书提问已入队` | 触发规则拒绝：看 `群消息未触发` 或会话已关闭/已转人工 |
| 有 `飞书提问已入队`，没有 `worker 领取执行` | `WORKER_ENABLED=false` 或 worker 异常，查启动日志与堆栈 |
| 有 `生成完成`，没有 `飞书消息已投递` | 投递问题：应用发送权限、机器人是否在群、`飞书消息缺少投递目标` / `投递失败` |

## 4. 涉及文件

| 文件 | 变更 |
| --- | --- |
| `feature_assistant/channels/feishu/longconn.py` | 事件到达日志、序列化失败日志 |
| `feature_assistant/channels/feishu/events.py` | 解析过滤、触发拒绝、指令与入队日志 |
| `feature_assistant/app.py` | 启动日志增加 bot/worker 配置状态 |
| `feature_assistant/worker/run_worker.py` | 领取与生成结果日志 |
| `feature_assistant/channels/feishu/delivery.py` | 投递成功/失败/缺目标日志 |
| `feature_assistant/__init__.py` | 版本 0.2.0 -> 0.2.1（便于确认部署生效） |
| `docker-compose.yml` / `dist/.../docker-compose.yml` | 镜像 tag 同步 0.2.1 |

## 5. 验证

- `ruff check feature_assistant tests`：全绿；
- `pytest`：**92 passed**（无新增用例：本次只加日志，未改变可断言的业务逻辑）；
- 真实飞书环境验证：部署 0.2.1 后 @ 机器人，按第 3 节顺序看日志落点。
