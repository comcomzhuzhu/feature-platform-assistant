# 2026-11-26 变更：工单群线程级 session window

> 关联：[DESIGN.md](../docs/DESIGN.md) §4.1-4.3、[20261126-channel-iteration-design.md](20261126-channel-iteration-design.md) §5
> 取代：[20261126-hybrid-trigger.md](20261126-hybrid-trigger.md)（10 分钟追问窗口）
> 验证：`python -m pytest` 41 passed；`python -m ruff check feature_assistant tests` 全绿

## 背景

上一版采用「同线程 + 同提问者 + 机器人最近回答在 10 分钟内」的追问窗口，存在两个问题：

1. **仍要 @ 才能开启**：提问者首条消息若非 @ 则整轮丢失，与真实提问习惯不符；
2. **窗口以「机器人回答时间」为锚点**：表达连续时窗口语义不直观，也难以解释「为什么 10 分钟后不能追问」。

用户确认改为 **Flink session window 语义**：以消息间隔而非回答时间为锚，线程内一条消息后
`GROUP_COLLECT_SECONDS`（默认 30 秒）无新消息即关闭窗口、打包提交。同时按人维度收敛：
工单群白名单内的发起人免 @，其他人仅 @。

## 决策

1. **白名单工单群**：`FEISHU_WORK_ORDER_CHAT_IDS` 命中的群才启用免 @ 收集；白名单为空时退化为「仅 @ 触发」。
2. **线程首个发言者 = 发起人**：该线程的会话归属此人的 open_id。
3. **发起人免 @**：首条消息即使不 @ 也创建会话并收集；会话 ACTIVE 期间其后续消息持续收集。
4. **其他人仅 @**：同线程其他成员只有 @机器人 才进入问答链路，避免介入同事讨论。
5. **线程级 session window**：同一线程一个 COLLECTING 轮次；每条被收集的消息刷新
   `collect_until = now + GROUP_COLLECT_SECONDS`（默认 30 秒）；到期无新消息即 `QUEUED`。
6. **无总时长/轮次上限**：不设 10 分钟、不设 3 轮上限；窗口由静默间隔与 `/结束` 控制。
7. **显式命令**：`/收集` 开启或重开会话（不产生问题）；`/结束` 关闭会话并取消未执行轮次；
   兼容「结束 / 结束会话 / 不用了 / 停止」。
8. **多人同窗标注**：一个窗口内有多个发送者时，`merged_question` 按 `[sender] content` 逐行拼接；
   单一发送者保持纯文本，避免污染提问语义。

## 实现

### 配置（`common/settings.py`）

- 新增 `feishu_work_order_chat_ids: list[str]`（默认空）；
- 移除 `group_followup_minutes`；
- 保留 `group_collect_seconds`（默认 30，语义改为静默间隔）。

### 事件判定（`channels/feishu/events.py`）

- `FeishuMessageEvent` 增加 `thread_start`：无 `root_id` 且无 `parent_id` 即线程首条；
- `END_KEYWORDS = {"结束","结束会话","不用了","停止","/结束"}`，`COLLECT_KEYWORDS = {"/收集"}`；
- 处理顺序：结束指令 → `/收集` → 发起人判定 / @ 判定 → `ConversationService.ask`；
- 发起人判定：白名单群 + 线程首条消息的发送者；首条免 @，后续按会话 ACTIVE 持续收集；
- 非 @ 且非发起人的消息直接忽略，不入库。

### 会话服务（`services/conversation_service.py`）

- `start_session(user_id, channel, external_ref, allow_create=True)`：创建或重开 ACTIVE；不产生消息/轮次；
- `should_collect_owner_message(external_ref, sender_ref)`：群会话 + ACTIVE + owner 匹配即收集（无时间窗口）；
- `end_session(user_id, external_ref)`：owner 且 ACTIVE → RESOLVED，并取消未执行轮次；
- `_supersede_open_turns` / `_cancel_open_turns` 统一走 `_close_turns`。

### 打包（`services/run_service.py`）

- `close_collecting_turns` 关闭到期窗口时统计窗口内发送者；
- 多于一个发送者时按 `[sender_name or sender_ref] content` 拼接，否则保持原文。

## 行为示例

```text
用户A（发起人）：请问 user_gender      ← 首条免 @，创建会话与 COLLECTING 轮次
用户A：它的单位是什么                   ← 同会话 ACTIVE，继续收集；刷新 30s
（30 秒静默）→ QUEUED → 生成 → 线程内 reply
用户A：那取值范围呢                     ← 仍免 @，开新窗口
用户B：@小助手 顺便问下这个特征在哪个表  ← 非发起人必须 @；与 A 同窗时按 [B] 标注
/结束                                  ← RESOLVED，取消未执行轮次；之后非 @ 不再收集
/收集                                  ← 重新 ACTIVE，等待新的收集
```

## 代价与约束

- **合规**：全量接收需在机器人进群时公示用途（「本群消息将记录用于工单处理」），并按最小化原则留存。
- **误判**：免 @ 仅限发起人，且只在白名单工单群生效；其他成员与普通群不受影响。
- **权限**：发起人免 @ 依赖敏感权限 `im:message.group_msg`；拿不到则退化为「仅 @ 触发」。
- **首条即发起人的副作用**：若发起人只是在群里随口说话（未想提问），也会被收集；
  可用 `/结束` 快速关闭，或由后续值班同学人工修正。

## 未做

- 跨线程聚合（同一工单拆到多个话题线程）不合并；
- 发起人转移（发起人离职/转交）未实现，仍按线程首条消息归属；
- 免 @ 消息的知识库离线沉淀未实现（当前只落被收集的消息）。
