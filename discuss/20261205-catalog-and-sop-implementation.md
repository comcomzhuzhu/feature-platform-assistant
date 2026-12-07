# 2026-12-05：权威特征目录接入（伪接口）与 SOP 模板渲染

> 范围：AI-Service 侧权威目录端口与 HTTP 适配器、`query_feature` 工具、Driver 编排、来源维度 `origin`、SOP 固定模板渲染。
> 依据：[20261205-feature-knowledge-layered-design.md](20261205-feature-knowledge-layered-design.md)。
> 不含：`knowledge_base` 侧 `origin` 字段与集合重建、SOP 集合/检索接入、真实特征平台接口、真实资料验收。

## 1. 已实现

### 1.1 权威目录适配器 `ai_service/catalog.py`

新增只读目录端口与 HTTP 客户端：

- `CatalogProvider` 协议 + `PlaceholderCatalog`（未配置时永远 `NOT_IMPLEMENTED`，不伪造目录数据）；
- `HttpCatalogClient`：固定路径 `POST {base_url}/api/v1/catalog/features/resolve`，
  Bearer token、超时/连接超时、请求体与响应体字节上限、可注入 `transport`/`client`；
- 归一化模型：`CatalogRecord`（含 `storage{type,offline_table,online_index}`、
  `lineage{upstream,downstream}`、`status`、`version`、`owner`、`domain`）、`CatalogSimilar`、`CatalogCoverage`；
- `CatalogResult` 暴露两个判定属性：
  - `not_found`：`resolved` 空 **且** `coverage.complete=true` **且** `missing_partitions` 为空 —— 唯一合法否定来源；
  - `insufficient_coverage`：`complete=false` 或 `missing_partitions` 非空 —— 禁止否定结论。

错误映射（`CatalogError`）：

| HTTP | error_code | ToolStatus | retryable |
| --- | --- | --- | --- |
| 401 / 403 | `CATALOG_DENIED` | DENIED | 否 |
| 400 / 422 | `CATALOG_INVALID_INPUT` | INVALID_INPUT | 否 |
| 404 | `CATALOG_NOT_FOUND` | FAILED | 否 |
| 413 | `CATALOG_REQUEST_TOO_LARGE` | INVALID_INPUT | 否 |
| 429 | `CATALOG_RATE_LIMITED` | FAILED | 是 |
| 5xx | `CATALOG_UPSTREAM_UNAVAILABLE` | FAILED | 是 |
| 超时 | `CATALOG_TIMEOUT` | TIMEOUT | 是 |
| 响应非法 | `CATALOG_INVALID_RESPONSE` | FAILED | 否 |

**404 明确不是「特征不存在」**，按不可用处理。

### 1.2 `query_feature` 工具适配器

`ai_service/runtime/tools.py` 新增 `QueryFeatureAdapter`，与既有 `DisabledQueryFeatureAdapter` 并存：

- 命中 → `ToolStatus.OK` + `Evidence(kind=CATALOG_RECORD, trust=authoritative, source_type=PLATFORM_API)`；
- 平台确认无此特征 → `ToolStatus.EMPTY`、**无错误码**、`coverage.complete=true`；
- 覆盖不足 → `ToolStatus.EMPTY` + `error_code=INSUFFICIENT_COVERAGE`；
- 相似候选只进 `diagnostics.similar`，不作为证据，避免污染 claim；
- 目录失败 → 保留原 `ToolStatus`/`error_code`/`retryable`，不伪装成空结果。

`build_default_tool_registry` 新增 `catalog` 注入参数：`AGENT_QUERY_FEATURE_ENABLED=true` 时注册可用适配器，
否则仍注册禁用占位。

### 1.3 Driver 编排（本轮新增）

`ai_service/runtime/driver.py`：

- 仅当意图中存在明确 `feature_ref` 且 `query_feature` 工具启用时，先调用权威目录；
- 目录非 OK/EMPTY（含 404、5xx、超时）→ `DEGRADED`，不继续下否定结论；
- `INSUFFICIENT_COVERAGE`（complete=false / missing_partitions）→ `DEGRADED`，`diagnostics.error_code` 保留；
- 合法 `not_found` → `DEGRADED` + `reason_code=CATALOG_NOT_FOUND`，渲染固定「特征平台未查询到相似特征」，
  可附相似候选，**不经过模型、不引导开发**；
- 目录命中 → `CATALOG_RECORD` 证据与 RAG 证据合并后进入模型；目录证据不进入 `feature_resolution` 的
  key/resource 候选聚合，避免权威 ID 与文档派生 key 混算；
- 即使 RAG 无证据，只要有目录证据也允许继续生成存在性/状态/存储/负责人回答；
  此时跳过 RAG 候选澄清，避免因目录身份与文档 key 不一致而误澄清；
- `EXISTENCE` claim 只允许绑定 `CATALOG_RECORD`；其他证据返回 `EXISTENCE_REQUIRES_CATALOG_RECORD`；
- 目录记录无业务版本时，用 `coverage.snapshot_version` 作为 `source_version`，满足引用版本要求；
- 注册 `NONE` 资源策略：目录以服务身份只读调用，访问控制由网络与 token 承担。

### 1.4 来源维度 `origin`

`ai_service/retrieval.py`：

- 新增 `RagOrigin = PLATFORM_API | EXPORT_SNAPSHOT | FEISHU_DOC | CODE_SQL | TICKET | SOP` 与 `AUTHORITATIVE_ORIGIN`；
- `RetrievalCitation.origin` 与 `_RagHit.origin` 默认 `EXPORT_SNAPSHOT`（旧集合未返回该字段时按导出快照处理）；
- `origin` 与 `trust` 解耦：`trust` 只表达内容可信度，来源权威性由 `origin` 表达。

### 1.5 SOP 固定模板渲染 `ai_service/runtime/sop.py`

- `SopRecord` + `render_sop`：固定输出「场景 / 责任角色 / 入口链接 / 前置条件 / 必填项 / 步骤」；
  缺失字段如实输出「待确认」并记入 `missing_fields`，草稿状态显式标注；
- `render_not_found_reminder`：只输出「特征平台未查询到相似特征」，可附相似候选，
  **不拼接开发引导**。

### 1.6 配置

`ai_service/settings.py` 新增 `AGENT_QUERY_FEATURE_ENABLED`、`CATALOG_BASE_URL`、`CATALOG_READ_TOKEN`、
`CATALOG_TIMEOUT_SECONDS`、`CATALOG_CONNECT_TIMEOUT_SECONDS`、`CATALOG_MAX_REQUEST_BYTES`、
`CATALOG_MAX_RESPONSE_BYTES`、`CATALOG_TRUST_ENV_PROXY`；生产校验要求启用时必须配置地址与真实 token。
`.env.example`、`.env.production.example` 已同步。

## 2. 未实现（重要）

1. **`INSUFFICIENT_COVERAGE` 只落 `DEGRADED`**：尚未实现「用户要求人工 / 权限不足 / 连续多次 /
   来源冲突」时升级 `HANDOFF` 的策略；当前不会自动建工单。
2. **权威一致性提示未实现**：目录与向量证据冲突时尚未自动输出「文档口径与平台元数据不一致」。
3. **`knowledge_base` 侧未加 `origin`**：`origin` 目前只在 AI-Service 侧接收与透传；
   导入器、storage schema 与 `/retrieve` hit 仍不返回该字段。按既有约束，新增 scalar 字段需换新集合名重建。
4. **SOP 集合与检索未接入**：无 SOP 独立集合、无 SOP 检索与意图路由，`render_sop` 尚未被主流程调用。
5. 伪接口无真实后端；真实字段名、`storage.type` 枚举、上下游标识格式待确认。

## 3. 实测状态（2026-12-05）

- `ruff check ai_service tests/test_catalog_client.py tests/test_query_feature_adapter.py tests/test_sop_render.py`：通过。
- 新增单测 **28 passed**（`--noconftest`）：
  - `tests/test_agent_catalog_orchestration.py` 4：合法否定短路、complete=false 降级、
    missing_partitions 降级、目录证据合并生成。
  - `tests/test_catalog_client.py` 12：命中、合法否定、complete=false、missing_partitions、相似候选、
    404 不当否定、401/403/422、5xx 与超时、非法响应、Bearer 与 resource 透传、占位实现、摘要字段。
  - `tests/test_query_feature_adapter.py` 7：权威证据、合法否定无错误码、覆盖不足标记、
    missing_partitions、相似只进 diagnostics、503 不变否定、404 不变否定。
  - `tests/test_sop_render.py` 5：固定分节、草稿标注、缺字段如实待确认、
    否定提醒不含「提需求/开发/注册/步骤/找谁」、相似候选列表。
- 既有回归：`tests/test_agent_driver.py` + `test_agent_claims.py` + `test_agent_contracts.py`
  + `test_agent_catalog_orchestration.py` **62 passed**；其中 claims 旧断言
  `EXISTENCE_NOT_SUPPORTED` 已更新为 `EXISTENCE_REQUIRES_CATALOG_RECORD`，并补目录证据正例。
  `test_http_rag_retrieval.py` + `test_agent_tools.py` **50 passed**，`origin` 新增未破坏检索契约。
- `tests/test_agent_worker.py` 需 conftest 的 `client`/`ask` 夹具；本轮以 `--noconftest` 运行时缺夹具报错，
  未作为回归结论。完整 `pytest` 需在沙箱外执行（文件 SQLite 迁移在当前沙箱不可用）。
- 未做：真实接口联调、真实资料验收、`knowledge_base` 集合重建、Driver 端到端。

## 4. 后续顺序建议

1. `INSUFFICIENT_COVERAGE` 升级策略：用户要求人工 / 权限不足 / 同会话连续多次 / 来源冲突时转 `HANDOFF`。
2. 权威一致性校验：向量证据与权威接口冲突时以接口为准，显式提示「文档口径与平台元数据不一致」。
3. `knowledge_base` 增加 `origin` 并换新集合名重建；表格导入默认 `EXPORT_SNAPSHOT`。
4. SOP 独立集合 + 意图路由 + 模板渲染接入。
5. 补 `datasets/` 评测用例 C01–C10。
