# 移除兜底、存在性问答与审查整改 - 实施计划

## Task 1: 删除 dev_header/disabled，仅保留 JWT

- **Status**: `completed`
- **Completion Evidence**:
  - `tests/test_auth_jwt.py` 启动空 secret 与 Bearer-only 依赖测试 `2 passed`；共享内存 SQLite 引导下认证/生命周期/引用合计 `12 passed`，含有效/缺失/畸形/过期 token、X-User-Id-only、签发开关。
  - Grep 运行代码无 `AUTH_MODE/DEV_USER_ID/resolve_current_user`；三个 env 模板与部署脚本已清理。正常 Alembic 文件库认证套件仍受沙箱 DDL 限制，见 Task 9。
- **Priority**: high
- **Depends On**: None
- **Description**:
  - `Settings` 删除 `auth_mode/dev_user_id`，JWT secret 在所有环境必填；production 禁止签发。
  - `dependencies.get_current_user` 只解析 Authorization Bearer JWT；删除 `resolve_current_user` 与启动警告分支。
  - 更新 `.env.example`、`.env.production.example`、`.env.full.example`、deploy/recover/verify 中的身份配置。
  - 测试夹具在导入前设置测试 JWT secret，按用户签发 token；保留未认证/无效 token/ ownership 测试。
- **Acceptance Criteria Addressed**: AC-1
- **Test Requirements**:
  - `rule` TR-1.1: 无 token、畸形/过期 token、仅 X-User-Id 返回 401，有效 JWT 可访问；运行代码无 dev_header/disabled。
  - `rule` TR-1.2: 空 JWT_SECRET 校验失败；production 开启 JWT 签发失败；非生产签发端点测试通过。
- **Notes**: 飞书内部回调与内部 Agent token 不是 Web 用户 JWT，不受影响。

## Task 2: 删除 placeholder 生成与旧 AnswerService

- **Status**: `completed`
- **Completion Evidence**:
  - Ruff 通过；`test_production_config.py` 验证模型 URL/name/key 必需，`test_structured_draft_builder.py` 验证空 key 失败、有效 key 可构建。
  - 旧 `answer_service.py/model_client.py/retrieval.py` 与 `NullDraftBuilder` 已删，生产引用 Grep 无残留；共享 schema 保留。
  - 共享内存 SQLite 引导下 worker/重试/一致性/飞书/hardening 等 `65 passed`，未删除状态机断言；完整正常 pytest 仍待 Alembic 环境补跑。
- **Priority**: high
- **Depends On**: None
- **Description**:
  - AI-Service 配置删除 `model_provider`，模型 URL/name/key 必填；`build_draft_builder` 始终构建 `OpenAICompatibleDraftBuilder`，删除 `NullDraftBuilder`。
  - 删除 `feature_assistant/services/answer_service.py`、`infrastructure/model_client.py`、`infrastructure/retrieval.py` 中仅旧 AnswerService 使用的实现；先确认 infrastructure 包内无其他引用。
  - 将 `tests/fake_agent_service.py` 改为接受固定 `AgentOutcome` 或 outcome factory；迁移 worker/一致性/重试测试，不删除状态机断言。
  - 删除/改写 `test_model_provider.py`、`test_citations.py` 中旧实现专属测试；共享 claims/citations 覆盖保留在 Agent 测试。
  - 删除 Session `model_*`、`retrieval_provider` 配置与模板；AI-Service `MODEL_PROVIDER` 同步删除。
- **Acceptance Criteria Addressed**: AC-2
- **Test Requirements**:
  - `rule` TR-2.1: 缺少模型必需配置时构建失败；有效配置构建真实 HTTP builder；全仓无 NullDraftBuilder/旧 AnswerService 生产引用。
  - `rule` TR-2.2: worker 领取、失败重试、取消、投递、幂等相关迁移测试通过，断言数量/语义不减少。
- **Notes**: 不删除 `ai_service/runtime/model_builder.py` 中的 OpenAI 实现；不删除共享 `AssistantReply/Citation` schema。

## Task 3: 归档提示、日志规范与文档口径

- **Status**: `completed`
- **Completion Evidence**:
  - `test_closed_guidance_is_terminal_and_directs_to_new_group_or_oncall` 通过；共享内存引导下 `test_closed_conversation_gets_traceable_notice` 与 CLOSED API 拒绝用例随 `65 passed` 集合通过。
  - DESIGN §13.4、AGENTS §8 明确内部运维 ID 允许范围及禁止项；README/DESIGN/HANDOFF/FEATURES/AI_SERVICE 已更新，历史 discuss 未改写。
- **Priority**: medium
- **Depends On**: Task 1, Task 2
- **Description**:
  - 修改 `ConversationClosedError` 默认消息与 `_record_closed_notice` 文案。
  - DESIGN §13.4 改为允许受控内部服务日志记录运维 ID，并明确禁止 token/密钥/完整问题正文；公开导出仍脱敏。
  - 更新 README/DESIGN/HANDOFF/FEATURES/AI_SERVICE 中身份、placeholder、旧 AnswerService、CLOSED、日志与 EXISTENCE 状态。
- **Acceptance Criteria Addressed**: AC-3, AC-6
- **Test Requirements**:
  - `rule` TR-3.1: CLOSED 相关测试断言新提示，不再出现“新线程重新提问”。
  - `rule` TR-3.2: 现行文档无 dev_header/placeholder 兜底操作指引，历史 discuss 保持不改写。
- **Notes**: 不删除既有日志中的 chat_id/open_id/union_id；不扩大到完整问题正文。

## Task 4: 权威目录驱动的固定存在性回答

- **Status**: `completed`
- **Completion Evidence**:
  - `67 passed`：意图、claims、目录 Driver 与 L2 评测，覆盖唯一记录、完整空结果、多候选、覆盖不完整、目录错误/未启用、无名称、缺快照、RAG/模型不调用。
  - 内存 SQLite `5 passed` 验证 CATALOG_RECORD/CATALOG_COVERAGE 的 PLATFORM_API citation 与 claim-citation 链接；共享 verifier 逐字重算模板并复核 coverage/snapshot，禁止模型修复。
  - TR-4.3 rubric 自评 **4/5**：文案含查询对象、目录快照、结论范围和下一步；未给人类可读 as_of，且中文省略指代/多名称仍需澄清。证据为 Driver 固定 claim 文本与渲染结果；真实目录未联调。
- **Priority**: high
- **Depends On**: Task 2
- **Description**:
  - 扩展规则意图，识别“有没有/是否存在/是否有”等存在性问法，并提取待查名称；无名称返回澄清。
  - 为目录 ToolResult 增加可审计的 resolved 摘要/coverage/snapshot；存在性分支在 RAG 和模型之前短路。
  - 唯一完整命中：生成固定 `EXISTENCE` claim + CATALOG_RECORD evidence，使用 renderer 输出“存在”；完整空结果：使用目录否定证据/coverage 生成固定“不存在”回答；多候选走澄清或要求补充名称。
  - 目录未启用/失败/超时/覆盖不完整/版本缺失：稳定 DEGRADED，不调用 RAG/模型。
  - 开放模型 EXISTENCE 仍然禁止；只有确定性存在性 builder 可生成该 claim。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-4.1: 唯一命中、完整空结果、多候选、覆盖不完整、目录错误/未启用、无名称六类 Driver 测试符合预期；后四类不调用 RAG/模型。
  - `rule` TR-4.2: 肯定/否定 outcome 均通过共享 claims 校验并保存 CATALOG_RECORD 引用；RAG 证据不能生成 EXISTENCE。
  - `rubric` TR-4.3: 模板可理解性；1–5；1=误导或含未核实结论，3=结论正确但生硬，5=明确查询对象、权威来源、时间/版本与下一步；阈值 >=4；证据为回答快照。
- **Notes**: 真实目录服务未提供时不宣称线上通过。否定结论需要可审计的完整 coverage；若现有 claims 矩阵无法表达空结果，则新增内部 `CATALOG_COVERAGE` 证据类型前先评估双端契约和迁移影响，优先复用现有 CATALOG_RECORD + diagnostics/事件，不伪造目录记录。

## Task 5: E1 发布包补齐

- **Status**: `completed`
- **Completion Evidence**:
  - `test_production_config.py::test_deploy_zip_manifest_*`、Prometheus 挂载断言通过；实际 zip 必需 8 类条目齐全、无真实 env，SHA256 已记录在 20261208 变更文档。
  - 5 个 YAML 解析通过；本机无 Docker，未执行 `docker compose config`。
- **Priority**: medium
- **Depends On**: None
- **Description**:
  - `ROOT_FILES` 增加 `docker-compose.prometheus.yml`、`.github/workflows/ci.yml`、`eval-l1.yml`（如保持包内 CI 资产）。
  - 增加 `deploy/prometheus/prometheus.yml` 复制；数据集已有文件核对 `tests/test_catalog_eval.py` 所需路径。
  - 如加入 docs，则使用包内相对链接验证；否则只带 DEPLOY.md，不复制会产生死链的部分文档。
  - 构建 zip 并断言新条目和无真实 env。
- **Acceptance Criteria Addressed**: AC-5
- **Test Requirements**:
  - `rule` TR-5.1: zip 中 Prometheus compose/config 路径与 README/DEPLOY 命令一致，解压后 `docker compose -f ... config` 所需文件齐全（本机无 Docker 时做 YAML/路径静态断言）。
  - `rule` TR-5.2: 包内无 `.env`/`.env.production`/`.env.product*`，SHA256 文件生成。

## Task 6: E2 verify.sh 支持 JWT

- **Status**: `completed`
- **Completion Evidence**:
  - `test_verify_scripts_use_bearer_jwt_and_never_user_id_header` 通过；两个脚本均支持 token 变量/文件并保留 internal token 诊断边界，DEPLOY.flat 写明生产不打开签发。
  - 本机无 bash，TR-6.1 仅完成文本/命令构造静态检查，未宣称 `bash -n` 或 mock curl 执行通过；Linux 验收时补跑。
- **Priority**: medium
- **Depends On**: Task 1
- **Description**:
  - 根目录与 `deploy/verify.sh` 如后者仍存在，统一逻辑或删除重复副本；支持 `VERIFY_BEARER_TOKEN`/token 文件。
  - 有 token 使用 Authorization Bearer；不再发 X-User-Id；未提供时给出明确错误和获取方式。
  - 内部 diagnostics 继续使用 `INTERNAL_SERVICE_TOKEN`，不要与用户 JWT 混用。
- **Acceptance Criteria Addressed**: AC-1, AC-5
- **Test Requirements**:
  - `rule` TR-6.1: Shell 静态检查通过；用 mock curl 或命令渲染测试验证用户请求带 Bearer、不带 X-User-Id，内部请求使用 internal token。
  - `rule` TR-6.2: 部署手册说明生产 JWT 由 SSO/测试签发方提供，不为验收打开 production 签发。

## Task 7: E3 指标口径与标签对齐

- **Status**: `completed`
- **Completion Evidence**:
  - `test_run_failure_and_retry_have_only_bounded_channel_label` 与既有 Prometheus 测试通过；DESIGN §13.3 明确失败/重试只有 channel、成功结算含非 ANSWER、queue_seconds 在 claim_next 记录。
  - 共享内存引导下 `/metrics` 鉴权与输出测试包含在 `65 passed` 集合。
- **Priority**: low
- **Depends On**: Task 2
- **Description**:
  - 给 `runs_failed/runs_retried` 使用有界 `failure_kind`/`error_code` 标签，或修订 DESIGN 明确只有 channel；优先最小实现：保留 channel 并修正规范，不制造高基数标签。
  - 文档明确 `runs_succeeded` 是正常结算，包含非 ANSWER；回答质量按 outcome/validation 统计。
  - 核对 `queue_seconds` 已在 claim_next 记录，保留并写清标签。
- **Acceptance Criteria Addressed**: AC-5, AC-6
- **Test Requirements**:
  - `rule` TR-7.1: 指标测试断言现有标签集合与文档一致，JSON/Prometheus 输出不包含 run/user/chat id。

## Task 8: E4/E5 部署说明与 CI Python 版本

- **Status**: `completed`
- **Completion Evidence**:
  - `test_deploy_docs_distinguish_restart_from_recreate`、`test_ci_covers_python_312_and_313` 通过；CI 三个 job 均为 3.12/3.13 matrix，缓存键覆盖 requirements。
  - `.github/workflows/ci.yml` 等 YAML 解析通过；GitHub Actions 尚未实际运行。
- **Priority**: low
- **Depends On**: None
- **Description**:
  - 部署手册明确 `docker compose restart` 不重建、不重新读取 env_file；`up -d --force-recreate` 才会重建并读取；代码变更需 build。
  - CI 改为 Python 3.12/3.13 matrix，或统一 3.13 并说明；检查 setup-python 与缓存键。
- **Acceptance Criteria Addressed**: AC-5
- **Test Requirements**:
  - `rule` TR-8.1: YAML 解析通过且包含两个版本（或与 Dockerfile 一致的单一版本及理由）；文档包含 restart/recreate 区别。

## Task 9: 全量验证、文档与独立审查

- **Status**: `completed`
- **Completion Evidence**:
  - Ruff 与 `git diff --check` 通过；相关离线集 `67 + 17 + 5 + 2 + 1` passed，共享内存 SQLite 引导下 `12 + 65` passed。
  - 全量临时内存引导 `468 passed / 25 failed`；18 个 agent_tools 失败隔离复跑 `26 passed`，4 个为绕过 Alembic 的专属断言，3 个为 Windows/沙箱清理问题。正常 pytest 仍在 Alembic SQLite DDL setup 阶段失败，未宣称全量通过。
  - TR-9.2：内部链接检查无缺失；三个 env 模板无旧身份/provider 键；历史 discuss 未改写；变更文档与审查追加状态已登记。
  - TR-9.3 自评 **4/5**：唯一 JWT/模型/AnswerService 链路、删除清单、契约与无迁移说明、真实限制完整；扣分点是双 verify 脚本仍有重复、正常 Alembic 全量与真实目录未验。Review R1 后降为 3/5，待 I-1–I-4 修复后复评。
- **Priority**: high
- **Depends On**: Task 1–8
- **Description**:
  - 运行 Ruff、受影响定向测试；尽可能在沙箱外运行完整 pytest；记录真实结果与限制。
  - 实际新增 `discuss/20261208-fallback-removal-existence-and-review-fixes.md`，登记 CODE_GUIDE；更新 review 报告每项处理状态。
  - 更新 `.env.example`/部署文档中的必需模型/JWT/目录配置和迁移注意事项。
  - 独立审查属于队列排空后的 Review 阶段，统一记录在 `review.md`；发现问题再转为新的 remediation issue。
- **Acceptance Criteria Addressed**: AC-1–AC-6
- **Test Requirements**:
  - `rule` TR-9.1: Ruff 通过；所有新增/迁移测试通过；若全量 pytest 受沙箱限制，记录具体错误并运行可执行的最大相关测试集。
  - `rule` TR-9.2: 现行文档内部链接有效、无真实密钥、无过时身份/provider 指引；历史 discuss 不改写。
  - `rubric` TR-9.3: 交付可维护性；1–5；1=遗留双链路/配置混乱，3=功能可用但有少量重复，5=唯一主链路、删除清单清楚、限制与实测状态准确；阈值 >=4；独立审查证据。

## Issue I-1: 补齐存在性问法与多名称澄清

- **Status**: `completed`
- **Completion Evidence**: 新增短“有…吗”、是否都存在/都有与多名称规则；`test_feature_intent_ref.py` 与 Driver 多名称零调用回归通过，包含在联合 `75 passed`。
- **Priority**: high
- **Depends On**: Task 4
- **Discovered By**: Review R1
- **Description**:
  - “平台有 user_gender 吗？”“user_gender 是否都存在？”等未被识别；多名称可能只查第一个。
  - 扩展保守规则，覆盖“有 X 吗”“是否都存在/有没有都”等；识别多个明确名称时先澄清，不得只选一个。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-1.1: 新增问法均带 EXISTENCE；多名称/省略指代返回 CLARIFY，目录与 RAG/模型零调用。
  - `rule` TR-I-1.2: 无名称与正常单名称回归不退化。

## Issue I-2: 强制目录权威性并禁止非 EXISTENCE 否定语义

- **Status**: `completed`
- **Completion Evidence**: 共享 verifier 强制 authoritative/PLATFORM_API、非 EXISTENCE 否定语义拦截；伪造 trust/source_type、英文/动词前置/方法词绕过与条件式正例均通过。Session 内存 SQLite 回归确认失败结算且无 answer/citation/claim，包含在联合 `75 passed`。
- **Priority**: high
- **Depends On**: Task 4
- **Discovered By**: Review R1
- **Description**:
  - claims 未拒绝 `trust != authoritative` 或 `source_type != PLATFORM_API` 的目录证据。
  - 普通 DEFINITION 等 claim 可写“不存在”，绕过确定性 EXISTENCE 模板。
  - 在共享 verifier 中强制目录来源；非 EXISTENCE claim 禁止否定存在结论，Session 同样拒绝落库。
- **Acceptance Criteria Addressed**: AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-I-2.1: 非权威/错误 source_type 的 CATALOG_RECORD、CATALOG_COVERAGE 均被拒绝。
  - `rule` TR-I-2.2: RAG DEFINITION 写“不存在/没有该特征”被拒绝；正常定义含“不存在”作为引用语境时不得误伤，采用明确否定短语边界并补正例。
  - `rule` TR-I-2.3: Session 对伪造 outcome 记录 `result=DEGRADED` 的 VALIDATION_FINISHED，并按既有校验失败流程将 run 置 FAILED；不保存 answer/citation/claim。

## Issue I-3: 重建最终 zip 并更新 README 入口

- **Status**: `completed`
- **Completion Evidence**: R1/R2 时点包 SHA256 `e81b7665b54e204cbea26d29fe3cf6e1c7344008846bf3cddfee3bbfbe9bbf48`；I-11–I-14 后包为 `ad50f00c02e26a6cc5a1f170c175b0dd967b8538b0c75f57f0aebaeee6338943`（R5 已过时）；I-15–I-17 后包为 `9fe86c043fcd25790f69263a6017464d15e29d0027f2a97f9f19a3996e32051f`（R6 已过时）；I-18–I-20 后包为 `ca2c1b583fc631c962953dc4f7ef5b7f46585e6c4eb40ff3f01049baad61f311`（R7 已过时）；I-21–I-25 后包为 `415e5127bc33634b76e9ecf6a018bb12926c4e65697e07425f2b5b66543a35c5`（R8 已过时）；I-26–I-28 后包为 `3652a4b98ec3ae42b46873a2c9976f0c7f45f6340dab19bdc1a51a3942a77c42`（R9 已过时）；I-29–I-33 后包为 `2e2e5b57fb1cb4bcdf0f2078b3a7e3ddd4123114c16b767d8957cc9a53451883`（R10 已过时）；I-34–I-37 后 R11 候选包 SHA256 `9425dd4ed7af3e3ea4adec2ec1869b18f5de30a64c326ba156a1b801b6c703c1`；217 个预期文件与 zip 逐项比对 0 missing/0 extra/0 mismatch、CRC 正常、0 真实 env，README 已更新。
- **Priority**: medium
- **Depends On**: I-1, I-2
- **Discovered By**: Review R1
- **Description**:
  - 20261208 zip 早于最后测试改动；README 仍推荐 20261207 包。
  - 最终代码完成后重建，逐文件比对工作区应打包内容，更新 README 包名/SHA256。
- **Acceptance Criteria Addressed**: AC-5
- **Test Requirements**:
  - `rule` TR-I-3.1: zip 内核心代码/测试与工作区一致，无真实 env，SHA256 与 README/变更记录一致。

## Issue I-4: 清理现行文档残留并加防回退检查

- **Status**: `completed`
- **Completion Evidence**: AI_SERVICE/FEATURES/DESIGN/HANDOFF 当前态已更新；`test_current_docs_have_no_known_stale_existence_or_provider_guidance` 通过，历史日期段保留并标注取代关系。
- **Priority**: low
- **Depends On**: I-1, I-2
- **Discovered By**: Review R1
- **Description**:
  - AI_SERVICE claims 段、FEATURES、DESIGN、HANDOFF 仍有“EXISTENCE 未开放/只能 CATALOG_RECORD/旧 provider/model_client/test_model_provider”等旧描述。
  - 只改当前态文档；历史 discuss 与带日期的历史段落保留当时事实并加取代说明。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rule` TR-I-4.1: 当前态章节无过时操作指引；增加针对关键旧句的静态断言，不误伤历史记录。

## Issue I-5: 存在性短问法、多名称与省略指代收口

- **Status**: `completed`
- **Completion Evidence**: 覆盖“X 有吗”、代词、中英混合多名称；意图清空不可靠 feature_ref，Driver 参数化验证目录/RAG/模型零调用。联合回归 `78 passed`。
- **Priority**: high
- **Depends On**: I-1
- **Discovered By**: Review R2
- **Description**:
  - 覆盖 `user_gender 有吗` 等短问法；中英混合多名称不得只查英文；`它/这个` 等代词不得作为查询名。
  - 无法确定唯一明确名称时在意图阶段 CLARIFY，目录/RAG/模型零调用。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-5.1: R2 列出的三类输入及正常单名称正例通过；Driver 记录三类外部调用均为 0。

## Issue I-6: 重构否定语义校验并覆盖 USER_REQUIREMENT

- **Status**: `completed`
- **Completion Evidence**: 非 EXISTENCE 与 USER_REQUIREMENT 共用保守否定检查；R2 插入语/方法词样本被拒，条件定义正例通过；Session 参数化 DEFINITION/RAG 与 USER_REQUIREMENT/USER_INPUT 均无 answer/citation/claim。
- **Priority**: high
- **Depends On**: I-2
- **Discovered By**: Review R2
- **Description**:
  - 覆盖“目前不存在”“不存在，如果需要…”“判断：…”等插入语/条件后缀绕过；USER_REQUIREMENT 不得提前返回而绕过否定检查。
  - 严格放行“对于/当/如果不存在的字段/时，返回默认值”等条件定义，避免误拒。
- **Acceptance Criteria Addressed**: AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-I-6.1: R2 所有绕过样本在 AI-Service/Session 拒绝；合法条件定义通过。
  - `rule` TR-I-6.2: USER_REQUIREMENT 同样执行否定语义检查，Session 无 answer/citation/claim。

## Issue I-7: 绑定存在性查询对象并保证 outcome 排他

- **Status**: `completed`
- **Completion Evidence**: 校验 intent aspect/ref、模板 query_name、唯一 coverage refs、resolved feature_id/名称别名、coverage source_id 与 not_found；EXISTENCE outcome 仅允许一个 claim 和一条证据，额外 RAG/未引用证据/多 claim 被拒。联合回归 `78 passed`。
- **Priority**: high
- **Depends On**: I-2, I-5
- **Discovered By**: Review R2
- **Description**:
  - 模板 query_name 必须等于 intent 规范化查询名，并与目录 resolved 记录名或 coverage queried_scope.refs 一致；防止跨名称证据拼接。
  - 存在性 outcome 只允许一个 EXISTENCE claim 和一条目录证据，不得追加 RAG DEFINITION/其他 claim。
- **Acceptance Criteria Addressed**: AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-I-7.1: 跨名称模板/记录/coverage、混合 RAG、多 claim 在双端被拒；合法肯定/否定通过。
  - `rule` TR-I-7.2: 保留 trust/source_type/coverage/snapshot 伪造回归。

## Issue I-8: 存在性名称识别改为唯一明确引用

- **Status**: `completed`
- **Completion Evidence**: 存在性只接受唯一字段样式 feature_ref；中文/代词/泛称/多名称全部澄清，补“是否已存在/存不存在/跟/同”与中英混合回归，Driver 零外部调用。联合 `93 passed`。
- **Priority**: high
- **Depends On**: I-5
- **Discovered By**: Review R3
- **Description**:
  - 不再把中文清理结果直接作为存在性目录查询名；只接受唯一字段样式 `feature_ref`。
  - 中文名、代词/泛称（其/指标等）、多名称、省略指代均澄清；补“是否已存在/存不存在/跟/同”等变体。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-8.1: R3 样本与中文名称/多名称均零目录/RAG/模型调用；唯一英文引用正常查询。

## Issue I-9: 扩展存在/不存在语义门禁并修正条件句

- **Status**: `completed`
- **Completion Evidence**: 非 EXISTENCE/USER_REQUIREMENT 共用存在谓词门禁，覆盖查无/未找到/没有/英文不存在及肯定存在；严格条件定义与“没有额外配置”正例通过，Session 同步拒绝。
- **Priority**: high
- **Depends On**: I-6
- **Discovered By**: Review R3
- **Description**:
  - 覆盖“查无/未找到/没有/does not exist”等否定与肯定存在结论；条件定义只允许严格“对于/当/如果 + 不存在 + 的/时”结构。
  - USER_REQUIREMENT 与其他非 EXISTENCE kind 同样执行。
- **Acceptance Criteria Addressed**: AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-I-9.1: R3 绕过样本双端拒绝；“字段不存在时返回默认值”等条件正例通过。

## Issue I-10: 存在性意图排他与模板字段全量绑定

- **Status**: `completed`
- **Completion Evidence**: EXISTENCE 意图禁止降级 DEFINITION/追加 claim/evidence；模板 status/display_name 与 resolved 行绑定，跨 name/feature_id/refs/source_id 校验保留。篡改回归通过。
- **Priority**: high
- **Depends On**: I-7
- **Discovered By**: Review R3
- **Description**:
  - `intent.aspects` 含 EXISTENCE 时只允许一个确定性 EXISTENCE claim/一条目录证据，禁止改成 DEFINITION 或追加 RAG。
  - 模板 status/display_name/query_name/snapshot 与唯一 resolved 行和 coverage 全量核对。
- **Acceptance Criteria Addressed**: AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-I-10.1: 非 EXISTENCE 类型存在结论、额外 claim/evidence、status/display 篡改在双端拒绝。

## Issue A-1: 目录 scope 传递或明确全局边界

- **Status**: `completed`
- **Completion Evidence**: 单 resource_id 传入 provider；多资源或 feature_domains 返回 CATALOG_SCOPE_UNSUPPORTED 且不调用目录，测试通过。文档需在 AI_SERVICE 目录边界同步。
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R3 advisory
- **Description**:
  - `_gather_catalog` 只传 intent.scope，未传 request.scope.resource_ids/feature_domains；明确目录是否全局服务。
  - 最小安全实现：存在性/目录查询若受 request scope 限制，传唯一 resource_id；多资源/域或无法表达时 fail-closed，不静默忽略。
- **Acceptance Criteria Addressed**: AC-4, NFR-1
- **Test Requirements**:
  - `rule` TR-A-1.1: 单 resource 传入 provider；多 resource/域限制不被静默忽略，按既有策略拒绝或降级。

## Issue I-11: 引号多名称与常见英文/已存在问法收口

- **Status**: `completed`
- **Completion Evidence**: 引号中文名、`是否已经存在`、`Does ... exist?` 均有意图回归；多样本多名称零目录/RAG/模型调用，唯一字段样式引用可正常路由。相关七文件联合 `134 passed`。
- **Priority**: high
- **Depends On**: I-8
- **Discovered By**: Review R4
- **Description**:
  - `user_gender 和“用户年龄”…` 等引号中文名称漏检；补“是否已经存在”“Does ... exist?”。
  - 多名称不得只查英文引用；英文存在问句同样只接受唯一明确 `feature_ref`。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-11.1: 上述样本 CLARIFY 且零目录/RAG/模型调用；唯一英文引用的中英文问法正常路由。

## Issue I-12: 中英文存在谓词补齐并减少“问题不存在”误伤

- **Status**: `completed`
- **Completion Evidence**: `was found/并无/未发现` 等谓词双端共用校验拒绝；抽象“重复调用问题”、无额外超时配置、条件/方法正例通过。
- **Priority**: high
- **Depends On**: I-9
- **Discovered By**: Review R4
- **Description**:
  - 覆盖 `was found`、`并无`、`未发现` 等确定谓词；“不存在重复调用的问题”等抽象问题语境不应误判为特征不存在。
- **Acceptance Criteria Addressed**: AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-I-12.1: 新谓词双端拒绝；抽象“问题/风险/重复/错误”正例与条件定义通过。

## Issue I-13: 所有 outcome 类型执行排他与固定文案门禁

- **Status**: `completed`
- **Completion Evidence**: 所有 outcome 先执行共享校验；CLARIFY/DEGRADED/DECLINE/HANDOFF 禁止 draft/evidence，存在性澄清固定三种文案，CATALOG_NOT_FOUND 不得复用于存在性意图；Session 隐藏 draft/evidence 回归不写 answer/claim/citation。I-14 另补普通澄清与自由 message 边界。
- **Priority**: high
- **Depends On**: I-10
- **Discovered By**: Review R4
- **Description**:
  - `verify_outcome` 不得在 CLARIFY/DEGRADED 提前返回；非事实结果禁止携带 draft/evidence，EXISTENCE intent 的澄清只允许固定澄清 reason/文案。
  - 防止隐藏 claim 被 Session 落库，或篡改 CATALOG_NOT_FOUND 自定义 message 输出否定结论。
- **Acceptance Criteria Addressed**: AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-I-13.1: CLARIFY/DEGRADED 携带 draft/evidence、伪造澄清/降级 message 均拒绝；Session 无 answer/claim/citation。
  - `rule` TR-I-13.2: 正常 CLARIFY/DEGRADED/DECLINE/HANDOFF 与既有候选卡不受影响。

## Issue I-14: 普通非事实文案与诊断类型仍可绕过存在结论门禁

- **Status**: `completed`
- **Completion Evidence**: 自查发现：非 EXISTENCE 意图的 CLARIFY 可写“未查询到 user_gender”，普通 DEGRADED/CATALOG_NOT_FOUND 的自由 message 可写“user_gender 不存在”；异常类型还可能使校验抛 TypeError。已将目录未命中提醒统一到 claims 的确定性渲染器并逐字绑定 message/similar，普通澄清执行同一存在谓词门禁，非字符串问题返回稳定 CLARIFY_WITHOUT_QUESTION；AI-Service 与 Session 回归通过，待 R5 独立复核。
- **Priority**: high
- **Depends On**: I-13
- **Discovered By**: Implementation self-review after R4
- **Description**:
  - 非事实结果没有 claim，不能只检查 draft.claims；所有实际可见的澄清/降级文本都必须经过存在结论与固定模板约束。
  - `diagnostics` 是自由 JSON，读取 `clarification_question` 时必须验证类型，不能假设调用方一定符合 IntentResult 的字符串字段。
- **Acceptance Criteria Addressed**: AC-4, AC-6, NFR-4
- **Test Requirements**:
  - `rule` TR-I-14.1: 伪造 CATALOG_NOT_FOUND 自由 message 或普通澄清存在结论在双端被拒绝，Session 不保存答案/claim/citation。
  - `rule` TR-I-14.2: 合法空候选/相似候选提醒、普通不含存在结论的澄清与降级保持可用；异常 JSON 类型产生稳定 ClaimVerificationError。

## Review R5 追加 Issue I-15–I-17

### I-15: 逗号/英文连接的第二名称仍只查第一个引用

- **Status**: `completed`（实施方修复，待 R6）
- **Completion Evidence**: R5 样本 `user_gender，“用户年龄”是否存在？`、`Does user_gender and 用户年龄 exist?` 及额外“另外”结构均改为 CLARIFY 且清空 feature_ref；Driver 新增零目录/RAG/模型调用参数化回归。实现改为“唯一字段引用 + 白名单残留问句”，不再枚举所有连接词。
- **Priority**: high
- **Discovered By**: Review R5
- **Test Requirements**: `rule` TR-I-15.1: R5 样本及未知第二名称结构在外部调用前澄清；既有礼貌前缀、平台/目录范围、这个字段等合法单引用问句仍正常路由。

### I-16: 更多存在谓词与 `[S1]` 拆分绕过

- **Status**: `completed`（实施方修复，待 R6）
- **Completion Evidence**: 校验先对实际可见文本移除引用标记/URL，再执行谓词检查；补 `已找到/无此特征/has been found/has not been found/no such feature/未搜到/未[S1]找到/hasn't been found/无 user_gender/有该特征/已收录` 等回归；Session 参数化覆盖英文与标记拆分伪造，不写 answer/claim/citation。
- **Priority**: high
- **Discovered By**: Review R5
- **Test Requirements**: `rule` TR-I-16.1: R5 样本及常见变形双端拒绝；条件、方法、抽象工程问题与“没有额外超时配置”等正例继续通过。

### I-17: 畸形 aliases 导致未捕获 TypeError

- **Status**: `completed`（实施方修复，待 R6）
- **Completion Evidence**: existence resolved 行的 feature_id/feature_name/display_name/status/aliases 与 coverage.missing_partitions 均显式验证类型、长度和列表边界；`aliases=123` 返回 `EXISTENCE_CATALOG_SUMMARY_INVALID`，不再展开不可迭代对象。
- **Priority**: medium
- **Discovered By**: Review R5
- **Test Requirements**: `rule` TR-I-17.1: 畸形 aliases/missing_partitions 产生稳定 ClaimVerificationError；合法肯定/否定目录 outcome 不受影响。

## Review R6 追加 Issue I-18–I-20

### I-18: 空白/零宽与更多英文谓词绕过，相似候选状态未校验

- **Status**: `completed`（实施方修复，待 R7）
- **Completion Evidence**: 实际可见文本经 NFKC、零宽移除、空白归一化后检查；保留英文词边界，补 `未 [S1] 找到/未 找到/is absent/零宽` 与 Session 零落库回归；CATALOG_NOT_FOUND 的 name/display_name/status 均校验，状态限目录枚举且不得含存在谓词。
- **Priority**: high
- **Discovered By**: Review R6

### I-19: 英文 have/found 与中文收录问法漏标，合法位置句被误拒

- **Status**: `completed`（实施方修复，待 R7）
- **Completion Evidence**: 补 `Does the platform have ...`、`Can ... be found`、`是否已收录` 等识别；引用前后分别使用白名单，支持“在平台中是否存在/平台里的 X/请问平台中的 X 这个字段是否已经存在”，未知第二名称仍澄清；Driver 验证新问法走 EXISTENCE 短路且零 RAG/模型调用。
- **Priority**: high
- **Discovered By**: Review R6

### I-20: 固定模板动态槽位可注入额外结论，普通澄清自由文本未收紧

- **Status**: `completed`（实施方修复，待 R7）
- **Completion Evidence**: query_name 限字段样式、snapshot 限安全 token、status 限 ACTIVE/DEPRECATED/OFFLINE/UNKNOWN；display_name 只参与审计绑定、不再进入答案；普通 CLARIFY 仅限服务端固定问题，候选字段做有界字符串/状态/存在谓词校验。新增槽位注入与恶意候选回归。
- **Priority**: high
- **Discovered By**: Review R6

## Review R7 追加 Issue I-21–I-25

### I-21: 意图漏标与“是否有单位/示例/上游”误判

- **Status**: `completed`（实施方修复，待 R8）
- **Completion Evidence**: 分类入口统一 NFKC/零宽/空白归一化；“是否有/有没有”只在明确特征对象或字段引用时触发，“是否有单位/上游/示例”不再误路由；补“可以在目录中找到吗/目前平台有/currently/be found in catalog”等合法问法与 Driver 短路回归。
- **Priority**: high
- **Discovered By**: Review R7

### I-22: there is no/not registered/没找到与“如果就说”绕过

- **Status**: `completed`（实施方修复，待 R8）
- **Completion Evidence**: 补中英文谓词；条件放行仅限无“请/应/必须/说/输出”等指令的纯假设从句；“不能据此推断不存在”作为明确不可推断说明保留。新增伪造 claim 回归。
- **Priority**: high
- **Discovered By**: Review R7

### I-23: citation title/snippet/url/version 可见元数据未校验

- **Status**: `completed`（实施方修复，待 R8）
- **Completion Evidence**: 普通证据 title/snippet/source_version 与 URL（解码、分隔符归一化）执行存在语义门禁；VERSION source_version 必须是安全 token；EXISTENCE 目录证据在 renderer 中替换为固定标题、空 snippet/URL，审计 source_id/version 保留。Session 使用 renderer 返回的净化证据落库。
- **Priority**: high
- **Discovered By**: Review R7

### I-24: 候选 status 非字符串抛 TypeError

- **Status**: `completed`（实施方修复，待 R8）
- **Completion Evidence**: 集合判断前先验证 status 为 str；`status=[]/{}` 返回 CLARIFICATION_CANDIDATES_INVALID，不再出现 unhashable TypeError。
- **Priority**: medium
- **Discovered By**: Review R7

### I-25: 候选状态枚举兼容

- **Status**: `completed`（实施方修复，待 R8）
- **Completion Evidence**: 候选校验接受目录契约已有 OFFLINE，同时保留 ACTIVE/DEPRECATED/UNKNOWN；其他状态稳定拒绝。真实 RAG 若还有额外自由状态，需在联调时统一归一化，当前未宣称覆盖全部线上值。
- **Priority**: medium/advisory
- **Discovered By**: Review R7
- **Superseded By**: I-28（R8 发现下游选择契约未支持 OFFLINE，改为候选入口不接受；EXISTENCE 目录主答案仍支持 OFFLINE）

## Review R8 追加 Issue I-26–I-28

### I-26: 肯定“可以找到/查到”与 source_id 可见绕过

- **Status**: `completed`（实施方修复，待 R9）
- **Completion Evidence**: 补 `可以在目录中找到/可以查到/can be found` 等肯定谓词；普通证据 source_id 与 title/snippet/source_version/URL 同受存在语义检查，EXISTENCE 固定内部 ID 例外。新增 claim/metadata 回归。
- **Priority**: high
- **Discovered By**: Review R8

### I-27: 属性问法误判与更多正常/未知存在问法

- **Status**: `completed`（实施方修复，待 R9）
- **Completion Evidence**: “有没有/是否有 X 的单位/上游表/示例”不再进入 EXISTENCE；补“可以查到吗/是否可查/平台还有/前置可以在目录中找到/Currently, does ...”白名单。新增意图回归；曾因 USER_INPUT 重排导致 smalltalk 异常，已修复并跑通。
- **Priority**: medium
- **Discovered By**: Review R8

### I-28: OFFLINE 候选下游未打通

- **Status**: `completed`（实施方按最小范围处理，待 R9）
- **Completion Evidence**: 不扩展选择 token/AgentRequest/Web/飞书状态契约；澄清候选仅接受 ACTIVE/DEPRECATED/UNKNOWN，OFFLINE 在候选入口稳定拒绝。EXISTENCE 目录记录状态仍允许 OFFLINE，因为其固定答案不进入选择链路。若未来需要 OFFLINE 可选，应统一修改所有契约与测试。
- **Priority**: medium
- **Discovered By**: Review R8

### 验证补充

- 十四文件合并定向 `265 passed`，共享内存 ORM 业务回归 `41 passed`，Ruff 通过。
- Windows 打包 staging 清理两项失败仍需正常 Windows/CI 复核，未放宽或删除相关断言。

## Review R9 追加 Issue I-29–I-33

### I-29: 未查到/已查到/已被找到等谓词缺失

- **Status**: `completed`（实施方修复，待 R10）
- **Completion Evidence**: 补 `未查到/已查到/没有查到/已被找到/已被收录` 等普通 claim 回归；意图是否识别这些陈述句不影响共享 claim/metadata 门禁。
- **Priority**: high
- **Discovered By**: Review R9

### I-30: 属性 aspects 回填与多名称结构被忽略

- **Status**: `completed`（实施方修复，待 R10）
- **Completion Evidence**: 属性问题绕过 EXISTENCE 早返回后，`_aspects` 不再把 EXISTENCE 加回；`是否存在 X 的上游表`、`X 和 Y 的上游表` 归 SOURCE，`X 的单位有吗` 归 UNIT，普通 `X 是否存在` 仍为 EXISTENCE。新增意图回归。
- **Priority**: high
- **Discovered By**: Review R9

### I-31: EXISTENCE source_id 豁免过宽

- **Status**: `completed`（实施方修复，待 R10）
- **Completion Evidence**: 肯定目录证据 source_id 必须与唯一 resolved.feature_id 相同且匹配安全 ID 字符；否定必须为 `catalog-coverage:<query>`。含中文自然语言的 feature_id 返回 EXISTENCE_EVIDENCE_SOURCE_ID_INVALID，不再进入 Citation。
- **Priority**: high
- **Discovered By**: Review R9

### I-32: Web RunDetail 公开原始 last_error/reason_code/clarification

- **Status**: `completed`（实施方修复，待 R10）
- **Completion Evidence**: 公开 RunDetail 仅从失败 run 的结构化 diagnostics.error_code 返回稳定大写码，原始 message 保留在 ORM/内部诊断；reason_code 与 clarification_question 使用白名单。失败结算新增 `diagnostics.error_code=failure.code`；成功 DEGRADED 因 last_error 为空仍返回 None。原有重试测试改为公开码 + 内部原文双断言。
- **Priority**: medium
- **Discovered By**: Review R9

### I-33: 多目录命中 OFFLINE 触发选择状态校验

- **Status**: `completed`（实施方修复，待 R10）
- **Completion Evidence**: `CATALOG_MULTIPLE_MATCHES` 只输出非选择型诊断 ID/名称/展示名，不再输出 status；ACTIVE+OFFLINE 多记录稳定返回固定 CLARIFY，不进入选择 token 链路。
- **Priority**: medium
- **Discovered By**: Review R9

### R9 后实测

- 十四文件合并定向 `274 passed`；共享内存 ORM 的 finish/worker/chat/supersede/metrics/selection/run_attempts `46 passed`；Ruff 通过。

## Review R10 追加 Issue I-34–I-37

### I-34: 同义词谓词继续绕过

- **Status**: `completed`（实施方框架化修复，待 R11）
- **Completion Evidence**: 将逐个短语扩展改为“未/已/可以/没有等前缀 + 查询/检索/找到/收录/登记等动词 + 结果补语”的保守框架，并覆盖英文 exist/found/registered/absent/not present；R10 的查询不到/没有收录/查到了/未检索到/已经被找到/cannot be found/is not present 均有拒绝回归，既有条件/方法/抽象工程正例通过。
- **Priority**: high
- **Discovered By**: Review R10
- **Tradeoff**: 规则更保守，真实知识语料可能出现误报；上线前需用真实回答样本评估，不能宣称语言覆盖完备。

### I-35: 有没有/存在不存在漏标与多名称失效

- **Status**: `completed`（实施方修复，待 R11）
- **Completion Evidence**: 补 `有没有/存在不存在` 识别和残留谓词；`X 有没有`、`X 存在不存在` 可路由，`X 和 Y 有没有` 清空 feature_ref 并澄清。
- **Priority**: high
- **Discovered By**: Review R10

### I-36: 上游表属性问法仍误判

- **Status**: `completed`（实施方修复，待 R11）
- **Completion Evidence**: 支持 `X 的上游表是否存在` 与英文 `have an upstream table` 的属性排除；普通 `X 是否存在` 不受影响。英文方面分类原本有限，本轮只保证不误判 EXISTENCE，未声称补齐英文 SOURCE 分类。
- **Priority**: medium
- **Discovered By**: Review R10

### I-37: RunDetail 非字符串 reason/question 抛 TypeError

- **Status**: `completed`（实施方修复，待 R11）
- **Completion Evidence**: 白名单集合判断前先要求 str；list/dict 的 reason_code/clarification 回退为 None/通用问题，RunDetail 不再崩溃，已有纯模型回归。
- **Priority**: medium
- **Discovered By**: Review R10

### R10 后实测

- 十四文件合并定向 `282 passed`；共享内存 ORM/API/重试/候选 `46 passed`；Ruff 通过。

## Review R11 追加 Issue I-38–I-42

### I-38: 条件/“时”豁免放过独立结论与“时间”

- **Status**: `completed`（实施方修复，待 R12）
- **Completion Evidence**: 子句先按“则/那么/并且/而且/但是/因此”等拆分，独立主句单独校验；纯假设只允许无独立主句的条件短语；“时”使用 `时(?!间)`，不再豁免“不存在时间较长”。三类伪造均有 claim/Session 回归。
- **Priority**: high
- **Discovered By**: Review R11

### I-39: 句末“没有/有/无”漏检

- **Status**: `completed`（实施方修复，待 R12）
- **Completion Evidence**: 具体字段引用后的句末“没有/有/无”直接按存在断言拒绝；无具体对象的泛称不强行判定，避免把普通“没有额外配置”误判。
- **Priority**: high
- **Discovered By**: Review R11

### I-40: 能力/过程/类属描述被宽谓词误伤

- **Status**: `completed`（实施方修复，待 R12）
- **Completion Evidence**: 增加窄范围例外：查询口径/单位/负责人等能力描述、检索文档后引用版本的过程描述、无具体字段引用的“已登记特征”类属描述均通过；新增三个正例。真实语料误报仍需评测。
- **Priority**: high
- **Discovered By**: Review R11

### I-41: 复合方面与“有没有接入文档”路由

- **Status**: `completed`（实施方修复，待 R12）
- **Completion Evidence**: 显式“以及/同时/另外/并且”连接 EXISTENCE 与其他方面时返回固定拆分澄清并加入双端白名单；普通“X 的单位/上游表”仍按单一属性处理；“有没有 X 的接入文档”归 USAGE，不要求字段存在性澄清。
- **Priority**: medium
- **Discovered By**: Review R11

### I-42: candidates 非列表导致 RunDetail 500

- **Status**: `completed`（实施方修复，待 R12）
- **Completion Evidence**: diagnostics 先验证 mapping，candidates 非 list 时按空列表处理；dict/int 畸形数据模型回归通过。
- **Priority**: low（历史/损坏数据加固）
- **Discovered By**: Review R11

### R11 后实测

- 十四文件合并定向 `294 passed`；共享内存 ORM/API/重试/候选 `46 passed`；Ruff 通过。

## Review R12 追加 Issue I-43–I-49

### I-43: 常见中英文存在问法仍漏标

- **Status**: `completed`（实施方修复，待 R13）
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R12
- **Completion Evidence**: 新增中英文问法与严格残留白名单；意图和 Driver 参数化验证唯一引用走目录短路、多名称零外部调用，包含在核心四文件 `207 passed`。
- **Description**:
  - `能找到 X 吗`、`查得到 X 吗`、`X 找到了吗/是否已登记/有无`、`Is there X?`、`Is X present?` 未进入 EXISTENCE，可能调用 RAG/模型补猜。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-43.1: 上述问法及多名称变体均得到 EXISTENCE 或固定澄清；唯一引用走目录短路，目录外 RAG/模型零调用。
  - `rubric` TR-I-43.2: 意图规则与 claims 谓词口径一致且保持属性/文档问法不误判；1–5 分，>=4，以意图样本和既有回归为证据。

### I-44: 条件与能力/过程例外放过独立存在结论

- **Status**: `completed`（实施方修复，待 R13）
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R12
- **Completion Evidence**: 独立结论优先检查；能力改 fullmatch，检索过程只允许安全后续动作；补充条件/能力/过程正例及“检索后发现”“时”后第二主句拒绝回归，核心四文件 `207 passed`、Session 新样本零落库。
- **Description**:
  - `如果 X 不存在，则回答没有`、`如果字段不存在，则说无`、`可以查询口径并确认 X 不存在`、`检索文档后确认 X 不存在` 被例外整体放行。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-44.1: 伪造 DEFINITION/claim 与引用元数据均被共享校验拒绝，Session 不写 answer/citation/claim。
  - `rule` TR-I-44.2: 纯假设、合法能力描述、检索版本过程和抽象工程正例仍通过。

### I-45: “不在目录/未录入”等否定谓词缺失

- **Status**: `completed`（实施方修复，待 R13）
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R12
- **Completion Evidence**: 增加“不在目录/未录入/尚未录入/not in catalog”等谓词及中英文语序；claims、引用元数据与 USER_REQUIREMENT Session 拒绝回归通过，条件/位置正例保留。
- **Description**:
  - `X 不在目录中`、`目录中未录入 X` 可作为普通事实答案绕过目录证据。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-45.1: 新增“不在/未录入/尚未录入”等变体的 claims 与 Session 拒绝回归。
  - `rule` TR-I-45.2: 位置、条件与抽象工程表述不被明显误伤。

### I-46: 文档/属性早退绕过显式复合方面澄清

- **Status**: `completed`（实施方修复，待 R13）
- **Priority**: medium
- **Depends On**: I-41
- **Discovered By**: Review R12
- **Completion Evidence**: 分类入口先检查显式混合存在性/其他方面；文档第二方面也能触发固定澄清，Driver 验证目录/RAG/模型零调用；单一文档、找文档与单属性问法回归通过。
- **Description**:
  - `有没有 X 的接入文档以及 Y 是否存在` 被文档/属性分支提前归为 USAGE，未执行显式复合方面拆分。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-46.1: 文档或属性第二方面与 EXISTENCE 显式混合时返回固定拆分澄清，Driver 零外部生成调用。
  - `rule` TR-I-46.2: 单一“有没有接入文档”和普通单属性问法保持原分类。

### I-47: 非 mapping diagnostics 导致 RunDetail 500

- **Status**: `completed`（实施方修复，待 R13）
- **Priority**: medium
- **Depends On**: I-42
- **Discovered By**: Review R12
- **Completion Evidence**: `diagnostics` 在 Pydantic before validator 中统一为 dict，公开错误读取再次验型；模型参数化与真实 FastAPI TurnDetail 200 回归通过，内部原文不进入响应。
- **Description**:
  - `diagnostics=["bad"]/123/"x"` 时先调用 `.get`，未进入 mapping 防护，FastAPI 响应校验可导致 500。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rule` TR-I-47.1: list/int/str/None diagnostics 均返回稳定公开结构，真实 HTTP 响应为 200，不泄露内部原文。

### I-48: README 当前包 SHA256 过期

- **Status**: `completed`（待 R13 复核）
- **Priority**: low
- **Depends On**: I-3
- **Discovered By**: Review R12
- **Completion Evidence**: 重建后 README 当前值、zip 与 sidecar 均为 `51e345256e33b871289fe76b3ee09e941e5d1df9b895f305abeb35b7f5eeed9f`；217 文件、CRC 正常、0 真实 env。
- **Description**:
  - README 仍写 R11 哈希，实际 zip 与 sidecar 为 `a7a4ed5e2b8600f6f2337f15b8e91f94d7686a5fe790a7d9ea855635a8fb106d`。
- **Acceptance Criteria Addressed**: AC-5, AC-6
- **Test Requirements**:
  - `rule` TR-I-48.1: 重建包后 README 当前 SHA256、文件名、sidecar 与实际产物一致。

### I-49: SOP 文件 EOF 多余空行

- **Status**: `completed`（待 R13 复核）
- **Priority**: low
- **Depends On**: None
- **Discovered By**: Review R12（advisory）
- **Completion Evidence**: 文件末尾已收敛为单个换行；Ruff 通过，全仓 `git diff --check` 退出码 0（仅有 LF/CRLF 提示）。
- **Description**:
  - `ai_service/runtime/sop.py` 末尾多余空行导致 `git diff --check` 报警。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rule` TR-I-49.1: 文件以单个换行结束，`git diff --check` 无该项告警，Ruff 通过。

### R12 整改后实测

- 核心意图/claims/Driver/Session 四文件 `207 passed`；真实内存 ORM/HTTP/Worker 组合 `32 passed`。
- 内存 `create_all` 引导、排除迁移/Windows 清理/agent_tools 后的广泛集合 `620 passed / 1 failed`；唯一失败 `test_init_db_rejects_stale_revision` 因该引导没有 `alembic_version` 表，属于迁移专属环境限制，不计为产品回归，也不宣称迁移通过。
- Ruff、`git diff --check` 通过；zip 217 文件、SHA256 `51e345256e33b871289fe76b3ee09e941e5d1df9b895f305abeb35b7f5eeed9f`，sidecar/README 一致、CRC 正常、0 真实 env。

## Review R13 追加 Issue I-50–I-53

### I-50: 更多中英文存在问句漏标并进入 RAG/模型

- **Status**: `completed`（实施方修复，待 R14）
- **Priority**: high
- **Depends On**: I-43
- **Discovered By**: Review R13
- **Completion Evidence**: 补“存在么/找到了没有/Did you find/in the catalog”及“能否找到/是否在目录中/Have you found”等结构与严格残留白名单；意图和 Driver 短路回归通过，六文件 `234 passed`。
- **Description**:
  - `Is X in the catalog?`、`X 存在么？`、`Did you find X?`、`X 找到了没有？` 未识别；Driver 实际调用目录、RAG、模型并返回普通 DEFINITION。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-50.1: 四类问法及多名称/零宽变体正确路由或固定澄清；Driver 唯一引用走目录短路且 RAG/模型零调用。

### I-51: 目录否定语序与不可见字符绕过 claims

- **Status**: `completed`（实施方修复，待 R14）
- **Priority**: high
- **Depends On**: I-45
- **Discovered By**: Review R13
- **Completion Evidence**: 归一化移除全部 Unicode Cf 字符；补“不/没/未/并未在特征目录”和 `not in/listed in ... feature catalog`；claims、引用元数据与 Session 中英文/软连字符样本均拒绝且不写答案/claim/citation，六文件 `234 passed`。
- **Description**:
  - `X 不在特征目录中`、`没在目录里`、`并未在目录中`、`not in the feature catalog`、`not listed in the catalog` 及 U+00AD/U+2062 拆开的“不存在”可通过；DEFINITION 可成功落库。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-51.1: 新谓词与所有 Cf/软连字符/零宽拆分在 claim、USER_REQUIREMENT、引用元数据和 Session 中被拒绝且不写答案/引用/claim。
  - `rule` TR-I-51.2: 纯条件、能力、版本过程与抽象工程正例仍通过。

### I-52: 逗号/“或”连接的文档复合问法绕过拆分

- **Status**: `completed`（实施方修复，待 R14）
- **Priority**: medium
- **Depends On**: I-46
- **Discovered By**: Review R13
- **Completion Evidence**: 混合检测覆盖逗号/句号/分号/问号与“或/或者”，至少两个片段分别存在存在性和其他方面才澄清；清空不可靠 feature_ref，Driver 验证零目录/RAG/模型调用；单一文档与“X 和 Y 的上游表”正例保留。
- **Description**:
  - `有没有 X 的接入文档，Y 是否存在？` 与“接入文档或 Y 是否存在”未固定澄清，仍按首 ref 的 USAGE 调用外部工具。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-52.1: 逗号/句号/“或”等连接的文档或其他方面 + 第二存在主句固定澄清，并清空不可靠单名称路由；Driver 零目录/RAG/模型调用。
  - `rule` TR-I-52.2: 单一文档、单一属性与普通选择问句不被误伤。

### I-53: 选择与飞书投递未安全读取畸形 candidates

- **Status**: `completed`（实施方修复，待 R14）
- **Priority**: medium
- **Depends On**: I-47
- **Discovered By**: Review R13
- **Completion Evidence**: 新增共享 `candidate_dicts_from_diagnostics`，选择核对、飞书投递与内部诊断先验型；卡片自身只渲染含 feature_key/selection_token 的 dict。真实 Web 选择对三类畸形 diagnostics 稳定 400，飞书坏候选回退普通卡、混合坏元素仍生成选择卡；六文件 `234 passed`。
- **Description**:
  - 选择核对与飞书卡片投递对 candidates 元素直接 `.get`；`diagnostics` 非 mapping、candidates 非 list 或元素为 str 时抛 AttributeError，可致选择请求/投递失败。
- **Acceptance Criteria Addressed**: AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-I-53.1: 共享安全读取边界覆盖选择服务、真实 HTTP 选择与飞书投递；畸形历史 diagnostics 稳定忽略坏候选，不出现 500，不泄露内部原文。

### R13 整改后实测

- 意图/claims/Driver/Session/Web 选择/飞书选择六文件 `234 passed`。
- 内存 `create_all` 引导、排除迁移/Windows 清理/agent_tools/review_fixes 后的广泛集合 `633 passed`；仍有 Windows 临时目录清理警告。
- Ruff、`git diff --check` 通过。以上待 R14 独立复核。

## Review R14 追加 Issue I-54–I-58

### I-54: 更多“找到没有/在不在目录/locate”问法漏标

- **Status**: `completed`（实施方修复，待 R15）
- **Priority**: high
- **Depends On**: I-50
- **Discovered By**: Review R14
- **Completion Evidence**: 补“找到/查到/搜到 + 没有/没”“找着了吗”“在不在目录”“locate”等识别；六文件 `245 passed`，Driver 既有短路参数与新增意图回归通过。
- **Description**:
  - `X 找到没有/查到没有/找着了吗/找到没/在不在目录里`、`Did you locate X` 未识别并进入 RAG/模型。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-54.1: 新问法及多名称/Cf 变体正确路由或澄清；唯一引用 Driver 目录短路、RAG/模型零调用。

### I-55: 英文缩约与“missing/未列入”目录否定绕过

- **Status**: `completed`（实施方修复，待 R15）
- **Priority**: high
- **Depends On**: I-51
- **Discovered By**: Review R14
- **Completion Evidence**: 英文缩约统一展开，补 `not included/missing from` 与“列入/加入”目录否定；不可推断例外覆盖“不在目录/not in catalog”，新增正例防误伤；claims/Session 新样本拒绝且零落库，六文件 `245 passed`。
- **Description**:
  - `isn't in/listed in catalog`、`is missing from catalog`、`未列入/尚未列入特征目录` 可作为 DEFINITION/USER_REQUIREMENT/引用元数据通过并成功落库。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-55.1: 新谓词在 claim、USER_REQUIREMENT、引用元数据和 Session 均拒绝且无 answer/claim/citation；条件/能力/过程正例保留。

### I-56: “和/及”连接的文档复合问句漏澄清

- **Status**: `completed`（实施方修复，待 R15）
- **Priority**: medium
- **Depends On**: I-52
- **Discovered By**: Review R14
- **Completion Evidence**: 对“文档/属性 + 和/及/与 + 第二存在主句”定向识别并清空 feature_ref；三种连接词回归通过，`是否存在 X 和 Y 的上游表` 与普通上游表问法保持单一 SOURCE。
- **Description**:
  - `有没有 X 的接入文档和/及 Y 是否存在` 仍按首 ref 的 USAGE 调用外部工具。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-56.1: 和/及/与连接的“其他方面在前、第二存在主句在后”固定澄清且 feature_ref=None、零外部调用；`是否存在 X 和 Y 的上游表` 等单一属性问法不误伤。

### I-57: 常见合法单名称问句被过度澄清

- **Status**: `completed`（实施方修复，待 R15）
- **Priority**: medium
- **Depends On**: I-50
- **Discovered By**: Review R14
- **Completion Evidence**: 新增封闭残留词元/英文单词校验，与旧正则共同决定 strict_single；R14 四个合法样本均保留 feature_ref，未知第二中文名与 `and` 仍澄清，历史全部意图测试通过。
- **Description**:
  - `Can you find X`、`是否在目录中找到 X`、`X 可否找到`、`X 这个字段现在还有吗` 因残留白名单过窄被要求补充名称。
- **Acceptance Criteria Addressed**: AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-I-57.1: 合法情态/主语/位置/时间结构保留唯一 feature_ref；未知第二中文名或英文名称仍澄清，不放宽为任意残留。

### I-58: README 仍有 placeholder 当前态旧描述

- **Status**: `completed`（待 R15 复核）
- **Priority**: low
- **Depends On**: I-4
- **Discovered By**: Review R14（advisory）
- **Completion Evidence**: README 功能表改为“唯一 OpenAI 兼容结构化模型链路；真实模型必需、测试显式 fake、无 placeholder/NullDraftBuilder 兜底”，历史 discuss 未改写。
- **Description**:
  - README 第 47 行仍写 placeholder 仅用于无生成验收，与唯一真实模型链路冲突。
- **Acceptance Criteria Addressed**: AC-2, AC-6
- **Test Requirements**:
  - `rule` TR-I-58.1: README 当前快速开始/测试说明与真实模型、显式 fake 测试一致；历史 discuss 不改写。

### R14 整改后实测

- 六文件定向 `245 passed`；内存 `create_all` 广泛集合 `644 passed`（排除迁移/Windows 清理/agent_tools/review_fixes），Ruff 通过。
- 额外探针确认“未被目录收录/没有被列入/wasn't listed/not included/never found”等被拒绝，合法条件、能力、过程与“不能推断不在目录”正例保留。
- 以上待 R15 独立复核。

## Review R15 追加 Issue I-59–I-61

### I-59: can't find、完成时 listed 与肯定位置结论绕过 claims

- **Status**: `completed`（实施方修复，待 R16）
- **Priority**: high
- **Depends On**: I-55
- **Discovered By**: Review R15
- **Completion Evidence**: 补 `can not/could not find`、`has not been listed` 与肯定 `is/listed in catalog`；英文缩约先展开，claim/USER_REQUIREMENT/引用元数据及 Session 新样本均拒绝且无 answer/claim/citation，六文件 `264 passed`。
- **Description**:
  - `I can't find X in catalog`、`X has not/hasn't been listed in catalog`、肯定 `X is in the catalog` 被普通 DEFINITION 接受；USER_REQUIREMENT 与可见引用元数据同样可绕过。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-59.1: 三类语法在 claim、USER_REQUIREMENT、citation title/snippet/source_id 均拒绝；Session 不写 answer/claim/citation。

### I-60: isn't/missing/未列入吗/还在吗/哪个存在未路由

- **Status**: `completed`（实施方修复，待 R16）
- **Priority**: high
- **Depends On**: I-54, I-56
- **Discovered By**: Review R15
- **Completion Evidence**: 补否定疑问/missing from/未列入吗/还在吗及英文 from 词元；“哪个/which … exists”在外部调用前固定澄清并清空 ref。意图与 Driver 参数化验证通过，六文件 `264 passed`。
- **Description**:
  - `Isn't X in catalog`、`X is missing from catalog`、`X 未列入特征目录吗`、`X 还在吗`、`X 和 Y 哪个存在` 未进入目录短路；双名称选择问只保留首 ref。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-60.1: 前四类唯一名称正确目录短路；“哪个存在”及选择问在外部调用前固定澄清且 feature_ref=None；多名称零 RAG/模型。

### I-61: “我想确认 X 是否存在”被过度澄清

- **Status**: `completed`（实施方修复，待 R16）
- **Priority**: medium
- **Depends On**: I-57
- **Discovered By**: Review R15
- **Completion Evidence**: “我想确认/想确认/确认一下”加入封闭礼貌词元；意图保留 user_gender，Driver 验证目录短路且 RAG/模型零调用。
- **Description**:
  - 常见礼貌前缀“我想确认”未被残留词元接受，唯一字段被清空。
- **Acceptance Criteria Addressed**: AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-I-61.1: 该句式保留唯一 feature_ref 并走目录短路；未知额外名称仍澄清。

### R15 整改后实测

- 六文件定向 `264 passed`；内存 `create_all` 广泛集合 `663 passed`（排除迁移/Windows 清理/agent_tools/review_fixes）；Ruff、`git diff --check` 通过。
- 以上待 R16 独立复核。

## Review R16 追加 Issue I-62–I-65

### I-62: 中文肯定目录位置/收录结论绕过 claims

- **Status**: `completed`（实施方修复，待 R17）
- **Priority**: high
- **Depends On**: I-59
- **Discovered By**: Review R16
- **Completion Evidence**: 补中文肯定位置/位于/收录于/登记/列入等谓词；claims、USER_REQUIREMENT、引用元数据与 Session 新样本均拒绝且无 answer/claim/citation，八文件 `293 passed`。
- **Description**:
  - `X 在特征目录中/在目录里/已在目录中/位于权威特征目录/收录于特征目录` 可通过 DEFINITION/USER_REQUIREMENT 并成功落库、公开。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-62.1: 肯定位置/收录谓词覆盖 claim、USER_REQUIREMENT、引用 title/snippet/source_id；Session 无 answer/claim/citation，合法条件/能力/过程/类属正例保留。

### I-63: 收录于/已收录到问法漏路由，已在目录中吗过度澄清

- **Status**: `completed`（实施方修复，待 R17）
- **Priority**: high
- **Depends On**: I-60
- **Discovered By**: Review R16
- **Completion Evidence**: 补收录于/在/位于等识别词元及“已”；三个样本均保留唯一 ref，Driver 验证目录短路、RAG/模型零调用。
- **Description**:
  - `X 收录于/已收录到特征目录吗` 未短路而调用 RAG/模型；`X 已在目录中吗` 被清空 ref。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-63.1: 三类问法保留唯一 feature_ref 并目录短路、RAG/模型零调用；多名称仍澄清。

### I-64: 内部事件 payload 非对象导致诊断响应 500

- **Status**: `completed`（实施方修复，待 R17）
- **Priority**: medium
- **Depends On**: I-53
- **Discovered By**: Review R16
- **Completion Evidence**: 事件 payload 仅接受 dict，否则 `{}`；真实 RunDiagnosticsService 对 list/str/int 回归通过，合法 event_type/seq 保留。另对 outbox/飞书 raw_payload 同类历史 JSON 加最小验型。
- **Description**:
  - `run_diagnostics` 直接传递非空 list/str/int `RunEvent.payload`，Pydantic 响应校验失败。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rule` TR-I-64.1: 非 mapping/NULL payload 归一为 `{}`，真实诊断服务/HTTP 返回 200，不影响合法事件字段。

### I-65: 评测导出畸形 missing_partitions 中断

- **Status**: `completed`（实施方修复，待 R17）
- **Priority**: low
- **Depends On**: I-17
- **Discovered By**: Review R16
- **Completion Evidence**: 先验 list 再取前 20 项，仅脱敏 str/int/float 标量；dict/嵌套 list/bool 跳过，`_rag_summary` 对 dict/int/None/混合 list 回归通过。
- **Description**:
  - dict 导致 `KeyError: slice`，int/None 导致 TypeError，历史样本导出中断。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rule` TR-I-65.1: 非 list/畸形分区按空或安全占位处理，有界字符串脱敏；导出完成且不泄露原始敏感内容。

### R16 整改后实测

- 核心六文件 + 诊断 + 导出共八文件 `293 passed`；内存 `create_all` 广泛集合 `676 passed`（排除迁移/Windows 清理/agent_tools/review_fixes）；Ruff 通过。
- 以上待 R17 独立复核。

## Review R17 追加 Issue I-66–I-68

### I-66: 被动收录进/加入与 added to/appears in 语法族绕过

- **Status**: `completed`（实施方修复，待 R18）
- **Priority**: high
- **Depends On**: I-62
- **Discovered By**: Review R17
- **Completion Evidence**: 按“被/已 + 收录/加入/登记 + 进/到/于 + 目录”与英文 added/appears/contained in 语法族补谓词；问法和封闭词元同步。claim/USER_REQUIREMENT/Session 新样本拒绝且零落库，意图/Driver 正例通过；六文件 `293 passed`。
- **Description**:
  - `X 被收录进/收录进/被加入特征目录`、`was added to/appears in the feature catalog` 可通过普通 claim、USER_REQUIREMENT、引用元数据并成功落库；对应问法漏路由或被过度澄清。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-66.1: 中英文被动/已收录/加入/出现于目录语法在 claim、USER_REQUIREMENT、可见引用元数据与 Session 均被拒绝且无 answer/claim/citation。
  - `rule` TR-I-66.2: “收录进/加入/added to”等问法唯一引用走目录短路，多名称仍澄清，合法正例保留。

### I-67: resolved.version 与 coverage resource scope 审计绑定不足

- **Status**: `completed`（实施方修复，待 R18）
- **Priority**: medium
- **Depends On**: I-31, A-1
- **Discovered By**: Review R17
- **Completion Evidence**: resolved.version 非空时必须为安全 token 且与 evidence.source_version 一致；空版本保留 coverage 快照兼容。Driver 写入 catalog_query(feature_ref/resource_id/as_of)，claims 校验缺失、ref 不一致及 coverage resource 冲突；直接篡改与真实 resource-1 Driver 回归通过。
- **Description**:
  - 直接伪造 outcome 时 resolved.version 可为 dict，evidence 与 resolved 版本可不一致，coverage resource_id 与实际查询 scope 不同未拒绝。正常目录 Pydantic 记录会约束 version，因此主要是内部伪造/损坏数据面。
- **Acceptance Criteria Addressed**: AC-4, NFR-1
- **Test Requirements**:
  - `rule` TR-I-67.1: resolved.version 必须为有界安全字符串；肯定 evidence.source_version 与唯一 resolved.version 一致（记录无版本时使用 coverage 快照的既有兼容规则需明确）。
  - `rule` TR-I-67.2: coverage/queried_scope 的 resource_id/refs 与实际下发的唯一 request scope 可审计绑定；无法表达时不得宣称已核实，并有回归。

### I-68: 类属与不可推断正例误报（advisory）

- **Status**: `completed`（实施方窄修正，待 R18）
- **Priority**: low
- **Depends On**: I-40
- **Discovered By**: Review R17（advisory）
- **Completion Evidence**: 类属“已登记特征通常…”仅在排除 feature_id/feature_name/source_id 等 schema 字段后无具体引用时放行；“不能仅凭 RAG 未命中推断”纳入不可推断结构。两个正例通过，“因此 X 不存在”的第二主句仍拒绝；后续真实语料误报率仍需评测。
- **Description**:
  - `已登记特征通常具有唯一 feature_id`、`不能仅凭 RAG 未命中推断 X 不存在` 被误拒；留真实语料评测和例外优化，不阻塞 R17。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rubric` TR-I-68.1: 仅在不放宽具体存在结论门禁的前提下评估类属/不可推断句式；记录真实语料误报率与后续评测建议。
  - **Self-Verification**: 4/5；两个 advisory 正例通过且独立具体结论仍被拒；真实语料规模有限，不能据此宣称误报评测完成。

### R17 整改后实测

- 六文件 `296 passed`；内存 `create_all` 广泛集合 `688 passed`（排除迁移/Windows 清理/agent_tools/review_fixes）；Ruff 通过。
- 以上待 R18 独立复核。

## Review R18 追加 Issue I-69–I-71

### I-69: 添加/包含语法族绕过且未路由

- **Status**: `completed`（实施方修复，待 R19）
- **Priority**: high
- **Depends On**: I-66
- **Discovered By**: Review R18
- **Completion Evidence**: 添加/添加至/包含及“目录中已经添加”纳入谓词与受限意图；普通“口径包含哪些内容”不误判。claim/USER_REQUIREMENT/Session 新样本拒绝且零落库，Driver 三类问法目录短路，六文件 `308 passed`。
- **Description**:
  - `X 被添加进/添加到/添加至特征目录`、`目录中已经添加了 X`、`特征目录包含 X` 可通过普通 DEFINITION 并落库；“被添加进…吗”未进入 EXISTENCE。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-69.1: 添加/包含语法在 claim、USER_REQUIREMENT、引用元数据和 Session 均拒绝且无 answer/claim/citation。
  - `rule` TR-I-69.2: 对应问法唯一引用走目录短路，多名称澄清，合法正例保留。

### I-70: 空 resolved.version 接受任意 evidence 版本

- **Status**: `completed`（实施方修复，待 R19）
- **Priority**: medium
- **Depends On**: I-67
- **Discovered By**: Review R18
- **Completion Evidence**: 非空 record version 继续逐字绑定；None/空版本强制 evidence.source_version == coverage.snapshot_version，匹配接受、v9 拒绝回归通过；版本校验置于结构/名称/模板检查之后，稳定错误码不被提前掩盖。
- **Description**:
  - `resolved.version=None` 时 evidence=`v9` 与 coverage 快照不一致仍通过。
- **Acceptance Criteria Addressed**: AC-4, NFR-1
- **Test Requirements**:
  - `rule` TR-I-70.1: 非空版本绑定 record version；None/空版本强制 evidence.source_version == coverage.snapshot_version，分别覆盖接受与拒绝。

### I-71: catalog_query 缺键、as_of 类型与 resource 单侧缺失未严格绑定

- **Status**: `completed`（实施方修复，待 R19）
- **Priority**: medium
- **Depends On**: I-67
- **Discovered By**: Review R18
- **Completion Evidence**: 三键必须存在；resource 按含 None 的精确值比较；as_of 限有界 ISO 并统一 naive UTC，缺键/错型/单侧 resource 均拒绝。Driver 真实 resource-1 + as_of 请求断言通过；Session 侧校验格式与内部一致性，request as_of 的来源由 Driver 边界负责，不与 coverage 快照时间等同。
- **Description**:
  - 删除 resource_id/as_of 键、as_of 为 dict、两侧 resource 一侧 None 一侧有值仍被接受。
- **Acceptance Criteria Addressed**: AC-4, NFR-1
- **Test Requirements**:
  - `rule` TR-I-71.1: feature_ref/resource_id/as_of 三键必须存在；resource 按含 None 的精确值比较；as_of 为有界可解析 UTC 时间；缺键/错型/单侧 resource 不一致均稳定拒绝，全局 None 基线通过。

### R18 整改后实测

- 六文件 `308 passed`；内存 `create_all` 广泛集合 `700 passed`（排除迁移/Windows 清理/agent_tools/review_fixes）；Ruff 通过。
- 以上待 R19 独立复核。

## Review R19 追加 Issue I-72–I-74（advisory，不阻塞）

R19 判定 `pass`；以下三项均为 advisory，按收敛约定不阻塞本规格。

### I-72: coverage 整体缺 resource_id 键时跳过 resource 比较（advisory）

- **Status**: `completed`（按 advisory 接受：保留跳过语义并注释原因）
- **Priority**: medium
- **Depends On**: I-71
- **Discovered By**: Review R19
- **Completion Evidence**: 仅当 `coverage.queried_scope` 含 `resource_id` 键时比较；真实 `QueryFeatureAdapter` 恒写入该键，缺失仅见内部手工诊断，且完整 coverage、快照、refs、唯一 resolved、source_id、version 与逐字模板已共同约束。强制要求该键会提前覆盖 `EXISTENCE_CATALOG_SUMMARY_INVALID` 等既有稳定错误码（10 个用例回归），已回退。
- **Description**: `queried_scope` 整体缺 `resource_id` 时 `requested_resource` 不与 `coverage_resource` 比较。
- **Acceptance Criteria Addressed**: AC-4, NFR-1
- **Test Requirements**:
  - `rule` TR-I-72.1: 含键且不一致仍拒绝；缺键形态仅内部手工诊断可达，不改变真实适配器路径。

### I-73: 空串 resolved.version 未按快照绑定（advisory）

- **Status**: `completed`
- **Priority**: low
- **Depends On**: I-70
- **Discovered By**: Review R19
- **Completion Evidence**: `resolved.version == ""` 归一为 None，随后强制 `evidence.source_version` 等于 coverage 快照；空串匹配快照接受、`v9` 拒绝，均补入 `test_missing_record_version_must_match_coverage_snapshot`。
- **Description**: 空串版本原先走 `EXISTENCE_CATALOG_SUMMARY_INVALID`，与“无版本”语义不一致（fail-closed，非绕过）。
- **Acceptance Criteria Addressed**: AC-4, NFR-1
- **Test Requirements**:
  - `rule` TR-I-73.1: 空串与 None 同义绑定 coverage 快照，匹配/不匹配分别覆盖。

### I-74: “已添加进/已添加至”被过度澄清（advisory）

- **Status**: `completed`
- **Priority**: low
- **Depends On**: I-69
- **Discovered By**: Review R19
- **Completion Evidence**: `_EXISTENCE_RESIDUE_TOKENS` 追加 `进/至`；探针验证 `已添加进/已添加至/是否已添加进/被添加进…了吗` 四种问法均归一为 EXISTENCE 且保留 `feature_ref`，仍零外部调用。
- **Description**: `已添加进/已添加至特征目录吗` 原先 ref=None 过度澄清。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-I-74.1: 添加进/至问法保留单一 ref 并走目录短路，不产生过度澄清。

### R19 advisory 整改后实测

- 核心四文件（意图/claims/目录编排/Session 零落库）`290 passed`；claims 单文件 `171 passed`；Ruff 通过。
- 沙箱外完整 `pytest -q`：**745 passed / 0 failed**（临时 SQLite + 真实 Alembic 迁移，约 64 秒）。
- 发布包已重建（217 文件），SHA256 见 `discuss/20261208-fallback-removal-existence-and-review-fixes.md`。

## 独立后续任务：真实语料误报评估（不在本规格验收范围）

- **Status**: `pending`
- **Priority**: low
- **Depends On**: I-40, I-68
- **Discovered By**: 用户决策（2026-12-08 收敛约定）
- **Description**:
  - 规则意图分类器与存在语义门禁的误报率/召回率需用真实脱敏语料评测；冷僻同义措辞、
    线上问法分布、类属/不可推断句式误报都归此项，不再作为本规格的阻塞 issue。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rubric` TR-CORPUS.1: 建立脱敏真实问法样本集，统计存在性路由召回率与非存在性误报率；
    维度 1–5，>=4 需有可复核样本集与误报清单，证据为评测报告。
