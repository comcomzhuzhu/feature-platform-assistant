# 飞书消息回执改用 Typing

> 日期：2026-11-29
> 状态：已实现；`ruff` 全绿，`pytest` **106 passed**；无数据库迁移。
> 触发依据：虚拟机生产数据库与飞书链路已联通，实测添加表情回复返回 `reaction type is invalid`。

## 1. 范围

1. 飞书入站消息的异步回执表情由 `EYES` 改为合法的 `Typing`。
2. `FeishuClient.add_reaction` 的默认 `emoji_type` 由 `OK` 同步改为 `Typing`，避免其他调用方继续使用旧默认值。
3. 更新当前态文档、配置模板注释与回归测试；不改数据库、API 路径或消息状态机。

## 2. 接口与数据契约

内部调用仍为：

```python
await client.add_reaction(message_id=message_id, emoji_type="Typing")
```

发送到飞书的请求体为：

```json
{
  "reaction_type": {
    "emoji_type": "Typing"
  }
}
```

公开 HTTP 接口与落库数据结构不变。

## 3. 实现要点

- `channels/feishu/events.py` 的 `_schedule_receipt` 显式传入 `Typing`。
- `channels/feishu/client.py` 的 `add_reaction` 默认值改为 `Typing`。
- 保持回执异步执行、失败静默，不阻塞事件 ACK，也不影响问答主链路。

## 4. 权限与限制

- 仍需 `im:message.reaction` 权限；未授权时继续静默失败。
- 本次只修复表情类型，不改变回执开关 `FEISHU_RECEIPT_REACTION_ENABLED`。
- 已生成发布包 `dist/feature-assistant-deploy-20261129.zip`；生产更新需从当前源码重新构建镜像。

## 5. 实测状态

- 新增用例验证 `_schedule_receipt` 传入 `Typing`。
- 新增用例验证 reaction 请求体中的 `emoji_type` 为 `Typing`。
- `.venv/Scripts/python.exe -m ruff check feature_assistant tests`：通过。
- `.venv/Scripts/python.exe -m pytest -q`：**106 passed, 2 warnings**；警告来自 `lark_oapi` 的弃用提示。
- 尚未在本轮重新向真实飞书租户发送 reaction；需部署后复测一次即可确认租户侧展示。

## 6. 官方依据

- [飞书表情文案说明](https://open.feishu.cn/document/server-docs/im-v1/message-reaction/emojis-introduce)
- [添加消息表情回复](https://open.feishu.cn/document/server-docs/im-v1/message-reaction/create)

## 7. 发布包

- 路径：`dist/feature-assistant-deploy-20261129.zip`
- 顶层目录：`feature-assistant-deploy-20261129/`
- 文件数：61；大小：101,615 字节。
- SHA-256：`5f5a28e0ee770df24b55794afbcacde94810fed57938db079ee49e0d588c2604`
- 已核对包内源码与当前源码一致，包含 `Typing` 修复；不含 `.env.production`、测试、`.venv` 或缓存。
- `zipfile.testzip()` 通过；本轮未执行 Docker 构建或部署。
