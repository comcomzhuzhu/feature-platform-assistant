# 特征口径知识库与真实 RAG 回答闭环 - 需求规格

## Overview

- **Summary**：复用同级独立项目 `d:\pyproject\knowledge_base` 的 Milvus、BGE-M3、混合检索/重排与资料导入能力，增加面向“特征名—特征含义—加工代码/SQL—人工解释”的知识供给和只读检索 API；当前 `dewu-feature-platform-assistant` 的 AI-Service 接入该 API，并用 OpenAI 兼容模型生成带证据的结构化回答。
- **Purpose**：解决当前没有真实特征资料、真实 RAG 和结构化生成模型的问题，使算法、产品、运营和值班同学能够通过飞书/网页询问特征定义、单位、来源、加工逻辑、用法和排障知识，并追溯到具体资料与版本。
- **Target Users**：特征平台使用者、算法工程师、产品/运营、值班与知识维护人员。

## Goals

1. 将 Excel/CSV 元数据、代码/SQL、已解决工单及值班解释转换为可检索、可追溯的特征知识。
2. 保留现有会话、Turn、Run、工单、事件、Claim 校验与投递链路，不重做对话系统。
3. 通过独立 `/retrieve` 接口返回稳定来源标识、版本、可信等级、可见范围和切片内容。
4. AI-Service 使用真实 RAG 证据和真实模型生成 `AnswerDraft`，事实 claim 必须绑定本次检索证据。
5. 无证据、检索失败、模型失败或校验失败时安全降级，不编造特征口径，不把“未检索到”表述为“特征不存在”。
6. 用少量真实资料完成端到端验收，并建立可重复的检索/回答评测样本。

## Non-Goals

- 不连接生产 Redis、ODPS/MaxCompute、DataWorks、飞书或业务数据库执行任意查询/SQL。
- 不实现权威特征目录实时查询、特征值查询、特征开通/变更或自动建单。
- 不实现 `FEATURE_GAP`、`FEATURE_CHANGE` 或“特征不存在”的确定性结论。
- 不实现完整用户级 ACL、SSO 资源授权、文档审批流和实时增量同步。
- 不重构现有育儿知识库，不替换其集合、历史数据、SSE 问答协议或前端页面。
- 不在本期实现多智能体、自由 ReAct、通用 HTTP 代理或模型自由拼 SQL。
- 不承诺一次接入全部历史资料；首批范围以可获得的真实样本和最小闭环为准。

## Background & Context

- 当前主链路为：Session Service worker → AI-Service `/v1/agent/execute` → 规则意图 → `search_knowledge` → `AnswerDraft` → Claim/Evidence 校验 → `finish_attempt` → citations/claims 落库 → 渠道投递。
- `ai_service/retrieval.py` 只有 `RetrievalProvider` 和返回空列表的 `PlaceholderRetrieval`；`ai_service/runtime/tools.py` 的真实 `SearchKnowledgeAdapter` 默认由 `AGENT_SEARCH_KNOWLEDGE_ENABLED=false` 关闭。
- `ai_service/runtime/driver.py` 默认使用 `NullDraftBuilder`，即使有证据也不会调用模型。旧 `feature_assistant/infrastructure/model_client.py` 与 `AnswerService` 不是 Agent Runtime 主路径。
- 现有证据契约要求：正式 RAG 引用必须有 `source_version`，不能是 `unverified`，不能是 `RESTRICTED`；来源类型写入 Session citations 前必须属于既有 `KnowledgeSourceType`：`FEISHU_DOC`、`TICKET`、`CODE`、`SQL`、`MANUAL`。
- `feature_assistant/agent/execution.py` 当前向所有用户注入全局 `knowledge:read`，并传递全局来源、业务域和资源范围。这只是 MVP 占位权限，不是真实 ACL。
- 当前仓库未发现可用的 Excel/CSV/JSONL 特征资料；模型配置仍为 `placeholder`，没有 RAG URL。
- `knowledge_base` 已有查询服务 `:8009`、导入服务 `:8000`、React/静态页面和 Milvus 混合检索；现有集合为育儿/产品资料，不应直接混入特征知识。其 `.env` 中已存在模型、BGE、Milvus 配置项，但本规格不读取或记录密钥内容。
- 两个工作区均有大量与本任务无关的未提交改动。实施只允许修改本任务所需文件，不回滚、不格式化、不提交他人改动。

## Functional Requirements

### 资料模型与导入

- **FR-1**：定义统一的特征知识信封。至少包含 `source_type`、`source_id`、`source_version`、`title`、`content`、`feature_names`、`aliases`、`feature_domain`、`resource_id`、`owner`、`doc_url`、`trust`、`visibility`、`updated_at` 和 `metadata`。
- **FR-2**：Excel/CSV 支持通过显式列映射读取；映射至少覆盖特征名、含义/定义，以及可获得的单位、粒度、来源表/字段、加工逻辑、owner、更新时间、链接和别名。无法识别的列保留在扩展 metadata，不猜测业务语义。
- **FR-3**：表格中一个特征可生成一条主档案及必要的代码/说明切片；特征名、别名、定义和加工代码必须进入可检索文本。重复导入同一版本必须幂等，新版本不得覆盖历史回答中的引用快照。
- **FR-4**：代码/SQL 资料以文件或明确的代码片段为单位，保留仓库/文件路径、片段范围、commit 或内容哈希、来源类型和版本。代码按函数、SQL 语句或长度边界切片，不得为了向量化而破坏关键语义。
- **FR-5**：工单/值班解释以“问题—上下文—结论”为单位导入，保留 ticket/chat/message 标识、时间和来源链接。只有人工确认或明确解决的结论可标记为 `trusted`；未确认讨论、模型回答和推测默认 `unverified`，不得作为正式事实引用。
- **FR-6**：提供可重复执行的本地导入入口和导入报告：成功数、跳过数、失败数、错误明细、集合名、资料版本。原始资料和生成的含内部信息文件不得写入公开示例或提交真实密钥/群 ID。

### 检索服务

- **FR-7**：在 `knowledge_base` 的查询服务中新增同步、只读 `POST /retrieve`，不创建会话、不写 Mongo 历史、不调用答案生成、不通过 SSE。请求支持 query、top_k、来源类型、域、资源和版本时间过滤；响应返回归一化 hits 与 coverage。
- **FR-8**：特征名和别名需要精确/关键词召回增强，不能只依赖向量相似度。检索结果必须保留或能够推导稳定 `source_id/source_version`；无版本资料不能作为正式证据返回为 `trusted/authoritative`。
- **FR-9**：RAG 服务使用独立特征集合，例如 `FEATURE_CHUNKS_COLLECTION`；未配置或集合不存在时返回明确错误/空覆盖，不得静默回退到育儿集合。
- **FR-10**：服务间 token 可通过 `RAG_RETRIEVAL_TOKEN` 配置；未配置时仅限本地开发并给出显著状态，生产暴露必须启用鉴权。检索接口需有请求大小、top_k、超时和错误映射。
- **FR-11**：检索故障、超时、鉴权失败和非法请求必须可区分，不得全部伪装成“无知识”。默认不启用联网搜索、HyDE 或知识图谱等与特征口径无关且增加不确定性的召回路。

### 当前助手接入

- **FR-12**：在 AI-Service 实现 `HttpRagRetrieval`，将 `/retrieve` hits 映射为 `RetrievalCitation`，完整保留来源类型、版本、域、资源、可见范围、信任等级、标题、片段和 URL；响应 schema 非法时按工具失败处理。
- **FR-13**：Session/AI-Service 增加 RAG URL、token、timeout、collection/scope 等必要配置，并同步 `.env.example`、生产配置示例和部署说明。密钥只能通过环境注入。
- **FR-14**：实现 OpenAI 兼容的结构化 `DraftBuilder`。模型只输出声明的 `AnswerDraft` 字段，不能自造 evidence_id、URL、来源或引用编号；服务端将 evidence id 映射到本次检索证据并执行现有校验。
- **FR-15**：模型输出需支持 JSON schema/JSON object 或严格 JSON 提示与解析；非法 JSON、未知 evidence id、重复 claim、空 claims 等进入现有一次修复/降级路径。模型异常不得产生无证据事实回答。
- **FR-16**：保持现有确定性渲染与引用落库，不在模型 prompt 中要求自由生成 `[S#]` 作为最终引用。最终答案只能包含服务端根据 claim 证据生成的引用标记。
- **FR-17**：检索为空时返回 EMPTY 并走既有“资料未能核实”降级；检索/模型失败按 retryable 语义处理。不得把“RAG 无命中”“目录未接通”“无权限”解释为特征不存在。
- **FR-18**：更新 README、DESIGN/HANDOFF、CODE_GUIDE 和新增 `discuss/YYYYMMDD_feature_knowledge_rag.md`；`knowledge_base` 侧按其三文件约定新增 discuss、docs 和 aicode 交付说明。

### 验收与评测

- **FR-19**：提供不含真实敏感信息的最小示例资料与测试，覆盖表格列映射、版本/哈希、代码切片、工单可信度、API 契约、HTTP 适配、结构化模型解析和引用校验。
- **FR-20**：在真实资料可用时，选取至少 10 条覆盖“定义/单位/来源/加工逻辑/用法/人工解释”的问题，记录期望特征名、关键结论和应命中的来源；分别评估 Recall@5、引用正确性和拒答/降级行为。
- **FR-21**：完成一次真实双服务端到端验证：提交问题 → RAG 命中 → 模型生成 → claim 校验 → 回答和 citations 持久化。若真实模型、Milvus 或资料不可用，必须明确标记为未验证，不得用 fake 结果替代。

## Non-Functional Requirements

- **NFR-1**：外部 RAG 与模型调用均在数据库事务外；沿用现有 attempt 预算、取消检查、租约和重试，不引入长事务。
- **NFR-2**：RAG 检索应设置独立超时，避免占满 Agent 20 秒预算；超时/连接错误有稳定错误码和日志，不记录密钥或完整敏感正文。
- **NFR-3**：新增配置默认保持现有安全行为；只有显式启用真实 RAG 和真实模型后才访问外部服务。
- **NFR-4**：导入和检索按来源范围过滤；scope 非空时缺少 `domain/resource_id` 的结果按现有 fail-closed 规则丢弃。
- **NFR-5**：代码遵循两个仓库各自的目录边界、类型注解、中文 docstring/说明、Ruff 与 pytest 要求。
- **NFR-6**：不将原始内部工单、用户 open_id、群 ID、app secret、API key 或生产连接串写入测试夹具、文档和日志。
- **NFR-7**：新增依赖必须有明确用途并同步锁文件；当前助手优先使用已有 `httpx`，表格解析优先复用轻量库，避免引入不必要的重型框架。

## Constraints

- **Technical**：当前助手 Python 3.12+、FastAPI、Pydantic v2、SQLAlchemy async、PostgreSQL 运行时、pytest 临时 SQLite；AI-Service 不依赖 Session ORM。`knowledge_base` 使用独立 `.venv`、uv、Python 3.12、Milvus/BGE-M3/LangGraph，不能假设两个环境可互相 import。
- **Business**：口径回答必须可追溯；官方元数据/确认代码优先于人工讨论，未确认解释不能作为权威结论。没有完整目录覆盖时禁止“不存在”结论。
- **Dependencies**：真实验收依赖可用的特征资料、OpenAI 兼容模型配置、BGE-M3 与 Milvus；若需访问用户提供的外部平台，应另行授权，不在本轮自行抓取。
- **Workspace**：`knowledge_base` 位于当前工作区外。用户已明确要求阅读并改造该项目，视为对该独立项目本任务相关文件的授权；仍须遵守最小改动，不触碰无关文件。

## Assumptions

1. 首批资料由用户以导出文件、本地代码目录或脱敏记录形式提供；在实际路径和样例列名明确前，列映射通过配置完成，不声称已经适配所有平台。
2. `knowledge_base` 现有 BGE-M3 embedding 与 Milvus 连接可复用；特征集合需要新建并导入，现有育儿集合保持不变。
3. 最小闭环先采用“导出资料批量导入”，不实现实时同步；版本可使用文件内容哈希，代码可优先使用 Git commit，无法取得 commit 时使用内容哈希。
4. 首期内部用户沿用全局 `knowledge:read` 和来源范围，不把该占位机制误称为真实用户 ACL。
5. `source_id` 可定位到特征档案、文件或工单线程，`source_version` 使用真实 commit、资料版本或内容哈希；同一 `source_id` 的新版本产生新证据，历史 citation 仍保留原版本。

## Acceptance Criteria

### AC-1: 多来源资料可转换为统一知识记录

- **Type**: `rule`
- **Given**: 一份包含已知列的 Excel/CSV 元数据、一段代码/SQL 和一条带确认状态的工单解释样例
- **When**: 执行对应导入转换
- **Then**: 每条记录均具备统一 schema、特征名/检索文本、来源 ID、版本、类型、信任等级、可见范围和内容定位；未确认解释不能标为 trusted
- **Pass Condition**: 自动化测试覆盖成功、缺列、空特征名、重复导入和未确认工单；断言全部通过，且真实样例的导入报告无未解释失败
- **Evidence**: 转换器测试、导入命令输出、脱敏后的导入报告

### AC-2: 独立特征集合与只读检索 API 契约

- **Type**: `rule`
- **Given**: 已导入的特征知识集合和运行中的 `knowledge_base` 查询服务
- **When**: 调用 `/retrieve` 查询已知特征名，并检查来源过滤、空结果、非法参数和未配置集合场景
- **Then**: 返回声明的 hits/coverage；hits 含可用于 Evidence 的字段；过滤生效；错误不被伪装为普通空结果；不写会话历史、不生成答案
- **Pass Condition**: API 契约/测试通过，真实服务至少完成一次已知特征检索；现有育儿集合未被删除或改写
- **Evidence**: OpenAPI/请求响应样例、pytest 或等价测试、Milvus 集合配置与查询日志

### AC-3: 当前助手使用真实 RAG 与模型生成可核验回答

- **Type**: `rule`
- **Given**: 已启用 RAG 和 OpenAI 兼容 DraftBuilder，检索结果包含回答所需证据
- **When**: 通过 Session API 或真实双服务提交一个特征口径问题
- **Then**: AI-Service 调用 `/retrieve` 和模型，生成合法 AnswerDraft；每个事实 claim 绑定本次证据；最终回答、citations、claim_citations 和 run 状态正确持久化
- **Pass Condition**: 自动化契约/集成测试通过；在外部依赖可用时完成一次真实端到端请求并保存脱敏 trace/citation 证据
- **Evidence**: pytest、真实 run/trace、citation 记录、模型调用与校验日志

### AC-4: 无证据和故障时不编造口径

- **Type**: `rule`
- **Given**: 无命中、RAG 超时/500、模型非法 JSON、未知 evidence id 和检索范围不匹配
- **When**: 执行 Agent
- **Then**: 不产生无证据事实回答或伪造引用；按既有重试/DEGRADED 语义终止，且不将无命中表述为特征不存在
- **Pass Condition**: 五类场景均有回归测试并通过；用户可见文案符合现有安全模板
- **Evidence**: 驱动/工具/结算测试和错误码断言

### AC-5: 特征名检索与回答质量达到首批可用标准

- **Type**: `rubric`
- **Dimension**: 首批真实问题的检索命中与回答依据质量
- **Scale**: 1-5
- **Anchors**: 1 = 多数问题找不到对应特征或回答无依据；3 = 常见显式特征名基本命中，回答主要结论可追溯，但别名/加工代码和边界问题仍有明显漏召回；5 = 10 条以上样本中目标证据稳定进入 top 5，回答准确区分官方定义、代码行为与人工解释，引用与结论一致，无臆造字段/版本
- **Pass Threshold**: >= 4，且不存在虚构特征、虚构来源或把未确认解释当官方口径的严重问题
- **Evidence**: 至少 10 条脱敏评测样本的 Recall@5、人工评分、失败案例与改进记录；若真实样本不足则该项保持未验收

### AC-6: 部署配置与文档可支持重复验收

- **Type**: `rule`
- **Given**: 一个新的开发/测试环境和两个项目的当前文档
- **When**: 按文档配置独立集合、RAG token、模型和服务地址并执行导入、测试与启动
- **Then**: 不依赖未记录的手工步骤或密钥；默认关闭行为和生产鉴权边界明确；两个仓库的变更记录、索引/长期契约齐全
- **Pass Condition**: 配置模板、文档和实际命令一致；Ruff 与当前助手完整 pytest 通过，`knowledge_base` 新增测试通过；未运行的检查明确标注
- **Evidence**: 配置 diff、文档链接、测试命令与结果、未验证项清单

## Open Questions

- [ ] 首批真实 Excel/CSV、代码/SQL、工单/群聊导出文件的具体路径、列名、时间范围和脱敏要求是什么？
- [ ] RAG 服务部署地址、是否已有服务间 token，以及允许当前助手访问的来源类型/域/资源范围是什么？
- [ ] OpenAI 兼容模型的 base_url、模型名、是否支持 response_format/JSON schema、超时和配额限制是什么？密钥由用户注入，不需要写入对话或文档。
- [ ] 工单和群聊中由谁、依据什么字段标记“已确认/值班结论”？若没有可靠确认标记，是否同意首期只导入 `TICKET.resolution` 和明确解决的问答，其他聊天仅作 unverified 辅助材料？
- [ ] 代码资料对应的 Git 仓库、commit 和允许导入的目录范围是什么？是否需要保留可访问的文件 URL？
- [ ] 生产环境是否要求立即启用用户级文档 ACL？若是，需要另行明确用户到域/资源/文档的授权来源，不能继续使用全局权限替代。
