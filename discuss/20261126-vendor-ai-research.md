# 厂商 AI 助手实现调研与轻量方案复核

> 日期：2026-11-26
> 目的：用公开资料核对主流厂商 AI 客服/服务台助手的工程做法，重新评估本项目的轻量架构。
> 交叉核对：本文件结论与 2026-11-25 会话「厂商AI助手实现设计调研与轻量方案」的记忆结论逐条核对一致；该会话原产出已于 2026-11-26 落盘为 [20261125-vendor-ai-research-initial.md](20261125-vendor-ai-research-initial.md)，本文件为对公开资料的独立复核与代码对照。
> 证据边界：以下均为厂商公开文档、帮助中心或技术博客；**没有任何厂商公开队列、调度、锁、上下文截断的内部实现**，因此只提取可公开验证的设计原则，不臆测内部架构。
> 关联文档：[DESIGN.md](../docs/DESIGN.md)

## 1. 调研范围

| 类别 | 对象 |
| --- | --- |
| 海外客服 AI | Intercom Fin、Zendesk、Salesforce（Einstein Trust Layer）、Ada、Sierra、Forethought |
| 国内云厂商 | 阿里云百炼 Knowledge / 智能联络中心、腾讯云大模型知识引擎 / 云联络中心、飞书开放平台 |

## 2. 厂商公开资料与可借鉴点

| 厂商 / 平台 | 公开资料要点 | 可借鉴 | 不能推断 |
| --- | --- | --- | --- |
| Intercom Fin | Fin AI Engine 公开三阶段：改写问题 -> RAG 检索/重排/生成 -> 校验准确性与 grounded；不安全或低置信时明确说无法回答并转人工；检索源需是“已批准、准确、安全”的内容 | 检索前改写、检索后重排、生成后校验、低置信拒答并升级 | 具体模型、索引、评分阈值、内部队列 |
| Salesforce | Einstein Trust Layer 在推理链路上做 PII 脱敏、注入模式过滤、输出毒性检查、交互审计、不持久化用户数据用于训练 | 把“信任层”作为模型调用前的统一入口；输出后置检查；审计记录 | Trust Layer 的具体实现与阈值 |
| Zendesk | Custom Agent 由 Instructions / Context / Tools / Controls 四层构成；AI 回答受限知识库文章时遵循文章查看权限 | 智能体配置分层；检索必须继承知识源权限 | 调度与多智能体协作的内部实现 |
| Sierra | Agent OS 强调安全集成、访问控制、提示注入检测，并用确定性代码校验 agent 动作与策略 | 用确定性代码做动作/输出校验，不只依赖模型自检 | Agent OS 内部编排 |
| Forethought | Autoflows 做意图理解与多步处理；产品线含 Solve / Assist / Triage / Discover（发现知识缺口） | 意图分流、人工辅助、知识缺口发现 | 内部模型与召回实现 |
| Ada | 公开文档暴露 AR rate、CSAT、containment 等会话指标；SDK 负责身份与 handoff 上下文 | 以 containment / 解决率 / 满意度作为核心指标；转人工要带上下文 | 推理与检索内部实现 |
| 阿里云百炼 Knowledge | 文档上传后自动解析、切片、向量化、索引，再提供检索与流式问答；AICCS 的 RAG 只取相关片段而非整份资料 | 入库流水线标准化；检索只注入相关片段 | 具体向量库与排序策略 |
| 腾讯云 | 云联络中心知识库分问答库 / 文档问答 / 任务流；支持转人工意图识别；大模型知识引擎提供知识问答应用范式 | 知识源分类；意图与转人工分流 | 内部调度 |
| 飞书开放平台 | 事件回调需 3 秒内返回 200，否则按 15 秒 / 5 分钟 / 1 小时 / 6 小时重试，最多 4 次；链路为至少一次投递，必须用 `uuid` / `event_id` 去重；部分事件有序推送 | **快速 ACK + 异步处理 + 至少一次投递 + 幂等去重 + 会话有序** 是本项目最可直接借鉴的一组语义 | 飞书内部消息系统实现 |

## 3. 共性做法

1. **快速 ACK，异步生成**：入口只做校验与入队，不在请求内等待模型。
2. **至少一次投递 + 幂等消费**：重试是常态，消费端必须去重；重复请求不能产生重复回答。
3. **检索治理**：知识源需白名单、版本、权限与更新策略；检索结果要可追溯。
4. **生成后校验**：检查是否回答问题、是否有依据、是否安全；不满足时拒答或转人工。
5. **信任层**：PII 脱敏、注入检测、输出毒性检查、审计，统一收口模型调用。
6. **人工接管带上下文**：转人工时携带会话、已核对的上下文与建议动作。
7. **指标与离线评测**：解决率 / containment、满意度、升级率、时延；上线前用评测集回归。

## 4. 与当前轻量架构对照

| 原则 | 当前实现 | 结论 |
| --- | --- | --- |
| 快速 ACK | `POST /messages` 返回 202，worker 异步生成 | 已符合 |
| 外部调用不占事务 | 领取与结算各自短事务；检索/模型调用在事务外执行 | 已符合，需作为硬约束保持 |
| 至少一次 + 幂等消费 | 领取用 CAS + 租约，结算只处理 `RUNNING`；重复结算会被忽略 | 消费端基本符合 |
| 提交幂等 | 无 `client_request_id`，重复提交会生成多个轮次/回答 | **缺口** |
| 会话有序 | 采用“最新提问作废旧轮次”（latest-wins），不是 FIFO | 有意取舍；交互式问答合理，多渠道异步场景需改队列 |
| 上下文截断 | `load_recent_questions` 只取最近 10 条已完成问题，且不含历史回答 | 反模式风险：采纳「token 预算 + 旧轮摘要」方向（见第 8 节裁决） |
| 生成后校验 | 仅 Pydantic 结构校验 + 引用来自身检索结果 | **缺口**：没有 grounded / 引用强制 / 低置信策略 |
| 检索治理 | 占位检索，无来源登记、版本、权限 | **缺口**，接真实检索前必须补 |
| 信任层 | 无 PII / 注入 / 毒性 / 审计 | 后续补，当前仅内网开发 |
| 指标与评测 | 无 | **缺口** |
| 崩溃恢复 | 租约过期可重领；但“崩溃 + 随后作废”会留下 RUNNING | 已知缺口，需清理任务 |

## 5. 失效顺序（按出现概率与影响排序）

1. **重复提交导致重复回答**：用户重试/网络重发，没有幂等键；影响直接可见。
2. **长事务跨外部调用导致连接池耗尽**：初始调研列为首要失效；代码复核确认已用「事务外调用 + 租约领取」规避，降级为需保持的硬约束，仅在破坏事务边界或引入流式回调时复活（见第 8 节裁决）。
3. **作废轮次的过期 run 永久停在 RUNNING**：worker 崩溃 + 用户插话触发；不产生错误回答，但状态不收敛。
4. **无依据回答**：检索质量差或模型幻觉，当前没有 grounded 校验与拒答策略。
5. **知识版本漂移**：文档更新但引用版本不变，口径回答无法对账。
6. **单库并发瓶颈**：SQLite 单写；多实例部署前必须切 PostgreSQL 并补唯一约束。
7. **权限越界**：检索未继承知识源权限，不同用户可能看到不该看的文档。

## 6. 最小改进清单（不引入重型基础设施）

| 优先级 | 改进 | 成本 | 说明 |
| --- | --- | --- | --- |
| P0 | 提问幂等键 `client_request_id` | 低 | `turns` 增加字段 + `(user_id, client_request_id)` 唯一索引；重复提交返回既有轮次 |
| P0 | 生成后校验钩子 | 中 | 结构校验之外，增加引用有效性、grounded、长度/空回答检查；策略待拍板 |
| P0 | 过期 RUNNING 清理 | 低 | 定期把“租约过期且轮次已作废/失败”的 run 置 `CANCELLED` |
| P0 | 知识源登记与版本规范 | 中 | source_type / source_id / doc_version / 权限 / 更新方式，接检索前完成 |
| P1 | 指标与离线评测集 | 中 | ACK 时延、排队时长、生成时延、失败率、引用命中率、拒答率、工单转化率；按三类问题建金标集；每轮 run 落一条 trace（步骤/耗时/token）；解决率口径参考 Intercom（confirmed / assumed，3 分钟无后续求助推定解决）；评测用例至少跑 3 次（Ada） |
| P1 | 信任层基础能力 | 中 | PII 脱敏、提示注入检测、输出安全检查、审计字段 |
| P1 | 会话串行化开关 | 中 | 交互式保持 latest-wins；邮件/IM 多渠道场景改为会话 FIFO（FIFO 需补 `turns.seq` 单调序号） |
| P2 | 消息队列 | 高 | 只有在吞吐或多实例成为真实瓶颈时再做，保留 `RunService` 领取/结算语义 |
| P2 | 多智能体编排 | 高 | 当前单链路（检索 + 生成）足够，不提前引入 |

## 7. 设计结论

- 轻量方案的方向成立：**快速 ACK + 短事务 + 租约重试 + 单库**足以支撑当前规模；不需要立即上 MQ 或分布式调度。
- 最值得吸收的是飞书的**投递语义**：至少一次、消费端幂等、快速 ACK、有序会话；而不是照搬其内部实现。
- 最需要补的是**提交幂等、生成后校验、检索治理、指标评测**，这四项决定回答是否可信、能否运营。
- “单库”不是问题；“在事务里调用外部 AI”才是问题，应作为代码评审硬约束。
- 会话并发的产品语义需要明确：交互式问答用 latest-wins（现状），异步多渠道再切 FIFO。

## 8. 与初始调研文档（20261125）的复核裁决

分工：[20261125-vendor-ai-research-initial.md](20261125-vendor-ai-research-initial.md) 是基于任务描述的通用判断（调研时未读本项目代码，量级阈值与失效顺序为工程经验判断）；本文件对照真实代码逐条复核。**两文件冲突处以本文件为准。**

| 初始判断（失效顺序） | 代码复核结果 |
| --- | --- |
| 1a 长事务持锁跨外部调用，可能最先失效 | **不是缺口**：`RunWorker.run_once` 领取与结算各自短事务，检索/模型调用在数据库会话外执行；租约四列 `status / attempt / locked_until / last_error` 已全部落地。降级为「需保持的硬约束」，仅在破坏事务边界或引入流式回调时复活 |
| 1b 无幂等键导致重复回复 | **证实，实际首要缺口**：`ask()` 无幂等键、`turns` 无 `client_request_id`，重复提交会作废旧轮次并重复生成 |
| 2 无中间态、不可恢复 | 已解决：turn / run 双状态机 + `attempt` + `last_error`；租约过期重领即崩溃恢复 |
| 3 锁竞争与热点 | 当前单 worker + SQLite 单写不触发；多实例前需 PostgreSQL 部分索引 + `FOR UPDATE SKIP LOCKED` |
| 4 无重试语义 / 毒消息 | 已解决：`attempt` / `max_attempts` / `retry_delay`；终态 `FAILED` + `last_error` 兼作死信 |
| 5 单库膨胀 | 未到期：引用/回答与业务同库（模型 v2 已拆 citations 表），暂无归档策略 |
| 6 无轨迹、无评测 | 证实：无 step 级 trace、无评测集 → 本文件 P1 |

裁决要点：

- 初始文档「如果只做三件事」：**#1（AI 调用移出事务 + 租约四列）骨架已实现**；#2（幂等去重）是真实 P0；#3（trace + 评测集）为 P1。
- 采纳为设计方向：上下文截断用 **token 预算 + 旧轮摘要**，避免「只保留最近 N 轮」丢失关键约束——当前 `load_recent_questions(limit=10)` 恰是该反模式，且不含历史回答。
- 采纳为 P2 升级触发信号：同会话并发消息、流式与取消需求、跨渠道共享会话、单条生成 > 10 秒、队列表扫描变慢、部署后出现卡在 RUNNING 的任务。
- 不采纳：初始文档建议的 `turn(role, content, token_count)` 消息化形状——本项目一轮一问，`turns` 已承载；`seq / token_count / trace_json` 字段在对应需求（FIFO、上下文预算、轨迹观测）落地时再加。

## 9. 参考来源

> 访问日期：2026-11-26。仅引用公开页面，未使用任何非公开资料。

- Intercom：The Fin AI Engine（三阶段与校验）
  <https://www.intercom.com/help/en/articles/9929230-the-fin-ai-engine>
- Intercom：Fin AI Agent explained（检索/重排/摘要/升级模型分层）
  <https://www.intercom.io/help/en/articles/7120684-fin-ai-agent-explained>
- Intercom：Fin AI Agent FAQs（仅基于知识内容回答、答不出时转人工）
  <https://www.intercom.io/help/en/articles/7837535-fin-ai-agent-faqs>
- Salesforce：Inside the Einstein Trust Layer（PII 脱敏、毒性检查、不持久化）
  <https://developer.salesforce.com/blogs/2023/10/inside-the-einstein-trust-layer>
- Salesforce：Einstein Trust Layer 产品页
  <https://www.salesforce.com/products/secure-ai/>
- Zendesk：Creating and using custom AI agents（Instructions / Context / Tools / Controls）
  <https://support.zendesk.com/hc/en-us/articles/10724438136858-Creating-and-using-custom-AI-agents>
- Zendesk：AI agent 与受限文章权限
  <https://support.zendesk.com/hc/en-us/articles/4408824263578-Creating-an-AI-agent-to-automatically-resolve-customer-issues-Legacy>
- Sierra：Agent OS（安全集成、提示注入检测、确定性代码校验）
  <https://sierra.ai/platform>
- Forethought：Solve / 多智能体产品线
  <https://forethought.ai/platform>
- Ada：Metrics 工具（AR rate、CSAT、containment）
  <https://docs.ada.cx/mcp/tools/overview>
- 阿里云：百炼 Knowledge（解析、切片、向量化、索引、检索问答）
  <https://help.aliyun.com/zh/model-studio/knowledge-base>
- 阿里云：智能联络中心知识库与 RAG 配置
  <https://help.aliyun.com/zh/aiccs/user-guide/knowledge-and-tools/>
- 腾讯云：云联络中心知识库（问答库 / 文档问答 / 任务流）
  <https://cloud.tencent.com/document/product/679/116599>
- 腾讯云：大模型知识引擎
  <https://cloud.tencent.com/document/product/1759>
- 飞书开放平台：事件概述（3 秒 ACK、重试间隔、至少一次、去重、有序事件）
  <https://open.feishu.cn/document/ukTMukTMukTM/uUTNz4SN1MjL1UzM?lang=zh-CN>
