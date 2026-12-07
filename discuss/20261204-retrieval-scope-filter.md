# 检索 Domain/Resource 范围过滤（2026-12-04）

> 状态：已实现并测试；用户确认的最小方案。
> 范围：AI-Service 检索端口与 Adapter、Session `RequestScope` 注入；不引入用户级 ACL 数据源。

## 1. 方案

- `RequestScope.feature_domains`、`resource_ids`、`allowed_source_types` 为空表示**不限制**。
- 非空时由 Driver 注入 `SearchKnowledgeInput.filters`：
  - `source_types`、`feature_domains`、`resource_ids` 为列表；
  - `as_of` 为 ISO 字符串（仅透传检索 provider，命中侧不强制）。
- `RetrievalProvider.search(question, top_k, filters)` 接收服务端过滤条件，供真实 RAG 在召回阶段使用。
- `SearchKnowledgeAdapter` 在召回后二次强制过滤：
  - `source_types` 不在白名单 → 丢弃；
  - `feature_domains` 非空且命中 `domain` 缺失/不匹配 → 丢弃（fail closed）；
  - `resource_ids` 非空且命中 `resource_id` 缺失/不匹配 → 丢弃（fail closed）；
  - `visibility=RESTRICTED` 且无 `knowledge:restricted` 权限 → 丢弃。
- Session 通过 `AGENT_FEATURE_DOMAINS`/`AGENT_RESOURCE_IDS` 配置默认范围，默认空数组。

## 2. 数据契约

`RetrievalCitation` 新增可选字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `domain` | `str | None` | 业务域标识；scope 非空时必填才可通过 |
| `resource_id` | `str | None` | 文档/特征/资源标识；scope 非空时必填才可通过 |

`Evidence` 不新增字段；过滤后的命中仍按既有 `source_type/source_id/source_version/visibility/trust` 进入 claim 校验与 citations 落库。

## 3. 限制

1. 用户级 ACL 未接入：范围值来自配置默认，所有用户相同；JWT 也不携带域/资源声明。
2. `as_of` 只透传给 provider，Adapter 不校验命中时间；真实 RAG 接入时需在命中元数据中补时间字段。
3. `domain/resource_id` 不落库到 citations；若后续审计需要，需新增迁移与字段。
4. `agent_search_knowledge_enabled=false` 时仍不会发生真实检索。

## 4. 实测状态

- `ruff check feature_assistant ai_service tests`：通过。
- `pytest -q`：256 passed。
- 新增用例：scope 非空时 domain/resource 缺失或不匹配被丢弃、scope 为空不限制、Driver 注入 filters、Worker 按配置填充 `RequestScope`。
