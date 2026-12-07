# 特征平台工单机器人

一个入口（`启动机器人.bat`）拉起两个机器人的长连接：

- **特征平台机器人**（bot1）：在「机器人测试」群被 @ 或命中关键词时，新建私有群 `工单群-MMDD-HHMMSS`，拉发起人 + AI小助手进群，并把发起人写进 `tickets.json`
- **特征平台AI小助手**（bot2）：在工单群里收消息，发起人（及白名单）免 @，其他人必须 @；消息落 `collected.jsonl`，可选转发到后端接口

每次触发都新建群，不复用旧群。

## 为什么是两个进程

lark-oapi 的 ws 客户端共用一个**模块级 event loop**，一个进程里起两个 Client 会报
`This event loop is already running`。所以 `run_all.py` 用两个子进程各跑一条连接，
任一退出自动重启；对外仍然只有一个 `启动机器人.bat`。

## 文件

| 文件 | 作用 |
|---|---|
| `启动机器人.bat` | 唯一入口，双击运行 |
| `start_bot.ps1` | 外层守护：`run_all.py` 退出后 5 秒重启 |
| `run_all.py` | 监管进程：拉起 bot1 / bot2 两个子进程并各自守护 |
| `bot_server.py` | 单条长连接的实现，`--role bot1|bot2` |
| `config.json` | 两个应用的凭证、来源群、关键词、白名单、转发地址 |
| `tickets.json` | 工单台账：`chat_id → 发起人 union_id / 群名 / 状态` |
| `processed.json` | 已处理消息 ID，防飞书重投导致重复建群 |
| `collected.jsonl` | AI小助手收集到的群消息（一行一条） |
| `bot_server.log` | 运行日志（含 SDK 连接日志） |

## 运行

双击 `启动机器人.bat`，窗口不要关。日志写 `bot_server.log`，
正常应有两条 `connected to wss://`（bot1、bot2 各一条）。

手动运行：`python -u run_all.py`

## 配置要点

`config.json`：

- `assistant_whitelist`：免 @ 也能被收集的人，填 `union_id`（值班同学可加）
- `collect_forward_url`：消息转发地址，留空则只写 `collected.jsonl`
- `max_event_age_seconds`：超过这个秒数的旧事件忽略，默认 300 秒

## 先决条件（飞书开放平台）

特征平台机器人（bot1，`cli_ab8d69d50e395c0d`）：
- 机器人能力
- 权限：`im:chat:create`、`im:chat:read`、`im:chat:members:write_only`、`im:message:readonly`、`im:message:send_as_bot`
- 事件与回调：订阅方式 = 长连接，已订阅 `im.message.receive_v1`
- 已发布，且在「机器人测试」群内

特征平台AI小助手（bot2，`cli_ab8d644a2cf9dcf0`）：
- 机器人能力
- 权限：`im:chat:read`、`im:message.group_at_msg:readonly`（@ 消息）、
  `im:message.group_msg`（**全量群消息，免 @ 的关键**）、`im:message:send_as_bot`
- 事件与回调：订阅方式 = 长连接，已订阅 `im.message.receive_v1`
- 已发布

## 排查

- 触发无反应：先看 `bot_server.log` 有没有两条 `connected to wss://`，再看有没有 `[bot1][event]`
- `[bot1][dup]` / `[bot1][stale]`：分别是重复投递、旧事件，属于正常的防重逻辑
- `建群失败 99991672`：bot1 缺 `im:chat:create`
- `发消息失败 99991672 ... im:message:send_as_bot`：bot1 缺「以应用身份发消息」权限
- bot2 只能收到 @ 它的消息、免 @ 的收不到：缺 `im:message.group_msg`
- 机器重启后不工作：服务不是开机自启，双击 `启动机器人.bat` 即可
