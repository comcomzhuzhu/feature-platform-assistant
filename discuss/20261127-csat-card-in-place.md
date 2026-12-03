# 卡片点击原地更新：满意度不再新发卡片

> 日期：2026-11-27
> 状态：已实现；版本 **0.2.2**；`ruff` 全绿、`pytest` **93 passed**；无迁移

## 1. 背景

群里点击「已解决」后会新建一张满意度评价卡片；评价卡片点击后没有状态变化，
用户会继续点击，产生多条 `card.action.trigger`，看起来像卡片反复弹出。

目标：点击即收集结果，并把**原卡片原地替换**成下一步或完成态，不再新发卡片。

## 2. 行为变化

| 用户操作 | 旧行为 | 新行为 |
| --- | --- | --- |
| 点「已解决 / 关闭并评价」 | 会话 RESOLVED，并**新发**一张满意度卡片 | 会话 RESOLVED；原卡片原地变成满意度评分卡，不新建消息 |
| 点满意度分数 | 只写库，卡片保持可点击 | 原卡片原地变成「感谢评价：X 分」静态卡，无按钮 |
| 重复点分数 / 已过期 | 抛错或静默 | 返回同一张静态卡或「评价未生效」，不再变化 |
| 点「还没解决 / 继续等待」 | 只写库，卡片保持可点击 | 原卡片变成「已记录 / 已延长会话」静态卡 |

说明：通过网页/API 发起解决时仍按原逻辑新建满意度卡片；只有**飞书卡片回调**路径
改为原地更新。

## 3. 实现

1. `cards.py`：
   - `_card` 支持空 actions（不再渲染空按钮区）；
   - 新增 `status_card`、`csat_submitted_card`；
   - 新增 `card_action_response`，统一生成
     `{"toast": ..., "card": {"type": "raw", "data": ...}}`。
2. `events.py`：
   - `process_feishu_event` 返回卡片更新 JSON；
   - `_process_card_action` 覆盖 resolve/close/need_help/snooze/csat 并返回静态卡；
   - 增加 `收到卡片操作` 日志（action / conversation / operator）。
3. `conversation_service.py`：
   - `resolve(..., csat_in_place=True)` 只记录 `csat_requested_at`，不建满意度消息。
4. `longconn.py`：把卡片更新放入 `P2CardActionTriggerResponse` 回包。
5. `routers/channels.py`：HTTP 回调模式同样返回卡片更新响应。

飞书回调要求 3 秒内响应；长连接路径仍保持 2.5 秒处理上限。

## 4. 涉及文件

| 文件 | 变更 |
| --- | --- |
| `channels/feishu/cards.py` | 静态状态卡、满意度已提交卡、回调响应构造 |
| `channels/feishu/events.py` | 卡片操作返回原地更新卡、操作日志 |
| `channels/feishu/longconn.py` | 长连接回包携带更新卡片 |
| `routers/channels.py` | HTTP 回调回包携带更新卡片 |
| `services/conversation_service.py` | `csat_in_place` 分支，避免新建满意度消息 |
| `tests/test_feishu_lifecycle.py` | 满意度点击原地更新、重复点击不新增消息 |
| `tests/test_handoff_csat_reminder.py` | 「已解决」原地变成评分卡，不再新建卡片消息 |

## 5. 验证

- `ruff check feature_assistant tests`：全绿；
- `pytest`：**93 passed**；
- 真实飞书环境待验证：点击「已解决」后原卡片应变成评分卡，点分数后变成「感谢评价」，
  群里不再出现新的满意度卡片消息。
