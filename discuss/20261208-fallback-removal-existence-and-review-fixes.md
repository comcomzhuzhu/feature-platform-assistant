# 2026-12-08：移除身份/模型兜底、权威目录存在性问答与审查整改

> 范围：按用户 2026-12-07 对 `review/20261207-code-docs-consistency-review.md` 的逐项裁决，
> 删除 `dev_header/disabled` 与 placeholder 生成/旧 AnswerService，保持 CLOSED 终态并改提示，
> 明确内部运维 ID 日志边界，实现权威目录驱动的固定存在性回答，闭环 E1–E5。
> 本文是变更记录；当前态以 `README.md`、`docs/DESIGN.md`、`docs/AI_SERVICE.md`、
> `docs/FEATURES.md` 与 `docs/HANDOFF.md` 为准。历史 `discuss/` 不改写。

## 1. 身份：只保留 Bearer JWT

- `Settings` 删除 `auth_mode`、`dev_user_id`；`get_current_user` 只读取
  `Authorization: Bearer <JWT>`，删除 `resolve_current_user` 与 `X-User-Id` 分支。
- `JWT_SECRET` 在所有环境必填；空值在 `lifespan` 的数据库初始化前直接拒绝启动。
  production 继续拒绝空/`CHANGE_ME` secret，并强制 `JWT_ISSUE_ENABLED=false`。
- 非生产可保留 `JWT_ISSUE_ENABLED=true` 用于测试签发；production 不为验收开放签发。
- `.env.example`、`.env.production.example`、`deploy/.env.full.example`、
  `recover-env.sh`、部署/验收文档同步删除旧键。飞书回调 HMAC、内部 Agent token
  与 Prometheus token 不是 Web 用户 JWT，未混用。
- 测试新增 `tests/auth_helpers.py`，按用户签发测试 JWT；仅传 `X-User-Id`、缺失、
  畸形/过期 token 均有 401 回归，有效 JWT 与跨用户 404 语义保留。

**破坏性部署变化**：现有调用方若仍发 `X-User-Id`，升级后会收到 401。
升级前必须由 SSO/受控签发方提供 JWT，并通过 `VERIFY_BEARER_TOKEN` 或
`VERIFY_TOKEN_FILE` 执行验收。

## 2. 删除 placeholder 生成与旧 AnswerService

### 2.1 删除的生产实现

- `feature_assistant/services/answer_service.py`
- `feature_assistant/infrastructure/model_client.py`
- `feature_assistant/infrastructure/retrieval.py`
- `ai_service/runtime/driver.py` 中的 `NullDraftBuilder`
- `tests/test_model_provider.py`（旧 provider 装配专属测试）

共享 `AssistantReply`/`Citation` API schema 未删除；当前 Agent 契约仍是
`AnswerDraft → claims/evidence → renderer`。

### 2.2 唯一模型链路

- `AIServiceSettings` 删除 `model_provider`；`MODEL_API_KEY`、`MODEL_BASE_URL`、
  `MODEL_NAME` 全部必需，空值或 `CHANGE_ME` 占位直接校验失败。
- `build_draft_builder` 始终构建 `OpenAICompatibleStructuredDraftBuilder`；
  `AgentDriver` 的默认构造在未注入 builder 时也只构建真实实现，不再返回空草稿。
- Session 删除已无用途的 `model_timeout_seconds` 与 `MODEL_TIMEOUT_SECONDS`。
  执行租约改为 `max(RUN_LEASE_SECONDS, AGENT_RUN_BUDGET_SECONDS + 30)`，
  与 AI-Service 整体预算一致。
- `/healthz` 不再报告 `model_provider/retrieval_provider`，改为
  `agent_execution=ai_service`；run.provider 默认记录 `openai_compatible`。
- worker 测试 fake 支持固定 `AgentOutcome`、outcome factory、结构化
  `ExecutionFailure` 与异常；失败重试测试使用明确的 failure，不再把失败结果误当回答。
  原有领取、重试、租约、取消、幂等与投递断言未删除。

## 3. CLOSED 提示与日志边界

- CLOSED 状态机不变，不自动重开、不新建会话。API 异常、会话 resolve 与飞书落库提示
  统一为：**“当前会话已关闭归档，无法继续应答；请新建工单群或联系值班同学。”**
- 删除“请在新线程中重新提问”的现行操作指引；增加异常与渠道文案断言。
- `docs/DESIGN.md` §13.4 明确：受控内部服务日志允许 `chat_id/open_id/union_id`
  用于工单定位、投递对账与排障；禁止 token、密钥、完整 prompt/问题正文、
  模型原始响应和完整未引用 snippet。公开文档、review、评测样本、错误响应与公开导出
  不得包含真实用户/群 ID，公开导出继续脱敏。未批量删除既有运维日志。

## 4. 权威目录驱动的固定存在性回答

### 4.1 意图与调用顺序

- `Aspect` 新增 `EXISTENCE`；规则识别“有没有 / 是否存在 / 是否有 / 存在吗 /
  有这个特征吗 / 有这个字段吗”。
- 优先提取 `feature_ref`；中文名称只做保守清理。没有明确待查名称时直接 CLARIFY，
  不调用目录、RAG 或模型；省略指代不做猜测。
- 存在性问题只先调用 `query_feature`，随后在 RAG 与模型之前短路。
  未注册/未启用目录、调用异常、超时、HTTP 错误、`coverage.complete=false`、
  missing partitions、缺少 `snapshot_version` 均 DEGRADED。
- 多条解析记录返回 CLARIFY，要求补充完整名称/业务域，不任意选择；这些目录候选没有
  RAG `feature_key/resource_id`，因此不签发选择 token，也不进入旧候选卡选择流程。

### 4.2 固定模板与证据

- 唯一记录 + 完整 coverage + 快照：固定“存在”模板，绑定一条 `CATALOG_RECORD`。
  模板包含查询对象、目录快照、状态及下一步。
- 完整空结果 + 无 missing partitions + 快照：固定“不存在”模板，绑定一条新增的
  `CATALOG_COVERAGE` 证据。该证据表示“某查询在某快照的完整覆盖结果为 0”，
  **不是伪造的特征记录**。
- `build_existence_template` 是唯一文案生成入口；参数含模板版本、查询名、快照、
  否定标记、状态和展示名。`AgentOutcome.diagnostics` 保存
  `existence_template` 与 coverage 摘要。
- 共享 `verify_outcome` 在 AI-Service 与 Session 两侧重新校验：
  - 只能绑定一条目录记录或覆盖证据，不能混入 RAG；
  - coverage 必须 `complete=true` 且无缺失分区，快照必须存在并与模板一致；
  - 覆盖证据的 `source_version` 必须等于快照；肯定记录可保留自身业务版本；
  - claim 文本必须与模板逐字一致；覆盖证据只能用于否定 EXISTENCE，
    不能支撑 DEFINITION/UNIT 等其他 claim。
- 存在性 outcome 禁止模型修复；任何校验失败只降级，不把目录证据交给模型改写。
  模型 `_ALLOWED_KINDS` 与 prompt 仍禁止 EXISTENCE。

### 4.3 公开契约与数据影响

- `EvidenceKind` 新增 `CATALOG_COVERAGE`，`Aspect` 新增 `EXISTENCE`；
  `CONTRACT_VERSION` 更新为 `2026-12-08`。AI-Service 与 Session 必须同版本发布。
- `KnowledgeSourceType` 新增 `PLATFORM_API`。`citations.source_type` 是既有
  `String(20)` 列，`evidence_kind` 是既有 `String(30)` 列，因此**不需要数据库迁移**；
  未新增表/列/索引，也未修改历史 revision。
- 目录 `ToolResult.diagnostics` 增加有界 `resolved` 摘要（ID、名称、状态、版本）；
  coverage 的 `queried_scope` 增加 `snapshot_version/as_of`，供审计与校验。
  完整目录元数据仍只进入证据摘要，不把完整问题写入诊断。

### 4.4 限制

真实目录服务 URL、字段、鉴权、coverage 语义与快照稳定性尚未在本环境联调。
上述通过结论仅覆盖离线 HTTP 契约、Fake Catalog、Driver、claims 和内存 SQLite 结算；
**不能宣称线上“有没有”已经验收**。中文多名称、省略指代和跨轮改写仍有限。

## 5. E1–E5 审查整改

| 项 | 处理 |
| --- | --- |
| E1 发布包 | `ROOT_FILES` 增加 Prometheus compose、CI/L1 workflow、开发依赖与项目配置；复制 Prometheus 抓取配置、完整评测数据目录和导入/构建脚本；排除真实 env；构建 zip 与 SHA256。 |
| E2 verify.sh | 根目录与 `deploy/verify.sh` 均支持 `VERIFY_BEARER_TOKEN` / `VERIFY_TOKEN_FILE`，用户请求只发 Bearer JWT，不再发 `X-User-Id`；缺失时给出 SSO/非生产签发说明。内部诊断继续使用 `INTERNAL_SERVICE_TOKEN`。 |
| E3 指标 | 保持 `runs_failed/runs_retried` 仅 `channel`，不增加自由文本错误码高基数标签；修订 DESIGN 总则，明确成功结算含 CLARIFY/DEGRADED/DECLINE，`queue_seconds` 在成功领取时记录且不含 AI 执行时长。 |
| E4 部署说明 | 平铺手册明确 `docker compose restart` 不重建、不重读 env_file；`up -d --force-recreate` 重建并读 env 但不编译代码；源码/依赖变化必须 build。 |
| E5 CI | Ruff/Pytest/L2 均改为 Python 3.12 + 3.13 matrix，缓存依赖包含运行时与开发依赖。 |

已实际生成并检查：

- `dist/feature-assistant-deploy-20261208.zip`
- 217 个复制文件，约 504 KiB；zip 条目以最终清单为准；
- 最新 SHA256（Review R2 整改后重建）：`e81b7665b54e204cbea26d29fe3cf6e1c7344008846bf3cddfee3bbfbe9bbf48`；
- 必需的 Prometheus/CI/评测条目存在，zip 内无真实 `.env`/`.env.production`/`.env.product*`；
- 本机无 Docker，未执行 compose config、镜像构建或真实部署；无 bash，未执行 `bash -n`。

## 6. 实测状态（2026-12-08）

### 6.1 已通过

- `python -m ruff check feature_assistant ai_service tests`：All checks passed。
- Review R1 整改后的意图/claims/目录 Driver/内存落库/配置部署联合定向集：`75 passed`。
- 存在性意图/claims/目录 Driver/评测等早期定向集：`67 passed`。
- 生产配置与部署资产：`17 passed`。
- 内存 SQLite 的 Agent 结算：`5 passed`，含肯定/否定目录引用、claim-citation 链接。
- 认证启动与 Bearer-only 依赖：`2 passed`；CLOSED 纯单元提示：`1 passed`。
- 使用“共享内存 SQLite + 常驻锚连接 + NullPool、以 ORM 元数据建表替代 Alembic”的
  临时测试引导，原始认证/生命周期/API 引用测试：`12 passed`。
- 同一引导下的 worker/重试/一致性/飞书/归属/指标/候选选择等：`65 passed`。
- 全量测试在同一引导下执行：`468 passed / 25 failed`。其中 `test_agent_tools.py`
  隔离复跑 `26 passed`，说明整轮 18 个 deadline 失败来自模块级固定时间在长时间套件后过期；
  其余为下述迁移/Windows 清理限制。该全量数字**不是正常 Alembic 测试环境下的全绿结论**。
- README、AGENTS、docs 与 DEPLOY.flat 的内部链接检查：无缺失目标。
- 5 个 workflow/compose/Prometheus YAML 经 PyYAML 解析通过。

### 6.2 未通过或未验证，不得写成已闭环

1. 正常 `pytest`（包括经批准的重跑）仍在 Alembic 初始迁移创建
   `ix_conversations_channel` 时报 `sqlite3.OperationalError: no such table: main.conversations`，
   测试在 setup 阶段终止。因此**迁移一致性、Alembic 版本检查与真实文件 SQLite 全量套件
   仍需在正常沙箱外环境补跑**；临时内存引导明确绕过了 Alembic，不覆盖这些断言。
2. Windows/沙箱中两个打包 staging 清理测试失败（`WinError 145`，目录非空），
   `test_tempdir_config.py::test_test_database_tempdir_removed_on_exit` 也失败；
   未删除或放宽这些断言，需在正常 Windows/CI 环境复核。
3. 未连接真实 PostgreSQL、Milvus、飞书或权威目录；未执行 Docker 构建、GitHub Actions、
   真实 JWT SSO 验收或部署。
4. 未提交 Git。

## 7. Review R1 整改追加

独立审查 R1 判定 fail，指出四项可执行问题，均已修复：

1. **问法覆盖**：增加“平台有 X 吗 / 请问有 X 吗 / 是否都存在 / 是否都有”等保守模式；
   多个明确英文特征名或“几个/哪些/这些”等多名称指代先澄清，不调用目录、RAG 或模型。
2. **证据权威与否定语义**：目录记录/覆盖快照必须 `authoritative + PLATFORM_API`；
   非 EXISTENCE claim 禁止断言式“特征/字段不存在”，并覆盖英文名称前置/后置否定、
   动词在前和夹用“判断”等绕过；条件式“不存在时默认值”及方法说明保留正例。
   Session 对伪造 outcome 走既有失败结算，不保存 answer/citation/claim。
3. **发布包一致性**：最终包在代码与测试冻结后重建，165 个 assistant 源码/测试和 ROOT_FILES
   与工作区逐字节比对：0 missing / 0 mismatch；README 更新为 20261208 包与最终 SHA256。
4. **文档残留**：更新 AI_SERVICE claims 矩阵、FEATURES 待办、DESIGN 架构/模型行与
   HANDOFF 已删除测试索引；带日期的历史段落保留并加取代说明。新增关键旧句静态断言。

最终验证：Ruff 通过，上述联合定向集 `75 passed`，配置文档测试包含在其中；
内存 SQLite 伪造否定与目录引用落库回归通过。Review R2 将由新的独立上下文执行。

## 8. 回滚与发布注意

- 回滚代码即可恢复旧行为，但旧版本不能识别 `CATALOG_COVERAGE/Aspect.EXISTENCE`；
  若新旧 AI-Service/Session 混部，存在契约不兼容窗口。应同镜像、同批次更新两侧。
- 无数据库迁移可回滚；新增 source_type/evidence_kind 是字符串值。旧代码读取新产生的
  coverage citation 时可能只展示为未知 evidence kind，是否需要兼容旧前端需在发布前确认。
- 升级前为所有 Web 调用方准备 JWT；为存在性问答准备真实目录、完整 coverage 与快照。
- 升级后应在正常环境补跑完整 `pytest`，再执行 `verify.sh`，最后用真实目录样本验收
  “唯一命中、完整空结果、多候选、覆盖不足、超时/未启用”五类行为。

## 9. Review R3/R4 整改与最终实现口径（追加）

本节记录后续审查后的最终口径；第 4.1 节关于“中文名称只做保守清理”的中间实现描述
**已被本节取代**。R1/R2 历史实测数字与包 SHA 保留在原段落，不代表最终候选包。

### 9.1 存在性意图与 scope

- 首轮只接受唯一、完整的字段样式 `feature_ref`（如 `user_gender`、`feat.click_1d`）。
  中文名、代词/泛称、多个名称、省略指代一律 CLARIFY，不把自然语言片段当作目录查询名；
  目前没有实现中文名到唯一 ID 的独立解析或多轮改写。
- 已覆盖“是否已经存在 / 存不存在 / Does ... exist?”以及引号中文名、中英混合多名称；
  多名称在目录、RAG、模型调用前澄清。
- request scope 含唯一 `resource_id` 时透传；多个 resource 或任何 `feature_domains`
  无法由当前 resolve 契约表达时返回 `CATALOG_SCOPE_UNSUPPORTED`，不调用目录；
  空 scope 才按全局目录服务处理，`as_of` 同步透传。
- 肯定模板的 `query_name/status/display_name` 与 intent、coverage refs、resolved 行、
  source_id、名称/别名逐项绑定；否定必须 `resolved=[]`、`not_found=true` 且使用
  `catalog-coverage:<query_name>` 证据。EXISTENCE 意图或 claim 禁止降级为 DEFINITION、
  追加 claim/evidence 或混入 RAG。

### 9.2 所有 outcome 的可见文本门禁

- `verify_outcome` 不再对 CLARIFY/DEGRADED/DECLINE/HANDOFF 提前返回：这些类型禁止携带
  draft/evidence；存在性澄清只能使用服务端三种固定问题，存在性 DEGRADED 不得复用
  `CATALOG_NOT_FOUND`。
- 普通澄清同样不得陈述未核实的存在结论；`diagnostics.clarification_question` 为异常
  JSON 类型时返回 `CLARIFY_WITHOUT_QUESTION`，不发生未捕获 `TypeError`。
- 自查追加 I-14：普通 DEGRADED 的 `CATALOG_NOT_FOUND.message` 也曾可自由生成
  “某字段不存在”。现将提醒渲染器移入共享 claims：`message` 必须与 `similar` 摘要重建的
  固定文本逐字一致，renderer 不再读取自由 message；相似候选最多 5 条、字段必须为字符串、
  无控制字符/URL/引用标记且不得夹带存在谓词。合法空候选和相似候选列表仍保留。
- Session 与 AI-Service 共用上述校验；伪造 outcome 走既有 `VALIDATION_FINISHED` +
  run `FAILED` 结算，不保存 answer、AnswerClaim 或 Citation。

### 9.3 最终定向实测

- 默认 `pytest`：`547 errors`，均为 setup 阶段 SQLite DDL
  `sqlite3.OperationalError: no such table: main.conversations`
  （创建 `ix_conversations_channel` / 部分唯一索引），不是断言失败；正常 Alembic 全量仍未通过。
- 不加载 `tests/conftest.py` 的七文件联合：
  `test_feature_intent_ref.py`、`test_agent_claims.py`、`test_sop_render.py`、
  `test_agent_catalog_orchestration.py`、`test_catalog_eval.py`、`test_agent_driver.py`、
  `test_rag_finish_sqlite.py`：**134 passed**。
- 目录客户端、查询适配、契约、边界、execute、生产配置六文件：**72 passed**。
- 使用共享内存 SQLite + 常驻锚连接 + NullPool、ORM `create_all` 替代 Alembic，并在导入应用前
  设置与 `conftest.py` 相同测试环境的补充引导：Session finish、worker、聊天、supersede、
  指标和候选选择 **41 passed**。该结果明确不覆盖 Alembic 迁移与版本一致性。
- `python -m ruff check feature_assistant ai_service tests`：All checks passed。
- 真实 PostgreSQL/Milvus/飞书/权威目录、Docker、GitHub Actions、SSO 与正常环境完整 pytest
  仍未由本会话验证。

### 9.4 最终候选部署包

- I-11–I-14 后重新生成 `dist/feature-assistant-deploy-20261208.zip`：217 个文件，约 506 KiB。
- SHA256：`ad50f00c02e26a6cc5a1f170c175b0dd967b8538b0c75f57f0aebaeee6338943`。
- 按打包规则独立重建预期清单并逐项读取 zip：expected=217、actual=217，
  missing=0、extra=0、mismatch=0；`testzip()` 无 CRC 错误，真实 env=0，
  `.sha256` 旁路文件匹配。R2 旧值只保留为第 5 节历史记录。

## 10. Review R5 结果与 I-15–I-17 追加

R5 判定 `fail`，确认 CP-R1/R2/R3/R5/R6 与 zip 一致性通过，但 CP-R4 仍不通过。
R5 推翻了此前对 I-11/I-12/I-14 的“已覆盖”完成判断：

1. **I-15**：`user_gender，“用户年龄”是否存在？`、
   `Does user_gender and 用户年龄 exist?` 仍只识别第一个引用。
   已将存在性名称判断改为“唯一字段引用 + 白名单残留问句”：移除唯一引用后，只允许
   礼貌前缀、平台/目录范围、指代词、时间和存在问法；任何未知第二名称或额外结构均澄清。
   既有合法单引用问法保留，新样本在 Driver 层断言目录/RAG/模型零调用。
2. **I-16**：`已找到/无此特征/has been found` 等谓词及 `未[S1]找到` 可绕过。
   已先移除引用标记和 URL，再对实际可见文本执行谓词检查，并补充常见中英文变形；
   Session 参数化回归确认不保存 answer/claim/citation。
3. **I-17**：`resolved.aliases=123` 会使校验抛 `TypeError`。
   已对 resolved 的 feature_id/feature_name/display_name/status/aliases 与
   coverage.missing_partitions 增加类型、长度和列表边界，统一抛
   `ClaimVerificationError`，由 Session 既有校验失败流程处理。

R5 后的实施方实测：

- 十四文件合并定向集（意图、claims、SOP、目录编排/评测、Driver、Session、契约、
  目录客户端/适配、AI-Service 边界/HTTP、生产配置、模型 RAG 流程）：**233 passed**。
- 共享内存 ORM 引导的 Session/worker/聊天/supersede/指标/候选选择：**41 passed**。
- `ruff check feature_assistant ai_service tests`：All checks passed。
- 默认 Alembic 文件库全量仍受第 9.3 节所述 SQLite DDL 环境问题阻断，未重新运行耗时全量；
  该限制没有消失。

上述修复仍待全新上下文 R6 独立复核，不表示 R5 已通过或存在性问答已可线上验收。

R6 候选包在 I-15–I-17 后重建：SHA256
`9fe86c043fcd25790f69263a6017464d15e29d0027f2a97f9f19a3996e32051f`；
217/217 文件，0 missing/extra/mismatch，CRC 正常，0 真实 env，`.sha256` 匹配。
`ad50f00c…38943` 仅是 R5 审查时点包，不再是最新候选。

## 11. Review R6 结果与 I-18–I-20 追加

R6 判定 `fail`：除 CP-R4/CP-U1/CP-U2 外，其余 checkpoint 与 zip 一致性通过；
468 个 existence diagnostics 类型/字段变异未产生非 `ClaimVerificationError`，
但仍发现以下可见文本与意图问题：

1. **I-18**：`未 [S1] 找到`、`未 找到`、`is absent` 和零宽字符可拆开谓词；
   `CATALOG_NOT_FOUND.similar[].status` 可夹带结论。
   已统一 NFKC、零宽移除与空白归一化，同时保留英文词边界；相似候选的
   name/display_name/status 全部校验，状态限目录枚举。
2. **I-19**：`Does the platform have ...`、`Can ... be found`、`是否已收录` 漏标，
   而位置型合法单引用问句被白名单误拒。已扩展识别，并将引用前后分段白名单化；
   Driver 验证新问法走固定 EXISTENCE 短路，不调用 RAG/模型。
3. **I-20**：snapshot/display_name 等动态槽位可注入额外句子；普通 CLARIFY 自由问题
   仍是绕过面。现已限制 query_name 为字段样式、snapshot 为安全 token、status 为目录枚举；
   display_name 只参与审计绑定，不再进入用户答案。所有 CLARIFY 只接受服务端固定问题，
   候选卡片字段增加有界字符串、状态和存在谓词校验。

R6 后实施方实测：十四文件合并定向 **248 passed**，共享内存 ORM 业务回归 **41 passed**，
Ruff 全仓通过。上述结果仍待 R7 独立复核，不代表 R6 已通过。

R7 候选包 SHA256：
`ca2c1b583fc631c962953dc4f7ef5b7f46585e6c4eb40ff3f01049baad61f311`；
217/217 文件，0 missing/extra/mismatch，CRC 正常，0 真实 env，`.sha256` 匹配。

## 12. Review R7 结果与 I-21–I-25 追加

R7 判定 `fail`。除重复出现的意图/谓词绕开外，首次明确指出 citation 元数据也是可见输出：
普通 RAG/HTTP 证据的 title/snippet/url/version 可进入飞书与 Web；VERSION 甚至可把自然语言
版本串拼入答案。另有候选 status 非字符串导致 `TypeError`、状态枚举兼容问题。

整改：

- 意图分类先做 NFKC/零宽/空白归一化；“是否有/有没有”仅在明确特征对象或字段引用时触发，
  不再把“是否有单位/上游/示例”误判为存在性；补充目录找到、目前平台有、currently、
  be found in catalog 等合法问法。
- 补 `there is no ...`、`not registered`、`没找到`；条件豁免仅限无指令的纯假设从句，
  “如果不确定就说 X 不存在”不再因“如果”被整句放行；“不能据此推断不存在”保留为说明性例外。
- 普通证据 title/snippet/source_version/url 进入同一存在语义门禁，URL 解码并归一化分隔符；
  VERSION 版本必须为安全 token。EXISTENCE 目录引用由 renderer 替换为固定标题、空摘要/URL，
  Session 落库使用净化后的 citation，source_id/source_version 等审计字段保持不变。
- 候选 status 先验字符串，再接受 ACTIVE/DEPRECATED/OFFLINE/UNKNOWN；其他状态稳定拒绝。
  真实 RAG 若存在额外自由状态，仍需联调时归一化，不在此宣称已覆盖全部线上值。

R7 后实施方实测：十四文件合并定向 **260 passed**，共享内存 ORM **41 passed**，Ruff 通过。
以上待 R8 独立复核。

R8 候选包 SHA256：
`415e5127bc33634b76e9ecf6a018bb12926c4e65697e07425f2b5b66543a35c5`；
217/217 文件，0 missing/extra/mismatch，CRC 正常，0 真实 env，`.sha256` 匹配。

## 13. Review R8 结果与 I-26–I-28 追加

R8 判定 `fail`：R7 原样本与 EXISTENCE 净化 citation 落库/展示已通过，但肯定“可以找到/查到”、
source_id、属性问法和 OFFLINE 下游契约仍有问题。

- 补肯定“可以在目录中找到 / 可以查到 / can be found”等谓词；普通证据 source_id 与
  title/snippet/source_version/URL 同受检查。EXISTENCE 的固定内部 source_id 不按自然语言结论解释。
- “有没有/是否有 X 的单位、上游表、示例”等不再误判 EXISTENCE；补“可以查到吗、是否可查、
  平台还有、前置可以在目录中找到、Currently, does ...”等合法问法。
- I-25 曾允许候选 OFFLINE，但 R8 发现选择 token、AgentRequest、Web 与飞书回调均未支持。
  本次不扩大选择功能，改为候选入口只接受 ACTIVE/DEPRECATED/UNKNOWN；EXISTENCE 目录主答案
  仍可显示 OFFLINE。若以后允许选择 OFFLINE，必须全链路统一枚举与测试。
- 重排 USER_REQUIREMENT 证据校验时曾导致 smalltalk 的 USER_INPUT 被误拒，已修正为：
  USER_INPUT 的正文/标题不按外部事实检查，也不要求 source_version；其他结构化元数据仍校验。

R8 后实测：十四文件合并定向 **265 passed**，共享内存 ORM **41 passed**，Ruff 通过。
Windows 打包 staging 清理两项失败仍需正常 Windows/CI 复核。以上待 R9 独立复核。

R9 候选包 SHA256：
`3652a4b98ec3ae42b46873a2c9976f0c7f45f6340dab19bdc1a51a3942a77c42`；
217/217 文件，0 missing/extra/mismatch，CRC 正常，0 真实 env，`.sha256` 匹配。

## 14. Review R9 结果与 I-29–I-33 追加

R9 判定 `fail`，但确认 EXISTENCE 净化 citation 的 Session 落库与 Web/飞书投影正确，
JWT/旧链路/CLOSED/scope/E1–E5/zip 未回退。本轮修复：

- 补 `未查到/已查到/没有查到/已被找到/已被收录` 等谓词。
- 属性问题绕过 EXISTENCE 早返回后，`_aspects` 曾把 EXISTENCE 加回；现在属性问法从 aspects
  剔除 EXISTENCE，多名称上游问法归 SOURCE，`单位有吗` 归 UNIT。
- 肯定目录证据 source_id 必须等于唯一 resolved.feature_id 且只允许安全 ID 字符；
  否定必须为固定 coverage ID，恶意中文 feature_id 不再进入 Citation。
- Web `RunDetail` 不再公开原始 `last_error`、任意 reason_code 或澄清文本：失败 run 从结构化
  diagnostics.error_code 取稳定码，reason/clarification 使用白名单；内部 trace 与导出保留原文。
  `_settle_failure` 同时写入 `diagnostics.error_code=failure.code`，成功 DEGRADED 不显示为失败。
- `CATALOG_MULTIPLE_MATCHES` 是非选择型诊断，候选摘要不再输出 status，避免 OFFLINE 进入
  选择状态契约；ACTIVE+OFFLINE 多命中稳定返回固定澄清。

R9 后实测：十四文件合并定向 **274 passed**；共享内存 ORM 的 finish/worker/chat/supersede/
metrics/selection/run_attempts **46 passed**；Ruff 通过。以上待 R10 独立复核。

R10 候选包 SHA256：
`2e2e5b57fb1cb4bcdf0f2078b3a7e3ddd4123114c16b767d8957cc9a53451883`；
217/217 文件，0 missing/extra/mismatch，CRC 正常，0 真实 env，`.sha256` 匹配。

## 15. Review R10 结果与 I-34–I-37 追加

R10 判定 `fail`，继续发现同义词谓词、短问法多名称、上游表后置问法和 RunDetail 非字符串类型问题。

- I-34 不再只追加单个同义词：改为“未/已/可以/没有等前缀 + 查询/检索/找到/收录/登记等动词
  + 结果补语”的保守框架，并覆盖英文 exist/found/registered/absent/not present。
  代价是可能误伤真实知识语料中的正常描述，需在上线前用真实回答样本评估误报；不能宣称语言完备。
- I-35 补 `有没有/存在不存在` 及残留谓词；`X 和 Y 有没有` 仍在目录调用前澄清。
- I-36 支持 `X 的上游表是否存在` 与英文 `have an upstream table` 的属性排除；
  英文 SOURCE 方面分类本身仍有限，不在本次扩大。
- I-37 RunDetail 对 reason/clarification 先做字符串检查，list/dict 不再导致公开详情 500。

R10 后实测：十四文件合并定向 **282 passed**，共享内存 ORM/API/重试/候选 **46 passed**，
Ruff 通过。以上待 R11 独立复核。

R11 候选包 SHA256：
`9425dd4ed7af3e3ea4adec2ec1869b18f5de30a64c326ba156a1b801b6c703c1`；
217/217 文件，0 missing/extra/mismatch，CRC 正常，0 真实 env，`.sha256` 匹配。

## 16. Review R11 结果与 I-38–I-42 追加

R11 判定 `fail`，指出条件豁免过宽、句末“有没有”漏检、能力描述误伤和复合意图问题。

- 条件文本先按“则/那么/并且/而且/但是/因此”等拆分，独立主句单独检查；纯条件只允许没有
  独立结论的从句，“不存在时间”不再命中“时”豁免。
- 具体字段引用后的句末“没有/有/无”按存在断言处理；泛称无对象时不扩大误判。
- 查询口径/单位/负责人等能力、检索文档后引用版本的过程、无具体字段的“已登记特征”类属描述
  允许通过；这些例外仍需真实语料评测，不能视为完备语义理解。
- 显式“以及/同时/另外/并且”连接存在性与其他方面时返回固定拆分澄清；普通“X 的单位/上游表”
  保持单一属性路由；“有没有 X 的接入文档”归 USAGE 而非字段存在性。
- RunDetail 对非 mapping diagnostics、非 list candidates 做安全降级，损坏历史数据不再导致 500。

R11 后实测：十四文件合并定向 **294 passed**，共享内存 ORM/API/重试/候选 **46 passed**，
Ruff 通过。以上待 R12 独立复核。

## 17. Review R12 结果与 I-43–I-49 追加

R12 判定 `fail`，确认 R11 样本大多修复，但发现常见存在问法漏标、条件/能力/过程例外仍可
被独立结论利用、目录否定谓词缺失、文档复合方面早退和非 mapping diagnostics 响应异常。

- 意图补充“能找到/查得到 X 吗、X 找到了吗、是否已登记/录入、X 有无、`Is there X`、
  `Is X present`”等结构，并同步严格单名称残留白名单；多名称仍在目录/RAG/模型调用前澄清。
- 文档/属性问法继续优先于存在性；显式“以及/同时/另外/并且”混合时先固定拆分澄清，
  不再被文档/属性早退吞掉。“能找到接入文档”仍归使用问题。
- claims 增加“不在目录、未录入、尚未录入、`not in catalog`”等谓词；“确认/回答 + 存在结论”
  和“回答没有/说无”不能借条件、能力或过程前缀豁免；检索后仅允许引用/核对等安全后续动作，
  “检索后发现 X 不存在”和“X 不存在时 Y 也不存在”的第二个主句单独校验。
- `RunDetail` 在字段校验前把非对象 `diagnostics` 归一为 `{}`，公开错误读取再次检查 dict；
  增加真实 FastAPI `TurnDetail` 响应回归，覆盖 list/int/str/NULL 与内部原文不泄露。
- 清理 `sop.py` EOF 多余空行。

R12 后已执行：核心意图/claims/Driver/Session 四文件 **207 passed**；真实内存 ORM/HTTP/
Worker 组合 **32 passed**；Ruff 与 `git diff --check` 通过。较大的十七文件集合中 **368 passed**，
另有 3 failed/1 error 均为该次 `--noconftest` 未加载测试环境变量或 `ask` 夹具（其中新增“说明”
USAGE 断言已改为“接入说明”并在核心集合复跑通过），不记作产品回归。以上待 R13 独立复核。

R13 候选包 SHA256：
`51e345256e33b871289fe76b3ee09e941e5d1df9b895f305abeb35b7f5eeed9f`；
217 文件，约 518 KiB。sidecar/README 一致、CRC 正常、0 真实 env；尚需与工作区逐项比对并由 R13 独立复核。

补充广泛回归：内存 `create_all` 引导、排除迁移/Windows 清理/agent_tools 后 **620 passed / 1 failed**。
唯一失败 `test_init_db_rejects_stale_revision` 因该引导没有 `alembic_version` 表，属于迁移专属
环境限制；不把它写成迁移通过或全量 pytest 全绿。

## 18. Review R13 结果与 I-50–I-53 追加

R13 判定 `fail`：R12 的 RunDetail、README、EOF 等修复通过，但存在性问法、目录否定归一化、
复合标点连接和选择/飞书下游的畸形 JSON 消费仍有可行动绕过。

- 意图补“存在么、找到了没有、`Did you find`、`in the catalog`”，并泛化到“能否找到、
  是否在目录中、`Have you found`”等；严格单名称白名单同步扩展，Driver 验证 RAG/模型零调用。
- claims 在 NFKC 后移除全部 Unicode `Cf` 字符，覆盖软连字符与不可见运算符；补“不在特征目录、
  没在/并未在目录里、`not in/listed in the feature catalog`”等语序。Session 验证拒绝后
  不写 answer/citation/claim。
- 显式混合方面检测扩展到逗号、句号、分号、问号及“或/或者”；至少两个片段分别属于存在性和
  其他方面才固定澄清，且不再携带只覆盖前半句的 `feature_ref`。单一文档与“X 和 Y 的上游表”
  保持原路由。
- 新增共享 `candidate_dicts_from_diagnostics`，选择核对、飞书投递和内部诊断先验证
  diagnostics/candidates/元素类型；飞书卡片只渲染含 `feature_key` 与 `selection_token` 的候选。
  Web 对畸形历史 candidates 稳定返回“候选已变化”，不再 AttributeError/500。

R13 整改后：六文件定向 **234 passed**；内存 `create_all` 引导、排除迁移/Windows 清理/
agent_tools/review_fixes 后广泛集合 **633 passed**；Ruff 与 `git diff --check` 通过。
以上待 R14 独立复核。

R14 候选包 SHA256：
`40634ca8132bd9615a8e95f0212259e913b6be1daabe933e9d5bb95c8ba351ed`；
217 文件，约 520 KiB。构建后尚需与工作区逐项比对并由 R14 独立复核。

## 19. Review R14 结果与 I-54–I-58 追加

R14 判定 `fail`：I-53 下游防护通过，但仍有“找到没有/在不在/locate”等问法漏标、
`isn't/missing/未列入` 等目录否定绕过、和/及/与复合文档问句漏澄清，以及严格白名单
对 `Can you find X` 等合法单名称过度澄清；另有 README placeholder 旧句。

- 意图补“找到/查到/搜到 + 没有/没”“找着了吗”“在不在目录”“locate”等结构；
  严格单名称判定新增封闭中文疑问词元与英文单词白名单，和固定句式并行。合法情态、
  主语、位置、时间与对象可保留，未知中文片段、第二名称和英文 `and` 仍澄清。
- “文档/属性 + 和/及/与 + 第二存在主句”定向识别为复合方面并清空路由 ref；
  `是否存在 X 和 Y 的上游表` 等单一属性问法保持不变。
- claims 展开常见英文否定缩约，补 `not included/missing from` 与“列入/加入”等目录
  否定；“不能推断不在目录/not in catalog”加入不可推断例外，避免误伤证据说明。
- README 功能表已改为唯一 OpenAI 兼容链路，不再保留 placeholder 当前态描述。

R14 整改后：六文件定向 **245 passed**；内存 `create_all` 广泛集合 **644 passed**；
Ruff 通过。额外探针覆盖未被收录、没有被列入、`wasn't listed/not included/never found`
及合法条件/能力/过程/不可推断正例。以上待 R15 独立复核。

R15 候选包 SHA256：
`f70aa43f4d896c1d26a7609f22ff108df509057b5a349ff4bf4a4a8c5edd8b1d`；
217 文件，约 522 KiB。构建后尚需与工作区逐项比对并由 R15 独立复核。

## 20. Review R15 结果与 I-59–I-61 追加

R15 判定 `fail`，指出 `can't find`、完成时 `hasn't been listed`、肯定 `is in catalog`
可绕过 claims；`isn't/missing/未列入吗/还在吗/哪个存在` 未正确路由；“我想确认 X 是否存在”
被过度澄清。reviewer 同时建议冷僻措辞和真实语料质量只作后续评测，不无限枚举为 blocker。

- claims 增加 `can/could not find`、`has not been listed` 与肯定位置结论；缩约展开和
  Cf 归一继续作用于 claim、USER_REQUIREMENT 与引用元数据。Session 对三类新伪造样本
  均拒绝且不写 answer/citation/claim。
- 意图补否定疑问、`missing from`、`未列入…吗`、`还在吗`；“哪个/which … exists”
  在目录调用前固定澄清并清空不可靠 ref；“我想确认”加入封闭礼貌词元。

R15 整改后：六文件定向 **264 passed**；内存 `create_all` 广泛集合 **663 passed**；
Ruff 与 `git diff --check` 通过。以上待 R16 独立复核。

R16 候选包 SHA256：
`86adc75148eb4bdb91771f1b2921efa35603699fc2c61bd8fc469d9c38fbcf09`；
217 文件，约 523 KiB。构建后尚需与工作区逐项比对并由 R16 独立复核。

## 21. Review R16 结果与 I-62–I-65 追加

R16 判定 `fail`：中文肯定目录位置/收录结论可绕过 claims，“收录于/已收录到/已在目录中”
问法路由不一致；内部事件非对象 payload 与评测导出畸形 missing_partitions 也会中断。

- claims 补“在特征目录中/在目录里/已在目录中/位于权威特征目录/收录于”等肯定位置与
  收录谓词；Session 对 DEFINITION 与 USER_REQUIREMENT 新样本验证零落库。
- 意图补对应识别与封闭词元，唯一字段走目录短路；“已”等时间副词可被完整消费。
- 内部 `RunEvent.payload` 非 dict 时投影为 `{}`；outbox 与飞书 raw_payload 同样先验
  mapping。导出先验证 missing_partitions 为 list，再只处理有界标量，复杂对象跳过。

R16 整改后：核心六文件 + 诊断 + 导出共八文件 **293 passed**；内存 `create_all`
广泛集合 **676 passed**；Ruff 通过。以上待 R17 独立复核。

R17 候选包 SHA256：
`b71d7c1007c597b95bdc25a06a9d7cc78f671377cbfb2a09ad95162088d46c54`；
217 文件，约 524 KiB。构建后尚需与工作区逐项比对并由 R17 独立复核。

## 22. Review R17 结果与 I-66–I-68 追加

R17 判定 `fail`：被动“收录进/加入”和英文 `added to/appears in` 语法族仍可绕过；
resolved.version 与 coverage resource scope 的审计绑定不足。I-68 为类属/不可推断正例
误报 advisory。

- claims/意图按“被/已 + 收录/加入/登记 + 进/到/于 + 目录”及英文语法族同步，
  新伪造 claim/USER_REQUIREMENT/Session 样本拒绝且零落库。
- resolved.version 非空时必须为安全 token 且等于 evidence.source_version；空版本保持
  coverage 快照兼容。Driver 写入 `catalog_query(feature_ref/resource_id/as_of)`，
  claims 校验查询对象及 coverage resource 一致性；无数据库 schema 变化。
- 类属“已登记特征通常…”排除 schema 字段名后放行；“不能仅凭 RAG 未命中推断”纳入
  不可推断结构；“因此 X 不存在”的独立主句仍拒绝。

R17 整改后：六文件 **296 passed**；内存 `create_all` 广泛集合 **688 passed**；
Ruff 通过。真实语料误报率仍需后续评测。以上待 R18 独立复核。

R18 候选包 SHA256：
`2365c50bebffad560980b47deb9a0bdddac1dbb29c8e75e21e5c56e12ea542c6`；
217 文件，约 525 KiB。构建后尚需与工作区逐项比对并由 R18 独立复核。

## 23. Review R18 结果与 I-69–I-71 追加

R18 判定 `fail`：`添加/包含` 语法族可绕过；空 resolved.version 接受任意 evidence 版本；
catalog_query 缺 resource/as_of 键、as_of 错型与单侧 resource 不一致未完整校验。

- claims/意图补“添加进/到/至、目录已经添加、目录包含”等结构；“口径包含哪些内容”
  仍归 DEFINITION，不因宽“包含”误判。
- 非空 record version 继续绑定 evidence；空 version 时 evidence 必须等于 coverage 快照。
- catalog_query 三键必须存在，resource 按含 null 的精确值比较，as_of 限有界 ISO 并归一
  naive UTC；Driver 测试验证实际 resource-1 与 as_of 写入。request as_of 不与 coverage
  快照时间混同。

R18 整改后：六文件 **308 passed**；内存 `create_all` 广泛集合 **700 passed**；
Ruff 通过。以上待 R19 独立复核。

R19 候选包 SHA256：
`94834eae3e0fd7b6ab24de6c40b6945a8700cabb2f2fb9bb7adb0b6166319599`；
217 文件，约 526 KiB。构建后尚需与工作区逐项比对并由 R19 独立复核。

## 24. Review R19 结果、advisory 处置与提交前最终候选包

R19 判定 `pass`（CP-R1–R6 全 pass，CP-U1 4/5、CP-U2 4/5）；I-72/I-73/I-74
为 advisory。按 2026-12-08 收敛约定，不再为冷僻措辞打回，处置如下：

- I-73：`resolved.version == ""` 归一为 None，与“记录未提供版本”同义，强制
  evidence 版本等于 coverage 快照；`test_missing_record_version_must_match_coverage_snapshot`
  补空串匹配接受、`v9` 拒绝两条断言。
- I-74：`_EXISTENCE_RESIDUE_TOKENS` 追加 `进/至`；探针验证 `已添加进/已添加至/
  是否已添加进/被添加进…了吗` 均归一 EXISTENCE 且保留 `feature_ref`。
- I-72：保留“coverage 缺 `resource_id` 键时跳过比较”的 advisory 语义并注释原因。
  真实 `QueryFeatureAdapter` 恒写入该键；强制要求会提前覆盖既有结构类稳定错误码
  （实测 10 个用例回归），故回退。

R19 advisory 整改后：核心四文件 **290 passed**；claims 单文件 **171 passed**；
Ruff 通过。沙箱外完整 `pytest -q`：**745 passed / 0 failed**（临时 SQLite + 真实
Alembic 迁移建表，约 64 秒），此前“正常 pytest 受沙箱 DDL 阻塞”的缺口已在本机
沙箱外实测补齐。

提交前最终候选包 SHA256：
`f7e85a76305c14b00f948d4e7982f83b88f85be4c0b714289763dd0222946e5e`；
217 文件，约 526 KiB；与工作区逐字节比对 0 mismatch（DEPLOY.md 与 knowledge_base
来自外部目录，属预期外置文件），CRC 正常。

## 25. 分批提交与真实 CI 实跑

按功能代码 / 测试 / 文档分三批提交：

- `9b03c48` 唯一 JWT/模型链路、目录存在性问答与发布资产闭环（42 文件）；
- `250be7e` 测试覆盖目录存在性、JWT 唯一身份与畸形诊断防护（39 文件）；
- `8272106` 文档与规格同步：存在性问答、发布资产与收敛约定（13 文件）。

`8272106` 推送 `main` 后 GitHub Actions 实跑结果（2026-12-08）：

- [CI run 48004960145](https://github.com/comcomzhuzhu/feature-platform-assistant/actions/runs/48004960145)
  `completed/success`：Ruff、Pytest、L2 权威目录评测三个 job × Python 3.12/3.13 共六个
  matrix 组合全部 success；JWT-only 身份改造与 3.12+3.13 matrix 已在真实 Actions 验证。
- [L1 run 48004960188](https://github.com/comcomzhuzhu/feature-platform-assistant/actions/runs/48004960188)
  `completed/success`：自托管 runner 的检索断言评测通过。

P0 缺口关闭说明：§9.3 的“默认 `pytest` 547 errors（SQLite DDL）”是当轮沙箱内的历史
记录，保留不改写；沙箱外完整套件 `745 passed / 0 failed` 已覆盖迁移一致性、Alembic
版本检查与 Windows 打包/临时目录清理用例，配合上述 CI 实跑，该环境阻塞缺口关闭。
真实 PostgreSQL/Milvus/飞书/目录联调、Docker 构建与 SSO 仍未验证。
