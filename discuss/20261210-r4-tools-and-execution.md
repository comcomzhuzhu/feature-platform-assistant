# R4：执行层与只读工具

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §7（执行层与工具）；
> 实施计划：[discuss/20261210-llm-replaces-rule-intent.md](20261210-llm-replaces-rule-intent.md) 卡 R4。
> 性质：整体重写第四张刀卡。只执行 R3 计划，不接线 runtime、不改旧 driver/retrieval/catalog。

## 1. 范围

- `ai_service/tools/base.py`：工具状态、coverage 三态、目录/RAG 覆盖结构与 `ToolResult`；
- `ai_service/tools/catalog.py`：权威目录只读 resolve，产出 `CATALOG_RECORD` 与
  `CATALOG_COVERAGE` 证据；
- `ai_service/tools/rag.py`：只读 `/retrieve`，coverage 三态、SOP 受控查询与占位集合；
- `ai_service/execution/engine.py`：按 `ExecutionPlan` 顺序执行，聚合证据与诊断；
- 不 import 旧 `ai_service/retrieval.py`、`ai_service/catalog.py`、`contracts/agent.py`。

## 2. 公开接口

| 名称 | 说明 |
| --- | --- |
| `CatalogTool.resolve(feature_ref, scope, deadline_at=...)` | 返回 `ToolResult`；含目录证据与覆盖 |
| `RagTool.retrieve(query, source_types, scope, top_k, deadline_at=...)` | 返回 `ToolResult`；含 RAG/SOP 证据与 coverage |
| `normalize_rag_coverage(raw)` | COMPLETE / INCOMPLETE / NOT_REPORTED 三态归一 |
| `ExecutionEngine.execute(plan, request)` | 返回 `ExecutionResult`（证据、状态、coverage、step 诊断） |
| `SOP_COLLECTION_PLACEHOLDER` / `SOP_DOCUMENT_PLACEHOLDER` | `kb_sop_chunks_placeholder` / `sop:register_feature:placeholder` |

## 3. 目录工具语义

- **合法否定唯一来源**：HTTP 200 + `resolved=[]` + `coverage.complete=true` +
  无 `missing_partitions` + 有 `snapshot_version` → `EMPTY` 且 `not_found=true`；
- **覆盖不足**：`complete=false` 或 `missing_partitions` 非空且无记录 → `FAILED` +
  `INSUFFICIENT_COVERAGE`，不得当作不存在；
- **快照必填**：快照版本缺失时返回 `FAILED(CATALOG_MISSING_SNAPSHOT)`，不产出目录证据；
- **上游错误不解释为不存在**：404 → `CATALOG_NOT_FOUND`、401/403 → `DENIED`、
  超时 → `TIMEOUT`、5xx → `FAILED`；
- **范围前置**：空范围、来源不允许 `PLATFORM_API`、多 `resource_ids` 或
  `feature_domains` 直接 `DENIED`，不发起 HTTP；`as_of` 与单一 `resource_id` 透传上游；
- 证据全部 `PLATFORM_API` + `authoritative` + 快照版本；目录证据与 RAG 候选隔离。

## 4. RAG 工具语义

- **coverage 三态**：缺失/空 dict → `NOT_REPORTED`；非法或明确不完整 → `INCOMPLETE`；
  只有 `complete=true`、无缺失分区、无部分失败才是 `COMPLETE`；
- **空结果 ≠ 失败**：空结果 + COMPLETE → `EMPTY`；空结果 + INCOMPLETE → `FAILED(INSUFFICIENT_COVERAGE)`；
  空结果 + NOT_REPORTED → `EMPTY(COVERAGE_NOT_REPORTED)`；
- **401/403/超时/5xx 与空结果分离**：分别映射 `DENIED` / `TIMEOUT` / `FAILED`；
- **目录证据不混入**：`PLATFORM_API` 来源直接 `INVALID_INPUT`；未请求来源与
  `RESTRICTED` 可见性命中在聚合前过滤并计数；
- **范围前置**：空范围或请求来源不在 principal 白名单 → `DENIED`，不发起 HTTP；
  `resource_ids` / `feature_domains` / `as_of` 透传上游；
- **SOP 受控查询**：`source_types=[SOP]`，请求携带 `collection=kb_sop_chunks_placeholder`，
  目标文档占位 `sop:register_feature:placeholder`；命中映射 `SOP_RECORD`，无命中返回
  `EMPTY`（由 renderer 明确“暂无流程记录”），不伪造 SOP 内容；
- 混合检索 + RRF + rerank 在知识服务内部，ai-service 只消费结果；
- 每步有超时、响应字节上限与请求头 trace 透传。

## 5. 执行层语义

- 无步骤模板（CLARIFY / DECLINE / HANDOFF / SMALLTALK）不调工具，返回 `OK`；
- 有步骤但 principal 范围为空 → `DENIED(SCOPE_EMPTY)`，工具零调用；
- 每步前检查 `deadline_at`，过期 → `TIMEOUT(DEADLINE_EXCEEDED)`；
- **EXISTENCE 短路**：只执行 catalog，返回后立即结束，不调用 RAG；
- CONSULTATION 的可选 catalog 前缀失败不阻断 RAG；最终状态由 RAG 决定；
- 证据按 `evidence_id` 去重；诊断只记录工具名、状态、错误码、证据数与 coverage，
  不含正文或用户标识。

## 6. 测试

`tests/test_tools_target.py`（29 个）+ `tests/test_execution_target.py`（7 个），共 36 个：

- 目录：成功证据、合法否定、覆盖不足、快照缺失、404/401/403/5xx、超时、响应超限、
  四种范围拒绝；
- RAG：来源与 RESTRICTED 过滤、空结果三态、401/403/404/5xx、超时、响应超限、
  SOP 占位集合与 `SOP_RECORD`、拒绝目录来源/混合 SOP、两种范围拒绝、coverage 归一；
- 执行：无步骤不调工具、EXISTENCE 短路且不调 RAG、EXISTENCE 覆盖不足、
  catalog 失败后继续 RAG、空范围 fail-closed、deadline 先于工具、空结果完整覆盖。

## 7. 实测状态

- ruff：通过；
- 新增测试 36 passed；全量 pytest 结果见提交记录。

## 8. 未验证项

- 未接真实特征目录与知识服务；SOP 集合仍为占位，真实 KB 接入后需替换集合名/文档 ID；
- RRF + rerank 假定在知识服务内部，ai-service 未实现检索融合；
- 未接线 runtime/R5/R6；取消、预算与事件未在工具层实现；
- 未验证多资源/业务域在真实目录接口上的支持度；当前按 fail-closed 拒绝；
- 未做工具级延迟/错误率指标（R6 统一接入）。
