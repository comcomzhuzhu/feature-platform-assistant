# 运行时可观测性：版本号与关键链路日志

> 日期：2026-11-27
> 状态：已实现，`ruff` 全绿、`pytest` 92 passed；无迁移。

## 1. 背景

部署更新后缺少可核对标识：无法从 `/healthz` 或日志判断容器里跑的是不是新代码；
长连接是否启动、事件是否到达、处理耗时多少也只能靠猜。

## 2. 变更

1. **版本号**：`feature_assistant.__version__` 从 `0.1.0` 升到 `0.2.0`。
2. **`/healthz` 增加字段**：
   - `version`：当前运行版本；
   - `feishu_event_mode`：`webhook` 或 `long_connection`；
   - `feishu_long_connection`：布尔值，便于脚本判断。
3. **启动日志**：
   - `[启动] 版本=0.2.0 飞书事件入口=long_connection|webhook`；
   - 长连接线程启动、事件注册、客户端等待握手、异常退出均有日志。
4. **链路日志**：
   - 事件入口：`处理飞书事件：type=... event_id=...`；
   - 触发判定通过：`飞书消息进入链路：message_id=... chat_id=... mentioned=... thread_start=...`；
   - 长连接回调：`长连接事件处理完成：type=... elapsed_ms=...`，失败时带堆栈。

## 3. 如何判断代码已更新

```bash
# 1. 版本号：旧版没有 version 字段
curl -s http://127.0.0.1:8000/healthz | python -m json.tool

# 2. 启动日志：旧版没有 [启动] 行
docker compose logs app | grep -E "\[启动\]|长连接"

# 3. 容器内确认模块存在
docker compose exec app python -c "import feature_assistant.channels.feishu.longconn as m; print(m.__file__)"
```

预期 `/healthz` 返回包含：

```json
{"status": "ok", "version": "0.2.0", "feishu_event_mode": "long_connection", "feishu_long_connection": true}
```

## 4. 限制

- 日志为进程标准输出，随容器日志轮转；未接入集中式日志。
- `elapsed_ms` 只统计事件处理到落库的时间，不含后续模型生成与投递。
- 未新增指标，验证以日志与 `/healthz` 为准。
