# 2026-12-07 代码 ↔ 文档一致性审查

> 范围：`feature_assistant/`、`ai_service/`、`migrations/`、部署/观测/CI 与现行 `docs/`、README、AGENTS。
> 方法：以当前源码和已落地变更记录为准；不把 `discuss/` 历史提案当作当前能力。
> 原则：可直接确认的过时文档已就地修正；代码缺陷、行为冲突和需产品决策项只报告，未擅自修改。
> 限制：未连接真实 PostgreSQL/Milvus/飞书，未执行 Docker/GitHub Actions；测试数量引用同日变更记录，不冒充本次全量实跑。

## 1. 结论摘要

- **已修正 15 类文档过时/冲突**，集中在 DESIGN 首页、上下文与校验、README 已知限制、指标口径、CI/Prometheus、AGENTS 职责边界。
- **建议优先讨论 5 项**：
  1. 生产是否允许 `AUTH_MODE=dev_header` 与 `MODEL_PROVIDER=placeholder`；
  2. `CLOSED` 后同一工单群无法重新提问，是否符合客服闭环；
  3. 日志仍打印 `chat_id/open_id/union_id`，与 §13.4 的“禁止”冲突；
  4. 通用 `EXISTENCE` 能力是否要开放，以及“有没有分享特征”应走目录还是 RAG；
  5. 旧 `AnswerService` 是否删除，避免后续维护者接错主链路。
- **发布完整性问题 1 项**：最新平铺 zip 未包含 Prometheus 叠加层、抓取配置和 CI/评测新增资产。
- **验收脚本问题 1 项**：`verify.sh` 仍只支持 `dev_header`，与生产模板默认 `jwt` 不匹配。
- **未发现** AI-Service 直连数据库、同 run 重试被周期租约检查漏掉、RAG scope 完全未过滤等问题；详见 §5 排除项。

## 2. 已更新的文档（无需决策）

| 位置 | 原问题 | 本次修正 |
| --- | --- | --- |
| `docs/DESIGN.md` 顶部状态 | 仍写“真实检索、事件加密/签名未实现” | 改为 RAG/模型/加密/诊断已接入，基础飞书联调已跑通；流式与知识治理未完成 |
| `DESIGN.md` §4.4 | 仍要求模型用 `[S#]` 标注、服务端保留标记 | 改为 claims + evidence_ids，renderer 生成引用编号并移除模型标记 |
| `DESIGN.md` §5.6 | “接入真实检索时再建知识源表”易被理解为尚未接 RAG | 明确外部 RAG 已接入，但知识源登记表仍未建 |
| `DESIGN.md` §5.7、§7.4 | 仍描述旧 AssistantReply/“非空且不过短”/自动转工单 | 改为当前 Draft → claims/evidence 校验 → 一次修复 → renderer → DEGRADED；旧 AnswerService 单独标注非主链路 |
| `DESIGN.md` §7.3 | “不采用只保留最近 N 轮”与代码相反 | 改为最近 10 个 Q/A 轮次、最多 20 条 history；无 token 预算/摘要；RAG query 不用 history 改写 |
| `DESIGN.md` §8 | “校验 tenant_key”但代码未校验 | 明确当前未校验，是否加租户白名单待决策 |
| `DESIGN.md` §9 | 固定“281 个用例” | 改为引用同日最新记录 473 passed，并说明用例族不是实时总数 |
| `DESIGN.md` §10 | “未接时序库、AI-Service 无指标、无 CI、新线程可重问”等旧状态 | 更新为双侧 `/metrics`、可选 Prometheus、CI 已添加未实跑；修正 CLOSED 后群聊无法靠新线程重问 |
| `DESIGN.md` §13.1/§13.3 | 把 Prometheus 写成默认已承接长期指标；成功率易被误解为回答合格率 | 改为“可选叠加层”；新增 `runs_succeeded` 包含 DEGRADED/CLARIFY/DECLINE 的口径警告 |
| `DESIGN.md` §14.1 | “L1/L2 可离线、无模型”表述不准确 | 改为“不依赖生成式 LLM”；L1 仍需 KB/BGE-M3/Milvus，L2 可完全离线 |
| `README.md` RAG 状态 | 仍写 Session/PG/飞书 E2E 待验收 | 更新为基础链路已由用户确认跑通，质量评测仍待补 |
| `README.md` API/限制 | `/api/v1/metrics` 未写鉴权；仍称身份恒 dev_header、回答恒占位、卡片未联调 | 补内部 token、`/metrics`；更新身份/模型/卡片现状 |
| `README.md`/`HANDOFF.md` 上下文 | 未说明 RAG query 不用 history；CLOSED 指引错误 | 补检索与历史边界；明确同群新线程仍被拒绝 |
| `AGENTS.md` | 目录表和 DoD 漏 `ai_service/`，ruff 命令漏 AI-Service | 将 `ai_service/` 纳入正式代码、DoD、测试与 ruff 范围，并记录变更原因 |
| `docs/FEATURES.md`、`docs/AI_SERVICE.md` | 少量指标/CI/存在性/需求 workflow 表述不够精确 | 同步 Prometheus/CI 状态、EXISTENCE 未开放、需求 workflow 无独立草稿生成器 |

## 3. 需要你决策的冲突 / 未实现项

### D1. 生产安全校验与实际部署模式不一致（P1，安全）

**代码事实**：

- `feature_assistant/common/settings.py:168-193`：production 强制内部 token、数据库、JWT 模式下的 secret/签发开关；但 **`AUTH_MODE=dev_header` 可以在 production 启动**。
- `ai_service/settings.py:81-113`：`MODEL_PROVIDER=placeholder` 不拒绝；只在显式 `openai_compatible` 时要求 key。
- `deploy.sh:80-86`：同样只在 jwt/openai_compatible 时校验；placeholder 仅打印警告（`:121-125`）。
- `.env.production.example` 默认 jwt；此前实际开发机配置曾是 `AUTH_MODE=dev_header` + placeholder，但不能据此推断 Linux 当前值。

**冲突**：文档多处写“dev_header 仅限本地/公网必须网关”，但代码没有强制“production 不得使用”。这不是文档错误，而是**安全策略尚未 fail-closed**。

**选项**：

- A（推荐）：`APP_ENV=production` 拒绝 `dev_header`/`disabled`，要求 jwt；如确有内网调试需求，新增显式 `ALLOW_INSECURE_DEV_HEADER=true` 并在启动日志高风险告警。
- B：保持现状，但把文档改成“允许但需部署者自行保证网络/网关”，并增加部署确认项。
- 对 placeholder：建议 production 至少在 `AGENT_SEARCH_KNOWLEDGE_ENABLED=true` 时拒绝，避免“服务健康、RAG 正常但所有事实回答降级”的假验收；若需要无模型联调，用 `APP_ENV=test/staging` 或显式开关。

**需确认**：当前飞书联调是否确实依赖 `dev_header`？如果拒绝，需要先确认 Web/验证脚本的身份来源。

### D2. CLOSED 后同一工单群无法再次提问（P1，产品闭环）

**代码事实**：

- `ConversationStatus.CLOSED` 没有出边：`conversation_service.py:95-107`。
- `_ensure_open` 对 CLOSED 抛 `ConversationClosedError`：`:1074-1078`。
- 群会话按 `channel + external_ref(chat_id)` 查找：`:934-942`；事件 `external_ref=chat_id`。
- `/收集` 对 CLOSED 也返回 false：`:789-797`。
- 因此“新线程重新提问”不会创建新会话；消息只会落 CLOSED 提示。

**影响**：工单群点击“已解决”关单后，若用户在同一群再次遇到问题，无法直接唤起 AI；必须新建工单群或人工走其他流程。旧文档曾误导为“新线程即可”。

**选项**：

- A：保持 CLOSED 终态，但允许同一 chat_id 在 CLOSED 后创建**新工单/新会话**（需定义旧工单与新工单关系、唯一未关闭工单、历史是否继承）。
- B：允许 CLOSED → ACTIVE（等价重新打开），清空提醒/handoff，保留历史；需明确是否复用原工单。
- C：维持现状，在关单卡片/提示中明确“请新建工单群或联系值班”，并修正所有操作指引。

### D3. 日志隐私规范与实现冲突（P1，安全/文档）

**代码事实**：

- `docs/DESIGN.md` §13.4（约 `:905-906`）禁止日志出现 open_id / union_id / 群 id。
- `channels/feishu/events.py` 多处 `chat_id=%s`，并在 `:584-590` 打印卡片操作的 `operator`(open_id) 与 `operator_union_id`；未触发日志 `:492-496` 也打印 sender。
- 本次新增的 AI 日志只打 run/turn/conversation id，未打印完整问题或 token；问题正文不记录这一点基本符合。

**结论**：不是“文档没跟上”，而是**实现违反现行规范**。要么改代码做哈希/脱敏，要么修改规范并明确哪些运维 id 允许、保留多久。

**建议**：

- 对 `chat_id/open_id/union_id` 使用稳定短哈希（如 HMAC 前 12 位），保留排障关联能力；
- 或至少默认 INFO 不打印 open_id/union_id，仅在受控 DEBUG 且明确审计时输出；
- 不建议简单删除所有 chat_id，否则工单群问题难以定位。

### D4. EXISTENCE / 需求草拟的产品能力未完成（P2，功能口径）

**代码事实**：

- `ClaimKind.EXISTENCE` 与 catalog 证据校验存在：`contracts/claims.py:162-168`。
- 真实模型 `_ALLOWED_KINDS` 不含 EXISTENCE，prompt 明确“不要判断特征是否存在或不存在”：`runtime/model_builder.py:29-39,210-218`。
- `AGENT_QUERY_FEATURE_ENABLED` 默认 false；目录 HTTP 后端是伪接口；通用“有没有用户分享特征”没有独立规则答案路径。
- `feature_requirement` 虽注册，但没有独立需求草稿生成器，仍复用通用事实回答；`FEATURE_GAP/FEATURE_CHANGE` 被禁止。

**需决定**：

1. “有没有某类特征”是否为首期必须支持？若是，建议走“权威目录精确/语义解析 + coverage 完整 + 固定存在性模板”，不要让 RAG 文档或模型自由推断不存在。
2. 是否开放 EXISTENCE claim；若开放，需要补模型输出测试、目录证据矩阵和 L2/L3 评测。
3. 需求草拟是保留当前“知识问答近似”，还是明确从功能地图降级/暂缓，避免用户预期为需求文档生成。

### D5. 旧 AnswerService 去留（P2，维护成本）

**代码事实**：

- `worker/run_worker.py` 只使用 `HttpAgentServiceClient`。
- 全仓未发现 `build_answer_service` 的生产调用方；`answer_service.py` 仍是旧检索+模型校验路径，`infrastructure/retrieval.py` 只有 placeholder。
- `README`/HANDOFF 已标明非主链路，但旧代码仍可被误用于新接口。

**选项**：

- A（推荐）：确认无外部脚本引用后，删除旧 AnswerService、旧 model_client/retrieval 及对应过时测试，保留共享 schema。
- B：若仍作为本地 fallback/测试夹具，明确标记 deprecated、禁止接入 worker，并补边界测试。

## 4. 建议修复的工程问题（待确认后可实施）

### E1. 发布 zip 缺少 Prometheus 与最新评测/CI 资产（P1，部署完整性）

**证据**：`deploy/build_deploy_zip.py:36-48` 的 `ROOT_FILES` 只有基础 compose、rag、deploy/verify 和 env 模板；没有：

- `docker-compose.prometheus.yml`
- `deploy/prometheus/prometheus.yml`
- `.github/workflows/*`（部署包通常不需要 CI，但评测资产可能需要）
- 新 docs（发布包只生成 `DEPLOY.md`，不带 `docs/`）

**影响**：按 README 在解压目录执行 Prometheus 命令会因文件不存在失败；这不是 Prometheus 功能代码错误，而是**打包清单未跟上**。

**建议**：把 Prometheus 两个文件加入包；若希望部署包可查设计文档，再选择性加入 `docs/AI_SERVICE.md`、`FEATURES.md`、`DESIGN.md`、`HANDOFF.md` 和 README（注意包内链接路径需校验）。CI 工作流可不放进运行包。

### E2. `verify.sh` 不支持 JWT（P1，验收工具）

**证据**：`verify.sh:64-86` 固定发送 `X-User-Id`；生产模板 `AUTH_MODE=jwt` 时会 401。它也不会自动使用 `JWT_ISSUE_ENABLED=true` 签发 token（生产应关闭）。

**建议**：

- 支持 `VERIFY_BEARER_TOKEN` / `VERIFY_TOKEN_FILE`，存在时用 `Authorization: Bearer ...`；
- 仅在 `AUTH_MODE=dev_header` 时发送 X-User-Id；
- 文档明确：JWT 模式使用外部 SSO/测试 token，不要为了验收打开生产签发端点；
- 可增加只读 `VERIFY_SKIP_ASK=1`，只验证 RAG/诊断，不制造新问题。

### E3. 指标命名/标签规范仍有少量不一致（P2，可观测）

**证据**：

- `DESIGN.md` §13.3 要求 run 相关指标可按 channel/outcome 分组；`runs_failed`、`runs_retried` 只有 channel。执行失败时确实可能没有 `AgentOutcome`，所以不能简单补一个伪造的 ReplyType。
- `runs_succeeded` 包含非 ANSWER，见上文口径说明。

**建议**：修订规范，明确“成功结算”和“执行失败”的标签差异；如需失败维度，使用有界 `error_code`/`failure_kind`，并控制错误码基数。新增指标前先确定“技术结算成功率”和“回答合格率”两套口径。

### E4. 部署文档对配置变更的描述不精确（P2）

`deploy/DEPLOY.flat.md` 写“只改配置后 `bash deploy.sh --skip-build` 重建 app/ai-service；仅重启进程不会重新读取 env_file”。实际 `deploy.sh` 的 up 命令会 `--force-recreate app ai-service`，所以描述基本正确；但如果用户手工 `docker compose restart`，确实不会重建容器。建议明确区分：

- `restart`：重启现有容器，不重新创建，env 不变；
- `up -d --force-recreate`：重新创建并读取 env_file；
- 修改镜像代码后需要 build，修改 env 后只需 recreate。

### E5. CI 的 Python 版本与生产不一致（P2）

- `.github/workflows/ci.yml` 使用 Python 3.12；Dockerfile 使用 3.13。
- AGENTS 写 Python 3.12+，因此不算冲突，但 CI 未覆盖生产 3.13。
- 建议 matrix `["3.12", "3.13"]` 或将 CI 固定 3.13；依赖锁也应在对应版本验证。

## 5. 已复核并排除的“疑似问题”

以下问题在自动盘点中被提出，但源码证据不支持，**不进入缺陷清单**：

1. **“`feature_requirement` 未注册”**：`runtime/workflows.py:85-89` 明确注册；真实问题只是没有独立需求草稿生成器（D4）。
2. **“租约不可用仍继续执行”**：`app.py:178-197` 在预检不可用/失效时直接返回 failure；执行中 `cancellation.py:84-95` 在不可用时也返回 cancelled。
3. **“重试导致旧 attempt 周期检查串号”**：每次重试创建新的 `run_id`/run 行；旧 run 过期后 `active=false`。首次预检还核对 run/turn/conversation/attempt。
4. **“Phase 转移未使用”**：Driver 的 `_change_phase` 调用 `assert_transition`；需要进一步证明某条具体非法路径，不能仅以“没广泛调用”定性。
5. **“RAG scope 完全未过滤”**：`_gather_knowledge` 构造 source/domain/resource filters，`HttpRagRetrieval` 与 KB 两侧均有过滤和诊断；若要报告越权，需构造具体绕过用例。
6. **“`query_feature` 没有 catalog 配置校验”**：`settings.py:86-88,107-113` 已校验启用时 URL/token；真正问题是后端为伪接口和 EXISTENCE 未开放。
7. **“Session dispatch marker 未实现”**：`mark_dispatched`、`execution_request_id` 与 worker 重复投递检查存在；进程内 AttemptRegistry 只是第二层防并发。

## 6. 建议的下一步顺序

1. 先决定 D1（生产安全）和 D2（关单后重开），这两项影响部署与用户操作，不适合仅改文档掩盖。
2. 决定 D3 日志脱敏口径；若同意，我可以只改日志字段并补测试，不改业务流程。
3. 修 E1/E2：发布包补齐 Prometheus、verify 支持 JWT；属于低风险工程完整性。
4. 清理 D5 旧 AnswerService 前做一次引用确认；如保留则加 deprecated 边界说明。
5. D4 单独立项：先定义“存在性回答”的产品契约与权威目录 coverage，再决定是否开放 EXISTENCE。

## 7. 本次验证

- 仅修改文档/AGENTS，未改服务代码、数据库迁移、配置或部署脚本。
- 对 `README.md`、`AGENTS.md`、`docs/*.md` 做了内部链接检查；结果通过。
- 未运行全量 pytest（本轮无代码变更）；历史最新实测为 473 passed，需以部署/CI 后续实跑为准。
- 本报告不包含真实 chat_id、open_id、union_id、token、API key 或生产连接串。

## 8. 2026-12-08 处理结果（追加，不改写以上原始发现）

用户已逐项裁决，实施记录见
[20261208-fallback-removal-existence-and-review-fixes.md](../discuss/20261208-fallback-removal-existence-and-review-fixes.md)。

| 项 | 状态 | 处理与剩余验收 |
| --- | --- | --- |
| D1 身份/模型兜底 | 已修复 | 仅保留 JWT，删除 `AUTH_MODE/DEV_USER_ID/dev_header/disabled` 与 X-User-Id 分支；空 secret 启动拒绝。删除 `MODEL_PROVIDER/NullDraftBuilder`，模型三项必需；旧 AnswerService/model_client/retrieval 已删。 |
| D2 CLOSED | 已按“保持现状”处理 | 状态机不变；API/飞书提示统一为新建工单群或联系值班，不再提示新线程重问。自动重开/同群新会话仍未实现，也不在本次范围。 |
| D3 日志 | 已按“允许受控内部运维 ID”处理 | DESIGN/AGENTS 明确允许内部日志记录 `chat_id/open_id/union_id`，禁止 token/密钥/完整问题正文；公开文档、review、评测、错误响应与导出仍不得含真实值。 |
| D4 EXISTENCE | 已实现确定性主路径，真实后端待联调 | 规则识别名称；先查目录并在 RAG/模型前短路；唯一记录/完整空结果 + coverage + 快照走固定模板，多候选澄清，失败/覆盖不足/快照缺失/未启用降级。新增 `CATALOG_COVERAGE` 证据与 `PLATFORM_API` 来源，无数据库迁移。真实目录与线上效果未验证。 |
| D5 旧 AnswerService | 已删除 | 删除前核对生产调用；worker 仅经 AI-Service HTTP 客户端。共享 API schema 保留。 |
| E1 发布包 | 已修复并构建 | zip 含 Prometheus、CI、评测资产，无真实 env；SHA256 见变更记录。未执行 Docker compose config/镜像构建。 |
| E2 verify.sh | 已修复 | 两个脚本支持 `VERIFY_BEARER_TOKEN/VERIFY_TOKEN_FILE`，不再发送 X-User-Id；手册说明生产不为验收开启签发。无 bash，未执行 `bash -n`。 |
| E3 指标 | 已修复口径 | `runs_failed/runs_retried` 保持 channel，不增加高基数 error_code；成功结算口径与 queue_seconds 已写入 DESIGN，并有标签回归。 |
| E4 restart/recreate | 已修复 | 手册明确 restart 不重读 env，force-recreate 读 env 但不编译代码，代码变更需 build。 |
| E5 CI Python | 已修复 | Ruff/Pytest/L2 覆盖 3.12 与 3.13；GitHub Actions 尚未实际运行。 |

**验证边界**：Ruff、相关离线 Driver/claims/配置/部署测试、内存 SQLite 结算和共享内存
SQLite 引导下的 API/worker 回归已执行。正常 Alembic 文件库 pytest 仍受沙箱
`no such table: main.conversations` 阻断；迁移一致性、Alembic 版本检查、Windows 打包/
临时目录清理、真实 PostgreSQL/Milvus/飞书/目录与 Docker/GitHub Actions 仍需在对应环境补验。
因此本段不把“全量测试全绿”或“线上存在性问答通过”作为结论。

### 2026-12-08 R3/R4 后追加

独立 R3/R4 又发现多名称与中英文存在谓词绕过、模板绑定不全、scope 被忽略、非事实 outcome
隐藏 draft/evidence 等问题；实施方已分别物化为 I-8–I-13 并修复。R4 后自查另发现普通澄清与
`CATALOG_NOT_FOUND` 自由 message 可绕过存在结论门禁，已作为 I-14 修复。最终口径、定向测试
与新候选包 SHA256 以变更记录第 9 节和
[I-14 任务记录](../.trae/specs/remove-fallbacks-existence-cleanup/tasks.md) 为准；这些修复仍待 R5
独立复核，不提前改判原始审查结论。

### 2026-12-08 最终验证闭环（追加，不改写以上历史结论）

- R19 独立复审判定 `pass`（CP-R1–R6 全 pass，CP-U1 4/5、CP-U2 4/5）；I-72–I-74 为
  advisory，按收敛约定不阻塞，处置记录见
  [tasks.md](../.trae/specs/remove-fallbacks-existence-cleanup/tasks.md)。
- 本机沙箱外完整 `pytest -q`：**745 passed / 0 failed**（临时 SQLite + 真实 Alembic
  迁移建表，约 64 秒）；迁移一致性、Alembic 版本检查、Windows 打包/临时目录清理用例
  均在套件内通过。
- 提交 `8272106` 推送后 GitHub Actions 实跑：CI run 48004960145 的 Ruff/Pytest/L2 ×
  Python 3.12/3.13 六个 matrix 组合全部 `success`；L1 run 48004960188 在自托管 runner
  `success`。
- 因此 §7/§8 中“正常 Alembic 文件库 pytest 受沙箱阻断”“GitHub Actions 尚未实际运行”
  的 P0 缺口已由上述实跑关闭；真实 PostgreSQL/Milvus/飞书/目录联调、Docker 镜像构建与
  SSO 仍未验证，不并入本结论。
