# dewu 特征平台助手 设计文档

> 版本：2026-11-26 v3（数据与会话模型重新设计：脱离 EcommerceAssistant，参考 OpenAI Assistants / Temporal / Chatwoot / Intercom / Zammad / FastGPT）
> 实现状态：数据模型 v2（6 表）+ 工单群绑定字段已落库；飞书事件接入、owner 全收 / 其他人 @、回答投递与重试、
> 工单群绑定（回调 + 群事件 + 首条消息收敛）、空闲单卡关单已实现；
> 网页转人工与双向桥接、交互卡片（提醒 / 满意度）保留为 P2 旧链路；
> 真实检索、事件加密/签名与流式更新仍未实现。
> 迁移与取舍见 [20261126-data-model-redesign.md](../discuss/20261126-data-model-redesign.md)，落地记录见
> [20261126-data-model-v2-implementation.md](../discuss/20261126-data-model-v2-implementation.md)。
> 调研依据：[20261125-vendor-ai-research-initial.md](../discuss/20261125-vendor-ai-research-initial.md)、
> [20261126-vendor-ai-research.md](../discuss/20261126-vendor-ai-research.md)、
> [20261126-channel-iteration-design.md](../discuss/20261126-channel-iteration-design.md)。

## 1. 背景与目标

### 1.1 业务背景

特征平台服务算法、运营、产品同学，咨询集中在：**特征口径**（定义/单位/来源/版本）、
**特征查询**（能否查/在哪张表/怎么查）、**接入用法**（接入方式/依赖/样例）。

现人工模式：提问者在飞书群 @特征平台小助手 → 工单群内 AI 先答 → 值班同学人工兜底。
经验分布：咨询类约 60%；其余为开发需求、接入需求、权限申请、故障/数据质量、状态查询、配额、平台 Bug。

### 1.2 目标与成功口径

逐步替代人工值班：AI 先答，解决不了由人工兜底。

| 指标 | 口径 | 参考 |
| --- | --- | --- |
| AI 截流率 | confirmed（用户确认/点赞）或 assumed（回答后 N 分钟无追问且值班未介入） | Keep AI 服务台 53% -> 69%；FanDuel 人工工单 -85% |
| 回答可信度 | 口径类回答必须带可追溯引用（来源 + 文档版本） | Intercom Fin validate |
| 运营指标 | ACK 时延、排队时长、生成时延、失败率、引用命中率、拒答率、工单转化率 | 上线看板与评测集 |

### 1.3 量级与形态

内部平台、QPS 低：单进程 FastAPI + 进程内 worker 轮询 + 单库 PostgreSQL；
不引入 MQ、分布式调度、多智能体编排（调研一致结论）。

## 2. 分阶段范围

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 骨架 | 问答/会话/轮次/运行记录/工单 API；Alembic；测试 | 已交付（旧四表，已被模型 v2 取代） |
| **Phase 0 后端就绪** | 数据模型 v2（已完成）、提交幂等（已完成）、生成后校验（已完成）、EXPIRED 清理（已完成）、真实模型（provider 已装配）、真实检索 | 部分完成 |
| **Phase 1 飞书工单群 AI 先答** | 建群回调绑定、owner 全收 / 其他人 @、COLLECTING 合并、AI 先答、回答投递与重试、空闲单卡关单 | 已实现；真实租户联调待做 |
| **Phase 2 网页聊天窗口** | 网页聊天、引用溯源、一键转工单、反馈；SSO | 待办 |
| **Phase 3 知识回流闭环** | 已解决工单问答对经确认回流知识库；分渠道评测常态化 | 远期 |

明确不做：全量群消息意图识别、自建向量数据库、多智能体编排、分布式调度（触发信号见 12.2）。

## 3. 整体架构

### 3.1 架构图

```text
飞书工单群(Phase 1)              特征平台网页(Phase 2)
   │ 事件订阅(WS/回调)               │ HTTP(SSO)
   ▼                                 ▼
┌─ 渠道接入层 channels/ ──────────────────────────────┐
│ feishu/                                            │
│  event_receiver   3s ACK；UNIQUE(conversation,     │
│                    external_message_id) 幂等       │
│  dispatcher       @ / 发起人判定 / COLLECTING 合并   │
│                   轮次合并（落库，非内存）          │
│  reply_sender     轮询 run/turn 终态 → 卡片 → reply │
│  delivery_retry   发送失败的出站消息重试            │
│ card              引用 / 反馈 / 转工单按钮          │
└──────────┬─────────────────────────────────────────┘
           │ POST /api/v1/chat/messages（channel, external_message_id, question）
           ▼
routers ── dependencies ── services（auth / conversation / run / answer / ticket）
           │                        │
           ▼                        ▼
   models（会话/消息/轮次/执行/工单/知识/引用）   infrastructure（db / retrieval / model_client）
           │                        │
           ▼                        ▼
   DB: PostgreSQL(Alembic)    worker: claim(QUEUED+available_at)
                              → RUNNING(租约) → 事务外[检索→生成→校验]
                              → 落库回答消息+引用 → SUCCEEDED/FAILED/EXPIRED
```

### 3.2 组件职责

| 组件 | 职责 |
| --- | --- |
| `channels/feishu/*`（已实现） | 事件接收与幂等、工单群绑定闸门、owner 全收 / 其他人 @、COLLECTING 轮次维护、回复与卡片发送、卡片回调 | 已实现文本回复、退避重试、空闲单卡与 `card.action.trigger`；剩余真实租户联调与流式更新 |
| `services/conversation` | 创建/复用会话、入站消息落库、轮次收集与提交、web 插话作废、解决归属 |
| `services/run` | run attempt 领取（CAS + 租约 + available_at）、失败重试、EXPIRED、结算 |
| `services/answer` | 检索 → 生成 → 校验 → 落库回答消息与引用 |
| `services/handoff` | 网页转人工、飞书线程桥接、网页/群消息互转 |
| `services/ticket_group` | 工单群 PENDING 收敛、回调绑定、卡片/群事件关单 |
| `services/csat` | 满意度调查发起与提交（工单群本阶段关闭）；`services/reminder` 负责空闲单卡 |
| `worker` | 轮询领取、恢复过期租约、超时提醒、触发投递重试 |
| `infrastructure` | 数据库、检索 provider、模型 provider |

### 3.3 运行时与并发

- 单进程 FastAPI（lifespan 启动 worker 与渠道任务）；事件接收、收集窗口计时、回复轮询均为 asyncio 任务，与生成 worker 分离。
- COLLECTING 窗口**落库**（`turns.collect_until`），重启不丢；窗口由定时扫描关闭，不依赖内存定时器。
- 窗口封口与消息追加用**同一行上的条件 UPDATE 互斥**：封口要求 `status=COLLECTING AND collect_until<=now`，
  追加要求 `status=COLLECTING` 并延长窗口；只有一方能成功，另一方改为新建轮次，避免“消息挂上但未合并”。
- 会话内串行由唯一索引保证：同一 conversation 最多一个 `RUNNING` turn；`QUEUED` 可多个按 FIFO 领取。
- 单实例内 `ask` 另按会话 key 取 asyncio 锁（`external_ref` 或 `web:owner`），
  避免同会话并发写竞争（pytest 的临时 SQLite 上尤其明显）；多实例由 DB 行锁 / 条件 UPDATE 兜底。
- worker 每轮先做维护（关闭收集窗口、回收过期租约、投递待发送消息），再领取执行。

### 3.4 架构硬约束（调研复核结论）

1. **快速 ACK**：渠道入口只做校验与落库（不调用模型），落库成功即回 200；
   落库失败返回 5xx，交给飞书按至少一次语义重试；生成一律异步。
2. **外部 AI 调用不占数据库事务**：领取/结算短事务；检索、模型、校验在事务外。
3. **至少一次 + 幂等**：入站按 `external_message_id` 唯一；提交按 `client_request_id` 唯一；
   结算只处理未终结的 run。
4. **会话内串行**：同一会话唯一 `RUNNING` turn；新消息排队，不并发生成。
5. **可恢复轨迹**：messages / turns / runs 全量落库，轨迹可重建；步骤级轨迹按需新增 run_steps。
6. **先落库后发送**：回答先写 outbound message（PENDING），发送成功后置 SENT；失败可重试，不重复生成。
7. **单库轻量**：不因渠道接入升级基础设施。

### 3.5 关键取舍

| 取舍 | 结论 | 理由 |
| --- | --- | --- |
| 是否建 messages 表 | **建** | 群聊多参与方、碎片合并、人工插话、知识回流、投递状态都需要逐条留痕 |
| 轮次收集窗口 | 落库为 COLLECTING，非内存 | 重启不丢、可审计；参考 OpenAI Thread 收集语义 |
| 执行模型 | run 1:N（每次重试新 attempt） | 历史失败不被覆盖；对齐 Temporal Activity/OpenAI Run |
| 引用存储 | 独立 citations 表 | 版本对账、失效检测、命中率统计、权限审计 |
| 会话并发 | 会话内串行 + 渠道语义（web latest-wins / 群聊排队） | 对齐 OpenAI 单活跃 run、Salesforce 423 busy |
| 工单 | 独立资源，引用会话/轮次/消息 | Zammad Ticket/Article 分离 |
| 知识源 | source → document(version) → chunk(外置) | FastGPT dataset/collection/data |
| 时间/枚举/建表 | naive UTC；字符串枚举；Alembic | 保持既有约定 |
| 开源自研 vs 厂商托管 | 自研后端 + 官方 SDK | 保留引用、版本、工单闭环控制权 |

## 4. 渠道与交互协议

### 4.1 渠道总览

| 渠道 | 触发 | 会话语义 | 归属 |
| --- | --- | --- | --- |
| `feishu_group` | 仅已绑定工单群：owner 全部消息、其他人 @；`/收集` 只恢复已有会话 | 一个工单群一个会话（`external_ref=chat_id`）、会话内串行排队、跨用户不作废 | owner 来自建群回调 |
| `feishu_p2p`（可选） | 私聊机器人 | 单人 latest-wins | 用户 |
| `web` | 网页聊天窗 | 单人 latest-wins | SSO 用户 |

事件入口有两种，由配置与飞书后台共同决定：

| 入口 | 配置 | 适用场景 |
| --- | --- | --- |
| HTTP 回调（默认） | 飞书后台 Request URL 指向 `POST /api/v1/channels/feishu/events` | 有固定公网域名 |
| 长连接（WebSocket） | `FEISHU_LONG_CONNECTION_ENABLED=true`，飞书后台订阅方式选「长连接」 | 内网机器、无公网入口、临时隧道域名频繁变化 |

长连接由应用主动外连飞书网关，断线自动重连；SDK 事件会还原成与 HTTP 回调一致的
事件字典，复用 `process_feishu_event`，触发判定、幂等与落库逻辑完全一致。两种入口二选一，
同时开启只会让其中一种实际收到推送。

官方约束：仅企业自建应用支持长连接；事件须 3 秒内处理完成（本实现等待上限 2.5 秒）；
开发者后台必须检测到至少一个客户端在线，才能保存「使用长连接接收事件」；事件配置与
回调配置是两个独立开关。

### 4.2 飞书群聊协议

1. **只有绑定工单群才响应**：工单群由特征平台机器人建群后回调本服务绑定；
   没有 `Ticket.bind_status=BOUND` 的群不建 `Conversation`、不落消息、不进入 AI。
   三路信号（建群回调 / 群事件 / 首条消息）都按 `chat_id` 收敛到同一张 `PENDING` 工单。
2. **owner 全收，其他人 @**：owner（提问者 open_id）来自建群回调，不从群消息推断，
   绑定后不可变；其他成员只有 @机器人 才进入问答链路。
3. **群级 session window**：一个工单群一个收集窗口；窗口内 owner 消息与其他人 @ 消息逐条落库并挂
   `turn_id`，每条刷新 `collect_until = now + GROUP_COLLECT_SECONDS`（默认 30 秒）。
   超过该静默间隔没有新消息即关闭窗口、生成 `merged_question`；多人参与时按 `[发送者] 内容` 标注。
4. **窗口关闭**：定时任务用条件 UPDATE 抢占到期的 COLLECTING turn（置 `QUEUED`），
   抢占成功才读取消息生成 `merged_question`；与消息追加并发时只有一方成功。
5. **排队**：同一会话已有 `RUNNING` turn 时，新 turn 留在 `QUEUED` 按 FIFO 等待；不并发、不作废。
6. **显式命令**：`/收集` 只恢复已有会话并清空转人工标记，不创建新会话；
   文字关单命令（`/结束`、`/解决`、`@机器人 解决`）已删除，关单只由空闲卡片点击触发。
7. **结束后**：非 @ 消息不再收集；`CLOSED` 为终态，新消息落库提示但不重开。
8. **监听范围 ≠ 响应范围**：非 @ / 非发起人的消息不进入问答链路；全量权限只用于接收判定。
9. **撤回**：订阅 `im.message.recalled_v1`，撤回消息置 `RECALLED`，不参与未封口 Turn 合并。
10. **转人工暂停**：`handoff_at` 非空时群聊也暂停 AI，回一条提示；`/收集` 清标记恢复。
11. **撤回后的顺序**：同一线程合并按 `event_time`；多个 Turn 领取按 `first_message_at`。
12. **群生命周期关单**：订阅 `im.chat.member.bot.added_v1`（登记 PENDING）、
    `im.chat.disbanded_v1` 与 `im.chat.member.bot.deleted_v1`（工单 RESOLVED、会话 CLOSED、取消未执行轮次）。

> 不设 10 分钟或 3 轮上限，窗口由静默间隔控制；窗口参数后续可调。

```text
用户A：@小助手 请问 user_gender   ← 触发；创建 COLLECTING turn；落库消息1
用户A：它的单位是什么             ← 同线程 COLLECTING；落库消息2；刷新 30s
（30 秒静默）→ turn QUEUED（merged_question）
（若同会话已有 RUNNING → 排队；否则领取）→ 生成 → 回答消息 PENDING → reply → SENT
值班同学：（与同事讨论）          ← 不触发、不作废；离线沉淀
```

### 4.3 权限依赖与降级

| 目标 | 权限 | 性质 |
| --- | --- | --- |
| 收群内 @机器人 消息 | `im:message.group_at_msg` | 常规 |
| 收群内所有用户消息 | `im:message.group_msg` | 敏感，需审批 |
| 发消息 / reply | `im:message:send_as_bot` | 常规 |
| 表情回执 | `im:message.reaction` | 常规 |
| 用户姓名 | `contact:user.base:readonly` | 常规/敏感（按租户） |

显式 @ 触发只依赖常规权限；owner 免 @ 与群会话沉淀依赖敏感权限，拿不到则退化为「仅 @ 触发」。
机器人只应被拉入工单群：没有绑定回调的群不会创建会话，只登记 `PENDING` 工单，
因此不再需要群白名单，也不会因任意群消息产生 AI 噪声。

### 4.4 回复体验

reply 到触发消息形成线程；收到消息异步加 `Typing` 表情回执。
AI 回答以卡片发送：多条输入时用折叠面板展示“已综合 N 条消息”，正文按 ≤2000 字分段，
引用以可点击链接展示，底部带「有帮助 / 没帮助」按钮；用户点击后写回回答消息的 `feedback`。
模型会收到带编号的输入消息（`[M1] 发送者：摘要`）与来源列表（`[S1] 标题（版本）`），
system prompt 要求分别用 `[M序号]`、`[S序号]` 标注；服务端只保留回答中实际标注 `[S序号]` 的引用。
文本仍用于告知、提醒与失败提示。
交互卡片用于三类服务动作：

| 卡片 | 时机 | 按钮 |
| --- | --- | --- |
| 解决确认 | 工单群最后一条消息后默认 3 小时无新消息（最低 2 小时），每工单一次 | 已解决 / 还没解决 |
| 满意度 | 工单群本阶段关闭；网页旧链路保留 | 1–5 分 |

按钮回调统一走事件接口的 `card.action.trigger`，`value` 内带
`{action, conversation_id, score?}`；只有会话发起人可以操作。
卡片 JSON 构造见 `channels/feishu/cards.py`，字段以飞书开放平台为准，需测试企业联调核验。

## 5. 功能流程

### 5.1 飞书群问答全链路

```text
用户A       飞书        渠道接入层                   DB                  worker
 │@+碎片 ───►│ 事件 ───►│ 校验 + 落库 → 200         │                    │
 │           │          │ 幂等：external_message_id │                    │
 │           │          │ 触发→COLLECTING turn      │                    │
 │           │          │ 落库 inbound message ────►│                    │
 │（碎片）───►│ ────────►│ 追加消息、刷新 collect_until                  │
 │           │          │〔到期扫描〕turn QUEUED ──►│                    │
 │           │          │                           │◄── claim(串行) ────│
 │           │          │                           │    RUNNING+租约    │
 │           │          │                           │    检索/生成/校验  │
 │           │          │                           │◄─ 回答消息 PENDING │
 │           │          │ 轮询到终态 ◄──────────────│    citations 落库  │
 │           │◄─ reply ─│ 发送成功 → message SENT   │    run SUCCEEDED   │
 │◄─ 线程回答│          │ 发送失败 → FAILED → 重试   │                    │
```

回答投递前附带本轮输入消息摘要（`turn_messages`），明确这次回答覆盖了哪几条；
飞书 reply 到该 Turn 最后一条入站消息，线程根不变。

### 5.2 Web 问答与插话作废

```text
POST /messages → 创建/复用 ACTIVE 会话 → 入站消息 → turn QUEUED（或直接 COLLECTING）
新提问到达 → 旧的非终态 turn 置 SUPERSEDED（记录 superseded_by_turn_id）
           → 旧 QUEUED run 置 CANCELLED；RUNNING run 结算时发现 turn 已作废 → 丢弃结果
```

群聊不触发跨用户作废；web 保持 latest-wins。被作废轮次的问题仍进入下一轮上下文：
`load_history` 对 `SUPERSEDED` 只带 `Q:` 不带废弃回答，保证“那它的字段呢”这类追问有指代。

### 5.3 执行、重试与租约

```text
turn QUEUED → 创建 run#1 QUEUED → claim → RUNNING（locked_until = now + lease）
成功 → 回答消息 + citations → run SUCCEEDED → turn COMPLETED
失败 → run FAILED（记录 last_error）
      ├─ attempt_no < max → 新建 run#(n+1) QUEUED，available_at = now + 退避；turn 回 QUEUED
      └─ 达到上限 → turn FAILED + 自动转人工（见 5.4）
租约过期（worker 崩溃）→ 条件 UPDATE 抢占仍为 RUNNING 且过期的 run → EXPIRED
      ├─ attempt_no < max → 新建下一次 run QUEUED（立即或退避）
      └─ 达到上限 → turn FAILED
```

领取按 `coalesce(turn.first_message_at, turn.created_at)` 排序：事件乱序到达时仍按用户真实
首条消息时间执行；同会话串行仍由唯一 `RUNNING` 保证。

### 5.4 转人工与工单闭环

```text
工单群：AI 回答 → 值班同学直接在群里回复（outbound message，sender=HUMAN），不作废 AI 轮次
工单来源：只由 `TicketGroupService` 写入（建群回调 / 群事件 / 首条消息），不再提供对外手工建单接口
网页（P2 旧链路）：POST /conversations/{id}/handoff
  → 创建 ticket（关联 conversation）→ OPEN
  → 向 FEISHU_HANDOFF_CHAT_ID 发通知卡片（群聊会话直接在当前群提示，不依赖固定群）
  → 卡片发送成功返回 message_id，记为 handoff_ref = chat_id:message_id（线程根）
  → 会话 handoff_at 非空，AI 暂停
网页用户继续发言：POST /conversations/{id}/messages → 转投线程根
线程内非发起人回复：事件 → 写回网页会话（outbound message，sender=HUMAN，状态 SENT）
  会话已 RESOLVED 时仍写回，保留人工补充；CLOSED 不再桥接
线程内发起人回复：写回网页会话（inbound message）
值班解决工单：ticket RESOLVED → 会话 RESOLVED + AGENT_CONFIRMED → 发起满意度
发起人确认：POST /conversations/{id}/resolve → 会话 RESOLVED + USER_CONFIRMED，
  同时解决未关闭工单 → 发起满意度
Phase 3：已解决工单问答对 → 人工确认 → 写入知识库（知识源表在接检索时迁移新增）。
```

**自动转人工**（`run_service.finish` 重试耗尽时触发，与手动 handoff 共用 `HandoffService.escalate`）：

```text
turn FAILED → 复用未关闭工单或新建 ticket（category=OTHER, priority=HIGH）
           → 写 conversation.handoff_at，取消该会话其余 COLLECTING/QUEUED 轮次
             被取消且已有入站消息的轮次逐条发告知（含工单号），不静默丢弃
           → 向工单群投递转人工通知卡片（群聊本身就在通知群时跳过，避免重复）
           → 给用户一条告知消息：已转人工 + 工单号
              web 落 SENT；飞书落 PENDING，reply 到该轮首条入站消息
```

- 自动转人工后 web 会话暂停 AI（`ask` 返回 409）；群聊同样暂停并回提示，
  发送 `/收集` 清空 `handoff_at` 恢复 AI。
- `handoff_at` 对飞书线程只作记录，桥接与“暂停 AI”判断仍以 `channel=web` 为准。

### 5.5 工单群空闲单卡与关单（已实现）

```text
T0 AI 回答成功（工单群）：next_reminder_at = 最后一条群消息时间 + effective(CONVERSATION_REMINDER_MINUTES)
   默认 180 分钟，配置低于 120 分钟时按 120 分钟执行；每工单只排一次
T1 到期：发「问题解决了吗」卡片，reminder_count=1，next_reminder_at=None
点击「已解决」：工单 RESOLVED（resolved_by=card）、会话 CLOSED、取消未执行轮次
点击「还没解决」：只记录 last_reminded_at，不再发下一轮卡片
无点击：不自动关单、不重复发卡（不做 T2/T3、不做假定解决）
```

- 新消息重置空闲计时，但不重发卡片；`TICKET_GROUP_REMINDER_ENABLED=false` 时完全不发卡。
- 提醒扫描用条件 UPDATE 抢占（`next_reminder_at` 仍等于到期值）；用户刚有新活动时跳过。
- 工单群满意度本阶段关闭（`TICKET_GROUP_CSAT_ENABLED=false`），关单不发起评分卡。
- 网页旧链路的 USER_CONFIRMED / AGENT_CONFIRMED 满意度逻辑保留在 P2，不在本阶段扩展。

### 5.6 知识源入库与检索

```text
飞书文档（revision）┐
历史工单（已解决）  ├→ 知识源登记（后续迁移新增）→ 文档版本（后续迁移新增）
平台代码（commit）  │        → 切片/向量（外置）→ INDEXED
特征 SQL（任务版本）┘
检索：按提问者可见范围过滤 → top_k → citations（来源 + 版本快照）
```

### 5.7 生成后校验

```text
AssistantReply → 结构校验 → 引用必须 ⊆ 本次检索结果 → 回答非空且不过短
  →（可选）grounded/置信度 → 不通过：拒答文案 + 转工单入口；不落半可信回答
```

## 6. 数据模型（已落库，6 张主表 + 1 张输入快照表）

### 6.1 关系总览

```text
conversations 1 ─── N messages ─────────────┐ (runs.answer_message_id)
      │ 1                                   │
      ├── N turns 1 ─── N runs 1 ─── N citations
      │       │ 1
      │       └── N turn_messages（输入消息快照）
      │ 1
      └── N tickets

参与者从 messages 派生（sender_type / sender_ref）；
run_steps 与 knowledge_sources / knowledge_documents 在对应功能落地时再迁移新增。
```

### 6.2 表定义

**conversations 会话**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | str PK | `conv_...` |
| channel | str | `feishu_group` / `feishu_p2p` / `web` |
| external_ref | str? | 工单群/私聊为 `chat_id`；web 为空 |
| owner_user_id | str idx | 提问者（web 为 SSO user，群聊为 open_id） |
| status | str idx | ACTIVE / RESOLVED / CLOSED |
| title | str? | 线程摘要（可空） |
| resolution / resolved_at / resolved_by | str? / datetime? / str? | 解决归属：USER_CONFIRMED / AGENT_CONFIRMED / ASSUMED_TIMEOUT |
| handoff_at / handoff_ref | datetime? / str? | 网页转人工时间；桥接线程 `chat_id:message_id` |
| reminder_count / last_reminded_at / next_reminder_at | int / datetime? / datetime? | 工单群空闲单卡状态 |
| csat_requested_at / csat_score / csat_comment / csat_submitted_at | datetime? / int? / text? / datetime? | 满意度；每解决周期一次，重新打开清空 |
| created_at / last_active_at / closed_at | datetime | naive UTC |

索引：`UNIQUE(channel, external_ref) WHERE external_ref IS NOT NULL`；
`UNIQUE(owner_user_id) WHERE channel='web' AND status='ACTIVE'`；
`(status, last_active_at)`；`(status, next_reminder_at)`。

**messages 消息**

| 字段 | 说明 |
| --- | --- |
| id / conversation_id FK idx / turn_id FK? idx | |
| direction | INBOUND / OUTBOUND |
| sender_type | USER / BOT / HUMAN / SYSTEM |
| sender_ref / sender_name | 发送者标识与展示名 |
| external_message_id | 飞书 message_id；出站卡片发送成功后回填返回的 message_id；web 入站为空 |
| event_time | 飞书消息发生时间；合并窗口按 `coalesce(event_time, created_at)` 排序 |
| content_type | TEXT / CARD |
| content | 文本内容（卡片为 JSON 文本） |
| raw_payload | 原始事件 JSON（可空，审计用） |
| status | RECEIVED / RECALLED / PENDING / SENDING / SENT / FAILED / CANCELLED |
| feedback | UP / DOWN（仅回答消息，反馈按钮写回） |
| error | 发送失败原因 |
| delivery_attempts / next_delivery_at | 投递尝试次数；`SENDING` 时表示租约到期时间 |
| reply_external_message_id | 回复某条飞书消息（线程追问 / 卡片 / 桥接） |
| delivery_chat_id | 主动发送到某个群（网页转人工通知） |
| created_at / sent_at | |

唯一：`(conversation_id, external_message_id) WHERE external_message_id IS NOT NULL`；
索引：`(conversation_id, created_at)`、`(turn_id)`、`(status)`。

**turns 轮次**

| 字段 | 说明 |
| --- | --- |
| id / conversation_id FK idx | |
| status | COLLECTING / QUEUED / RUNNING / COMPLETED / FAILED / SUPERSEDED / CANCELLED |
| merged_question | 合并后的问题快照（提交时生成） |
| message_count | 本轮收集的入站消息数 |
| first_message_at / last_message_at | 收集区间 |
| collect_until | 静默窗口截止时间（COLLECTING 用） |
| client_request_id | Web 提交幂等键（可空） |
| superseded_by_turn_id | 被哪一轮取代（仅存 id） |
| created_at / updated_at | |

部分唯一索引：`(conversation_id) WHERE status='COLLECTING'`；
`(conversation_id) WHERE status='RUNNING'`；
`(conversation_id, client_request_id) WHERE client_request_id IS NOT NULL`；索引 `(status, created_at)`。

**turn_messages 轮次输入快照**

| 字段 | 说明 |
| --- | --- |
| id / turn_id FK idx / message_id FK idx | 均 `ON DELETE CASCADE` |
| position | 本轮内顺序，从 1 开始 |
| sender_ref / sender_name | 发送者（多人同窗时用于回复标注） |
| excerpt | 封口时截断的摘要（80 字 + `…`） |
| created_at | |

唯一：`(turn_id, message_id)`。封口时与 `merged_question` 用同一份非空入站消息列表；
`messages.turn_id` 仍是反向索引，本表是不可变快照，用于“这次回答针对哪几条消息”。

**runs 执行（attempt）**

| 字段 | 说明 |
| --- | --- |
| id / turn_id FK idx | |
| attempt_no | 从 1 开始 |
| status | QUEUED / RUNNING / SUCCEEDED / FAILED / CANCELLED / EXPIRED |
| available_at | 最早可领取时间（重试退避） |
| locked_until | 租约到期（RUNNING 用） |
| started_at / finished_at | |
| last_error | 本次尝试失败原因 |
| answer_message_id | FK messages?，成功后的回答消息 |
| provider / model | 模型标识 |
| prompt_tokens / completion_tokens | 用量（可空） |
| created_at | |

唯一：`(turn_id, attempt_no)`；部分唯一 `(turn_id) WHERE status IN ('QUEUED','RUNNING')`；
索引：`(status, available_at)`、`(locked_until)`。

**tickets 工单**

| 字段 | 说明 |
| --- | --- |
| id / conversation_id FK? idx / turn_id FK? idx / message_id FK? idx | |
| owner_user_id idx | 提问者；PENDING 时为空，BOUND 后写入且不可变 |
| chat_id | 工单群 chat_id；一个群一张工单 |
| group_name | 建群回调或群事件带来的群名 |
| bind_status | PENDING / BOUND |
| bind_source | CALLBACK / GROUP_EVENT / FIRST_MESSAGE / WEB_CREATE |
| bound_at | 绑定时间 |
| category | 见 6.3 |
| status | OPEN / IN_PROGRESS / WAITING_USER / RESOLVED / CLOSED |
| priority | LOW / NORMAL / HIGH / URGENT |
| summary / detail / resolution | summary 非空；PENDING 写占位「待绑定工单」 |
| assignee_ref | 值班同学 |
| created_at / updated_at / resolved_at | |

部分唯一：`(conversation_id) WHERE status IN ('OPEN','IN_PROGRESS','WAITING_USER')`；
部分唯一：`(chat_id) WHERE chat_id IS NOT NULL`。`PENDING` 默认不对外展示。

**citations 引用**

| 字段 | 说明 |
| --- | --- |
| id / run_id FK idx | |
| source_type / source_id / title / doc_version / snippet / url | 快照，防来源后续变更 |
| rank / score | 排序与相关度 |
| created_at | |

唯一：`(run_id, rank)`。
知识源登记表（source / document 版本）在接入真实检索时通过新迁移新增，届时再给引用补 `document_id`。

### 6.3 枚举

| 枚举 | 取值 |
| --- | --- |
| ChannelType | `feishu_group` / `feishu_p2p` / `web` |
| ConversationStatus | `ACTIVE` / `RESOLVED` / `CLOSED` |
| ResolutionMode | `USER_CONFIRMED` / `AGENT_CONFIRMED` / `ASSUMED_TIMEOUT` |
| TicketBindStatus | `PENDING` / `BOUND` |
| TicketBindSource | `CALLBACK` / `GROUP_EVENT` / `FIRST_MESSAGE` / `WEB_CREATE` |
| MessageDirection | `INBOUND` / `OUTBOUND` |
| SenderType | `USER` / `BOT` / `HUMAN` / `SYSTEM` |
| MessageStatus | `RECEIVED` / `RECALLED` / `PENDING` / `SENDING` / `SENT` / `FAILED` / `CANCELLED` |
| TurnStatus | `COLLECTING` / `QUEUED` / `RUNNING` / `COMPLETED` / `FAILED` / `SUPERSEDED` / `CANCELLED` |
| RunStatus | `QUEUED` / `RUNNING` / `SUCCEEDED` / `FAILED` / `CANCELLED` / `EXPIRED` |
| TicketStatus | `OPEN` / `IN_PROGRESS` / `WAITING_USER` / `RESOLVED` / `CLOSED` |
| TicketPriority | `LOW` / `NORMAL` / `HIGH` / `URGENT` |
| TicketCategory | `FEATURE_DEFINITION` / `FEATURE_LOOKUP` / `USAGE` / `DEV_REQUEST` / `ONBOARDING` / `ACCESS_REQUEST` / `DATA_ISSUE` / `OTHER` |
| KnowledgeSourceType | `FEISHU_DOC` / `TICKET` / `CODE` / `SQL` / `MANUAL`（引用来源类型） |

### 6.4 状态机

```text
Conversation: ACTIVE -> RESOLVED / CLOSED
              RESOLVED -> ACTIVE（重新提问）/ CLOSED
              CLOSED 终态

解决归属（RESOLVED 时）:
  USER_CONFIRMED    发起人点击已解决 / 网页确认
  AGENT_CONFIRMED   值班解决工单
  ASSUMED_TIMEOUT   T3 超时自动关闭（只关会话，不关工单）
  重新打开会清空 resolution / 提醒 / CSAT，允许再次评价。

Turn: COLLECTING -> QUEUED / CANCELLED
      QUEUED     -> RUNNING / SUPERSEDED / CANCELLED
      RUNNING    -> COMPLETED / FAILED / SUPERSEDED / CANCELLED
      COMPLETED / FAILED / SUPERSEDED / CANCELLED 终态

Run:  QUEUED  -> RUNNING / CANCELLED
      RUNNING -> SUCCEEDED / FAILED / EXPIRED / CANCELLED
      EXPIRED/FAILED 后可创建下一次 attempt（不修改历史行）

Ticket: OPEN -> IN_PROGRESS
        IN_PROGRESS -> WAITING_USER / RESOLVED
        WAITING_USER -> IN_PROGRESS / RESOLVED
        RESOLVED -> CLOSED / OPEN（重开）
        CLOSED 终态

Message(出站): PENDING -> SENDING -> SENT / FAILED
               SENDING 租约（默认 2 分钟）过期 -> 可被重新领取（至少一次）
               PENDING / SENDING / FAILED --(轮次 SUPERSEDED / CANCELLED)--> CANCELLED（不再发送）
```

### 6.5 归属与权限

- web：conversation.owner_user_id = SSO 用户；跨用户 404。
- 飞书群：conversation 按线程归属提问者；其他参与方从 messages 派生（sender_type / sender_ref），
  值班同学读取权限尚未落地（当前 API 严格按 owner 校验）。
- 检索：知识源可见范围过滤在接入真实检索时实现（先于召回）。

## 7. AI 与检索

### 7.1 契约

```python
RetrievalProvider.search(question, top_k) -> list[Citation]
ChatModel.answer(question, history, citations) -> AssistantReply
```

模型返回必须经 Pydantic 校验；引用落 citations 表，同时保留快照字段。

### 7.2 知识源与版本

| 源 | source_type | source_ref | doc_version |
| --- | --- | --- | --- |
| 飞书文档 | FEISHU_DOC | 文档 token | revision（或人工版本号，待拍板） |
| 历史工单 | TICKET | ticket id | 解决时间/版本 |
| 平台代码 | CODE | repo + path | commit |
| 特征 SQL | SQL | 库表/任务 id | 任务版本/上线日期 |

当前只有 `citations` 快照字段；`knowledge_sources` / `knowledge_documents` 在接入真实检索时
通过新迁移新增，避免提前固化切片/权限 schema。

### 7.3 上下文组装

token 预算 + 旧轮摘要压缩；不采用「只保留最近 N 轮」。历史来自 messages + turns，
不再只取历史问题文本。

### 7.4 生成后校验

结构校验 → 引用 ⊆ 本次检索 → 非空/不过短 →（可选）grounded/置信度 → 失败拒答 + 转工单。

## 8. 安全与身份

- web（Phase 2）：SSO/JWT；角色（算法/运营/产品/值班/管理员）。
- 飞书（Phase 1）：open_id 映射；校验 tenant_key；群内权限由飞书群控制。
- 信任层（P1）：PII 脱敏、提示注入检测、输出安全检查、审计。
- 知识源权限：visibility_scope 在检索阶段过滤，不依赖模型。

## 9. 测试策略

当前 108 个用例，临时 SQLite（仅测试）+ 真实 Alembic 迁移建表，覆盖：

| 用例族 | 覆盖 |
| --- | --- |
| 消息幂等 | 同 external_message_id 重复事件只落一条 |
| COLLECTING | 窗口内消息合并为一个 turn；到期转 QUEUED |
| 会话串行 | 同会话同时最多一个 RUNNING；QUEUED 按 FIFO |
| run attempt | 失败创建新 attempt；历史 run 不被覆盖；达到上限 turn FAILED |
| 租约过期 | run EXPIRED → 新 attempt；不重复写回答 |
| 引用 | 不存在的引用被校验拒绝；有效引用落 citations 表 |
| 工单 | 状态流转、同会话唯一未关闭工单 |
| 工单群绑定 | `chat_id` 唯一；PENDING 不建会话；三路信号收敛同一工单；回调幂等、owner 冲突保留原值；HMAC 签名/时间戳/nonce 拒绝 |
| 飞书事件 | URL 校验、@ 触发、无绑定群只登记 PENDING、owner 免 @、其他人 @ 才收集、群级窗口、多人标注、`/收集` 只恢复、事件幂等 |
| 投递 | 成功置 SENT；失败累加重试并退避 |
| 会话生命周期 | RESOLVED/CLOSED 流转；关闭取消未执行轮次 |
| 转人工 | 建工单、暂停 AI、重复 handoff 返回同一工单 |
| 桥接 | 网页消息转投线程；线程人工回复写回网页；发起人消息回写；事件幂等 |
| 空闲单卡 | 每工单只发一次；新消息重置计时不重发；无点击不自动关单；点击已解决关工单+会话 |
| 群生命周期 | 群解散/助手被移出关闭工单与会话并取消未执行轮次 |
| 满意度 | 工单群本阶段关闭；网页旧链路保留确认解决后发起、评分落库、重复提交 409 |
| 卡片权限 | 仅发起人可提交；非发起人操作被忽略 |
| 失败转人工 | 重试耗尽建工单、置 handoff、通知群并告知用户；群聊在通知群时不重复发卡片 |
| 窗口封口 | 封口后到达的消息新建轮次，不出现“挂上但未合并” |
| 事件落库 | 同步落库后再 ACK；处理失败返回 500；重复事件幂等 |
| 作废投递 | 已作废轮次的出站消息置 CANCELLED、不发送 |
| 上下文继承 | `SUPERSEDED` 轮次的问题进入下一轮 history，不带废弃回答 |
| 并发幂等 | 并发重复飞书事件只落一条；并发 web 提问经会话行锁保持 latest-wins |
| 转人工告知 | 被转人工取消的排队轮次逐条收到告知（含工单号） |
| 桥接与关闭 | RESOLVED 后线程回复仍写回；CLOSED 拒绝时落库原消息 + BOT 提示并返回 200 |
| 投递抢占 | `SENDING` 条件 UPDATE 领取；已发送不重复；失败退避期内不重试 |
| 事件时间 | 飞书事件乱序到达时按 `event_time` 合并 |
| 非文本 | 图片/文件等落库并回复「暂不支持」，不创建轮次 |
| 输入快照 | 封口写入 `turn_messages`；API 返回；飞书回答前展示覆盖消息摘要；reply 最后一条 |
| 撤回 | `im.message.recalled_v1` 置 `RECALLED`；未封口合并跳过；全部撤回则 Turn 取消 |
| 转人工暂停 | 群聊 `handoff_at` 非空时拒绝 AI 并提示；`/收集` 恢复 |
| 回执与反馈 | 收到消息加 `Typing` 表情；回答卡片折叠摘要、引用编号、反馈按钮写回 `messages.feedback` |
| 领取顺序 | 多 Turn 按 `coalesce(first_message_at, created_at)` 领取 |
| 指标与 trace | `/api/v1/metrics` 计数/时延/比率；`/api/v1/chat/traces/{message_id}` 追溯 turn → run |
| 长连接 | SDK 消息/撤回事件还原为 webhook 结构；未启用或缺应用凭证时不启动连接 |
| 审查修复 | 有效租约、租约耗尽转人工、结算条件抢占、SENDING 崩溃回收、加密事件验签解密、Alembic 版本校验 |
| 模型装配 | placeholder 与 openai_compatible（缺 key 报错） |
| 临时目录 | 项目根目录启动时固定到 `qoder/tmp`，环境变量与实际临时文件落点一致 |
| 迁移 | Alembic 升级后表/列/部分唯一索引与模型一致 |

尚未覆盖：真实租户的卡片渲染与回调结构、知识回流、多进程并发、PostgreSQL 回归。

## 10. 已知限制

- 数据模型 v2（6 表）+ 工单群绑定字段已落库；飞书工单群绑定、触发判定、回答投递、空闲单卡关单已实现；
  网页转人工桥接与满意度保留为 P2 旧链路；
- 飞书 HTTP 加密事件已支持（签名校验 + AES-256-CBC 解密，需 `FEISHU_ENCRYPT_KEY`）；长连接由 SDK 内置加密；
  流式更新未实现；未配置应用凭据时回答与卡片停留 `PENDING`；
- 工单群绑定回调密钥与空闲卡片尚未在真实租户联调；`PENDING` 工单不对外展示，历史工单不参与群路由；
- 真实检索未接入（模型已支持 OpenAI 兼容 provider）；run_steps、知识源登记表按需迁移新增；
- 单 worker、单库；多实例前需 PostgreSQL 部分索引 + SKIP LOCKED 实测；
- web 会话行锁依赖一次 UPDATE 获取写锁；pytest 的临时 SQLite 为单写，跨会话高并发仍可能 `database is locked`（已设 5 秒 busy timeout）；运行时 PostgreSQL 不受此项限制；
- 投递 `SENDING` 租约固定 2 分钟，发送超过该时长会被重新领取并可能重复发送一次（至少一次）；
  最后一次发送中进程崩溃时，租约到期后统一置 `FAILED`，不会永久卡在 `SENDING`；
- 执行租约取 `max(RUN_LEASE_SECONDS, MODEL_TIMEOUT_SECONDS + 30)`，模型超时内不会被误判过期；
- 投递的飞书 HTTP 调用在数据库事务之外执行，抢占与状态回写各用短事务；
- 启动时校验 `alembic_version` 与迁移 head 一致，落后会拒绝启动并提示 `alembic upgrade head`；
- 非转人工线程里的图片/文件只回复「暂不支持」；转人工线程以 `[图片]/[文件]` 占位桥接，
  附件本体不在网页侧展示；
- 飞书未提供公开的“消息编辑”事件，编辑内容不会实时同步；
- 表情回执需要 `im:message.reaction` 类权限，未授权时静默失败；
- 姓名查询依赖 `contact:user.base:readonly`，未授权时回退 open_id；
- 回答卡片一次性发送，未实现流式增量更新；长回答按 ≤2000 字分段；
- 指标为进程内计数，单实例、重启清零；
- `CLOSED` 为终态不可重开，飞书用户需在新线程重新提问；
- 值班同学读取会话的权限未实现（当前 API 严格按 owner 校验）；
- 无指标、评测、信任层、限流、审计；无 CI；
- 飞书敏感权限 `im:message.group_msg` 未获批时，owner 免 @ 与群会话沉淀降级为「仅 @ 触发」。

## 11. 设计参考

### 11.1 公开平台/开源

| 参考 | 借鉴 |
| --- | --- |
| OpenAI Assistants（Thread/Message/Run/RunStep 与状态枚举） | 会话-消息-执行分层、run 状态、步骤轨迹、单活跃 run |
| Temporal（Activity Retry / Timeout / Heartbeat） | attempt、available_at、locked_until、EXPIRED |
| Chatwoot（conversation open/pending/resolved/snoozed + CSAT） | 会话状态与消息分离；resolved 即发 CSAT、1–5 分、每会话一次；自动解决 |
| Intercom（Conversation Parts、open/closed/snoozed） | 消息 part 化；关闭/转派为一等事件；confirmed / assumed 解决口径 |
| Zammad（Ticket/Article/State、pending reminder / pending close） | 工单独立于消息；两段式超时；提醒按天去重 |
| FreeScout（Conversation status） | 关闭归属 `closed_by` + `closed_at` |
| FastGPT（dataset/collection/data/indexes） | 知识源-文档版本-切片；处理状态 |
| 飞书 lark-cli（官方 MIT，2500+ API） | 渠道接入层直接复用官方 SDK/CLI |

### 11.2 厂商调研

Intercom Fin（三阶段 + validate + confirmed/assumed）、Salesforce（Trust Layer、session 资源、423 busy）、
Zendesk（统一检索 + 权限）、Moveworks（Channel Handoff）、Ada（分类评测 + 3 次重复）、
Sierra（supervisor + trace）、阿里百炼、腾讯 ADP、飞书（3s ACK / 至少一次 / event_id 去重 / 有序事件）。
CSAT 时机、两段式超时与转人工桥接的源码级依据见
[20261126-csat-handoff-timeout-research.md](../discuss/20261126-csat-handoff-timeout-research.md)。

## 12. 演进路线

### 12.1 优先级

| 优先级 | 事项 |
| --- | --- |
| P0 | 数据模型 v2 迁移（已完成）；消息/提交幂等（已完成）；生成后校验（已完成）；EXPIRED 清理（已完成）；飞书工单群模型：建群回调绑定、无绑定群不建会话、仅空闲卡关单（**Phase 1–3 已实施**，见 [20261202-ticket-group-binding-design.md](../discuss/20261202-ticket-group-binding-design.md) 与 [20261202-ticket-group-binding.md](../discuss/20261202-ticket-group-binding.md)）；知识源登记与真实检索；真实模型（provider 已装配）；引用策略拍板 |
| P1 | 飞书流式更新；卡片联调；指标与离线评测（按需新增 run_steps）；信任层；工单分类终版 |
| P2 | 网页聊天窗与转人工（登录 + `feishu_open_id`；本服务建群 + 绑定；P2 再定同步/异步与轮询）；SSO + 角色；知识回流闭环；流式卡片 |

### 12.2 升级信号

同会话并发消息、流式与取消、跨渠道共享会话、单条生成 > 10 秒、队列扫描变慢、部署后卡 RUNNING。

### 12.3 明确推迟

消息队列、分布式调度、多智能体编排、独立向量库。
