# 渠道迭代与工单分类设计

> 日期：2026-11-26
> 输入：产品需求描述（见第 1 节）；厂商实践检索；[20261126-vendor-ai-research.md](20261126-vendor-ai-research.md) 复核结论
> 性质：迭代方案 v1；事件接收、触发判定、回复投递与会话生命周期已实现，事件加密/卡片/网页端待做。
> 模型说明：数据模型已按 [DESIGN.md](../docs/DESIGN.md) v3 第 6 节落库（精简 6 表，迁移 `52d84575eeb7`）；
> 本文第 6 节工单分类仍有效。
> **触发口径更新**：第 5.1 / 5.4 / 5.5 节的「10 分钟追问窗口」已被
> [20261126-thread-session-window.md](20261126-thread-session-window.md) 取代——
> 现行策略为白名单工单群发起人免 @、其他人仅 @、线程级 30 秒静默 session window；
> 第 5 节其余协议（静默合并、跨用户不作废、reply 线程）仍适用。
> 关联：[DESIGN.md](../docs/DESIGN.md)、[20261126-data-model-redesign.md](20261126-data-model-redesign.md)、[HANDOFF.md](../docs/HANDOFF.md)

## 1. 需求输入

1. 服务对象：得物特征平台内部用户——算法工程师、运营、产品。
2. 目标：逐步替代人工值班。现人工模式为：提问者在飞书群里 @特征平台小助手，生成工单会话，由值班同学人工解决。
3. 两个候选渠道方案：
   - **方案 A（群内 AI 先答）**：在原工单生成群内自动接入飞书小助手，AI 机器人优先解答，解决不了再由人工解决；
   - **方案 B（网页聊天窗口）**：特征平台网页新增聊天窗口，算法/运营同学来此提问咨询。
4. 工单构成（经验值）：咨询类（口径、特征查询）约 60%；开发需求（想要新特征）；接入需求（开发完成后请平台接入）；其余类型待调研确认（见第 6 节）。
5. QPS 很低（内部咨询平台）→ 轻量实现；知识库计划接入：飞书文档、飞书会话（过往工单）、代码（特征平台代码）、SQL（离线/实时数据）。

## 2. 厂商实践证据

| 厂商 | 公开做法 | 与本方案的关系 |
| --- | --- | --- |
| **Jira Service Management Virtual Agent** | 同一虚拟坐席跑在 Slack、Microsoft Teams、JSM 门户、**可嵌入网页挂件**四个渠道；先分流 tier-1 请求（密码重置、权限开通、状态查询、政策查询）；复杂问题自动建工单、预填上下文路由给团队。FanDuel 人工介入工单 -85%，Atlassian IT 15% 由虚拟坐席解决 | **A/B 是同一后端的两个渠道**，厂商先上 IM 渠道、后上网页挂件；「分流-建单-预填上下文」与本项目的问答+工单闭环同构 |
| **Moveworks** | Live Agent Handoff 四形态，其中 **Channel Handoff**：AI 把用户请求转到有人工值班的聊天频道，用户与人工同频道继续 | 与方案 A 完全同型：AI 先答、人工兜底在同群 |
| **飞书生态** | aily 智能体可接入飞书服务台：AI 回复带点赞/点踩、工单内多轮、沿用服务台现有「转人工」机制；飞书自带在线客服也是「机器人先答、输入『人工』转人工」；群聊 @机器人问答可用 | 方案 A 在飞书内有原生形态可对照；也提供「不自建」的备选路径（见 3.3） |
| Intercom Fin | resolution = confirmed（用户确认/点有帮助）或 assumed（3 分钟无后续求助推定解决） | 群聊渠道「AI 是否解决」的成功口径可直接借用 |
| **飞书官方 AI 服务台（Keep 案例）** | 知识源 = 云文档知识空间 + 批量 FAQ 导入，关联服务台后机器人查找生成答案；机器人工单解决率 53% -> 69% | 与本项目「飞书文档 + 历史工单知识库」同构；53% -> 69% 可作目标基线参考 |
| **新大正（自建 aily 机器人）** | 用户未从机器人获得有效内容、转人工结束工单后，机器人抓取工单信息到多维表格，以消息卡片推给客服与管理员做知识归纳确认，处理完反写状态 | 正是 Phase 3「已解决工单回流知识库」的飞书原生实践版本 |

## 3. 方案对比与结论

| 维度 | A：工单群内 AI 先答 | B：网页聊天窗口 |
| --- | --- | --- |
| 用户习惯 | **零改变**（本来就 @小助手） | 需迁移到新入口 |
| 人工兜底 | **天然**（值班同学就在群里） | 需要额外通知/转单链路 |
| 引用/版本展示 | 受群消息卡片限制 | **完全可控**（引用、文档版本、一键转工单、反馈按钮） |
| 技术前提 | 飞书机器人进群 + 事件订阅 + 主动发消息 | 前端开发 + 鉴权打通（SSO） |
| 对现有后端改动 | 事件接入层 + channel 字段 | 仅前端 + channel 字段 |

**结论：A、B 不互斥，共享同一问答/工单后端（本项目骨架即该后端）。推荐 A 先行、B 跟进**：

- **Phase 1 = 方案 A**：最贴合「逐步替代人工」——60% 咨询类先被 AI 截流，人工兜底零改造成本；
- **Phase 2 = 方案 B**：服务深度咨询（引用溯源 UI、一键转工单、点赞/点踩反馈），与 JSM「IM 渠道先行、挂件补强」的次序一致。

**备选「不自建」路径（供拍板）**：飞书 aily 智能体 + 知识空间可直接在群内答疑（厂商托管、上线快），但引用结构、文档版本口径、工单闭环受 aily 能力边界约束；自建保留这三项控制权。若验证期要求极短，可用 aily 做 PoC、自建做正式版。

## 4. 分阶段路线

| 阶段 | 内容 | 依赖 |
| --- | --- | --- |
| **Phase 0（后端就绪，未完成）** | 提交幂等键、生成后校验、过期 RUNNING 清理（复核 P0）；接入真实模型与检索 | 已在 HANDOFF P0，两渠道共同依赖 |
| **Phase 1（方案 A）** | 飞书机器人进工单群：订阅消息事件 → 调用问答 API → 异步生成后主动回复；低置信/无引用时明确提示并保留人工直接回答 | 飞书开放平台应用与权限（收消息、发消息、进群） |
| **Phase 2（方案 B）** | 网页聊天窗口：会话 UI、引用/版本展示、一键转工单、反馈（👍/👎） | SSO 身份替换 dev header |
| **Phase 3（闭环）** | 已解决工单回流知识库；按渠道统计解决率/引用命中率；评测集常态化 | 前两阶段数据 |

群聊渠道的成功口径：AI 回答后 N 分钟内提问者无追问且值班同学未介入，推定解决（Intercom assumed 口径），统计口径与 Phase 3 评测共用。

## 5. 群聊交互协议（Phase 1 方案 A 的承接设计）

回答三个问题：谁触发机器人、碎片消息如何合并、他人的消息如何处理。

### 5.1 触发：白名单工单群发起人免 @ + 其他人仅 @

> 现行口径见 [20261126-thread-session-window.md](20261126-thread-session-window.md)；本节表格为最终形态，旧「10 分钟追问窗口」已废弃。

| 触发模式 | 说明 | 判断 |
| --- | --- | --- |
| **显式 @ 触发** | 消息事件的 `mentions` 含机器人即触发一轮提问 | 与现人工流程（@小助手）零迁移；零额外模型调用；无误触发 |
| **发起人免 @（推荐）** | 仅 `FEISHU_WORK_ORDER_CHAT_IDS` 白名单工单群；线程首个发言者为发起人，首条即免 @，ACTIVE 期间后续消息持续收集 | 工单群是准单聊形态，发起人表达连续；不 @ 也不会丢问题 |
| **线程级 session window** | 同一线程一个收集窗口，最后一条被收集消息后 `GROUP_COLLECT_SECONDS`（默认 30 秒）无新消息即关闭并提交 | 对齐 Flink session window；碎片表达自动合并 |
| **显式命令** | `/收集` 开启或重开会话（不产生问题）；`/结束` 关闭会话并取消未执行轮次，兼容「结束 / 结束会话 / 不用了 / 停止」 | 给用户可控感，避免机器人无限占用线程 |
| 全量 review 所有说话 | 每条群消息过意图分类，判断是否在对机器人提问 | 不推荐：值班同学内部讨论会被误判；每条消息一次分类调用；与现有 @ 习惯不符 |

**监听范围 ≠ 响应范围**：机器人需订阅群内全量消息事件（第 1 节需求 5：知识库要沉淀过往工单会话），
但只有「@机器人 / 白名单群发起人」的消息进入问答链路，其余消息不触发、不入库。

### 5.2 打包：静默合并窗口

微信式碎片表达（「请问 user_gender」「单位是什么」连发多条）不能每条都提交一次生成：

1. 触发后开启**静默合并窗口**（默认 30 秒，可配置 `GROUP_COLLECT_SECONDS`）；
2. 窗口内被收集的消息（白名单群发起人的消息、其他人的 @ 消息）逐条落库并挂同一 `turn_id`，
   每条新消息刷新计时；多人参与时按 `[发送者] 内容` 标注；
3. 窗口关闭后一次性提交 turn + run，机器人以回复（reply）原消息的方式发出带引用回答，问答在线程内延续。

选「静默合并」而不是「先生成、新消息到达就作废重生成」（web 的 latest-wins）的理由：群聊是异步节奏，多等 30 秒可接受；作废重生成是双倍模型成本与延迟。若要即时感，留渠道开关 `GROUP_SUPPRESS_ON_NEW_MESSAGE`（生成期间同用户新消息到达即作废重生成），默认关闭。

### 5.3 生成期间与他人的消息语义

| 消息来源 | 处理 |
| --- | --- |
| 发起人、生成期间到达 | 默认排队为下一轮（同线程、含上下文）；可选作废重生成（5.2 开关，默认关） |
| 值班同学 / 其他人的非 @ 消息 | 不触发、不归入、**不作废**提问者正在生成的轮次 |
| 其他人 @机器人 | 进入当轮收集（与发起人同窗时按发送者标注） |

**「不作废」的精确含义**：群聊渠道取消的是**跨用户**插话作废（现行 web 语义是单人会话，latest-wins 会误伤群聊多参与方）；**同一用户**的碎片消息用静默合并解决，两种渠道各得其所。

### 5.4 时序示例

```text
用户A（发起人）：请问 user_gender      ← 白名单工单群，首条免 @，开 30s 静默窗口
用户A：它的单位是什么                  ← 发起人免 @，窗口内拼接，刷新计时
（30 秒静默）
机器人：合并提问一次性提交 → 生成 → 线程内回复带引用回答
用户A：那取值范围呢                    ← 仍免 @，开新窗口，同线程下一轮
用户B：@小助手 这个在哪个表            ← 非发起人，必须 @；同窗时按 [B] 标注
值班同学：（与同事讨论，未 @）         ← 不触发、不作废
/结束                                  ← 会话 RESOLVED，取消未执行轮次
```

### 5.5 配置项（现行）

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `FEISHU_WORK_ORDER_CHAT_IDS` | `[]` | 启用「发起人免 @」的工单群 `chat_id` 白名单；为空则仅 @ 触发 |
| `GROUP_COLLECT_SECONDS` | 30 | 线程级 session window 静默间隔：最后一条被收集消息后 N 秒无新消息即打包提交 |

### 5.6 飞书接入技术事实：消息接收权限分级（官方文档）

| 目标 | 所需权限 | 性质 |
| --- | --- | --- |
| 接收群聊中 **@机器人** 的消息（仅用户消息） | `im:message.group_at_msg`（或 `im:message.group_at_msg:readonly`） | 常规权限 |
| 接收群聊中**所有用户**消息 | `im:message.group_msg`（获取群组中所有消息） | **敏感权限，需审批** |
| 接收群聊中所有用户 + 其他机器人消息 | `im:message.group_msg.include_bot:read` | 敏感权限（不含本机器人自发消息） |
| 以应用身份发消息 / 回复 | `im:message:send_as_bot` | 常规权限 |
| 拉取群会话历史消息 | 机器人在群内 + `im:message.group_msg` | 依赖同一敏感权限族 |

关键结论：

1. **显式 @ 触发只依赖常规权限**（`group_at_msg`）——方案 A 最小可行路径无敏感权限依赖；
2. **发起人免 @ 依赖敏感权限 `im:message.group_msg`**：未 @ 的消息默认根本不会推送给机器人，拿不到该权限则免 @ 收集失效——降级路径：仅 @ 触发（交互上向用户说明「提问请 @小助手」）；
3. **知识库沉淀过往工单群会话**依赖同一权限族（实时订阅全量消息或事后拉历史消息 API，都需 `group_msg`）；两项都拿不到时，知识库只能沉淀 @ 消息与机器人回答；
4. 回复走 reply（回复指定消息形成线程）；富展示用交互卡片（引用链接、点赞/点踩按钮、生成中指示器）。

### 5.7 AI 后端集成模式（后端即 AI 服务）

检索到的官方与社区实现（火山引擎 AgentKit、飞书 Lark Channel SDK、aily 对话 API）与本项目的接入形态一致：

```text
飞书事件（WebSocket 长连接或 Webhook 回调）
  → 接入层 3 秒内 HTTP 200 ACK
  → 转发 AI 后端（本项目即 POST /api/v1/chat/messages，幂等键 = event_id）
  → AI 后端异步生成（worker，事务外调用模型）
  → 完成后调用 im 消息 API 主动回复群 / 线程
```

- AgentKit 的 TRAE 集成示例为同型并发架构：HTTP 主线程 + 独立事件循环跑耗时 Agent 任务 + WebSocket 线程收飞书消息（生成与消息接收分离，互不阻塞）；
- Lark Channel SDK 的 Reply policy 五阶段：传输连接 → 事件归一化 → **去重 / 过期消息过滤 / 会话序列化 / 单聊与群聊策略拦截** → 业务分发——与本节协议一一对应（去重 = 幂等键、会话序列化 = 一问一线程、群聊策略 = 发起人免 @ / 其他人 @ + 线程窗口）；
- 回复卡片实践（Qwen Code 飞书频道）：交互式卡片流式更新 + 生成中指示器 + 停止按钮，可作 Phase 1 卡片交互参考。

## 6. 工单分类体系（回答「还有其他类型吗」）

用户已知三类：**咨询类 ~60%**（口径、特征查询）、**开发需求**（新特征）、**接入需求**（特征接入）。检索补充的高频类型（依据见第 8 节来源）：

| 补充类型 | 依据 |
| --- | --- |
| **权限申请**（特征/表/项目访问授权） | JSM 列权限开通为 tier-1 分流类目；Tecton/H2O 特征平台公开五级权限模型（Owner/Editor/Consumer/Sensitive/Viewer），授权是平台常态工单 |
| **故障/数据质量**（缺数、延迟、特征值异常、物化/回填任务失败、取数或查询报错、SLA 超时） | Azure ML 托管特征仓库官方故障分类：创建/更新错误、取数与查询错误、物化任务错误 |
| **状态/进度查询**（排期、工单进度、数据就绪） | JSM 分流类目之一（status updates） |
| **配额/资源**（quota、计算资源扩容） | Azure Synapse 等数据平台支持工单的标准类型 |
| **平台使用异常/Bug**（平台功能本身报错） | 通用平台支持类目 |

**建议**：`TicketCategory` 在现有咨询三分类（FEATURE_DEFINITION / FEATURE_LOOKUP / USAGE）基础上扩展 `DEV_REQUEST`（开发）、`ONBOARDING`（接入）、`ACCESS_REQUEST`（权限）、`DATA_ISSUE`（故障/数据质量），其余归 `OTHER`——避免过度分类，**先用历史工单拉一次真实分布验证 60% 经验值，再定终版枚举**；同一批工单直接转评测集金标。

## 7. 对现有骨架的设计影响

1. **conversations 增加 `channel`**（`feishu_group` / `web`）；渠道决定会话语义（详见第 5 节交互协议）：
   - 群聊：一问一线程；白名单工单群发起人免 @（含首条），其他人仅 @；线程级 30 秒静默 session window；跨用户不作废；
   - web：保持现有 latest-wins。
2. **提交幂等键落地形态**：飞书渠道以 `event_id` / `message_id` 作 `client_request_id`（P0 幂等键在真实渠道上的取值即确定，无需新拍板口径）。
3. **多参与方归属**：现 conversation 单 `user_id` 所有（跨用户 404）。群聊需放宽为「参与者集合」或按线程归属提问者（需拍板，见第 9 节）。
4. **快速 ACK 对齐**：飞书事件 3 秒内必须 200——现有「202 入队 + worker 异步 + 主动回复」架构天然满足，不阻塞生成；静默合并窗口（30 秒）发生在提交前，不影响 ACK。
5. **`Citation.source_type` 扩展 `sql`**（离线/实时 SQL 与代码分开管理版本）。
6. **轻量确认**：低 QPS 下保持单 worker 轮询 + 单库 + 无 MQ（与复核结论一致，无需为渠道接入升级基础设施）。
7. **检索权限继承**：飞书文档按提问者可见范围过滤（不同用户可见文档不同，已列 P2，接真实检索时必须前置）。
8. **飞书权限申请清单**（Phase 1 前置）：`im:message.group_at_msg`（收 @ 消息，常规）、`im:message:send_as_bot`（发消息，常规）、`im:message.group_msg`（全量群消息，**敏感**——发起人免 @ 与工单群会话沉淀的依赖，见 5.6）。

## 8. 参考来源

> 访问日期：2026-11-26，均为公开页面。

- Moveworks：Live Agent Handoff（四形态，Channel Handoff 与方案 A 同型）
  <https://help.moveworks.com/service-management/live-agent-handoff-assistant>
  <https://help.moveworks.com/service-management/live-agent-handoff-assistant/live-agent-handoff-channel-handoff.md>
- Atlassian：JSM Virtual Agent（Slack/Teams/门户/挂件四渠道、分流类目、转工单预填上下文、FanDuel -85% / Atlassian IT 15%）
  <https://www.atlassian.com/itsm/service-request-management/virtual-agent>
  <https://www.atlassian.com/software/jira/service-management/features/itsm/virtual-agent>
- 飞书 aily：智能体接入飞书服务台（AI 回复反馈、工单内多轮、转人工机制）
  <https://aily.feishu.cn/hc/1u7kleqg_luswsd01?_lang=zh>
- 飞书帮助中心：在线客服（机器人先答、「人工」转人工）
  <https://www.feishu.cn/hc/zh-CN/articles/786561797903>
- Intercom：Fin AI Agent outcomes（confirmed / assumed 解决口径）
  <https://www.intercom.com/help/en/articles/8205718-fin-ai-agent-outcomes>
- Tecton：Access Control in ML Feature Platforms（权限模型与授权工单）
  <https://www.tecton.ai/apply/session-video-archive/access-control-in-ml-feature-platforms/>
- H2O Feature Store：Permissions（Owner/Editor/Consumer/Sensitive/Viewer 五级）
  <https://docs.h2o.ai/featurestore/v2.0.0/api/permissions>
- Azure ML：托管特征仓库故障分类（创建/更新、取数与查询、物化任务错误）
  <https://learn.microsoft.com/azure/machine-learning/troubleshooting-managed-feature-store>
- Azure Synapse：配额增加工单类型
  <https://learn.microsoft.com/azure/synapse-analytics/sql-data-warehouse/sql-data-warehouse-get-started-create-support-ticket>

飞书机器人接入（2026-11-26 检索补充）：

- 飞书开放平台：接收消息 im.message.receive（@ 消息与全量消息的权限分级）
  <https://open.feishu.cn/document/server-docs/im-v1/message/events/receive?lang=zh-CN>
- 飞书开放平台：获取会话历史消息（依赖群内 + `im:message.group_msg`）
  <https://open.feishu.cn/document/server-docs/im-v1/message/list?lang=zh-CN>
- 飞书开放平台：Lark Channel SDK 集成指南（Reply policy：去重 / 过期过滤 / 会话序列化 / 群聊策略）
  <https://open.larkoffice.com/document/mcp_open_tools/integrating-agents-with-feishu/integrate-feishu-channel>
- 火山引擎 AgentKit：使用 TRAE 快速集成飞书机器人（收消息 / AI 生成 / 回复的并发架构）
  <https://www.volcengine.com/docs/86681/2222895?lang=zh>
- 飞书开放平台：AI 助力服务台（Keep 案例，机器人工单解决率 53% -> 69%）
  <https://open.feishu.cn/solutions/detail/ai_helpdesk?lang=zh-CN>
- 飞书客户案例：新大正（转人工工单由机器人抓取归纳、回流知识库）
  <https://www.feishu.cn/customers/NDZ>
- 飞书客户案例：小鹏汽车 IRON 数字员工（44 个服务台 / 2000 万文档 / 85 个消息渠道）
  <https://www.feishu.cn/customers/x-peng>

## 9. 待拍板

1. **Phase 1 先行方案 A** 是否确认（含备选：aily PoC vs 自建正式版）。
2. **群聊归属模型**：conversation 按话题线程归属提问者（推荐，保留跨用户 404 语义）或改为参与者集合。
3. **AI 无引用/低置信时在群内的行为**：明确提示「无法确认」并允许人工直接回答（推荐），还是自动建工单并 @值班同学。
4. **历史工单分布验证**：拉取过往工单按第 6 节分类统计，确认 60% 口径并产出评测集金标。
5. ~~**群聊交互默认值**~~ **已确认**：线程级静默窗口 30 秒（`GROUP_COLLECT_SECONDS`）、
   白名单群发起人免 @、不设 10 分钟/3 轮上限、`/收集` 与 `/结束`；见
   [20261126-thread-session-window.md](20261126-thread-session-window.md)。
6. ~~**敏感权限申请**~~ **已确认申请**：`im:message.group_msg`（获取群组中所有消息）——
   决定发起人免 @ 与过往工单群会话沉淀是否可用；拿不到则降级为「仅 @ 触发」（见 5.6）。
   合规要求：机器人进群时公示「本群消息将记录用于工单处理」，并按最小化原则留存。
