# dewu 特征平台助手 设计文档

> 版本：2026-11-26 v3（数据与会话模型重新设计：脱离 EcommerceAssistant，参考 OpenAI Assistants / Temporal / Chatwoot / Intercom / Zammad / FastGPT）
> 实现状态：数据模型 v2（6 表）+ 工单群绑定及 union 身份字段已落库；飞书事件接入、requester 全收 / 其他人 @、回答投递与重试、
> 工单群绑定（回调 + 群事件 + 首条消息收敛）、空闲单卡关单已实现；
> 独立 AI-Service、真实 HTTP RAG、OpenAI 兼容结构化生成、事件加密/签名与内部诊断已接入；
> 用户反馈 2026-12-07 基础飞书联调已跑通。网页转人工与双向桥接、交互卡片（提醒 / 满意度）保留为 P2 旧链路；
> 流式更新、完整知识治理与持续质量评测仍未完成。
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

内部平台、QPS 低：Session Service（FastAPI + worker 轮询）与独立 AI-Service（FastAPI，单 attempt 执行）两个部署单元 + 单库 PostgreSQL；
不引入 MQ、分布式调度、多智能体编排（调研一致结论）。

## 2. 分阶段范围

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 骨架 | 问答/会话/轮次/运行记录/工单 API；Alembic；测试 | 已交付（旧四表，已被模型 v2 取代） |
| **Phase 0 后端就绪** | 数据模型 v2、提交幂等、生成后校验、EXPIRED 清理已完成；HTTP RAG 与结构化生成已接入，真实 Milvus/模型/PostgreSQL 基础链路已跑通；知识覆盖与回答质量持续评测 | 基础链路完成，质量与知识源增量待补 |
| **Phase 1 飞书工单群 AI 先答** | 建群回调绑定、requester union 免 @ / 其他人 @、COLLECTING 合并、AI 先答、回答投递与重试、空闲单卡关单 | 已实现；用户反馈基础联调已跑通，卡片全场景与复杂会话待覆盖 |
| **Phase 2 网页聊天窗口** | 网页聊天、引用溯源、一键转工单、反馈；SSO | 待办 |
| **Phase 3 知识回流闭环** | 已解决工单问答对经确认回流知识库；分渠道评测常态化 | 远期 |

明确不做：全量群消息意图识别、自建向量数据库、多智能体编排、分布式调度（触发信号见 12.2）。

## 3. 整体架构

### 3.1 架构图

> 2026-12-08 校准：下方为总体逻辑视图。**与当前代码完全对应的端到端时序、评测入口、AI-Service/目录分支和逐模块职责，以 [ARCHITECTURE.md](ARCHITECTURE.md) 为准**；AI-Service 字段级契约见 [AI_SERVICE.md](AI_SERVICE.md)。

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
routers ── dependencies ── services（auth / conversation / run / agent_client / ticket）
           │                        │
           ▼                        ▼
   models（会话/消息/轮次/执行/工单/知识/引用）   infrastructure（db；模型/RAG 适配器在 AI-Service）
           │                        │
           ▼                        ▼
   DB: PostgreSQL(Alembic)    worker: claim(QUEUED+available_at)
                              → RUNNING(租约) → POST /v1/agent/execute
                              → AI-Service: 理解→策略→执行→生成→校验→渲染
                              → 落库回答消息+引用 → SUCCEEDED/FAILED/EXPIRED
```

> 2026-12-11 校正：worker **不再**在事务外做检索/生成/校验——这三段已整体移入独立
> AI-Service（`ai_service/`），worker 只负责领取、dispatch marker、调用与结算。
> 端到端时序以 [ARCHITECTURE.md §2](ARCHITECTURE.md) 为准。

### 3.2 组件职责

| 组件 | 职责 |
| --- | --- |
| `channels/feishu/*`（已实现） | 事件接收与幂等、工单群绑定闸门、requester union 免 @ / 其他人 @、COLLECTING 轮次维护、回复与卡片发送、卡片回调；已实现文本回复、退避重试、空闲单卡与 `card.action.trigger`；剩余真实租户联调与流式更新 |
| `services/conversation` | 创建/复用会话、入站消息落库、轮次收集与提交、web 插话作废、解决归属 |
| `services/run` | run attempt 领取（CAS + 租约 + available_at）、失败重试、EXPIRED、结算；`finish_attempt` 落库回答消息、answer_claims 与 citations |
| `services/agent_client` | 通过 HTTP 调用独立 AI-Service，映射超时与 4xx/5xx，不持有检索/模型实现 |
| `services/handoff` | 网页转人工、飞书线程桥接、网页/群消息互转 |
| `services/ticket_group` | 工单群 PENDING 收敛、回调绑定、卡片/群事件关单 |
| `services/csat` | 满意度调查发起与提交（工单群本阶段关闭）；`services/reminder` 负责空闲单卡 |
| `worker` | 轮询领取、恢复过期租约、超时提醒、触发投递重试；通过 HTTP 调用独立 AI-Service |
| `ai_service/*`（独立进程） | LLM 理解、确定性策略、catalog/RAG 工具、结构化模型、claim 校验与事件上报；不连接业务数据库。详见 [AI_SERVICE.md](AI_SERVICE.md) |
| `infrastructure` | 数据库会话与连接（`db.py`）；检索与模型实现已全部迁至 AI-Service，Session 侧不再保留旧 provider |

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
| `feishu_group` | 仅已绑定工单群：requester 全部消息、其他人（含值班同学）@；`/收集` 只恢复已有会话 | 一个工单群一个会话（`external_ref=chat_id`）、会话内串行排队、跨用户不作废 | requester union_id 来自建群回调 |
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
2. **requester 全收，其他人 @**：requester 的 `union_id/open_id/name` 由建群回调写入，
   不从群主或首条消息推断，绑定后不可变；消息与卡片事件优先按 `union_id` 识别，历史记录缺少
   union 时回退 `open_id`。值班同学的 `union_id` 按工单存储用于审计，但不享有免 @；
   其他成员只有 @机器人 才进入问答链路。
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
11. **撤回后的顺序**：同一轮消息按 `event_time` 排序合并；多个 Turn 领取按 `first_message_at`。
12. **群生命周期关单**：订阅 `im.chat.member.bot.added_v1`（登记 PENDING）、
    `im.chat.disbanded_v1` 与 `im.chat.member.bot.deleted_v1`（工单 RESOLVED、会话 CLOSED、取消未执行轮次）。

> 不设 10 分钟或 3 轮上限，窗口由静默间隔控制；窗口参数后续可调。

**当前群聊上下文边界（2026-12-07 核对）**：会话、COLLECTING 窗口、FIFO 队列与历史轮次均按
工单群 `chat_id` 聚合，不按飞书 `thread_root` 拆分；`thread_ref` 只用于回复/转人工线程定位。
因此同一工单群不同话题共享会话与最近最多 10 轮历史。历史问答会进入模型上下文，但 RAG
检索 query 只由本轮 `merged_question` 与识别出的 `feature_ref` 构成，不会自动改写为历史 query。
若产品要求“不同话题独立上下文”，需另行变更会话唯一键、索引、排队与历史语义，不能仅调整
`GROUP_COLLECT_SECONDS`。真实“消息粘性/召回”案例的分层排查见
`discuss/20261207-feishu-e2e-retrieval-triage.md`。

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
| 收群内所有用户消息 | `im:message.group_msg` | 已具备并实测可用（2026-12-02） |
| 发消息 / reply | `im:message:send_as_bot` | 常规 |
| 表情回执 | `im:message.reaction` | 常规 |
| 用户姓名 | `contact:user.base:readonly` | 常规/敏感（按租户） |

显式 @ 触发只依赖常规权限；requester 免 @ 与群会话沉淀使用 `im:message.group_msg`，该权限已具备并实测可用。
机器人只应被拉入工单群：没有绑定回调的群不会创建会话，只登记 `PENDING` 工单，
因此不再需要群白名单，也不会因任意群消息产生 AI 噪声。

### 4.4 回复体验

reply 到触发消息形成线程；收到消息异步加 `Typing` 表情回执。
AI 回答以卡片发送：多条输入时用折叠面板展示“已综合 N 条消息”，正文按 ≤2000 字分段，
引用以可点击链接展示，底部带「有帮助 / 没帮助」按钮；用户点击后写回回答消息的 `feedback`。
模型会收到带编号的输入消息（`[M1] 发送者：摘要`）与结构化证据列表（evidence id、标题、片段、版本、来源类型）。
当前结构化 DraftBuilder 只输出 claims 与 evidence_ids，不输出自由引用标记；服务端校验证据后，
由 renderer 按实际引用生成回答编号，并移除模型文本自带的 `[S#]` 与 URL。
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

> **本图已过期（2026-12-11 标注）**：`检索/生成/校验` 已整体移入独立 AI-Service，渠道接入层
> 也不再轮询 run 终态（改由 worker 调 `DeliveryService.deliver_pending` 推送）。
> **当前端到端时序以 [ARCHITECTURE.md §2](ARCHITECTURE.md) 为准**；本图仅保留历史形态供对照。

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
 │           │          │                           │    调 AI-Service   │
 │           │          │                           │◄─ 回答消息 PENDING │
 │           │          │ deliver_pending 推送 ◄────│    citations 落库  │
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

**自动转人工**（`run_service.finish_attempt` 重试耗尽时触发，与手动 handoff 共用 `HandoffService.escalate`）：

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

2026-12-04 起，特征口径资料由同级 `knowledge_base` 的独立特征集合与 `POST /retrieve` 提供；当前助手不自建向量数据库，也不新增知识源登记表。

```text
Excel/CSV 平台元数据 ┐
代码/SQL（commit/哈希）├→ 本地转换与可信度标记 → BGE-M3 → 独立 Milvus 集合
已解决工单/人工确认  ┘                                      │
                                                           ▼
AI-Service HttpRagRetrieval ← /retrieve（名称直查 + 混合召回 + scope）
        → AnswerDraft 模型 → claim 证据校验 → citations/claims 快照
```

- 来源版本必填；未确认工单为 `unverified`，不能成为正式事实引用。废弃状态独立记录为 `DEPRECATED`，不再自动等同 `unverified`。
- `coverage` 按三态解释：明确完整（`complete=true`、无缺失分区、无部分失败）→ 空结果归
  `NO_EVIDENCE`，仅表示当前检索范围未找到证据；明确不完整/部分失败/字段非法 →
  `INSUFFICIENT_COVERAGE`；旧适配器未上报 → `NOT_REPORTED`，按未确认覆盖处理。
  三种情况都不能推出“特征不存在”；RAG 不是权威目录。
- `as_of` 仅过滤可解析的资料更新时间，不是历史版本回放。
- 特征身份为 `feature_key + resource_id`：有正式 `feature_id` 时 key 为 `id:<feature_id>`，否则为 `derived:<domain>:<normalized_name>`；派生 key 不冒充正式 ID。原始 `feature_ref` 只增强 query，唯一解析或用户选择后才以 `feature_key` 硬过滤。
- 多 key/resource、同身份 ACTIVE+DEPRECATED、唯一 DEPRECATED 且未明确询问历史时，Driver 在事实 DraftBuilder 前返回 CLARIFY；状态冲突展开为 ACTIVE/DEPRECATED 两个选项。明确历史问法只使用 DEPRECATED 证据，无历史证据则安全降级，版本/状态仍须由证据支持。
- Web 与飞书选择通过 Session 签发的短时 HMAC token 绑定会话、原 turn、用户、key/resource/status 和候选摘要；选择写入入站消息受控 JSON，不传 token 给 AI-Service，也不新增表/列。token 不是 ACL，检索仍执行 source/domain/resource/visibility 过滤。
- 旧 Milvus 集合缺少 `feature_id/display_name/status/feature_key`，必须以新集合名重建并重导入，不能与新代码混用。
- 知识源登记/文档版本表、飞书与平台实时同步、用户级 ACL 仍在后续阶段。
- 完整接口、导入命令、选择 API 与评测导出见 `knowledge_base/docs/2026-12-04-feature-knowledge-rag.md`、`discuss/20261204-feature-knowledge-rag.md` 和 `discuss/20261205-feature-disambiguation.md`。

### 5.7 生成后校验

```text
当前主链路：AnswerDraft → Pydantic 结构校验 → claim/evidence 兼容与版本/可见性/trust 校验
  →（普通事实回答预算内一次修复；存在性固定回答禁止模型修复）→ 确定性 renderer；
  失败输出 DEGRADED，不落半可信回答。旧 AnswerService 已删除。
grounded/置信度、自动拒答转工单入口仍待拍板，不是当前已实现步骤。
```

## 6. 数据模型（已落库，6 张主表 + 1 张输入快照表 + 4 张 Agent Runtime 表）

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
run 级事件、最终 claim、claim-citation 关系与 HANDOFF outbox 见 §6.6；
run_steps 与 knowledge_sources / knowledge_documents 在对应功能落地时再迁移新增。
```

### 6.2 表定义

**conversations 会话**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | str PK | `conv_...` |
| channel | str | `feishu_group` / `feishu_p2p` / `web` |
| external_ref | str? | 工单群/私聊为 `chat_id`；web 为空 |
| owner_user_id | str idx | 提问者（web 为 SSO user，群聊为回调 open_id） |
| owner_union_id | str? idx | 飞书发起人 union_id；历史为空时回退 owner_user_id |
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
| sender_ref / sender_union_id / sender_name | 发送者 open_id、跨应用 union_id 与展示名 |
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
| sender_ref / sender_union_id / sender_name | 发送者 open_id、union_id 与展示名（多人同窗时用于标注） |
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
| owner_user_id idx | 回调传入的发起人 open_id；PENDING 时为空，保留审计/兼容用途 |
| requester_union_id idx | 发起人 union_id，跨应用识别与卡片/消息鉴权的优先依据 |
| requester_name | 发起人姓名，仅存储/展示 |
| oncall_union_ids JSON? | 本群值班同学 union_id 列表；只记录，不享受免 @ |
| chat_id | 工单群 chat_id；一个群一张工单，是 bot1 与 bot2 的关联键 |
| group_name | 建群回调或群事件带来的群名 |
| group_created_at | bot1 提供的精确建群时间（naive UTC），区别于工单记录创建时间 |
| bind_status | PENDING / BOUND |
| bind_source | CALLBACK / GROUP_EVENT / FIRST_MESSAGE / WEB_CREATE |
| bound_at | 本服务完成绑定的时间 |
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
| KnowledgeSourceType | `FEISHU_DOC` / `TICKET` / `CODE` / `SQL` / `MANUAL` / `PLATFORM_API`（引用来源类型；`PLATFORM_API` 仅用于权威特征目录证据） |
| EvidenceKind | `RAG_CHUNK` / `CATALOG_RECORD` / `CATALOG_COVERAGE` / `HTTP_RECORD` / `USER_INPUT`；`CATALOG_COVERAGE` 只支撑否定 `EXISTENCE` claim，不代表一条特征记录 |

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

### 6.6 Agent Runtime 扩展（迁移 `e1a2b3c4d5f6`）

| 表/字段 | 作用与不变式 |
| --- | --- |
| `runs.trace_id` / `execution_dispatched_at` / `execution_request_id` / `lease_token` / `outcome_type` / `handoff_reason` / `diagnostics` | `trace_id = turn_id` 跨 attempt 稳定；`execution_request_id` 非空唯一保证同 attempt 至多投递一次；`outcome_type` 存成功 ReplyType 快照 |
| `run_events` | `(turn_id, seq)` 唯一、`(run_id, client_seq)` 唯一、`event_id` PK；只做投影事件，不是第二套状态机 |
| `answer_claims` | `(run_id, claim_id)` 唯一、`(run_id, position)` 唯一；与最终 assistant message 同属 finish 事务 |
| `claim_citations` | `(answer_claim_id, citation_id)` 唯一；claim 与证据快照多对多 |
| `handoff_outbox` | `idempotency_key = handoff:{run_id}` 唯一；finish 只写 PENDING 意图，事务外执行转人工 |
| `citations` 新列 | `evidence_kind` / `visibility` / `trust` / `observed_at` / `tool_call_id`；历史数据回填 `LEGACY*` / `UNVERIFIED` |

`RunService.finish_attempt` 在同一事务写 message、citations、claims、claim-citations、Run/Turn 状态与终态事件；
`HANDOFF` 副作用不在该事务内执行，统一由 `handoff_outbox` 在事务外执行。

Agent 执行在独立 AI-Service 中完成（`ai_service/`）：
- Session Worker 通过 `POST /v1/agent/execute` 发起单次 attempt，不在本进程执行 Agent 链路；
- AI-Service 通过 `POST /internal/v1/agent/events` 以 NDJSON 逐条上报事件，Session Service 落库并返回 durable ack；
- AI-Service 通过 `GET /internal/v1/agent/runs/{run_id}/lease` 检查 attempt 是否仍有效；
- 两个内部接口统一使用 `Authorization: Bearer INTERNAL_SERVICE_TOKEN`；
- 契约唯一真源为 `ai_service/contracts/`（`request/understanding/plan/evidence/claim/outcome/event/response`），Session 侧 `feature_assistant/schemas/agent_runtime.py` 只重导出；
- AI-Service 不导入任何 `feature_assistant.*` 模块，配置、时间/ID 工具与检索端口均为 `ai_service` 自有实现；
- execute 入口先读取租约快照并核对 `run_id/turn_id/conversation_id/attempt_no`；不一致返回 `422 REQUEST_IDENTITY_MISMATCH`，`active=false` 或租约端点不可用时不进入 Driver；
- Evidence 携带 `source_type/visibility`；事实 claim 必须有稳定 `source_version`，`visibility=RESTRICTED` 不得进入最终回答；
- Session 构造 `AgentRequest` 时注入 `principal.permission_codes`（默认 `knowledge:read`）与 `scope.allowed_source_types`，`kb_read_v1` 资源策略要求 `knowledge:read`，检索结果按来源类型与可见性二次过滤。
- **服务间信任边界（当前 MVP）**：AI-Service 只校验 `INTERNAL_SERVICE_TOKEN`，不验证 `delegation_ref/credential_ref` 中的用户 JWT，也不直接验证 body 中 principal 的真实性。principal/permission/scope 均由 Session 服务端生成，因此 AI-Service 不得暴露给不可信调用方；生产必须使用高强度、独立轮换的内部 token，并限制网络来源。Session 的 JWT 只解决 Web 用户身份识别，不做角色/资源 ACL；飞书身份由渠道校验。接入真实用户级文档 ACL 前，不能把该模型描述为“AI 已验证用户权限”。
- `scope.feature_domains/resource_ids` 默认空（不限制）；非空时检索按命中 `domain/resource_id` 强制过滤，缺少元数据的命中直接丢弃（fail closed）。
- 用户可见文案只来自服务端确定性渲染：ANSWER 仅拼接已验证 claims，非白名单 `closing` 丢弃；DEGRADED/DECLINE/HANDOFF 使用固定模板，不接受模型 `diagnostics.message`；模型文本中的 `[S#]`/URL 被移除。
- finish 前校验 `Evidence.source_type` 属于 `KnowledgeSourceType` 且不超过 citations 列宽；非法值按不可重试证据校验失败结算。
- handoff outbox 以 `PROCESSING + attempts` 作为所有权 fencing，旧执行者不能覆盖新执行者的成功/失败状态。
- 事件端点限制单行 64 KiB、单批 100 条与总字节上限；固定事件 payload 做必需字段校验，`list_events` 仅内部使用，用户投影白名单待后续任务。
- 2026-12-05 起增加校验、模型调用与 RAG 检索三类事件；**2026-12-10 R7 整体重写后事件名已变更**：
  现行 `EventType`（`ai_service/contracts/event.py`）只有 8 个——
  `UNDERSTANDING_FINISHED`、`PLAN_CREATED`、`TOOL_STARTED`、`TOOL_FINISHED`、
  `MODEL_CALL_FINISHED`、`VERIFICATION_FINISHED`、`RENDER_FINISHED`、`RUN_SETTLED`。
  旧名 `VALIDATION_FINISHED`（现 `VERIFICATION_FINISHED`）与 `RAG_RETRIEVAL_FINISHED`
  （现 `TOOL_FINISHED`）已不存在。Session 侧 `run_event_service` 曾在 `validate_event_payload`
  保留这两个事件名的 3 条校验分支，入口已用 `AgentEvent` 枚举把 `event_type` 限制在 8 个值内，
  **这 3 条分支可证不可达，已于 2026-12-11 删除**；`_PAYLOAD_RULES` 与现行 8 类一一对应。
  候选只保留来源定位、score、disposition、snippet 字符数和哈希，不保存完整未引用正文。
- 内部排障接口 `GET /internal/v1/agent/diagnostics?run_id=...|trace_id=...` 复用 `INTERNAL_SERVICE_TOKEN`，只读聚合跨 attempt 事件、repair、claims/citations、最终答案与 digest；历史空 `runs.trace_id` 以 `turn_id` 兼容。它不是普通用户接口，也不代表 admin 角色或用户级 ACL。
- 普通用户 `RunDetail` 只暴露稳定错误码、白名单澄清/原因与安全候选；`diagnostics` 为 `NULL` 或 list/标量等非对象值时公开层归一为 `{}`，非列表 candidates 按空列表处理，避免历史脏数据导致响应 500 或泄露内部原文。
- 特征选择核对与飞书澄清卡同样通过共享 `candidate_dicts_from_diagnostics` 读取历史 JSON：非对象 diagnostics、非列表 candidates、非 dict 元素均跳过；飞书卡片只渲染含 `feature_key` 与 `selection_token` 的完整候选，坏数据不得导致选择请求或投递 500。
- 内部诊断的 `RunEvent.payload` 仅接受 dict，非对象历史/损坏值投影为 `{}`；转人工 outbox 与飞书 `raw_payload` 读取同样先验 mapping。评测导出只从 list 类型的 `coverage.missing_partitions` 读取有界标量，畸形对象/嵌套结构跳过，避免中断历史样本导出。
- AI-Service 通过 ContextVar 和 `X-Trace-ID/X-Run-ID/X-Turn-ID/X-Attempt-No` 向 RAG/模型传播 attempt 上下文。当前仍无 OTel/Prometheus、跨服务聚合告警和质量评测看板；`/api/v1/metrics` 仍是单实例进程内指标。
- 2026-12-07 起 `LOG_LEVEL` 同时控制 Session/app 与 AI-Service 日志；关键文本日志覆盖问题入队、Session→AI HTTP、`agent_start/intent/feature_resolution`、`rag_http_*`/`rag_call`、`model_call`、`claim_validation`、`degraded` 错误码和最终结算。日志只记 id、计数、状态、错误码与耗时，不记完整问题正文或密钥。Windows external RAG 入口可用 `RAG_ENV_FILE` 共享部署 env 中的集合/token 等配置，Windows 专用 `RAG_MILVUS_URL`/`RAG_BGE_*` 与 Linux builtin 值分离。

## 7. AI 与检索

### 7.1 契约

> AI-Service 的模块、HTTP 端点、Phase/预算、工具、配置、事件与限制已整理为专题文档：
> [AI_SERVICE.md](AI_SERVICE.md)。功能与代码入口总览见 [FEATURES.md](FEATURES.md)。

当前主链路为 `AgentRequest(question, history, inputs, feature_selection, scope)` →
AI-Service `SearchKnowledgeInput(query, filters, feature_key, resource_id)` →
`ToolResult.evidence + citations` → `AnswerDraft` → claim 校验。Session 不再保留
旧 `RetrievalProvider` / `ChatModel` / `AnswerService` 实现；RAG 与模型端口均在 AI-Service。

`AgentRequest.feature_selection` 只含 Session 已验证的 `feature_key/resource_id/status/source_turn_id/selection_ref`，不含用户 token。模型返回必须经 Pydantic 与证据矩阵校验；引用落 citations 表并保留快照。

### 7.2 知识源与版本

| 源 | source_type | source_ref | doc_version |
| --- | --- | --- | --- |
| 飞书文档 | FEISHU_DOC | 文档 token | revision（或人工版本号，待拍板） |
| 历史工单 | TICKET | ticket id | 解决时间/版本 |
| 平台代码 | CODE | repo + path | commit |
| 特征 SQL | SQL | 库表/任务 id | 任务版本/上线日期 |
| 权威特征目录 | PLATFORM_API | 目录 `feature_id`（否定结论用 `catalog-coverage:<query_name>`） | 目录 `snapshot_version` |

当前虽已接入外部特征 RAG，但数据库仍只有 `citations` 等证据快照字段；
`knowledge_sources` / `knowledge_documents` 尚未建表。是否需要知识源登记、版本与权限 schema，
待增量同步和治理需求明确后通过新迁移设计，不提前固化。

### 7.3 上下文组装

当前 Session 查询同一会话最近 10 个已完成/被取代轮次，组装为最多 20 条 user/assistant
历史消息；被取代轮次只带问题、不带废弃回答。本轮 `turn_messages` 另作为带 `[M序号]`
的 inputs 传入。尚未实现 token 预算、按消息全量重建历史或旧轮摘要压缩。

RAG 检索 query 只由本轮 `merged_question` 和识别出的 `feature_ref` 构成，不自动使用
history 改写 query；因此历史主要影响模型生成，不必然改善省略式追问的召回。

### 7.4 生成后校验

当前主链路为 `AnswerDraft` Pydantic 结构校验 → claim/evidence id 存在性与类型兼容 →
source_version/visibility/trust 校验 → 版本文本等专项校验 → 确定性 renderer。
所有 outcome 都执行共享校验：CLARIFY/DEGRADED 等非事实结果不得携带隐藏 draft/evidence，
澄清问题与 `CATALOG_NOT_FOUND` 可见文案也不能绕过存在结论门禁或使用自由结论。
存在谓词检查基于移除引用标记/URL、NFKC 与零宽/空白归一化后的实际可见文本；所有澄清只能
使用固定问题，候选卡片字段同样受类型/长度与存在结论约束；目录 resolved/coverage 诊断 JSON
必须满足显式类型与长度边界，模板快照/名称/状态不得自由注入；引用标题、source_id、摘要、URL、版本同样
经过存在语义与安全 token 校验，EXISTENCE 引用使用固定展示元数据。畸形结构按稳定校验失败
结算而非抛出未捕获类型异常。
首次失败可在预算内修复一次，仍失败则返回稳定错误码的 DEGRADED，不保存半可信答案。
grounded/置信度模型与自动转工单策略尚未实现；旧 `AnswerService` 的“引用 ⊆ 本次检索 +
非空”校验已随旧链路删除，不再作为兼容入口。

## 8. 安全与身份

- web：唯一身份入口为 JWT（HS256）：`Authorization: Bearer <token>`，校验签名与 `exp`，`sub` 作为 user_id；本地可由 `POST /api/v1/auth/token` 签发，生产由 SSO 或受控测试签发方提供。仅传 `X-User-Id` 返回 401，不存在 dev/disabled 分支。
- 角色（算法/运营/产品/值班/管理员）与资源级 ACL 尚未实现；JWT 不做角色限制，所有合法用户使用同一默认权限码/来源范围。
- 生产启动 fail-closed：`INTERNAL_SERVICE_TOKEN`/`JWT_SECRET`/`DATABASE_URL` 为空或含 `CHANGE_ME` 时拒绝启动，且 `JWT_ISSUE_ENABLED` 必须为 false。
- 飞书（Phase 1）：使用 open_id/union_id 识别与映射；群内权限由飞书群控制。
  **当前代码尚未校验 `tenant_key`**；HTTP 入口依赖 verification token（配置时）与
  `X-Lark-Signature`/Encrypt Key，长连接由 SDK 鉴权。是否增加租户白名单待安全决策。
- 信任层（P1）：PII 脱敏、提示注入检测、输出安全检查、审计。
- 知识源权限：visibility_scope 在检索阶段过滤，不依赖模型。

## 9. 测试策略

测试使用临时 SQLite（仅测试）+ 真实 Alembic 迁移建表。2026-12-07 最新指标变更记录为
沙箱外 **473 passed**（以下为主要用例族，不是实时总数）：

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
| 模型装配 | 唯一 OpenAI 兼容结构化模型；`MODEL_API_KEY/BASE_URL/NAME` 必需，无 placeholder |
| 临时目录 | 项目根目录启动时固定到 `qoder/tmp`，环境变量与实际临时文件落点一致 |
| 迁移 | Alembic 升级后表/列/部分唯一索引与模型一致 |

2026-12-05 新增特征消歧/token/Web/飞书/评测导出的独立离线测试；因本机沙箱 Alembic SQLite DDL 限制，这些流程测试使用内存 SQLite `create_all + --noconftest`，定向结果见 `discuss/20261205-feature-disambiguation.md`。2026-12-07 后续可观测/评测与 Prometheus 变更记录分别为沙箱外 464、473 passed；真实飞书基础问答由用户确认跑通。CI 工作流已于 2026-12-08 实跑通过：Ruff/Pytest/L2 × Python 3.12/3.13 六个矩阵组合全绿，
L1 在自托管 runner 上 success；L3 回放工作流每日定时执行。日常回归以 Actions 记录为准。尚未覆盖：卡片与权限全场景、知识回流、多进程并发、PostgreSQL 专项回归、L4 与持续质量评测。

## 10. 已知限制

- 数据模型 v2（6 表）+ 工单群绑定字段已落库；飞书工单群绑定、触发判定、回答投递、空闲单卡关单已实现；
  网页转人工桥接与满意度保留为 P2 旧链路；
- 飞书 HTTP 加密事件已支持（签名校验 + AES-256-CBC 解密，需 `FEISHU_ENCRYPT_KEY`）；长连接由 SDK 内置加密；
  流式更新未实现；未配置应用凭据时回答与卡片停留 `PENDING`；
- 工单群绑定与基础问答已完成真实租户联调；空闲卡片/按钮全场景、异常权限与群生命周期仍需逐项覆盖；`PENDING` 工单不对外展示，历史工单不参与群路由；
- RAG 与结构化 Agent 已接入真实 Milvus/模型；知识覆盖、召回质量、合并 query 与多轮指代仍需用真实失败样本评测，知识源增量同步和登记表待建设；run_steps 按需迁移新增；
- 特征候选只来自当前 hits，不是权威目录；无精确名称命中时不会强行消歧。选择 token 默认 10 分钟有效且依赖 `INTERNAL_SERVICE_TOKEN`，轮换后旧候选需重新提问；
- 单 worker、单库；多实例前需 PostgreSQL 部分索引 + SKIP LOCKED 实测；
- web 会话行锁依赖一次 UPDATE 获取写锁；pytest 的临时 SQLite 为单写，跨会话高并发仍可能 `database is locked`（已设 5 秒 busy timeout）；运行时 PostgreSQL 不受此项限制；
- 投递 `SENDING` 租约固定 2 分钟，发送超过该时长会被重新领取并可能重复发送一次（至少一次）；
  最后一次发送中进程崩溃时，租约到期后统一置 `FAILED`，不会永久卡在 `SENDING`；
- 执行租约取 `max(RUN_LEASE_SECONDS, AGENT_RUN_BUDGET_SECONDS + 30)`，覆盖 Agent 整体预算与结算余量；
- 投递的飞书 HTTP 调用在数据库事务之外执行，抢占与状态回写各用短事务；
- 启动时校验 `alembic_version` 与迁移 head 一致，落后会拒绝启动并提示 `alembic upgrade head`；
- 非转人工线程里的图片/文件只回复「暂不支持」；转人工线程以 `[图片]/[文件]` 占位桥接，
  附件本体不在网页侧展示；
- 飞书未提供公开的“消息编辑”事件，编辑内容不会实时同步；
- 表情回执需要 `im:message.reaction` 类权限，未授权时静默失败；
- 姓名查询依赖 `contact:user.base:readonly`，未授权时回退 open_id；
- 回答卡片一次性发送，未实现流式增量更新；长回答按 ≤2000 字分段；
- 指标为进程内计数，单实例、重启清零；已加内部 token 鉴权与有界维度，Session 与 AI-Service
  均提供 Prometheus `/metrics`；可选 Prometheus 叠加层尚未在真实环境验证，无告警/Grafana 看板，
  RAG/目录调用也尚无独立指标；
- `CLOSED` 为终态不可重开；群会话按 `chat_id` 复用，因此同一工单群的新线程也不能重新提问。
  用户可见提示统一为“会话已关闭归档，请新建工单群或联系值班同学”；是否另行设计关单后
  重开/新建轮次属于后续产品决策，当前不自动重开；
- 值班同学读取会话的权限未实现（当前 API 严格按 owner 校验）；
- 无聚合指标看板、完整评测平台、信任层、限流、审计；已有 run 诊断 API 和失败轨迹 PENDING 评测候选导出，尚无真实 50–100 条人工标注集；
  CI 已接入 ruff + pytest + L2 目录评测，L1 检索门禁需自托管 runner；
  可观测与评测的缺口清单与规范见 §13、§14；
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
| P0 | 数据模型 v2、幂等、EXPIRED 清理、飞书工单群 Phase 1–3（均已完成）；真实 RAG/模型已接通，当前重点是知识源登记/增量同步、检索质量、模型稳定性与真实失败样本评测；引用策略拍板；生产安全与 CLOSED 重开口径待决策 |
| P1 | 飞书流式更新与卡片全场景验收；指标/离线评测持续补齐（按需新增 run_steps）；信任层；工单分类终版；日志脱敏规范落地 |
| P2 | 完整网页聊天窗与 SSO + 角色；既有转人工/双向桥接与 Web UI 整合；知识回流闭环；流式卡片 |

### 12.2 升级信号

同会话并发消息、流式与取消、跨渠道共享会话、单条生成 > 10 秒、队列扫描变慢、部署后卡 RUNNING。

### 12.3 明确推迟

消息队列、分布式调度、多智能体编排、独立向量库。

## 13. 可观测规范

> 评审与完整规范见 [20261207-observability-review-and-spec.md](../discuss/20261207-observability-review-and-spec.md)。
> 本节是当前态约束，新增观测点必须遵守。

### 13.1 三类信号的职责边界

| 信号 | 载体 | 回答的问题 | 保留期 | 禁止 |
| --- | --- | --- | --- | --- |
| 事件 | `run_events` 表 | 单次 run 内部发生了什么、哪条校验拦截、修复是否成功 | 与 run 同生命周期 | 高频遥测、完整 prompt/响应正文 |
| 指标 | 进程内聚合 → 可选 Prometheus 抓取（`GET /metrics`） | 计数、成功率、总耗时/平均值与退化趋势；AI-Service 模型/理解层已有 histogram，Session 侧仍无分位数 | 部署 Prometheus 后可跨重启；否则仅进程内 | 携带用户/会话标识 |
| 日志 | 受控标准输出 / 内部日志平台 | 上下文、运维 ID 与异常栈 | 短期、限制访问 | token、密钥、完整问题/prompt/证据正文；公开导出仍脱敏 |

硬约束：**能在指标里回答的问题不要写事件；能在事件里回答的问题不要写日志。**
新增观测点先判定属于哪一类，再选载体。

### 13.2 事件

当前事件类型全集（`ai_service/contracts/event.py` `EventType`）：
`UNDERSTANDING_FINISHED`、`PLAN_CREATED`、`TOOL_STARTED`、`TOOL_FINISHED`、
`MODEL_CALL_FINISHED`、`VERIFICATION_FINISHED`、`RENDER_FINISHED`、
`RUN_SETTLED`。

1. 新增事件类型必须同时改：`EventType`、Session 侧 payload 校验、契约测试、本节。
2. 每条事件必须带 `event_id / request_id / trace_id / turn_id / run_id / attempt_no / client_seq`，
   由 Session 分配跨 attempt 稳定的 `seq`。
3. payload 必须经有界出口（`observability.events.bound_payload`，单事件 8 KiB）；
   裁剪时置 `payload_truncated=true`，且不删除 `status / template / outcome_type / state /
   error_code` 等必填标量。
4. 错误码必须取自稳定枚举；未知错误归入既有 `error_code` + `detail`，不得把自由文本当错误码。

### 13.3 指标

1. **命名**：`<domain>_<action>_<unit?>`，全小写 snake_case。计数统一用**过去分词**
   （`runs_succeeded`、`events_received`）；时延统一用**秒**并带 `_seconds` 后缀。
   禁止在名字里编码维度。
2. **维度按事件阶段确定**：`runs_succeeded` 等已产生 `AgentOutcome` 的指标使用
   `channel`（`feishu` / `web`）+ `outcome_type`；`runs_failed` / `runs_retried`
   在执行失败或重试时可能没有 outcome，只使用 `channel`，不伪造 `outcome_type`，
   也不把自由文本 `error_code` 变成高基数标签。模型相关按 `model` 与
   `prompt_version` 分组。维度基数必须**有界**，禁止把 `run_id` / `turn_id` /
   `trace_id` / `chat_id` / 用户标识放进维度。
3. **持久化**：进程内聚合只作**导出源**，不作长期查询源；可选 Prometheus 叠加层抓取
   `GET /metrics` 承接跨重启趋势，未部署时重启清零。替换时保持 `snapshot()` 字段兼容。
4. **派生比率**：`snapshot()` 中的 `*_rate` 属派生值，禁止再被 `incr`；比率必须能由原始计数器重算。
5. **鉴权**：指标端点与诊断端点同级保护，必须挂内部 token 校验，不得裸露在公网。

#### 13.3.1 指标 API（已实现）

`feature_assistant/common/metrics.py`：

```python
incr(name: str, value: int = 1, **labels: object) -> None
observe(name: str, value: float, **labels: object) -> None
snapshot() -> dict[str, object]
render_prometheus() -> str
reset() -> None
```

- `ALLOWED_LABELS = {channel, outcome_type, model, prompt_version}`；传入未登记的维度键
  **抛 `ValueError`**（编程错误由测试拦截，不静默丢弃）。
- 指标名必须匹配 `^[a-zA-Z_:][a-zA-Z0-9_:]*$`，否则 `incr` / `observe` 抛 `ValueError`
  （非法名字会让时序库拒绝整次抓取）。
- 维度值归一保证基数有界：`channel` 输出 `feishu` / `web` / `unknown`
  （`feishu_group` 与 `feishu_p2p` 合并为 `feishu`）；`outcome_type` 只接受 `ReplyType` 值；
  `model` / `prompt_version` 截断到 64 字符；无法识别或缺失一律 `unknown`。
- `snapshot()` 的 `counters` 与 `timings` 是**序列列表**，每项含 `name` / `labels` / `value`
  （时延另含 `count` / `avg` / `max` / `min`）；`ratios` 跨维度求和后计算。
- `GET /api/v1/metrics` 与 `GET /metrics` 同源同鉴权，均挂 `require_internal_token_dependency`，
  缺失或错误 token 返回 401。

#### 13.3.2 维度落点

| 指标 | 维度 |
| --- | --- |
| `turns_created` / `collect_seconds` / `queue_seconds` / `runs_failed` / `runs_retried` / `handoffs_created` / `csat_submitted` / `csat_score` | `channel`；`queue_seconds` 在 `claim_next` 成功领取时记录为 `now - turn.created_at`，不含 AI 执行时长 |
| `runs_succeeded` / `generate_seconds` | `channel` + `outcome_type` + `model` + `prompt_version` |
| `delivery_*` / `events_*` / `feishu_ack_seconds` | `channel`（飞书模块恒为 `feishu`） |
| `handoff_outbox_*` | 无维度（outbox 内部处理，不属 run 生命周期） |

`prompt_version` 取 `ai_service.execution.generation.GENERATION_PROMPT_VERSION`（部署期常量）；
`model` 取 `Run.model`；`outcome_type` 取 `Outcome.outcome_type`。

**口径边界**：`runs_succeeded` / `run_success_rate` 表示 Agent **正常完成结算**（包括
`ANSWER`、`CLARIFY`、`DEGRADED`、`DECLINE` 等），不是“事实回答成功/用户满意”；
`runs_failed` 主要统计执行失败与最终失败。回答质量必须按 `outcome_type`、claim 校验和
人工标注另行统计，不能把该比率当作答案合格率。

当前指标全集（Session 侧）：
计数 `turns_created` / `runs_succeeded` / `runs_failed` / `runs_retried` / `handoffs_created` /
`handoff_outbox_succeeded` / `handoff_outbox_failed` / `handoff_outbox_lease_exhausted` /
`delivery_sent` / `delivery_failed` / `delivery_cancelled` / `events_received` / `events_recalled` /
`events_ignored` / `events_unsupported` / `events_failed` / `events_pending_group` / `csat_submitted`；
时延与数值 `collect_seconds` / `queue_seconds` / `generate_seconds` / `feishu_ack_seconds` / `csat_score`；
派生比率 `run_success_rate` / `delivery_success_rate` / `handoff_rate`。

#### 13.3.3 时序库导出（已实现）

两个服务各自暴露 `GET /metrics`（Prometheus text exposition，内部 token 保护）：

| 服务 | 端点 | 渲染实现 |
| --- | --- | --- |
| Session | `GET /metrics` | `feature_assistant/common/metrics.py` `render_prometheus()` |
| AI-Service | `GET /metrics` | `ai_service/observability/metrics.py` `render_prometheus()` |

导出契约（两侧一致）：

1. 计数器 `<name>` → `<name>_total`（`# TYPE ... counter`）；
   数值样本 `<name>` → `<name>_count` + `<name>_sum`；summary 指标 `# TYPE ... summary`，
   `agent_stage_seconds`
   额外导出 `<name>_bucket{le="..."}`（含 `le="+Inf"`），`# TYPE ... histogram`。
2. **不导出** min/max 与派生比率：比率必须由原始计数器在时序库侧重算，避免两处口径。
3. 标签值转义 `\` / `"` / 换行；无维度时不输出空花括号；无样本时返回空串。
4. 响应类型 `text/plain; version=0.0.4; charset=utf-8`。
5. 抓取端用 `authorization.credentials_file` 带 Bearer token；**配置文件内不得写密钥**。

AI-Service 侧指标（`ai_service/observability/metrics.py`，不依赖 Session 侧任何模块）：

| 指标 | 类型 | 维度 |
| --- | --- | --- |
| `agent_stage_seconds` | histogram | `stage` + `result` |
| `agent_tool_calls` | counter | `tool` + `status` |
| `agent_generation` | counter | `result`（`ok` / `skipped` / `error`） |
| `agent_verification` | counter | `result` + `error_code`（含 `CLAIM_VERIFICATION_FAILED`） |
| `agent_outcome` | counter | `outcome_type` |
| `agent_stage_errors` | counter | `error_code` + `template`（含 `SOP_NOT_FOUND`） |
| `agent_schema_failures` | counter | `stage` + `error_code`（理解/生成 schema 失败） |
| `agent_sop_inconsistent` | counter | 无维度（SOP 结构化字段与 snippet 不一致，仅告警） |
| `agent_dropped_claims` / `agent_truncated_citations` | counter | 无维度 |
| `agent_render_citations` | 数值样本 | 无维度 |

- 维度值只允许固定集合或截断长度；禁止 run/turn/trace、问题正文与用户标识；
- histogram 桶上界 ≠ 精确 P95，取数必须同时写明 bucket 配置与进程内限制；
- 生成失败路径只记录指标后返回结构化错误码，不改变校验/渲染语义。
- token 仅在 usage 存在时记录，缺失不写 0。
- RAG 检索与权威目录调用仍只有事件，无指标（待补）。
- 分位数与成本口径：
  - P95：Prometheus `histogram_quantile(0.95, sum by (le) (rate(model_call_seconds_bucket[5m])))`；
    本地只能按导出的 bucket 读取上界（非插值精确值）；进程内不再提供 `histogram_p95`。
  - 按 run 成本：同窗口 `sum(rate(model_tokens_total[5m]))` 与
    `sum(rate(understanding_routing_*_tokens[5m]))` 分别除以 Session 侧结算 run 数
    （`runs_succeeded_total + runs_failed_total`）；不把 `run_id` 作为标签。

部署：可选叠加层 `docker-compose.prometheus.yml` + `deploy/prometheus/prometheus.yml`，
默认 `docker-compose.yml` 不变；详见
[20261207-metrics-prometheus-integration.md](../discuss/20261207-metrics-prometheus-integration.md)。

### 13.4 脱敏与隐私

- **受控内部服务日志**允许记录 `chat_id` / `open_id` / `union_id`，仅限工单定位、
  投递对账与排障，访问权限跟随内部日志平台；不得据此把这些 ID 写入公开文档、review、
  评测样本、对外错误响应或公开导出。`run_id` / `turn_id` / `trace_id` 可用于内部关联，
  但仍禁止作为指标标签。
- 禁止写入事件/日志/指标：API key、`Authorization`、内部服务 token、JWT、
  完整 prompt/问题正文、模型原始响应正文、完整未引用 snippet。
- 候选与证据的事件/导出只保留摘要：来源定位、来源类型、标题、版本、trust、visibility、
  处置原因、snippet 字符数与 SHA-256 前 16 位；公开导出继续对用户/群/会话标识脱敏。
- `Run.diagnostics` 中的签名 token 在**任何**对外出口都必须掩码；
  `run_diagnostics._mask_selection_tokens` 是唯一实现，新增出口必须复用。

### 13.5 trace

- `trace_id` 在同一 turn 的多次 attempt 间稳定；历史空值按 `turn_id` 兼容，不回写。
- AI-Service → RAG/目录 必须传播 `X-Trace-ID`，并尽可能带 `X-Run-ID / X-Turn-ID / X-Attempt-No`；
  header 不含 principal 或权限信息。
- 新增日志必须带 `trace_id/run_id/turn_id/attempt_no` 前缀。
- 不要求改造飞书入口、worker、DB 访问与全部三方 SDK 的日志。

### 13.6 诊断 API

`GET /internal/v1/agent/diagnostics`（`INTERNAL_SERVICE_TOKEN` 保护）：

- 只读：不触发 worker、重试、模型、RAG、事件写入或状态变更。
- 鉴权：缺失/错误 token 返回 401，且**不暴露 run 是否存在**。
- 参数：`run_id` / `trace_id` 二选一，都缺或都给返回 400，不存在返回 404。
- 上界：单次返回的 run / event / claim / citation 数量必须有上限，超限置 `truncated=true`；
  禁止加载无关消息全文或跨 conversation 数据。
- 排序：按 `attempt_no`、事件 `seq` 稳定排序。
- 空值：失败、取消、无答案、无 citation 的 run 返回空集合与 null，**不伪造**答案或引用。

### 13.7 灰度门禁与告警线（任务卡 F）

> 本节是当前态门禁定义；**任务卡 F 不放量**。任一阻塞项未闭环，不得开启流量。
> 指标口径与数据来源必须按下表核对；取不到的写「未验证」，不得编造。

#### 13.7.1 上线阶段

R7 之后架构为整体重写，**没有规则/shadow 开关，也没有按比例 A/B**；发布 = 整包替换，
回退 = 回退部署版本。

| 阶段 | 进入条件 | 观察窗口 | 退出条件 |
| --- | --- | --- | --- |
| 整包替换 | 全量 `ruff` + `pytest` 绿；理解评测与 L3 回放通过；§13.7.4 阻塞项闭环 | 持续 | 告警线持续满足；存在性违规 0 |
| 回退 | 出现不可接受的存在性违规或事件/结算故障 | — | 回退到上一部署版本 |

pass^k 口径：固定评测集重复 k=3 次，要求 3 次均满足判定；离线 replay 使用已提交报告，
单次 LLM 输出不得当作实时准确率。当前 LLM task 单次 0.829 ⇒ pass³ 约 0.57，仅作参考。

#### 13.7.2 告警线

| 指标 | 阈值 | 数据来源 | 现状 |
| --- | --- | --- | --- |
| 存在性违规 | 必须 0 | `answer_claims kind='existence'` join `claim_citations`/`citations`；`evidence_kind` 不在 `CATALOG_RECORD`/`CATALOG_COVERAGE` 即违规；辅以 `run_events VERIFICATION_FINISHED result=degraded` | 可查；需部署后实跑 |
| DEGRADED 率 | 相对基线突增即告警 | `runs.outcome_type='DEGRADED' / 非 NULL outcome`（A0a 聚合） | 可查 |
| 追问率 | 相对基线 | A0a `follow_up.rate`（30 分钟窗口，`turns`/`messages`） | 可查 |
| 澄清率 | 相对基线 | `runs.outcome_type='CLARIFY' / 非 NULL outcome` | 可查 |
| 理解/生成 P95 | 相对基线突增 | `agent_stage_seconds{stage="understanding"}` / `agent_stage_seconds{stage="generation"}` histogram bucket；不得把桶上界当精确 P95 | **可查**（需部署后抓取） |
| 成本 | ≤2x 基线 | `agent_stage_seconds_count{stage="generation"}` 与模型侧 token 统计；按 run 用同窗口 token 总量 ÷ Session 结算 run 数 | **可部分查**（token 维度需模型供应商侧；进程内指标不含 token） |

#### 13.7.3 error_code 口径

- `runs` 没有 error_code 列；A0a 读取 `runs.diagnostics->>'error_code'`。
- 成功结果（ANSWER/CLARIFY/DECLINE/HANDOFF）不是失败，不计入失败层 UNKNOWN；
  失败层分母 = `status IN ('FAILED','EXPIRED','CANCELLED')` 或 `outcome_type='DEGRADED'`。
- 任务卡 A 窗口（2026-11-25～12-09）实测 run.status 聚合：
  EXPIRED/NULL 10、SUCCEEDED/ANSWER 26、SUCCEEDED/DEGRADED 24（全部有码）、SUCCEEDED/NULL 17。
- 原始 UNKNOWN `53/77=68.8%` 不是失败率：ANSWER 26 是成功无码；EXPIRED 10 是失败层无码；
  SUCCEEDED/NULL 17 是**历史数据不一致**（当前 `_settle_outcome` 必写 outcome_type，现网代码不会产生该组合）。
- 失败层（EXPIRED+DEGRADED）UNKNOWN = `10/34=29.4%`；历史不一致桶 `17/77=22.1%`，backfill 未授权。
- 部署后新窗口（2026-12-09，评测 6 run）：3 ANSWER/UNKNOWN（成功）+ 3 DEGRADED 全部有码
  （RAG_TIMEOUT 1 / VERSION_TEXT_MISMATCH 2）；失败层 UNKNOWN `0/3=0%`。样本小且无
  EXPIRED/CANCELLED，`LEASE_EXPIRED` 生产路径未观察，仍以单测为准，不得当作长期比率。
- 任务卡 G 评测窗口（DB UTC 最近 2 小时，6 冒烟 + 33 全量 = 39 run）：
  ANSWER/UNKNOWN 19 + DEGRADED 20（MODEL_INVALID_OUTPUT 4 / RAG_TIMEOUT 1 /
  VERSION_TEXT_MISMATCH 15），失败层 UNKNOWN `0/20=0%`；与 6+33 条评测数量吻合。
  这是评测流量，不得当作线上长期比率。
- 时区警告：Windows 评测脚本打印的 `eval_start_utc` 实为本地时间（UTC+8），
  不能直接作为 DB UTC 边界；DB `now()` 为 UTC，查询用相对窗口或换算后的 UTC。
- 任务卡 F 已在 `RunService.expire_stale_runs` / `_cancel_active_run` 写
  `LEASE_EXPIRED` / `RUN_CANCELLED` + `cancel_reason`；任务卡 G 补齐残余两处：
  重试中过期写 `LEASE_EXPIRED_RETRYING` + `cancel_reason=RETRY_SCHEDULED`，
  `conversation_service` 批量取消 QUEUED run 写 `RUN_CANCELLED` +
  `cancel_reason=TURN_CANCELLED`/`TURN_SUPERSEDED`。失败层无码仅剩历史数据与新未知路径。
- 补齐后精确占比需在部署后用**新窗口**重跑（旧 77 条不追溯）：
  `SELECT status, COALESCE(outcome_type,'NULL'), COALESCE(diagnostics->>'error_code','UNKNOWN'), count(*)`
  `FROM runs WHERE created_at >= ... AND < ... GROUP BY 1,2,3`。不得编造新窗口数字。

#### 13.7.4 灰度阻塞项（缺一不得放量）

1. 卡 E T3/T1：真实飞书/Web 入口 answer/citations/claims 逐字段一致；HANDOFF 投递、outbox 恢复、人工接手。
   2026-12-09 部署环境 10 条金标 off/on 对比：ON 有 3 条 ANSWER→DEGRADED
   （G003 `BUSINESS_QUERY_DISABLED`；G005/G007 `VERSION_TEXT_MISMATCH`）；
   2026-12-10 复跑（`29c6a2d` + `737681c`）：off/on 均 10 ANSWER，0 DEGRADED、
   0 存在性违规；8 条文本差异中 7 条可解释，G002 缺金标 key point
   “数据类型 BIGINT”。部署 `e656ee4` 后曾出现 G003/G009 降级；部署 `57ef275`
   后第三轮 ON 恢复 10/10 ANSWER，10 条数据类型与定义类 key point 均覆盖；
   同代码 OFF/ON 对比（`off_20261210060103` vs `on_20261210060256`）曾暴露
   G009 间歇 DEGRADED（`MODEL_INVALID_OUTPUT` / `JSONDecodeError: Extra data`）；
   改为只取首个完整 JSON 对象并丢弃尾部后，部署 `fde9930` 的 ON
   `on_20261210063026` 为 10/10 ANSWER、0 DEGRADED，与 OFF 的 6 条文本差异
   可解释、citations 10/10 一致、0 存在性违规，**T1 闭环**；
   HANDOFF outbox 因 `AGENT_HANDOFF_ENABLED=false` 未验证。
2. 卡 E T4②：配置级「目录不可用」已接线（任务卡 G T1）；运行时目录硬失败按裁定 A 另评估，未闭环。
   2026-12-10 产品口径调整：存在性问法不再因目录不可用直接 HANDOFF——具体字段名给固定
   “无法核验”提示，类目/描述型转相似特征发现；权限/UNSURE 等其他高风险仍 HANDOFF。
3. 任务卡 F/G T2：error_code 残余已补（G）；2026-12-09 部署后窗口（排除 eval）生产 run 为 0，
   失败层 UNKNOWN 占比未复算。
4. 预算：新默认值 `AGENT_RUN_BUDGET_SECONDS=24`、`RAG_RETRIEVAL_TIMEOUT_SECONDS=5`、
   `AI_MODEL_TIMEOUT_SECONDS=12`、`AGENT_UNDERSTAND_TIMEOUT_SECONDS=3` 需在部署环境验证；
   P95 叠加 `1.029+5+12=18.029s`、全超时 `3+5+12=20s` 均 ≤24s；
   单调关系 `12s < 24s < HTTP 30s < 租约 60s`。当前部署实际仍为 `90/8/60/3`，
   24/5/12/3 未实测（部署脚本只补缺失 key，不覆盖已有值）；
   2026-12-10 复核整改新增显式覆盖入口 `APPLY_BUDGET_DEFAULTS=true bash deploy.sh`，
   默认仍不覆盖，需授权后执行。
5. 回滚演练：2026-12-09 已执行 `false → true → false` 并恢复 `false`；
   ON 行为一致性受 T1 的 G003/G009 降级阻塞。

#### 13.7.5 口径警告

- 混合路由 task 指标对策略层 deny 行按 `unsupported` 计，**不得与纯规则报告混用**；
- 70 条混合路由结果来自已提交 shadow 报告回放，**不是实时 LLM 重跑**，不得当作实时基线；
- 存在性语义不变：只认权威目录 + 完整 coverage + 快照；RAG 无命中不能推出不存在。

## 14. 评测规范

> 评审与完整规范见 [20261207-eval-system-review-and-spec.md](../discuss/20261207-eval-system-review-and-spec.md)。
> 本节是当前态约束，新增评测必须遵守。

### 14.1 分层

评测按四层组织，**每层独立判定、独立退出码**，不得跨层混算通过率。

| 层 | 对象 | 依赖 | 判定方式 | 现状 |
| --- | --- | --- | --- | --- |
| L1 检索 | `knowledge_base` `POST /retrieve` | KB + BGE-M3 + Milvus（无需生成式 LLM） | 确定性断言（命中/过滤/歧义/冲突/状态） | 已有；自托管门禁已于 2026-12-08 实跑通过 |
| L2 权威目录 | `query_feature` 工具与目录适配器 | **无需真实后端**（契约夹具） | 确定性断言（resolve/合法否定/覆盖不足/404 不当否定） | 已有（`tests/test_catalog_eval.py` C01–C10） |
| L3 Agent 端到端 | Session + AI-Service + 模型 | 固定模型版本 + 录制回放 | 意图分流、工具选择、claim 引用正确性、拒答/降级/转人工 | 已有回放门禁：模型与外部服务用录制夹具，每日定时，见 `check_agent_replay.py` |
| L4 SOP | SOP 集合 + 意图路由 + 模板渲染 | KB 支持 `source_type=SOP` | 场景路由正确、固定分节齐全、缺字段如实待确认 | 缺失 |

硬约束：**L1/L2 不得依赖生成式 LLM，判定必须确定**；L2 使用契约夹具，可完全离线。
L1 仍需要已启动的 knowledge_base、BGE-M3 与 Milvus，不是“无模型/无外部服务”，
因此放在自托管 runner。L3 允许依赖模型，但必须固定模型与 prompt 版本，并对核心样本
重复运行以暴露非确定性。

### 14.2 指标

| 指标 | 层 | 定义 | 判定 |
| --- | --- | --- | --- |
| Recall@k | L1 | 期望 key 出现在前 k 个 hit 中的用例占比 | 确定性 |
| 过滤正确率 | L1 | 禁止身份/越界 resource/越界 domain 未出现的用例占比 | 确定性 |
| 歧义判定正确率 | L1 | `resolution.state` 与候选状态符合预期 | 确定性 |
| 否定结论正确率 | L2 | 该否定的否定、不该否定的未否定（含 404/5xx 不当否定） | 确定性 |
| 覆盖不足降级率 | L2 | `complete=false` / `missing_partitions` 必然降级 | 确定性 |
| 工具选择正确率 | L3 | 意图 → 工具调用序列符合预期 | 录制回放 |
| claim 支持率 | L3 | 通过校验的 claim 占模型产出 claim 的比例 | 确定性（校验器输出） |
| 引用正确率 | L3 | claim 绑定的 citation 与人工金标一致 | 需人工金标 |
| 拒答/降级正确率 | L3 | 应拒答时拒答、不应拒答时不拒答 | 需人工金标 |
| 答非所问率 | L3 | 回答未覆盖问题要点 | 需人工金标 |

1. 指标必须区分「确定性可判」与「需人工金标」，**不得把规则猜测写成人工标签**。
2. 阈值必须在首批基线测出后设定，**禁止直接照搬外部项目数字**。
3. LLM 评分器只能作参考，不能替代人工金标与确定性安全测试。
4. 报告必须同时给出分母与失败用例明细，不允许只报一个百分比。

### 14.3 数据集

1. **来源标注强制**：每个数据文件必须在 `datasets/manifest.json` 标注 `public` / `synthetic`；
   合成数据**不得用于上线质量结论**（当前仅 `00_uci_online_retail_fields.csv` 为公开字段字典）。
2. **真实样本**：脱敏后进入 `datasets/`，人工补 `expected_answer` / `human_labels`，
   状态 `PENDING` → `LABELED`；未标注样本不参与通过率计算。
3. **相关性阈值**：必须显式定义「无关 query」的判定方式。KB 未提供阈值前，
   不得把「返回了最近邻」当作「命中」；空结果断言必须显式说明构造方式。
4. **版本锁**：评测报告必须记录 `collection`、`source_version`、模型名、`prompt_version`、
   `contract_version`；缺任一项视为不可复现，不作回归结论。
5. **对抗集独立**：`adversarial` 用例（如 `08/09` 同身份状态冲突）不与 normal 混算，
   单独集合、单独报告。

### 14.4 判定与退出码

1. 三态：`PASS` / `FAIL` / `OBSERVE`（只观察不判定）/ `ERROR`（请求或配置错误）。
   `OBSERVE` 不计入失败，但必须出现在报告里。
2. 退出码：0 全部非 observe 通过；1 有 FAIL 或 ERROR；2 配置/请求错误。
3. 报告必须落盘为 JSON，含每条用例的 `id / scenario / status / failures / hit_count` 与 `summary`，
   且 `summary` 分母口径与实际参与判定的用例数一致。
   L2 由 pytest 承担判定，报告即 pytest 输出（用例 ID 为 C01–C10），不额外落盘 JSON。
4. **禁止**把「未跑」「跳过」记为通过；未跑项必须在报告里显式列出。
5. L1 报告必须带 `version_lock`（`collection` / `source_version` / `model` / `prompt_version` /
   `contract_version`）；L1 不涉及模型与 Agent 契约时对应字段写 `not_applicable`，**不得省略字段**。
   缺 `collection` 或 `source_version` 时 `reproducible=false`，该报告不得作为回归结论。

### 14.5 CI

1. L1 与 L2 必须进 CI 门禁：起 `knowledge_base`（固定集合）→ 跑检索与目录用例 → 退出码非 0 即阻断。
2. L3 不进阻塞门禁，但必须有**定期任务**跑并归档报告，失败通知到人。
3. 门禁必须同时跑 `ruff` 与 `pytest`（pytest 需在具备迁移环境的 runner 上执行）。
4. 评测产物（`last_*_report.json`）应纳入版本控制或归档，使回归可追溯。

当前实现：

| 工作流 | 触发 | 内容 |
| --- | --- | --- |
| `.github/workflows/ci.yml` | push `main` / PR / 手动 | `lint`（ruff）、`test`（全量 pytest）、`eval-l2`（`tests/test_catalog_eval.py -v`） |
| `.github/workflows/eval-l1.yml` | push `main` / 每日 02:30 UTC / 手动 | 自托管 runner（标签 `kb-milvus`）跑 `check_retrieval.py` 并归档报告 |
| `.github/workflows/eval-l3.yml` | 每日 03:10 UTC / 手动 | 托管 runner 跑 `check_agent_replay.py`（录制回放），归档 `last_l3_report.json` |

L3 不进 push 阻塞门禁，只做每日定期与手动触发；报告版本锁的 `collection` /
`source_version` 写 `not_applicable`，`model` 写 `replay`，`prompt_version` 与
`contract_version` 取代码常量，缺失即不可复现。L3 回放只覆盖固定夹具内的意图/工具/
claims 路径，不替代真实模型质量评测。

L1 需要 Milvus、已导入集合与 knowledge_base 服务，GitHub 托管 runner 无法提供，
因此固定在自托管 runner；缺 runner 或集合时**不会**给出「通过」结论，
版本锁缺失时该工作流以退出码 2 失败。

### 14.6 脱敏

- 导出真实轨迹必须脱敏：不得出现真实 app secret、API key、群 id、open_id / union_id、
  用户隐私与生产连接串。
- 导出只读，不触发 worker、重试、模型、RAG 或任何状态变更。
- 规则预分类只作**候选标签**，必须标 `PENDING`，不得当作人工标注或标准答案。

### 14.7 当前评测资产

| 资产 | 位置 | 规模 |
| --- | --- | --- |
| 检索结构化断言用例 | `datasets/expected/retrieval_cases.jsonl` | 26 条（24 normal + 2 adversarial） |
| 检索问题级冒烟用例 | `datasets/expected/smoke_questions.jsonl` | 25 条 |
| 检索断言评测器 | `datasets/scripts/check_retrieval.py` | — |
| 冒烟评测器 | `datasets/scripts/smoke_retrieval.py` | — |
| 数据集构建 / 导入 | `datasets/scripts/build_dataset.py`、`import_features.py` | — |
| 数据政策与导入契约 | `datasets/manifest.json` | — |
| 失败轨迹脱敏导出 | `feature_assistant/services/eval_candidate_export.py`、`cli/export_eval_candidates.py` | — |
| 双端契约 golden fixture | `tests/fixtures/agent_contract_golden.json` | — |
| L2 权威目录评测 | `tests/test_catalog_eval.py` | 10 条（C01–C10） |
| CI 门禁 | `.github/workflows/ci.yml`、`.github/workflows/eval-l1.yml` | — |

已知缺口：无 L3/L4 评测；无相关性阈值；无质量指标实现与基线；
无真实人工标注集（目标 50–100 条）；L1 门禁依赖自托管 runner，尚未实跑；
`last_smoke_report.json` 为旧产物、无 `version_lock`，需重跑后才有回归效力。
