# dewu-feature-platform-assistant 与 sz260716 对比评审（Qoder）

> 评审人：Qoder
> 日期：2026-12-11
> 范围：`D:\pyproject\dewu-feature-platform-assistant`（下称 **dewu**）与 `D:\net_download\sz260716`（下称 **sz**）当前工作区代码。
> 方法：**dewu 侧实测**（pytest 全量、ruff、解释器行为、评测报告读取）；**sz 侧只读**（未安装依赖、未起服务、未连 PostgreSQL/Redis/模型），仅对语言级行为用本机解释器实测。
> 与上次的关系：2026-12 上旬做过一次同题对比（结论只存在于共享记忆，未落盘）。本次按当前代码重做；上次结论已多处失效，见 §6。

## 0. 结论

| 维度 | dewu | sz | 判定 |
| --- | --- | --- | --- |
| 项目性质 | 生产内部工具（飞书工单群 + 网页） | 教学/演示型电商客服（前后端分离） | **不可直接比总分**，见 §5 |
| 代码规模 | 19,298 行（业务）+ 17,448 行（测试） | 3,854 行（业务）+ 0 行（自动化测试） | dewu ≈ 5×业务 / ∞×测试 |
| 可运行性证据 | 602 passed / ruff 全绿（本次实测） | 未执行；3.12 下 `db.py` 导入即 `TypeError`（实测） | dewu 强 |
| 并发正确性 | 条件 UPDATE + 租约 + 令牌 + 部分唯一索引 | `SELECT … FOR UPDATE` + 应用层判断，缺领取态与 CAS | dewu 强 |
| AI 执行架构 | 确定性流水线（理解→策略→执行→生成→校验→渲染） | LangChain Agent + 中间件 + 校验器 + 纠错重试 | **dewu 有意不采用 Agent 范式**（硬约束，见 §2.3）；sz 的自主多轮在其电商场景合理，在本场景与硬约束冲突 |
| 事实性护栏 | claim×evidence 结构化校验 + 确定性渲染 + DEGRADED | 工具记录取证 + 正则核对 + JEV 语义护栏 | 各有强项，dewu 更可判定、sz 覆盖面更宽 |
| 实时性 | 网页端**轮询** `/turns/{turn_id}`；飞书走长连接/回调 | Outbox + Redis Pub/Sub + **WebSocket** | **sz 强** |
| 认证与安全 | 纯 JWT（强制 `exp`/`sub`）+ 生产 fail-closed | JWT 无 `exp`、两服务算法不一致、默认密钥、令牌用 `!=` 比较 | dewu 强 |
| 可观测与评测 | Prometheus 指标 + 事件 durable ack + L1/L2/L3 CI + 金标套件 | 轨迹/工具调用表 + admin 统计，**无指标导出、无评测** | dewu 强 |
| 工程实践 | Alembic 10 版迁移、3 个 CI workflow、Docker 非 root、健康检查 | 无迁移（`drop_all`+`create_all`）、无 CI、无容器 | dewu 强 |
| 文档与自审 | 11 篇现行文档 + 139 篇变更记录 + 5 篇评审 | 4 篇文档，含 586 行并发审计（C1–C8）与 12 条自述薄弱点 | **sz 的自审文档质量值得学习** |

一句话：**dewu 在「能上线」这条线上全面领先；sz 在「实时推送、语义护栏、自审文档范式」三点上做得比 dewu 好或更值得抄。** Agent 自主编排不算 sz 的优势项——dewu 是按硬约束有意不采用（§2.3）。两者不是同一类项目，评分只用于定位差距，不用于分胜负。

## 0.1 维度评分（0–10）

锚点：**10** = 生产级且有实测证据；**8** = 实现完整，仅有已知缺口或局部未实测；**6** = 主路径可用，但关键环节缺保障；**4** = 有实现但存在结构性缺陷；**2** = 占位或仅开发期可用；**1** = 缺失。

权重口径为**生产上线导向**（并发/安全/测试权重最高）。sz 未执行，凡需运行证据的维度按「静态阅读 + 声明口径」封顶。

| # | 维度 | 权重 | dewu | sz | 评分依据（扣分点） |
| --- | --- | --- | --- | --- | --- |
| 1 | 领域建模与状态机 | 8% | **9** | **5** | dewu：Turn/Run 分离、attempt 不可覆盖、消息三正交维度、证据/事件独立成表、6 条不变式由 DB 约束保证；扣分于复杂度（`conversation_service.py` 1405 行）。sz：会话/轮次/消息/工单齐全且有部分唯一索引；扣分于无执行实体、轮次不存消息归属、消息无投递状态 |
| 2 | 并发与一致性 | 12% | **9** | **3** | dewu：条件 UPDATE + `lease_token` + dispatch marker + 结算四项校验 + 过期回收 + 部分唯一索引（`run_service.py:256-659`）；扣分于「同会话已有 RUNNING」是读后写、靠唯一索引兜底而非 `SKIP LOCKED`，`AttemptRegistry` 为进程内。sz：单实例下会话行锁确实串行化同会话写入、插话判定原子、接单 409 有效；扣分于领取锁错对象、事件无领取态、工单无 CAS、幂等先查后插（自述 C1–C5） |
| 3 | AI 执行可判定性 | 8% | **9** | **5** | dewu：确定性流水线、同一输入同一 Outcome、校验失败即 `DEGRADED` 不落半可信答案、入口租约预检 + 身份四元组。sz：有校验器与纠错重试、工具记录作证据；扣分于正则误判漏判、仅知识工具时绕过校验、JEV 无降级会放大为整次失败 |
| 4 | 硬约束达成度（可追责·可预算·可回归） | 7% | **9** | **3** | dewu：五条硬约束全部落在代码里（[agent-runtime-selection.md](../docs/agent-runtime-selection.md) §1）——存在性只认权威目录+快照+完整 coverage、文本只由确定性 renderer 生成、每条 claim 绑证据、控制流/预算/权限/结束条件不进模型；模型调用有界（理解层语义单次、仅传输层有界重试 `MAX_ATTEMPTS=2`；生成层 `MAX_REPAIRS=1`）、工具白名单只有 catalog/rag、65 条 L3 确定性回放。sz：ReAct 自由循环与这些约束直接冲突——模型自选工具与轮次、存在性可被 RAG 无命中带偏、自由文本无法绑定引用、预算只能硬截断成半成品、随机路径只能统计评测。**注：这是范式与场景不匹配，不是 sz 的实现缺陷**，见 §2.3 |
| 5 | 事实性与护栏 | 10% | **8** | **6** | dewu：claim×evidence 六类结构化校验 + EXISTENCE 绑定目录证据 + 确定性渲染；扣分于生产默认关闭存在断言文本门禁、语义级仅 20% 抽检。sz：规则核对（资源号/数值/状态）+ JEV 语义护栏 + 写操作先查后动 + 状态矩阵，覆盖宽但不可判定、覆盖不完整 |
| 6 | 渠道与实时投递 | 5% | **7** | **7** | dewu：长连接 + 加密回调验签 + 出站租约重试 + 卡片/提醒/满意度/桥接；扣分于网页端仅轮询、无服务端 WebSocket。sz：Outbox + Redis Pub/Sub + WebSocket 同生共死清理干净；扣分于事件无领取态（崩溃重发）、Redis 地址硬编码、推送延迟受 1s 轮询限制 |
| 7 | 认证与安全 | 12% | **6** | **3** | dewu：强制 `exp`/`sub`、生产 fail-closed、常量时间比较、密钥无默认值；扣分于**事件入口仍 fail-open（P0 未整改）**、`union_id` 非凭证却作归属锚点、无角色/ACL。sz：有 JWT + 三角色 + 服务间令牌；扣分于无 `exp`、两服务默认算法不一致、默认密钥、令牌用 `!=` 比较、WS 首帧取 token、无生产 fail-closed |
| 8 | 可观测性 | 7% | **7** | **4** | dewu：Session 与 AI-Service 双侧 Prometheus 指标、durable ack 事件、`run_events` seq、trace/diagnostics API；扣分于无 histogram（P95 非指标口径）、单实例重启清零、无跨 run 聚合。sz：轨迹 + 工具调用表 + admin 统计与详情；扣分于无指标导出、JEV token 不计入、工具记录与请求事务分离可能不一致 |
| 9 | 评测与质量门禁 | 8% | **6** | **1** | dewu：L1/L2/L3 CI、33 条 LABELED 金标、真实 5 条运行、指标已实现；扣分于金标全合成、无 `baseline.json`、门禁未按阈值闭环、L3 非阻塞。sz：无评测集、无指标、无门禁（轨迹表不等于评测） |
| 10 | 测试与 CI | 10% | **9** | **1** | dewu：602 passed、ruff 全绿、3.12/3.13 矩阵、三 workflow；扣分于 L1 依赖自托管 runner、本次未验证。sz：0 条自动化测试、无 CI，pyproject 装了 pytest 但无用例 |
| 11 | 部署与运维 | 8% | **8** | **2** | dewu：非 root 容器、健康检查、仅绑本机、Alembic 迁移、打包 + sha256、env 模板；扣分于单实例单 worker 的设计约束。sz：无容器、无迁移（`drop_all`+`create_all`）、无健康检查，且 3.12 下 `db.py` 导入即失败 |
| 12 | 文档与自审 | 5% | **9** | **8** | dewu：11 篇现行文档 + 139 篇变更记录 + 5 篇评审 + 索引 + DoD 规范；扣分于存在需人工更正的过期文档。sz：architecture.md 12 条薄弱点 + concurrency.md C1–C8 含修复 SQL/验收/观测 SQL，且诚实标注「尚未落地」；扣分于无索引与变更记录规范 |

**加权总分（生产上线口径）**：dewu **8.0** / sz **3.7**。

**本节更正（2026-12-11）**：初版把维度 4 写成「AI 能力覆盖与灵活性」并给 dewu 6 / sz 7，把「不用 LangChain Agent」当成能力缺口扣分——**这是框架错误**。dewu 是按硬约束**有意不采用** Agent 默认范式（见 §2.3 与 `docs/agent-runtime-selection.md` 附录 A），不是遗漏。维度 4 已改为「硬约束达成度」，dewu 9 / sz 3；原「敏感性总分」一并撤销，理由见下。

**维度 4 的适用范围**：只在「特征问答 + 存在性核验 + 工单」场景下成立。sz 的 ReAct 编排在其自身场景（电商多工具、步骤难枚举）是合理选择；把它放到存在性必须可追责的场景里，模型自主选工具不是能力而是风险。若未来出现步骤无法预先枚举的需求，该维度必须重新评估，不能沿用本表。

**不再提供「产品能力」敏感性总分**：初版用它证明「sz 不是功能做不出来」，但把「自主编排」计入加分项会与硬约束直接矛盾。sz 的功能完成度改由 §2.3 与 §3 文字说明，不折算成分数。

**评分限制**：sz 未执行，1/2/8/10/11 项基于静态阅读与其自述口径，若实跑可能再降；dewu 的 9/10 项基于本次实测（602 passed、ruff 全绿），但未连 PostgreSQL、未起服务、未跑 L1。

## 1. 硬事实基线

| 项 | dewu | sz | 证据 |
| --- | --- | --- | --- |
| 版本控制 | git，HEAD `111319d`，工作区 9 个改动/未跟踪文件 | git，70 commits，`main` + `origin/main` | `git log` / `git status` |
| 业务代码 | `feature_assistant` 56 文件 + `ai_service` 47 文件 = 19,298 行 | `customer-service` 1,697 + `ai-service` 2,157 = 3,854 行 | `wc -l` |
| 测试 | `tests/` 67 文件 17,448 行，**602 passed in 37.40s**（Python 3.13.13） | **无 pytest 套件**；`test/` 下是 2 个教学脚本 + 1 个演示脚本，无 `conftest.py` | `pytest -q` / `find` |
| 静态检查 | `ruff check ai_service feature_assistant tests datasets` → All checks passed | 未配置 ruff | 本次实测 |
| 数据库演进 | Alembic，10 个 revision；部分唯一索引同时给 `sqlite_where` 与 `postgresql_where` | 无迁移；`init_db()` 先 `drop_all` 再 `create_all` | `migrations/versions/` / `customer-service/atguigu/infrastructure/db.py:39-46` |
| CI | `ci.yml`（ruff + pytest + L2，3.12/3.13 矩阵）、`eval-l1.yml`（自托管 + Milvus）、`eval-l3.yml`（回放，非阻塞） | 无 `.github` | `.github/workflows/` |
| 部署 | `Dockerfile`（python:3.13-slim，非 root uid 10001）、`docker-compose.yml`（db/app/ai-service，健康检查，仅绑 127.0.0.1）、`deploy.sh`、`dist/*.zip` + sha256 | 无 Dockerfile / compose / 部署脚本 | 仓库根 |
| 文档 | `docs/` 11 篇 4,584 行；`discuss/` 139 篇 23,529 行；`review/` 5 篇 | `docs/` 4 篇 2,041 行 | `wc -l` |
| 解释器兼容 | 声明 3.12+，CI 双版本矩阵实测 | 声明 `requires-python >=3.12`，但 `db.py:26` 的单参 `AsyncGenerator[AsyncSession]` 在 **3.12.10 抛 `TypeError: Too few arguments … actual 1, expected 2`**，3.13.13 才合法（PEP 696 默认值） | 本机 3.12.10 / 3.13.13 实测 |

## 2. 逐维度对比

### 2.1 领域建模与状态机

| | dewu | sz |
| --- | --- | --- |
| 会话 | `Conversation`（channel + external_ref + owner，web 单活跃、群按 `chat_id`） | `Conversation`（`user_id` + `mode`：AI/QUEUED/HUMAN/CLOSED） |
| 轮次 | `Turn`（COLLECTING/RUNNING/QUEUED/终态）+ `TurnMessage` 输入快照 | `ConversationTurn`（COLLECTING/RUNNING/COMPLETED/SUPERSEDED/FAILED），**只存 `snapshot_message_id`，不存消息归属** |
| 执行 | `Run`（attempt_no、lease_token、locked_until、execution_request_id、diagnostics） | 无独立执行实体；attempt 计数在 turn 上 |
| 消息 | `Message`（direction × status × content_type 三正交维度 + 投递重试） | `Message`（role × message_type） |
| 工单 | `Ticket`（PENDING/BOUND 绑定态 + requester union 身份）+ `handoff_outbox` | `Handoff`（WAITING/ACTIVE/RESOLVE） |
| 证据 | `citations` / `answer_claims` / `claim_citations` / `run_events`(seq) | `agent_traces` / `agent_tool_calls` |

判定：dewu 的 Turn/Run 分离、attempt 不可覆盖、消息三正交维度、证据与事件独立成表，是 sz 的模型里完全没有的。sz 用「上一条非 USER 消息 id → 最新 USER 消息 id」切轮次（`chat.py:228-286`）很巧，但代价是「本轮包含哪些消息」无法直接查询、必须二次推导——它自己的 architecture.md §8 也把这列为取舍代价。

### 2.2 并发与一致性

dewu 的领取与结算全部落在 SQL 原子性上：

- 领取：`claim_next` 先查候选，再对 `Run` 做 `status=QUEUED AND available_at<=now` 的条件 UPDATE 写 `lease_token`/`locked_until`，`rowcount != 1` 即放弃（`run_service.py:412-456`）；`Turn` 同样条件 UPDATE（:435-446）；并发撞唯一索引走 `IntegrityError` 回滚（:454-456）。
- 投递幂等：`mark_dispatched` 用 `execution_dispatched_at IS NULL` 的条件 UPDATE 抢占 at-most-once 投递权（:559-580）。
- 结算：`finish_attempt` 在 `FOR UPDATE` 下校验 `status/attempt_no/lease_token/locked_until` 四项，任一不符返回 `STALE`（:603-639），再锁 Turn 行防 settle 与 supersede 交叉（:650-659）。
- 回收：`expire_stale_runs` 逐条条件 UPDATE 抢占，失败即说明已被他人结算（:256-291）。
- 兜底：数据库层有「同会话唯一 COLLECTING / 唯一 RUNNING」「单轮次唯一未完结 run」「`execution_request_id` 唯一」等部分唯一索引（`models.py:111-132, 255-270`）。

sz 的做法与缺口（它自己已审计）：

- 领取：`select(COLLECTING 且到期)` → 锁 **conversation** → 改 turn 状态并 `attempts += 1`（`chat.py:176-214`）。锁错了对象，且 `attempts` 由应用层基于内存值计算；多 worker 会重复推理、重复回复，特定交错下轮次卡在 RUNNING（`concurrency.md` C1）。
- 幂等：`message_id` 先查后插、首次建会话 `FOR UPDATE` 锁空集，并发下 500（C2/C3）。
- 事件发布：`realtime_events` 无领取态，PUBLISH 与标记之间崩溃会重发（C4）。
- 工单迁移：只判 `== ACTIVE`，不要求 `== WAITING`，已关闭工单可被复活；`reply`/`resolve` 不判状态（C5）。
- 优点：会话行锁确实串行化了「同会话写入」，`finish_turn` 的插话判定与写回复在同一把锁内（`chat.py:305-358`），`accept_handoff` 的 409 防抢单是全项目唯一正确依赖「锁后重读」的地方。

判定：dewu 明显更强，且差距是范式级的（条件 UPDATE vs 读实体改实体）。需要说明的是：sz 的并发缺陷在**单实例单 worker** 部署下大部分不触发，它在 `concurrency.md` §〇 把这条口径写得很清楚——这种「先界定部署前提再判严重度」的做法比 dewu 的部分评审更严谨。

### 2.3 AI 执行架构

| | dewu | sz |
| --- | --- | --- |
| 编排 | 固定流水线：理解（LLM）→ 策略（模板选择）→ 执行（工具）→ 生成（claims）→ 校验 → 渲染 | LangChain `create_agent` 自主多轮 + `ModelFallbackMiddleware` + `SkillScopeMiddleware` |
| 决策点 | 模板枚举（EXISTENCE/CONSULTATION/SOP/CLARIFY/DECLINE/HANDOFF/SMALLTALK），由策略层确定性选择（`policy/engine.py:293-299`） | 模型自己调 `load_skill` 切领域，工具集按 `state.skill_code` 裁剪并强制 `parallel_tool_calls=False`（`middleware/scope.py:33-44`） |
| 工具 | catalog / rag / 本地 SOP 三类，范围空则 fail-closed（`execution/engine.py:118-125`），EXISTENCE 只跑 catalog 后短路（:215-217） | 8 个工具分 BUSINESS/KNOWLEDGE/GUIDANCE 三类（`tools/catelog.py:42-54`），异常转 `TOOL_CALL_FAILED` 不中断推理（`tools/executor.py:46-54`） |
| 失败处理 | 校验不过直接 `DEGRADED`，不保存半可信答案（`verification/verifier.py:398-412`） | 校验失败把错误塞回 `SystemMessage` 让模型重写，最多 2 次（`run/execute.py:120-148`） |
| 副作用边界 | 入口做 attempt 防重（409）、租约预检与身份四元组比对（`app.py:189-220`）、事件通道不可用即终止（:247-248） | 轨迹先 commit 再推理（`run/execute.py:52-63`），工具记录用独立 session 写（`tools/executor.py:82-95`，与请求事务分离） |

#### 为什么 dewu 不用 Agent 循环（有意不采用，不是遗漏）

dewu 的运行时与 LangChain Agent 的默认范式（模型决定是否调工具、调哪个、循环几轮）**直接冲突**。选型判据见 [agent-runtime-selection.md](../docs/agent-runtime-selection.md) 附录 A，调研结论见 [20261203-agent-routing-research.md](../discuss/20261203-agent-routing-research.md)（其中已写明「本项目更适合 Manager / Workflow 主控」「不采用静默 fallback」「第一版不需要插件运行时 / MCP / 多渠道 Pipeline」）。

| # | 原因 | 仓库内证据 |
| --- | --- | --- |
| 1 | 步骤本来就能枚举 | 链路固定为「理解 → 策略 → 工具 → 生成 → 校验 → 渲染」，只读工具只有 `catalog` / `rag`（+ 本地 SOP 源）；附录 A 判据「步骤能否预先枚举 = 能 → 确定性管线，不上 ReAct」；`ai_service/app.py:116-127`、`execution/engine.py:59-66` |
| 2 | 存在性结论必须可追责 | 硬约束 §1.1：存在性/否定结论只认权威目录 + 快照版本 + 完整 coverage，RAG 无命中、检索失败、权限拒绝都不等于不存在；自由循环容易把 RAG 无命中当成「不存在」，这是本业务最不能接受的错误 |
| 3 | 用户可见文本必须由确定性 renderer 生成 | 硬约束 §1.2–1.3：模型只产结构化 claims、每条绑证据，文本由 renderer 拼接引用；Agent 直接产自由文本时引用、证据绑定与「无依据陈述」都不可控 |
| 4 | 预算、权限、结束条件必须在代码里 | 硬约束 §1.4：模型不选工具、不产 URL/SQL、不决定业务结论；实现上理解层语义单次调用（仅超时/HTTP 错误/5xx 做有界传输重试，`understanding/service.py:161-190`、`MAX_ATTEMPTS=2`）、生成层 `MAX_REPAIRS=1`（`execution/generation.py:35`）、deadline 逐工具检查（`execution/engine.py:134-148`）、入口租约检查点（`app.py:206-220`） |
| 5 | 可测试、可回归 | 65 条确定性 L3 回放（`datasets/l3/agent_replay_cases.jsonl`）、事件/指标分层归因，存在性违规可断言为 0；Agent 随机路径只能做统计评测，给不出门禁级保证 |
| 6 | 依赖与排障成本 | 当前只用 OpenAI 兼容 HTTP + httpx，链路短、日志可控；LangChain 抽象层厚、API 变动快，出问题难定位是 prompt、工具、回调还是框架 |

**代价（dewu 自认）**：灵活性较低——新增能力要改代码/契约，不能靠 prompt「即插即用」。这是用确定性换可追责、可预算、可回归，符合当前「特征问答 + 存在性核验 + 工单」场景。

**重新评估触发条件**：出现「多手册/多版本选优」「多工具动态规划」「跨小时长任务」这类**步骤无法预先枚举**的需求时，才考虑 LangGraph 或其他图/Agent 框架；届时需重新对照硬约束评估，而不是直接套 LangChain Agent。

判定：**这是场景约束下的正确选型，不是能力差距**。dewu 用确定性换可判定性（同一输入同一 Outcome），代价是新增能力要改策略层与模板；sz 让模型自主编排换取灵活性，在其电商多工具场景下合理，但失败模式不可枚举、知识检索仍是占位实现（§2.4）。另需注意：dewu 的 `AttemptRegistry` 是**进程内**去重，多副本下仍靠 Session 侧 dispatch marker + 租约，这一点两边都该注意。

### 2.4 事实性与护栏

dewu（结构化、可判定）：

- `ClaimVerifier._validate` 逐 claim 校验证据子集、EXISTENCE claim 只能绑目录证据、非 EXISTENCE claim 可选存在断言文本门禁（`verifier.py:350-383`）；`_check_evidence` 校验 scope 非空、可见性非 RESTRICTED、trust 非 UNVERIFIED、`source_version` 非空、来源在批准列表内（:385-396）。
- 文本由确定性 renderer 产出，Session 侧只持久化不再二次渲染（`run_service.py:595-598`）。
- 已知缺口：生产默认关闭存在断言文本门禁（`verifier.py:50-52`），关闭后仅剩结构级校验。

sz（覆盖面宽、可判定性弱）：

- `validate_answer` 递归收集工具参数与返回数据做证据集，再用正则核对资源编号、带单位数值、12 个中文状态词，缺证据即抛错（`validator/answer.py:30-74`）。
- JEV 语义护栏：前置判技能/情绪/转人工（阈值 `handoff>=0.8` 或 `anger>=1.5` 或 `anger>=1.0 且置信度<0.5`，`validator/jev.py:62-70`），后置判 `readonly`/`consistent`（:101-105）。
- 动作校验：白名单 + 必须 `get_order` 成功确认 + 订单状态矩阵（`validator/action.py:22-73`）——这条「写操作先查后动」的设计与 dewu 的 EXISTENCE 绑定思路一致，值得肯定。
- 已知缺口（其自述）：正则误判/漏判；只有知识工具时 `ANSWER` 提前返回、绕过事实与语义校验（`validator/validator.py:61-62`）；JEV 无独立超时与降级，抖动会放大为整次失败；`search_kb` **完全忽略 query**、只返回最早一篇全文、空库时 `None` 取属性崩溃（`app/services/admin.py:133-145`）。

判定：dewu 的护栏可判定、可写进门禁；sz 的护栏更贴近「自然语言回复」的实际风险（越权承诺、语义不一致），但不可判定、无法进 CI 门禁。**sz 的 JEV 后置语义护栏是 dewu 目前没有的能力**（dewu 的语义级无依据率只做人工抽检，见 `docs/EVAL_SYSTEM.md` §7.3）。

### 2.5 渠道与投递

| | dewu | sz |
| --- | --- | --- |
| 入口 | 飞书长连接（WebSocket 客户端，`longconn.py`）+ HTTP 回调（加密事件验签解密，`routers/channels.py:80-91`），两者共用同一套事件处理 | 纯 HTTP REST |
| 出口 | 出站消息表 + 投递租约 + 重试 + 卡片渲染（`channels/feishu/delivery.py`） | `realtime_events` Outbox + Redis Pub/Sub + WebSocket 转发（`routers/realtime.py:44-87`） |
| 实时性 | 网页端**轮询** `GET /api/v1/chat/turns/{turn_id}`（`routers/chat.py:60-66`）；无服务端 WebSocket | 服务端 WebSocket，`asyncio.wait(FIRST_COMPLETED)` 做「Redis 订阅与 WS 连接同生共死」 |
| 人工链路 | 工单群绑定（PENDING/BOUND）、网页转人工桥接、提醒、满意度 | 工单接单/回复/关闭三接口 + 模式徽章推送 |

判定：**sz 的实时推送是 dewu 明确缺失的能力**。dewu 网页端靠轮询，飞书侧靠长连接；`delivery.py` 的租约+重试比 sz 的「PUBLISH 后标记」更可靠，但用户可见延迟取决于轮询间隔。sz 的 WebSocket 清理逻辑（取消 pending task + `gather(return_exceptions=True)`）写得干净。

### 2.6 认证与安全

| | dewu | sz |
| --- | --- | --- |
| 身份 | 仅 Bearer JWT（HS256），解码强制 `exp`+`sub`（`services/auth.py:45-50`），`jwt_issue_enabled` 默认 false | JWT 但**无 `exp`**，签发/解码都不设有效期（`customer-service/.../services/auth.py:46, 51-69`） |
| 密钥 | 默认空串；生产 fail-closed 校验 INTERNAL_SERVICE_TOKEN / JWT_SECRET / 禁止签发 / DATABASE_URL（`settings.py:160-183`） | 默认值即「demo-secret」「customer-internal-token」，`.env` 缺失也能起（`common/settings.py:19-20, 32`） |
| 服务间 | `hmac.compare_digest` 常量时间比较（`ai_service/app.py:157-159`）；`/metrics` 需内部令牌（:169-174） | `token != settings.internal_service_token` 普通比较（`ai-service/.../dependencies.py:26`） |
| 算法一致性 | 单服务单算法 | customer-service 默认 HS512、ai-service 默认 HS256，必须靠 `.env` 对齐否则鉴权直接失败（其自述薄弱点 3） |
| 事件入口 | **仍 fail-open**：明文事件不验签、token 为空即跳过（`routers/channels.py:98-102`），生产校验不要求该 token | 无外部事件入口 |
| 硬编码 | 无（Redis/模型地址均走配置） | Redis 地址与库号写死在代码（`infrastructure/redis_client.py:5`） |

判定：dewu 明显更强，但 **dewu 的事件入口 fail-open 仍是未整改的 P0**（`discuss/20261205-qoder-review-remediation.md` §5 列为待决策）。这一条与 sz 无关，却直接决定 dewu 的「谁能冒充发起人」。

### 2.7 可观测与评测

dewu：

- 指标：`feature_assistant/common/metrics.py` 与 `ai_service/observability/metrics.py` 均可渲染 Prometheus 文本；**目前只有 count/sum/avg/max/min，没有 histogram**（`docs/EVAL_SYSTEM.md` §7.4 仍把 `observe_hist` 列为待实现），所以 P95 是评测脚本按时间戳算的，不是指标口径。
- 事件：AI-Service 通过 NDJSON 上报并等待 durable ack，通道不可用即终止执行（`ai_service/app.py:247-248`）；Session 侧 `run_events` 带 `(run_id, client_seq)` 与 `(turn_id, seq)` 唯一约束。
- 评测：`docs/EVAL_SYSTEM.md` + 内部评测端点（`routers/internal_eval.py`）+ 金标套件 + L1/L2/L3 CI。**本次实测证据**：`datasets/gold/gold_qa.jsonl` 33 条全部 `LABELED`，但 `origin` **全部为 synthetic**；`datasets/expected/last_eval_suite.json`（2026-12-11T19:50）实跑 5 条，Recall@5=1.0（`metric_notes.recall_at_5_basis=cited_evidence`）、引用合法率 1.0、引用正确率 0.98、结构性无依据率 0.0、P50 33.5s；`datasets/gold/baseline.json` **不存在**，所以「≥ 基线−5%」类门禁当前无法判定；L1 `check_retrieval.py` 的退出码是「有失败或错误即 1」（:242），不是阈值门禁；L3 为回放且不进 push 阻塞。
- 三态判定（沿用上次口径）：**仍为「已有部分基础」，但已明显推进**——有真实运行、有指标实现、有 CI 分层；缺基线、金标全合成、门禁未按阈值闭环、语义级只抽检。run event 落库与导出脚本不计为闭环。

sz：

- 有 `agent_traces`（状态/模型/prompt 版本/token/耗时）与 `agent_tool_calls`（参数/结果/成功/耗时），并直接作为校验器证据来源；admin 侧有统计与轨迹详情接口。
- **无指标导出、无评测集、无门禁**。token 口径不完整：JEV 的 token 被接收但未写入 `agent_traces`（其自述）。

判定：dewu 强。sz 的「工具调用记录同时服务监控与校验」这一复用思路与 dewu 的 claims/citations 异曲同工。

### 2.8 工程实践

- 测试：dewu 602 条全绿且进 CI；sz 无自动化测试，`pyproject.toml` 装了 pytest 但没有用例。
- 迁移：dewu Alembic + 部分唯一索引双方言；sz `drop_all`+`create_all`，其自述也标注「仅开发期」。
- 部署：dewu 容器化、非 root、健康检查、仅绑本机；sz 无部署产物。
- 文档：dewu 现行文档 + 变更记录 + 评审三层齐全，`docs/CODE_GUIDE.md` 做索引；sz 的 `architecture.md`（534 行，含 12 条薄弱点）与 `concurrency.md`（586 行，C1–C8 含修复 SQL、验收标准、落地顺序、观测 SQL）**质量很高**，且明确写了「修复方案尚未落地」——这种「审计与实施分离、不假装已修」的写法值得 dewu 的评审文档照抄。

## 3. sz 值得 dewu 借鉴的四点

1. **服务端 WebSocket 推送**（`routers/realtime.py:44-87`）：dewu 网页端目前只能轮询 `/turns/{turn_id}`。Outbox 表已经在，缺的是订阅端与连接生命周期管理。
2. **JEV 式后置语义护栏**（`validator/jev.py:73-105`）：dewu 的无依据陈述率在语义级只做 20% 人工抽检（`EVAL_SYSTEM.md` §7.3），「越权承诺」「与证据语义不一致」这两类风险目前无自动判定。
3. **并发审计文档范式**（`concurrency.md`）：先界定部署前提（实例数、worker 数、隔离级别、连接池）再判严重度，并给「当前部署必验 / 扩容前必验」两档验收标准与观测 SQL。
4. **技能门控 + 串行工具调用**（`middleware/scope.py:33-44`）——**当前不适用**。dewu 只有 `catalog`/`rag` 两个只读工具、步骤可枚举，且硬约束 §1.4 明确「模型不选工具」，因此没有可裁剪的工具集。只有当未来工具数量增长**且**步骤仍可枚举、且仍不允许模型自选工具时，才参考其「按领域裁剪 + 禁并行」的实现方式；一旦允许模型自选工具，就与硬约束冲突，须按 §2.3 的触发条件重新评估。

## 4. dewu 值得 sz 借鉴的六点

1. 领取/结算全部改为条件 UPDATE + 租约令牌，废弃「读实体改实体」（对应 sz 的 C1/C5）。
2. 事件表引入领取态与租约，而不是「事后标记」（对应 C4）。
3. JWT 强制 `exp`、密钥无默认值、生产 fail-closed 启动校验、令牌比较用常量时间。
4. schema 只由迁移管理，删除 `drop_all`/`create_all` 初始化路径。
5. 补自动化测试与 CI（sz 目前 0 条用例）。
6. 修 `db.py:26` 的单参 `AsyncGenerator`（3.12 导入即失败，与 `requires-python >=3.12` 冲突），并把 Redis 地址移出代码。

## 5. 口径分叉与不可比说明

- **不是同一类项目**：dewu 是面向内部员工的生产工具（飞书工单群、特征目录、权威目录、评测门禁）；sz 是电商客服教学/演示项目（前后端分离、卡片消息、页面动作）。用同一张总分表会掩盖差异，故 §0 只给逐维判定。
- **规模差 5 倍以上**，且 dewu 的测试代码量（17,448 行）接近业务代码量（19,298 行），sz 无测试。
- **sz 未执行**：未 `uv sync`、未起 PostgreSQL/Redis、未配置模型密钥，因此「能否跑通」只有静态判断与语言级实测，不构成可运行性结论。
- **dewu 的实测范围**：pytest 全量与 ruff 在本机 `.venv`（Python 3.13.13）通过；未在 3.12 上实跑（CI 矩阵声明覆盖）；未连 PostgreSQL、未起服务、未发飞书消息。
- sz 的 `agent_traces`/`handoffs` 等表结构与 dewu 无对应关系，不做迁移价值判断。

## 6. 对 2026-12-05 Qoder 评审的更正

上次评审（`review/20261205-qoder-union-identity-and-disambiguation-review.md`）的部分结论已被后续整改推翻，本次按当前代码更正：

| 上次结论 | 当前事实 | 依据 |
| --- | --- | --- |
| 认证默认 `dev_header`、可伪造 `X-User-Id` | **已废止**：仅 Bearer JWT，强制 `exp`/`sub`，生产禁止签发 | `services/auth.py:45-50`、`settings.py:39-43, 176-179` |
| `ai_service/runtime/driver.py` 状态不确定、导出候选字段错配 | **模块已整体删除**，AI-Service 重写为 contracts/execution/policy/verification/render | `ai_service/` 目录现状、`docs/EVAL_SYSTEM.md` §5.2 更正注记 |
| 评测闭环「部分基础」（无真实导出、无指标） | 方向不变但**已推进**：内部评测端点、33 条 LABELED 金标、真实 5 条运行、L1/L2/L3 CI | `routers/internal_eval.py`、`datasets/expected/last_eval_suite.json` |
| 核心代码 untracked | 已入库（git 仓库，HEAD `111319d`） | `git log` |
| **事件入口 fail-open（P0）** | **仍成立、未整改**，已登记为待决策 | `routers/channels.py:98-102` 与上次一致；`discuss/20261205-qoder-review-remediation.md` §5 |

## 7. 未验证项

1. sz 在 Python 3.12 下 `db.py` 导入失败：由单参 `AsyncGenerator` 表达式在 3.12.10 实测抛错推得，**未实际导入 `atguigu.infrastructure.db`**（缺依赖）。
2. sz 的并发缺陷（C1–C5）均为静态阅读结论，未做并发压测；其自述已说明单实例下多数不触发。
3. dewu 的 L1 检索评测依赖 Milvus 与自托管 runner，本次未运行；`last_eval_suite.json` 的 5 条样本量不足以支撑质量结论。
4. dewu CI 的 3.12 矩阵与 L2 目录评测本次未在本地复现。
5. 两项目的真实模型效果（准确率、幻觉率）均未评估；dewu 仅有 5 条合成样本的指标。
