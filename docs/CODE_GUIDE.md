# 文档索引（CODE GUIDE）

> 更新时间：2026-12-03
> 本文件只做索引，不记录功能细节。规范见 [AGENTS.md](../AGENTS.md)。
> `docs/` 只放与当前真实代码对应的文档；历史变更与调研放 `discuss/`，只追加不改写。

## 1. 现行文档（先读）

| 文档 | 状态 | 内容 |
| --- | --- | --- |
| [README.md](../README.md) | 现行 | 唯一入口：项目定位、当前状态、文档地图、快速开始、接口 |
| [DESIGN.md](DESIGN.md) | 现行 | 设计文档 v3：分阶段范围、整体架构、飞书交互协议、功能流程、6 表模型、状态机、参考实现、路线 |
| [HANDOFF.md](HANDOFF.md) | 现行 | 交接：已定结论、待办、后续替换点、已知坑、关键文件索引 |
| [CODE_GUIDE.md](CODE_GUIDE.md) | 现行 | 本索引 |

## 2. 设计与调研（现行依据）

| 文档 | 状态 | 内容 |
| --- | --- | --- |
| [20261203-agent-runtime-design.md](../discuss/20261203-agent-runtime-design.md) | 历史设计提案（部分内容已被后续裁决取代） | 原始 Runtime 方案；与最终裁决或实施契约冲突的部分不作为实现依据，保留供追溯 |
| [20261203-agent-runtime-final-decision.md](../discuss/20261203-agent-runtime-final-decision.md) | 最终设计基线（尚未实现） | 交叉核对后的最终裁决：分层意图、Workflow Router、状态机可达性、事件所有权、RAG/HTTP 工具边界、证据判定与 MVP 落地顺序 |
| [20261203-agent-runtime-implementation-contract.md](../discuss/20261203-agent-runtime-implementation-contract.md) | 实施契约（第二轮评审修订；P0 schema/migration 评审前的冻结候选，尚未实现） | 明确 execution=turn_id、attempt=run_id、AgentOutcome/finish 状态映射、Claim×Evidence 矩阵、citations 扩展、工具 I/O/ToolContext/HTTP 错误映射、EventSink ack/背压/payload、Phase 转移和 AnswerDraft 渲染规则 |
| [20261203-agent-runtime-implementation-contract.md](../discuss/20261203-agent-runtime-implementation-contract.md) | 实施契约（设计稿，尚未实现；开发依据） | 收敛两位评委意见：Intent/Tool/Coverage/AgentResult 契约、EventSink 与事件表、Claim/Evidence 落库、finish 映射、MVP 能力边界和实施门禁 |
| [20261203-qoder-agent-runtime-implementation-contract-review.md](../discuss/20261203-qoder-agent-runtime-implementation-contract-review.md) | Qoder 评审反馈（尚未实施） | 对实施契约的独立评审：有条件通过；列出 AgentRequest、同 attempt 重试、ReplyType 状态映射、终端事件、HANDOFF 事务、Tool 权限、answer/claim 关系 7 个 P0 |
| [20261203-agent-runtime-implementation-contract-review.md](../discuss/20261203-agent-runtime-implementation-contract-review.md) | 实施契约评审（反馈，尚未实施） | 逐条核对 P0 七项：3 项基本闭合、4 项部分闭合；列出 run/attempt/seq 冲突、结果落库、claim-evidence 矩阵、citations 迁移、Tool 认证等代码级缺口 |
| [20261203-agent-runtime-final-review.md](../discuss/20261203-agent-runtime-final-review.md) | 设计评审反馈（尚未实施） | 对最终版的交叉评审：可行性与实施边界判断、与仓库现状/前序设计的冲突、事件持久化/claim 落库/工具契约/单一 KB 的 P0–P2 修正项 |
| [20261203-agent-routing-research.md](../discuss/20261203-agent-routing-research.md) | 外部机制调研与设计修订 | LangBot、Dify、FastGPT、Chatwoot AI Agents、OpenAI Agents SDK、LangGraph 的意图路由、Agent Loop、工具和状态隔离机制；含核验声明与本项目建议 |
| [20261203-ai-service-boundary-design.md](../discuss/20261203-ai-service-boundary-design.md) | 设计提案（尚未实现） | 基于当前会话 / Run Worker 代码的 AI-Service 边界、delegation JWT、内部执行协议、SSE Proxy 与 MVP 任务 |
| [20261126-vendor-ai-research.md](../discuss/20261126-vendor-ai-research.md) | 设计依据 | 厂商公开实践调研、轻量方案复核、失效顺序、最小改进 |
| [20261126-csat-handoff-timeout-research.md](../discuss/20261126-csat-handoff-timeout-research.md) | 设计依据 | Chatwoot / Zammad / FreeScout 源码调研：CSAT 时机、两段式超时、confirmed/assumed 口径与落地设计 |
| [20261126-channel-iteration-design.md](../discuss/20261126-channel-iteration-design.md) | 设计依据 | 渠道方案：飞书工单群 AI 先答、网页聊天窗、群聊交互协议、工单分类 |
| [20261126-data-model-redesign.md](../discuss/20261126-data-model-redesign.md) | 设计依据 | 会话/数据模型重设计：参考实现、取舍、迁移与不变式；最终以 DESIGN §6 为准 |
| [20261202-ticket-group-binding-design.md](../discuss/20261202-ticket-group-binding-design.md) | 设计依据（Phase 1–3 已实施） | P0 飞书工单群：平台机器人建群回调绑定、无绑定群不建会话、仅空闲卡关单；网页聊天窗与转人工 P2；迁移仅 DDL；`summary` 非空；`group_msg` 已实测可用 |
| [20261129-multichannel-ticket-conversation-design.md](../discuss/20261129-multichannel-ticket-conversation-design.md) | 归档（已被 20261202 取代） | 原多渠道 Ticket 聚合/渠道会话隔离/网页签名令牌设计讨论与 Chatwoot 等仓库调研证据，仅存档 |
| [20261125-vendor-ai-research-initial.md](../discuss/20261125-vendor-ai-research-initial.md) | 归档 | 初期调研原始产出（未读代码），已被上一行复核文档取代 |
| [reference/电商后台项目部署.md](../discuss/reference/电商后台项目部署.md) | 外部参考 | 电商服务 Docker Compose 部署记录（外部资料，非本项目口径） |

## 3. 变更记录（新 → 旧）
| [20261203-ai-service-boundary-design.md](../discuss/20261203-ai-service-boundary-design.md) | AI-Service 服务边界、内部 API、delegation JWT、事件持久化 / SSE Proxy、Agent 工具与分阶段实施任务（设计提案，未实现） |

| 文档 | 内容 |
| --- | --- |
| [20261202-ticket-group-binding.md](../discuss/20261202-ticket-group-binding.md) | 工单群绑定 Phase 1–3：绑定字段与迁移、回调 HMAC 鉴权、群事件/首条消息收敛、owner/@ 触发、空闲单卡关单、删除手工建单与文字关单 |
| [20261129-reminder-delay-and-resolve-command.md](../discuss/20261129-reminder-delay-and-resolve-command.md) | 首次提醒改为默认 3 小时、最低 2 小时；支持显式「解决」命令立即确认解决并评价 |
| [20261129-feishu-reaction-typing.md](../discuss/20261129-feishu-reaction-typing.md) | 飞书消息回执改用合法 `Typing` 表情，统一客户端默认值并补请求体回归测试 |
| [20261128-bug-review-fixes.md](../discuss/20261128-bug-review-fixes.md) | 缺陷审查修复：租约、投递事务与恢复、结算竞态、转人工告知、加密事件、Alembic 版本校验 |
| [20261128-project-tempdir.md](../discuss/20261128-project-tempdir.md) | Python 临时目录固定到项目 `qoder/tmp`，避免沙箱回退到根目录；新增启动钩子与回归测试 |
| [20261128-compose-db-seccomp.md](../discuss/20261128-compose-db-seccomp.md) | compose 的 db 服务内置 `seccomp:unconfined`，修复 CentOS 7 下 PostgreSQL 容器无法启动；随包发布 |
| [20261127-csat-card-in-place.md](../discuss/20261127-csat-card-in-place.md) | 卡片点击原地更新：已解决变成评分卡、评分后变静态卡，不再新发满意度卡片；版本 0.2.2 |
| [20261127-feishu-event-diagnostics.md](../discuss/20261127-feishu-event-diagnostics.md) | 飞书事件诊断日志：到达、解析过滤、触发拒绝、入队、生成、投递逐段定位；版本 0.2.1 |
| [20261127-simplify-docker-update.md](../discuss/20261127-simplify-docker-update.md) | 精简部署：`deploy.sh`、compose 内置构建参数、PG bind mount、覆盖式更新 3 步 |
| [20261127-runtime-version-and-logs.md](../discuss/20261127-runtime-version-and-logs.md) | 版本号 0.2.0、`/healthz` 字段与启动/事件链路日志；如何确认代码已更新 |
| [20261127-feishu-long-connection.md](../discuss/20261127-feishu-long-connection.md) | 飞书长连接事件入口：WebSocket 主动外连、无需公网 Request URL、事件还原与限制 |
| [20261127-remove-feishu-chat-whitelist.md](../discuss/20261127-remove-feishu-chat-whitelist.md) | 移除固定群白名单：按机器人所在群工作、任意群首条免 @、动态工单群说明 |
| [20261127-vm-docker-deployment.md](../discuss/20261127-vm-docker-deployment.md) | 虚拟机 Docker Compose 部署包：版本矩阵、包结构、部署/备份步骤与待确认配置 |
| [20261127-feishu-experience-refinements.md](../discuss/20261127-feishu-experience-refinements.md) | 👀 回执、折叠摘要、引用编号、发起人 reply、姓名、指标与 trace |
| [20261127-feishu-lifecycle-experience.md](../discuss/20261127-feishu-lifecycle-experience.md) | 撤回、转人工暂停、图片桥接、领取顺序、回执/失败提示/反馈按钮、指标与 trace |
| [20261127-turn-input-snapshot.md](../discuss/20261127-turn-input-snapshot.md) | Turn 输入消息快照：`turn_messages` 表、API、飞书回复摘要与 reply 目标 |
| [20261127-postgresql-only-runtime.md](../discuss/20261127-postgresql-only-runtime.md) | 运行时统一切换 PostgreSQL：默认连接串、依赖、启动迁移与待验证项 |
| [20261127-concurrency-hardening.md](../discuss/20261127-concurrency-hardening.md) | 幂等冲突、转人工告知、RESOLVED 桥接、CLOSED 提示、CAS 抢占、SENDING 投递、web 行锁、event_time 与非文本消息 |
| [20261126-consistency-hardening.md](../discuss/20261126-consistency-hardening.md) | 失败自动转人工、收集窗口原子封口、飞书事件落库后 ACK、作废回答拦截与上下文继承 |
| [20261126-handoff-csat-reminder-implementation.md](../discuss/20261126-handoff-csat-reminder-implementation.md) | 网页转人工 + 飞书双向桥接 + 两段式超时 + 满意度：迁移、接口、状态机、限制与实测 |
| [20261126-docker-deploy.md](../discuss/20261126-docker-deploy.md) | Docker Compose + PostgreSQL 生产部署：镜像、迁移、反代、飞书配置、备份升级与排障 |
| [20261126-thread-session-window.md](../discuss/20261126-thread-session-window.md) | 工单群线程级 session window：白名单发起人免 @、其他人仅 @、30 秒静默窗口、`/收集` 与 `/结束`、多人标注 |
| [20261126-hybrid-trigger.md](../discuss/20261126-hybrid-trigger.md) | 历史：飞书混合触发（10 分钟追问窗口），触发策略已被上一行取代，保留问题记录 |
| [20261126-code-cleanup.md](../discuss/20261126-code-cleanup.md) | 代码整理：合并轮次关闭逻辑、删除无用字段、引入 ruff 基线，无行为变更 |
| [20261126-feishu-channel-and-delivery.md](../discuss/20261126-feishu-channel-and-delivery.md) | 飞书事件接入、回复投递与重试、会话生命周期、模型 provider（触发判定已被 session window 取代） |
| [20261126-model-trim-to-six.md](../discuss/20261126-model-trim-to-six.md) | 模型精简：10 表 -> 6 表，删除预留表的理由与后续新增触发条件 |
| [20261126-data-model-v2-implementation.md](../discuss/20261126-data-model-v2-implementation.md) | 模型 v2 落库：迁移、服务/worker 改造、实现取舍与测试 |
| [20261126-alembic-and-tests.md](../discuss/20261126-alembic-and-tests.md) | 引入 Alembic、移除启动 create_all、首版测试（当时 16 个用例） |

## 4. 维护约定

- 现行文档放 `docs/`，原地更新到与代码一致；历史变更、实验与调研放 `discuss/`，只追加不改写。
- 每次代码变更在 `discuss/` 新增独立文档（`YYYYMMDD_topic.md`），并在本索引登记一行。
- 行为、接口、启动方式变化必须同步更新 `README.md` 与 `docs/HANDOFF.md`；设计取舍变化更新 `docs/DESIGN.md`。
- 变更记录不改写历史事实；当前状态以 README / DESIGN / HANDOFF 为准。
- 新增迁移时在 `migrations/versions/` 生成 revision，不修改已发布的历史 revision；
  上线前的基线重建是唯一例外（模型 v2 已重建一次，旧库需删除）。
- `alembic.ini` 保持纯 ASCII；提交前执行 `python -m ruff check feature_assistant tests` 与 `python -m pytest`。
