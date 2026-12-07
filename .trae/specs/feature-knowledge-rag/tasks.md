# 特征口径知识库与真实 RAG 回答闭环 - 实施计划

## Task 1: 冻结跨服务知识契约、配置项与脱敏样例

- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Description**:
  - 在 `knowledge_base` 新增独立的特征知识 schema 与字段映射约定，明确来源类型、source_id、source_version、feature_names、aliases、domain/resource、trust、visibility、content 和 URL。
  - 为当前助手与 RAG 服务定义 `/retrieve` 请求/响应 JSON 契约及错误码；不共享 Python 环境，不建立跨仓库 import。
  - 提供最小、脱敏的 CSV/Excel 映射样例、代码/SQL 片段和已解决/未确认工单样例；真实内部资料不进入测试夹具。
  - 明确独立集合名 `FEATURE_CHUNKS_COLLECTION` 和本地默认值，禁止回退到 `CHUNKS_COLLECTION`。
- **Acceptance Criteria Addressed**: AC-1、AC-2、AC-6
- **Test Requirements**:
  - `rule` TR-1.1: 样例记录覆盖必需字段、别名、版本和信任等级；缺少 source_version 的正式证据不能通过契约校验。
  - `rule` TR-1.2: 相同输入生成稳定 source_id/source_version；内容变化会改变内容哈希版本。
  - `rule` TR-1.3: 配置未设置特征集合时，检索/导入不会读取现有育儿集合；以配置探针或单元测试证明。
- **Completion Evidence**:
  - 新增 `feature_knowledge/schemas.py`，来源版本必填，trust/visibility/source_type 受类型约束；样例位于 `aicode/2026-12-04-feature-knowledge-rag/examples/`。
  - `content_hash` 对 bytes/str 生成稳定 SHA-256；`test_feature_collection_must_be_explicit` 证明空集合配置失败，不回退育儿集合。
  - 2026-12-04 执行：`knowledge_base\.venv\Scripts\python.exe -m pytest tests/test_feature_converters.py tests/test_feature_retrieval.py tests/test_feature_storage.py -q`，17 passed。
  - 字段命名已对齐 `RetrievalCitation`：`doc_version/domain/url` 与内部 `source_version/feature_domain/doc_url` 在 API 边界转换。

## Task 2: 实现表格、代码/SQL、工单解释的离线转换与导入

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 实现 CSV 与 XLSX 读取、显式列映射、空特征名/重复行/缺列报告；仅将已确认字段解释为业务口径，其余列保留到 metadata。
  - 实现代码/SQL 文件清单读取、路径与行号/片段定位、commit 或内容哈希版本和按函数/语句/长度边界的最小切片。
  - 实现工单/群聊导出记录转换：问题与上下文合并、结论保留、确认状态映射；未确认记录只能为 `unverified`。
  - 复用 BGE-M3 和 Milvus，实现独立特征集合 schema、索引、按 `source_id` 幂等替换和可重复执行的 CLI 导入报告。
  - 不直接连接生产数据库、飞书、ODPS，不执行用户提供的 SQL 加工代码。
- **Acceptance Criteria Addressed**: AC-1、AC-6
- **Test Requirements**:
  - `rule` TR-2.1: CSV/XLSX 正常映射、缺列、空特征名、重复特征名和非法日期均有明确结果；失败行不会产生伪特征档案。
  - `rule` TR-2.2: 同一资料重复导入不会产生重复当前 chunk；source 内容变更后 source_version 改变，旧回答引用字段不被修改。
  - `rule` TR-2.3: 代码/SQL 切片保留来源路径、版本和定位；工单 `resolution`/明确确认可映射为 trusted，普通讨论和未确认回答为 unverified。
  - `rule` TR-2.4: 使用 fake embedding/Milvus 的单元测试可离线运行，不下载模型、不连接真实外部服务。
- **Notes**: XLSX 解析使用 openpyxl，已同步 `pyproject.toml` 与 `uv.lock`。
- **Completion Evidence**:
  - 表格支持 CSV/XLSX、显式/自动列映射、缺列/空名/重复特征名报告、未映射列保留；代码/SQL 保留路径、行号、commit/哈希；工单区分人工 resolution 与未确认 answer。
  - `test_import_deletes_source_before_inserting_current_chunks` 与 `test_embedding_failure_happens_before_delete` 验证按 source 替换和失败保护。
  - 2026-12-04 三种示例 dry-run 均返回 `failed=0`；上述 17 个测试全部通过。

## Task 3: 为 knowledge_base 增加只读 /retrieve 与特征名增强召回

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1、Task 2
- **Description**:
  - 在查询服务新增同步 `POST /retrieve`，复用 BGE-M3/Milvus 和必要的重排能力，但不运行答案生成、HyDE、联网搜索、图谱或 Mongo 历史写入。
  - 支持 query/top_k、source_types、feature_domains、resource_ids、feature_ref 和 as_of 等已定义过滤；返回 hits、coverage、版本、score 和稳定错误码。
  - 对显式特征名/别名增加精确或关键词召回，并与向量/稀疏召回融合；避免仅靠语义相似导致下划线字段名漏召回。
  - 增加可选 `RAG_RETRIEVAL_TOKEN` Bearer 鉴权、请求大小和 top_k 限制；未配置 token 时仅允许本地开发并记录警告。
  - 区分 EMPTY、INVALID_REQUEST、UNAUTHORIZED、TIMEOUT、UPSTREAM_UNAVAILABLE、COLLECTION_NOT_CONFIGURED。
- **Acceptance Criteria Addressed**: AC-2、AC-4、AC-6
- **Test Requirements**:
  - `rule` TR-3.1: 已知特征名查询返回对应 source_id/source_version/content/trust/visibility/domain/resource；top_k 和 metadata 过滤生效。
  - `rule` TR-3.2: 空结果与 Milvus/模型异常返回不同响应；非法 top_k、缺失 query 和错误 token 被拒绝。
  - `rule` TR-3.3: `/retrieve` 不调用答案 LLM、不写 Mongo、不创建 task/SSE 队列；以依赖替换或间谍测试证明。
  - `rule` TR-3.4: scope 非空时缺少 domain/resource 的 hit 不返回；as_of 过滤按契约生效。
- **Notes**: 未改变现有 `/query`、`/stream`、`/history` 和育儿前端行为。
- **Completion Evidence**:
  - 查询服务 OpenAPI 实际包含 `POST /retrieve`；路由不经过 QueryMainGraphRunner、Mongo 或答案生成。
  - 精确名称 `client.query` + 稠密/稀疏混合召回 + RRF 融合；支持来源/域/资源过滤、as_of 后置时间过滤、Bearer token、请求体上限与稳定 401/422/413/503。
  - 离线测试覆盖命中映射、top_k、scope/as_of、无版本跳过、集合/上游错误和精确名称补召回；17 passed。
  - 未完成真实 Milvus 检索：2026-12-04 连接 `MILVUS_URL` 超时，真实服务联调归入 Task 8 阻塞项。

## Task 4: 当前助手实现 HTTP RAG Provider 与配置接线

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1、Task 3
- **Description**:
  - 在 `ai_service/retrieval.py` 增加 `HttpRagRetrieval`，使用 httpx 调用 `/retrieve`，实现 token、超时、响应大小限制、状态码映射和 Pydantic 响应校验。
  - 将 AI-Service settings、Session settings 和请求 scope 正确接线；`build_default_tool_registry` 默认在显式启用时构造真实 Provider。
  - 保留 SearchKnowledgeAdapter 的 source/domain/resource/visibility fail-closed 过滤，并传递 feature_ref/as_of 等检索参数。
  - 同步 `.env.example`、`.env.production.example` 与部署配置；默认仍关闭，生产未配置 token/URL 时给出明确校验或启动错误。
- **Acceptance Criteria Addressed**: AC-3、AC-4、AC-6
- **Test Requirements**:
  - `rule` TR-4.1: 使用 MockTransport 验证请求路径、Bearer token、filters、top_k 和 hits → RetrievalCitation 的完整字段映射。
  - `rule` TR-4.2: 401/403、408/429、5xx、超时、非法 JSON、缺少 source_version 和超大响应均映射为稳定失败，不被当作空知识。
  - `rule` TR-4.3: 默认配置不访问网络；启用后缺少必要 URL 不会静默使用 Placeholder。
  - `rule` TR-4.4: 非 RESTRICTED 且符合 scope 的结果保留；越权、缺 domain/resource 和不允许来源被过滤。
- **Notes**: 不修改旧 AnswerService 的主链路地位，不做无关清理。
- **Completion Evidence**:
  - `HttpRagRetrieval` 实现路径/token/filter 映射、超时、响应大小、严格必需字段和附加 metadata 兼容；错误映射到 DENIED/INVALID_INPUT/TIMEOUT/RESPONSE_TOO_LARGE。
  - `build_default_tool_registry` 在启用时构造真实 Provider，缺少 URL fail-closed；生产启用必须配置非占位 token。
  - `.env.example`、`.env.production.example` 已增加 RAG 与模型配置。
  - 2026-12-04 相关 AI-Service 测试 `--noconftest` 84 passed；改动文件 Ruff passed。

## Task 5: 实现 OpenAI 兼容结构化 AnswerDraftBuilder

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 在 AI-Service 新增独立模型客户端和 `OpenAIStructuredDraftBuilder`，复用 `MODEL_BASE_URL/MODEL_API_KEY/MODEL_NAME` 等环境配置。
  - prompt 只允许使用请求、意图和本次 evidence；要求输出可校验的 claims/kind/text/evidence_ids，不输出 URL、source_id、引用编号或隐藏推理。
  - 解析 JSON 并通过 `AnswerDraft` 校验；处理 Markdown code fence、空 claims、非法 kind、未知 evidence id、重复 ID 和响应超限。
  - 将模型超时/HTTP 错误与无效输出转换为可诊断的稳定结果，接入现有修复/降级与预算，不绕过 ClaimVerifier。
  - 在 `build_driver` 中仅当显式配置真实模型时启用；测试使用假 HTTP 响应，不调用真实外部模型。
- **Acceptance Criteria Addressed**: AC-3、AC-4、AC-6
- **Test Requirements**:
  - `rule` TR-5.1: 合法模型 JSON 可生成 AnswerDraft，claim evidence ids 均来自本次证据；模型伪造 URL/来源不会进入最终 Evidence。
  - `rule` TR-5.2: 非法 JSON、空 claims、未知 evidence id、模型 500/超时和响应过大均不会产生无证据事实回答。
  - `rule` TR-5.3: 真实模型客户端的请求包含问题、历史、意图和证据，且 API key 只存在于 Authorization header，不出现在日志。
  - `rule` TR-5.4: 未配置模型或保持 placeholder 时仍使用安全 Null/显式占位行为，不会误调外部地址。
- **Notes**: 使用严格 JSON 提示与解析，`AI_MODEL_JSON_MODE_ENABLED` 可选 response_format；不假设所有网关支持 JSON Schema。
- **Completion Evidence**:
  - 实现 Chat Completions、Bearer key、超时/响应上限、JSON code fence 清理与 AnswerDraft 校验；未知 evidence id 留给 ClaimVerifier 和一次修复。
  - Driver 对非 retryable 非法输出复用一次修复预算，不进行非法 Phase 转移；模型 5xx/超时直接安全降级。
  - 默认 NullDraftBuilder；真实 provider 在 `build_driver` 显式装配，启动配置校验已覆盖缺失 key。
  - 模型/RAG/Driver 相关测试包含在最终 124 passed 中；Ruff passed。模型不输出当前 verifier 不支持的 EXISTENCE claim，未确认材料只能作为候选解释，不能包装成确定事实。

## Task 6: 打通端到端自动化回归与引用持久化

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 4、Task 5
- **Description**:
  - 用假 RAG HTTP 与假模型 HTTP 组装真实 AI-Service Driver，验证“检索 → 结构化 draft → claim 校验 → 确定性渲染 → finish_attempt”。
  - 校验 answer message、citations、answer_claims、claim_citations、run/turn 终态和 trace 中的证据一致性。
  - 覆盖无命中、RAG 失败、模型无效输出、错误 evidence id、scope 不匹配和作废 run 不结算等关键路径。
  - 检查飞书卡片引用仍只显示服务端生成的 S 编号，历史 citation 快照不被知识库更新改变。
- **Acceptance Criteria Addressed**: AC-3、AC-4
- **Test Requirements**:
  - `rule` TR-6.1: 一个定义类问题可通过真实 Driver 和 Session 结算测试完成，最终每个事实 claim 均有本次 citation，run=SUCCEEDED、turn=COMPLETED。
  - `rule` TR-6.2: AC-4 的五类失败场景均有断言，用户可见文本不包含模型伪造的来源、URL 或“特征不存在”结论。
  - `rule` TR-6.3: 运行当前助手完整 Ruff 与 pytest，无新增失败；如存在任务前已失败项，需单独列出且不得归因于本任务。
- **Notes**: 此任务证明代码链路，不等于真实模型/真实资料效果验收。
- **Completion Evidence**:
  - `test_retrieve_generate_verify_render_answer_path` 验证 RAG→模型→claim→render，S1 由服务端生成且模型自带 S9/URL 被清除。
  - RAG 503、模型 500、非法输出、未知 evidence id、scope 不匹配均有降级测试。
  - 新增 `test_rag_finish_sqlite.py`，使用内存 SQLite + `Base.metadata.create_all` 验证 answer/citation/answer_claim/claim_citation 与 run 成功结算；单独执行 1 passed。
  - 完整 Alembic 文件库测试因当前沙箱 `no such table: main.conversations` 未通过，需在沙箱外补跑；未将其记为通过。

## Task 7: 补齐双仓库文档、配置说明与质量门禁

- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Task 2、Task 3、Task 4、Task 5、Task 6
- **Description**:
  - 当前助手新增 `discuss/20261204-feature-knowledge-rag.md`，记录范围、接口、schema、数据契约、取舍、限制和实测状态；登记 CODE_GUIDE，并同步 README、DESIGN、HANDOFF 的真实状态。
  - `knowledge_base` 按项目约定补齐同 slug 的 discuss、docs 和 aicode/README，记录 `/retrieve`、导入 CLI、独立集合、鉴权和未验证项。
  - 为运营/值班提供一份最小 Excel 列模板说明和工单确认口径；不创建或提交含真实内部数据的文件。
  - 检查依赖锁、环境变量、部署示例和实际启动命令一致；执行两个项目新增测试及可行的静态检查。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rule` TR-7.1: 文档中的路径、接口、环境变量和命令与代码一致；所有未执行的真实外部验证均明确标注。
  - `rule` TR-7.2: `git diff` 仅包含本任务相关文件；没有密钥、真实群 ID、open_id、内部生产连接串或无关格式化变更。
  - `rule` TR-7.3: 当前助手 `ruff check feature_assistant ai_service tests` 与 `pytest` 已执行并记录结果；knowledge_base 新增测试和编译检查已执行并记录。
- **Notes**: 不创建 Git commit，除非用户另行明确要求。
- **Completion Evidence**:
  - 当前助手新增 `discuss/20261204-feature-knowledge-rag.md` 并登记 CODE_GUIDE；README/DESIGN/HANDOFF 已同步真实状态。
  - knowledge_base 新增同日期 discuss/docs/aicode 三文件；`.env.example` 增加独立集合、token、环境与超时配置；当前助手两份 env 模板增加 RAG/AI 模型配置。
  - `uv.lock` 已同步 openpyxl（同时补齐 pyproject 中既有 neo4j/trl 的锁信息）；未提交 Git。
  - 当前助手全量 Ruff passed；knowledge_base 新增模块及测试通过 E4/E7/E9/F/I/B/BLE 检查，19 tests passed。
  - 完整 pytest 已多次执行但均在 Alembic 文件 SQLite 迁移阶段失败；结果与限制已记录，未宣称通过。跨项目真实 record/hit 契约校验通过。

## Issue I-1: 修复 Milvus IN 过滤表达式嵌套数组

- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - `_in_expr` 使用 `f"{field} in [{json_format(escaped)}]"`，生成 `source_type in [["MANUAL","SQL"]]`，域和资源过滤同样错误；真实 Milvus 解析失败并返回 503。
- **Acceptance Criteria Addressed**: AC-2、AC-3、AC-4
- **Test Requirements**:
  - `rule` TR-I-1.1: 精确断言 expression 为 `source_type in ["MANUAL", "SQL"]` 形式（允许空白差异），不得出现 `[[`；domain/resource 同理。
  - `rule` TR-I-1.2: 使用默认非空 source_types 完成一次真实 Milvus `/retrieve` 或等价集成查询并返回 200；记录脱敏结果。
- **Completion Evidence**:
  - `_in_expr` 只序列化一次数组；精确表达式测试断言无 `[[`，9 个检索测试通过。
  - 2026-12-04 真实 Milvus 使用五类默认来源过滤查询成功返回 2 条，目标 `MANUAL` 命中；使用独立冒烟集合，未触碰育儿集合。

## Issue I-2: 阻止 VERSION claim 编造与证据不一致的版本

- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - `verify_outcome` 只要求 evidence 有 source_version，不核对 VERSION claim 正文；模型可在真实引用下写错误版本号。
- **Acceptance Criteria Addressed**: AC-3、AC-5
- **Test Requirements**:
  - `rule` TR-I-2.1: VERSION claim 文本与所绑定证据版本不一致时，verify 抛出稳定错误，Driver 不输出该事实回答。
  - `rule` TR-I-2.2: 版本一致或版本由服务端标准模板生成时可通过；不影响 DEFINITION/SOURCE 等其他 claim。
- **Completion Evidence**:
  - `verify_outcome` 对 VERSION claim 增加严格文本校验，只允许所绑定证据版本与固定前缀/连接词；错误码 `VERSION_TEXT_MISMATCH`。
  - 正向“资料版本为 v1”和反向“当前线上版本为 v9”测试通过，DEFINITION 等其他 claim 不受影响；生成 prompt 同步限制 VERSION 文案。

## Issue I-3: 模型 repair 与 RAG 调用受剩余 deadline 约束

- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - `_build_draft` 只在调用前检查剩余时间，模型客户端固定 15 秒超时；首次调用接近预算后，repair 可能越过 deadline。
- **Acceptance Criteria Addressed**: AC-4、NFR-1、NFR-2
- **Test Requirements**:
  - `rule` TR-I-3.1: 注入接近耗尽的 deadline，第二次 repair 前直接降级，不再发起模型调用。
  - `rule` TR-I-3.2: 每次 RAG/模型请求 timeout 不超过剩余预算（扣除安全余量），超时映射为可诊断降级；测试用假 HTTP 验证传入 timeout。
- **Completion Evidence**:
  - HttpRagRetrieval 与 StructuredDraftBuilder 按 `deadline_at` 收缩 timeout，预留 0.25 秒收尾；RAG 工具接收 ToolContext.deadline_at。
  - Driver repair 前要求剩余至少 1 秒，低预算测试断言模型只调用一次并降级；超时收缩、过期 deadline 测试通过。
  - 修复后合并 AI-Service/配置/claims/内存结算回归合计 127 passed，全量 Ruff passed。
  - 另增加 `RAG_TRUST_ENV_PROXY` 与 `AI_MODEL_TRUST_ENV_PROXY`（默认 false），避免本地系统代理劫持内网请求；env 模板已同步。

## Issue Q-1: Qoder 评审核对与修正

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Issue I-1/I-2/I-3
- **Description**: 逐条核对 `review/20261204-qoder-feature-knowledge-rag-review.md`，不直接采信评审结论。
- **Completion Evidence**:
  - P1-1 噪声 feature_ref 已修并通过真实 Milvus 对照；P1-2 已补共享 token/principal 信任边界文档。
  - P2-5 顶层响应扩展兼容、P2-6 observed_at 贯通已修；P2-1～P2-4/P2-7 记录为非阻断后续优化。
  - 迁移前提、spec 链接、CODE_GUIDE 过时状态和“三项/四项验收缺口”口径已校正。
  - 详细逐条判定见 `discuss/20261204-feature-knowledge-rag.md` §5。

## Task 8: 真实资料、真实模型与检索质量验收

- **Status**: `blocked`
- **Priority**: high
- **Depends On**: Task 7
- **Description**:
  - 使用用户提供或授权的真实/脱敏特征资料完成导入，记录来源数量、版本、失败行和集合信息。
  - 使用真实 OpenAI 兼容模型、BGE-M3 和 Milvus 执行至少 10 条评测问题，检查 Recall@5、claim 引用正确率、未知问题降级和人工解释可信度。
  - 启动真实 AI-Service/Session 双服务，完成一次端到端提问并保存脱敏 trace、citation 和回答证据。
  - 根据失败案例做最小必要修正；任何阈值调整必须有样本依据，不将经验值宣称为生产常量。
- **Acceptance Criteria Addressed**: AC-3、AC-5
- **Test Requirements**:
  - `rule` TR-8.1: 至少一次真实端到端请求的 run/trace/citation 可核对，且回答由真实 RAG 与真实模型产生；若任一外部依赖不可用，本项不得标记完成。
  - `rubric` TR-8.2: 首批样本质量；维度为目标证据 top5 命中、事实正确、引用一致、来源优先级与未知问题处理；scale 1-5；anchors 同 AC-5；threshold >= 4；证据为脱敏评测表、评分理由和失败案例。
- **Blocked By**: 尚未提供真实内部资料路径与列名；无法执行至少 10 条真实样本质量评测和 Session/PostgreSQL/渠道端到端请求。
- **Unblock Condition**: 提供至少一批可读取的真实或脱敏内部资料；如需验证正式环境，提供 Session/PostgreSQL/飞书测试条件。模型与 Milvus 已用现有配置和独立冒烟集合验证，不再是主要阻塞。
- **Partial Evidence**: 2026-12-04 已用 2 条公开脱敏示例完成真实 BGE-M3/Milvus 导入与检索、真实 qwen-flash + HTTP `/retrieve` + 完整 Driver 的 ANSWER；未做 10 条真实内部样本评分。
