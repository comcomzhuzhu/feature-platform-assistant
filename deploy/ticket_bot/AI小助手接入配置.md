# 特征平台AI小助手 · 群消息采集配置清单

目标：在「工单群」里，无论用户是否 @ 小助手，都能把群消息收集起来交给自己的 Python 后端。

## 一、必须新增的配置（应用：特征平台AI小助手）

### 1. 事件订阅

| 项 | 取值 | 说明 |
|---|---|---|
| 订阅方式 | 使用长连接接收事件（推荐） | 后端用 lark-oapi 的 ws 客户端，不需要公网地址；或选「将事件发送至开发者服务器」用 webhook，需要公网 HTTPS |
| 事件 | `im.message.receive_v1`（接收消息） | 群内消息的主事件 |

可选事件（按需）：

| 事件 | 用途 |
|---|---|
| `im.chat.member.bot.added_v1` | 小助手被拉进新工单群时初始化会话、发开场白 |
| `im.chat.member.bot.deleted_v1` | 被移出群时清理上下文 |
| `im.message.recalled_v1` | 消息撤回，避免已打包内容脏数据 |
| `im.message.reaction.created_v1` | 表情回复（若要统计反馈） |
| `im.chat.disbanded_v1` | 群解散，结束工单 |

> 一个应用只能有一种订阅方式；长连接和 webhook 不能同时用。

### 2. 权限（权限管理页按名称搜索）

| 权限名称 | 权限标识 | 用途 | 必须 |
|---|---|---|---|
| 接收群聊中 @ 机器人消息事件 | `im:message.group_at_msg:readonly` | 只收 @ 小助手的群消息 | 是（仅 @ 场景） |
| 获取群组中所有消息 | `im:message.group_msg` | **不 @ 也收**群内所有用户消息（不含机器人消息） | 全量场景必须 |
| 获取群组中用户和机器人消息 | `im:message.group_msg.include_bot:read` | 全量场景且要收其他机器人消息时用 | 按需 |
| 以应用的身份发消息 | `im:message:send_as_bot` | 小助手在群里回复 | 需要回复就要 |
| 获取与更新群组信息 | `im:chat`（含 `im:chat:read`） | 拿群名、群成员等上下文 | 建议 |
| 获取单聊、群组消息 | `im:message:readonly` | 拉历史消息 / 断线补数据 | 建议 |
| 获取消息中的资源文件 | `im:resource` | 下载图片、文件、语音 | 按需 |

关键点：
- **不 @ 也想收消息，只能靠 `im:message.group_msg`**，这是敏感权限，需要在权限管理里提交申请、写清楚用途，审批通过后重新发布版本才生效。
- 只申请 `group_at_msg:readonly` 时，非 @ 的消息不会推送到后端，无论事件订阅怎么配。
- 权限改动必须重新发版。

### 3. 机器人本身

- 已开启「机器人」能力、已发布、已被拉进工单群（当前已满足）
- 可用范围要覆盖群成员，否则拉不进群

## 二、后端实现要点

1. 长连接示例（需先 `pip install lark-oapi`）：

```python
import lark_oapi as lark

def on_msg(data: lark.im.v1.P2ImMessageReceiveV1):
    e = data.event
    if e.message.chat_id != TICKET_CHAT_ID:
        return
    # 用 event_id / message_id 做幂等去重
    # 文本在 json.loads(e.message.content)["text"] 里，@ 占位符是 @_user_1
    # mentions 列表可拿到被 @ 人的 open_id 与名字
    ...

handler = lark.EventDispatcherHandler.builder("", "").register_p2_im_message_receive_v1(on_msg).build()
lark.ws.Client(APP_ID, APP_SECRET, event_handler=handler).start()
```

2. 幂等与顺序
   - 用 `header.event_id` 或 `message.message_id` 去重，事件可能重投
   - 群消息可能乱序到达，打包时按 `create_time` 排序

3. 只收自己人的消息
   - `event.sender.sender_id.open_id` 过滤；`sender_type == "user"` 排除机器人
   - 自己的机器人发的消息不会回推（不会自激）

4. 断线补数据
   - 长连接断线后可能丢事件，可用 `GET /open-apis/im/v1/messages?container_id_type=chat&container_id=oc_xxx&start_time=...&end_time=...` 拉历史补齐（应用身份需要 `im:message.group_msg`）

5. 打包交付自己的后端
   - 事件体里的资源（图片/文件）只有 file_key，要用 `im.resources.download` 或消息资源下载接口转存后再和文本一起打包
   - 建议先把原始事件落库，再按窗口（如 30 秒 / N 条）批量推给 Python 业务服务

## 三、验证顺序

1. 事件订阅改成「使用长连接接收事件」并保存（本地长连接需已在线）
2. 添加事件 `im.message.receive_v1`
3. 权限管理申请 `im:message.group_at_msg:readonly`（全量再加 `im:message.group_msg`）
4. 发布新版本（可用范围含群成员）
5. 群里 @ 一次验证收到；再发一条不带 @ 的验证全量是否生效
