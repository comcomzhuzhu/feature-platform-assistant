# 飞书长连接事件入口：不再依赖公网 Request URL

> 日期：2026-11-27
> 状态：已实现，`ruff` 全绿、`pytest` 92 passed；无迁移。

## 1. 背景

原事件入口是 HTTP 回调 `POST /api/v1/channels/feishu/events`，飞书要求配置公网可达的
Request URL。当前虚拟机没有固定公网入口，临时隧道软件每次启动都生成随机域名，
必须反复回飞书后台改地址，无法稳定运行。

选购方案对比：

| 方案 | 前提 | 结论 |
| --- | --- | --- |
| 固定域名 + Nginx 反代 | 公网 IP + 域名 + 证书 | 最稳，但需要网络与域名资源 |
| Cloudflare Tunnel / 付费固定隧道 | 域名或第三方账号 | 可用，但依赖外部服务 |
| 飞书长连接（WebSocket） | 仅需出网 | **采用**：不依赖任何公网入口 |

## 2. 实现

1. **配置开关**：`FEISHU_LONG_CONNECTION_ENABLED`（默认 `false`）。
   为 `true` 且配置了 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` 时启动。
2. **入口模块**：`feature_assistant/channels/feishu/longconn.py`
   - 守护线程内新建事件循环并导入 `lark_oapi`（SDK 导入时绑定当前循环），
     调用 `lark.ws.Client(app_id, app_secret, event_handler=...).start()`；
   - 注册 `im.message.receive_v1`、`im.message.recalled_v1`、`card.action.trigger`。
3. **事件复用**：SDK 事件对象经 `JSON.marshal` 还原为与 HTTP 回调一致的字典，
   直接调用现有 `process_feishu_event`；触发判定、消息幂等、COLLECTING 合并、
   卡片动作、撤回处理全部不变。
4. **ACK 语义**：回调线程等待应用主循环处理完成（超时 10 秒）后才返回 ACK；
   落库失败向上抛出，SDK 回 500，飞书按其策略重试，重复投递由唯一约束兜底。
5. **依赖**：`lark-oapi>=1.9.0`；SDK 要求 `websockets<16`，锁文件同步为 `15.0.1`。

数据契约无变化：不新增表、不新增字段，`process_feishu_event` 的输入仍是
`{"header": {...}, "event": {...}}`。

## 3. 飞书后台配置（顺序很关键）

官方限制：**必须已有长连接客户端在线，订阅方式才能保存成功**。因此不能先在后台切模式：

1. 先部署并启动新版服务：`.env.production` 设置 `FEISHU_LONG_CONNECTION_ENABLED=true`，
   填好 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`；日志出现 SDK 的 `connected to wss://...`
   或应用侧 `飞书长连接客户端启动，等待握手`；
2. 开发者后台 → 事件与回调 → **事件配置** → 订阅方式 → 「使用长连接接收事件」→ 保存
   （客户端不在线时保存会失败）；
3. 开发者后台 → 事件与回调 → **回调配置** → 订阅方式 → 「使用长连接接收事件」→ 保存
   （卡片按钮 `card.action.trigger` 走这一页，和事件配置是两个独立开关）；
4. 事件配置里添加 `im.message.receive_v1`、`im.message.recalled_v1`；
5. 发布应用新版本，机器人重新拉进目标群。

其他官方限制：

- **仅支持企业自建应用**，商店应用只能用 HTTP 回调；
- 收到事件后 **3 秒内**处理完成且不抛异常，否则超时重推（本实现等待上限 2.5 秒）；
- 每个应用最多 50 个连接；多客户端为集群模式，事件只随机投给其中一个 → 本项目只允许单实例；
- 「消息卡片回传交互（旧）」不支持长连接；本项目使用新版 `card.action.trigger`，可用长连接。

## 4. 限制

- 长连接与 HTTP 回调二选一：后台选定一种后，另一种收不到推送。
- 仅企业自建应用可用；商店应用只能走 HTTP 回调。
- 事件须在 3 秒内处理完成；超时由飞书重推，重复由消息唯一约束兜底。
- 连接数按应用维度管理（上限 50）；本项目按单实例设计，不要多副本同时开长连接。
- 长连接线程为守护线程，进程退出即断开，重启后自动重连（SDK `auto_reconnect`）。
- 事件加密/签名在长连接路径不需要；HTTP 回调的加密仍未实现。
- 未做真实租户联调：需在飞书后台切换订阅方式后，用新群首条消息与 @ 消息验证。

## 5. 涉及文件

| 文件 | 变更 |
| --- | --- |
| `feature_assistant/common/settings.py` | 新增 `feishu_long_connection_enabled` |
| `feature_assistant/channels/feishu/longconn.py` | 新增长连接入口与事件还原 |
| `feature_assistant/app.py` | lifespan 中按开关启动长连接线程 |
| `tests/test_feishu_longconn.py` | 消息/撤回事件还原、开关与缺凭证跳过 |
| `requirements.txt` / `requirements.lock` / `pyproject.toml` | 新增 `lark-oapi` 及锁版本 |
| `.env.example` / `.env.production.example` | 新增开关说明 |

## 6. 实测

- `ruff` 全绿；`pytest` **92 passed**（新增 4 个长连接用例）。
- 无数据库迁移。
- 真实飞书长连接握手与事件推送待在测试企业验证。
