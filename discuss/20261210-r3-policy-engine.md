# R3：确定性策略层（Understanding → ExecutionPlan）

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §6（策略层）、§4.2（ExecutionPlan）；
> 实施计划：[discuss/20261210-llm-replaces-rule-intent.md](20261210-llm-replaces-rule-intent.md) 卡 R3。
> 性质：整体重写第三张刀卡。纯确定性策略，不接线 runtime、不改旧 driver。

## 1. 范围

- 新增 `ai_service/policy/scope.py`：`principal → KnowledgeScope`；
- 新增 `ai_service/policy/engine.py`：`Understanding + Request + PolicySignals → ExecutionPlan`；
- 只使用 R1 契约（`contracts/plan.py`、`understanding.py`、`request.py`、`evidence.py`），
  不 import 旧 `contracts/agent.py` / `claims.py`，不产出 `IntentResult`；
- 不修改 `runtime/driver.py`；输出由 `ExecutionPlan` 的三个 `model_validator` 兜底。

## 2. 公开接口

| 名称 | 说明 |
| --- | --- |
| `PolicyEngine.decide(understanding, request, signals=...)` | 返回 `ExecutionPlan`；不处理理解层降级 |
| `PolicySignals` | `catalog_available` / `retrieval_available` / `clarification_failures` / `precondition_blocked` |
| `resolve_knowledge_scope(principal)` | 返回去重后的 `KnowledgeScope`，供执行层做工具过滤 |
| `KnowledgeScope` | `permission_codes` / `source_types` / `resource_ids` / `feature_domains` / `as_of`；`source_types` 为空表示 principal 未限制 |
| `SOP_QUERY_BY_SCENARIO` | SOP 模板查询词：注册特征SOP / 修改特征定义SOP / 申请特征权限SOP / 值班SOP / 特征流程SOP |
| `MIN_CONFIDENCE` / `DEFAULT_TOP_K` | aspects 低置信过滤阈值 0.35；检索 top_k 5 |

## 3. 决策顺序（全部确定性）

1. 显式转人工（问题含“转人工/人工客服/human agent”等）→ `HANDOFF(EXPLICIT_REQUEST)`；
2. 前置门控信号 → `HANDOFF(PRECONDITION_BLOCKED)`；
3. `out_of_scope` / `unsupported` → `DECLINE(OUT_OF_SCOPE/UNSUPPORTED)`，不得降级为 knowledge_qa；
4. `business_query` → `DECLINE(BUSINESS_QUERY_DISABLED)`；
5. `smalltalk` → `SMALLTALK`（不需要知识范围）；
6. 连续澄清失败 ≥2 → `HANDOFF(CLARIFICATION_FAILED)`；
7. 知识类任务且 principal 范围为空中 → `DECLINE(SCOPE_EMPTY)`；
8. 澄清：固定 `ClarificationQuestion`（缺主体 / 多名称 / 存在性+属性混合 / 指代不明）；
9. 模板：`existence aspect → EXISTENCE`，`sop_scenario → SOP`，否则 `CONSULTATION`；
10. aspects 白名单 + 来源权限 + 低置信过滤；
11. 高风险且目录与 RAG 均不可用 → `HANDOFF(HIGH_RISK_UNAVAILABLE)`；
12. 生成步骤：EXISTENCE `[catalog]`；CONSULTATION `[rag]` 或 `[catalog, rag]`；SOP `[rag(source_types=[SOP])]`。

## 4. 关键裁定

- **风险分层**：existence / 权限（`request_permission`）= high；口径类 = medium；
  寒暄 / 不支持 / 数值查询 = low。
- **fail-closed**：`permission_codes`、`allowed_source_types`、`resource_ids`、
  `feature_domains` 全为空即 `SCOPE_EMPTY`；来源被 principal 限制到无法支撑请求时
  `PERMISSION_DENIED`，不放宽为全量。
- **FilterReason 三值**：`scope_restricted`（来源权限）、`not_allowed_for_template`
  （模板白名单）、`low_confidence`（confidence < 0.35）；EXISTENCE 属安全方面，不因低置信被过滤。
- **澄清只取枚举**：策略层不接收模型自由文本；`ambiguous_ref` 映射
  `AMBIGUOUS_REFERENCE`，`other` 映射 `MISSING_SUBJECT`。SOP 场景（注册/改口径/权限/值班）
  不要求特征主体，避免把流程问题误判为缺主体。
- **SOP 来源**：`RagStepInput.source_types` 契约上限 5，咨询默认使用
  FEISHU_DOC/TICKET/CODE/SQL/MANUAL 五类文档来源；SOP 只经 SOP 模板以
  `[SOP]` 召回，不在咨询中混入。
- **feature_selection**：候选回调的 `feature_key` 优先作为 catalog/RAG 的特征引用；
  超过契约 256 字符时视为未解析，走澄清或纯 RAG。
- **查询词**：`resolved_query or question`，有特征引用且查询中未出现时加前缀，
  截断到 2000 字符；不覆盖原始 `question`。

## 5. 测试

`tests/test_policy_target.py`，21 个用例：

- 模板与步骤白名单：EXISTENCE 只 catalog 且 high；CONSULTATION `[rag]`/`[catalog, rag]`；
  SOP 只 `rag + [SOP]`；CLARIFY/DECLINE/HANDOFF/SMALLTALK 无步骤；
- 风险分层与 handoff 四值：显式请求、前置门控、澄清失败 ≥2、高风险且目录/RAG 均不可用；
- aspects 过滤：三种 FilterReason 与 EXISTENCE 低置信保护；
- 固定澄清问题：多名称、指代不明、缺主体；SOP 场景不误判缺主体；
- 范围：空范围 `SCOPE_EMPTY`、只允许 PLATFORM_API/SOP 时 `PERMISSION_DENIED`；
- 域外通道：unsupported / out_of_scope / business_query 均 DECLINE；
- feature_selection 驱动步骤；KnowledgeScope 去重与 as_of 保留；
- 所有产物通过 `ExecutionPlan.model_validate` 回环。

## 6. 实测状态

- ruff：通过；
- 新增测试 21 passed；全量 pytest 结果见提交记录。

## 7. 未验证项

- 未接线 understanding/runtime/execution；`PolicySignals` 的可用性信号由 R6 注入；
- `as_of` 只在 `KnowledgeScope` 中携带，实际工具过滤在 R4 实现；
- 未做策略层离线金标评测（task/aspects/澄清/域外/存在性高危分层指标在 R7 统一重建）；
- 未处理多 intent 拆分（`multi_intent` 当前只记录，不拆分计划）。
