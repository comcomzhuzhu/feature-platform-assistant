# 2026-12-05 特征规范化、候选消歧与失败评测候选

## 1. 结论与范围

用户提出的三项建议均只有部分基础，本轮补齐最小闭环，而不是继续堆叠提示词：

1. 名称规范化、`feature_id/display_name/status/feature_key` 导入与返回；
2. 真实 hits 聚合候选，唯一身份才硬过滤，多候选/状态冲突/非历史废弃返回 `CLARIFY`；
3. Web 结构化选择与飞书候选按钮，经短时 HMAC token 绑定会话、原轮次、用户和候选摘要；
4. 只读失败轨迹导出为脱敏、待人工标注 JSONL。

明确未做：权威实时特征平台、自动判断用户意图、完整评测与回放平台、用户级文档 ACL、数据库新表/列、真实 Milvus/PostgreSQL 数据变更。

本轮涉及两个仓库：

- `D:\pyproject\knowledge_base`：特征记录、Milvus 字段、过滤和候选聚合；
- `D:\pyproject\dewu-feature-platform-assistant`：AI-Service Driver/RAG 契约、Session 选择校验、Web/飞书闭环、评测导出和文档。

## 2. 名称、身份和状态契约

### 2.1 规范化

- Unicode NFKC、小写、非法字符转 `_`、重复下划线合并；
- 三段及以上 `db.table.column` 取最后一段；两段 `table.column` 只有左段登记在 `FEATURE_QUALIFIER_PREFIXES`（两个项目使用同一配置）时才去前缀，未登记的 `User.Feature` 保留为 `user_feature`，避免误删业务前缀；
- 普通 `User.Click_Cnt 1D` 归一为 `user_click_cnt_1d`；
- 不盲目删除所有业务前缀，避免把语义不同的前缀误合并；
- AI-Service 与 knowledge_base 各保留一份轻量实现，避免跨部署仓库 import。

原始 `intent.feature_ref` 继续保留用于 query 增强；规范化值只用于精确名称/别名匹配，不直接成为 Milvus 硬过滤。

### 2.2 身份

记录新增可选字段：

| 字段 | 说明 |
| --- | --- |
| `feature_id` | 平台正式 ID；未提供时保持空字符串，不伪造 |
| `display_name` | 中文名/展示名；缺失时可使用第一个 alias |
| `status` | `ACTIVE` / `DEPRECATED` / `UNKNOWN` |
| `feature_key` | 有正式 ID 时为 `id:<feature_id>`；否则为 `derived:<domain或_default>:<normalized_name>` |

完整消歧身份是 `feature_key + resource_id`。同一个 key 在不同资源表/来源中仍作为不同候选；同 key 同 resource 的多个 chunk 合并。`derived:` 只是派生聚合键，不是权威平台 ID。

表格导入支持 `feature_id/特征ID/特征唯一标识`、`display_name/中文名/中文名称`、`status/状态`。废弃状态不再自动降低 `trust`；是否可信仍由来源确认状态独立决定。

### 2.3 Milvus 上线边界

`feature_id`、`display_name`、`status`、`feature_key` 是新增 scalar 字段。**旧集合没有这些列，不能只改环境变量后继续使用。**

上线步骤：

1. 在 knowledge_base 的 `.env` 显式设置新集合名，例如 `FEATURE_CHUNKS_COLLECTION=kb_feature_knowledge_v2`；名称由负责人按环境确定，本文不创建真实集合。
2. 使用更新后的导入命令重新转换并导入全部特征表格/代码/SQL 资料；首次写入会按新 schema 创建集合和索引。
3. 核对新集合包含四个新字段，且 `feature_key/status` 非空策略符合输入；检查导入报告中的失败 source。
4. 将查询服务与助手切到同一新集合，先验证唯一 key 过滤、同名跨资源、废弃状态和 scope。
5. 回滚时把 `FEATURE_CHUNKS_COLLECTION` 指回旧集合并恢复旧版助手镜像。旧集合只供旧版本回滚；新旧代码/集合不能混用。

本轮未连接真实 Milvus，未创建、删除或重建任何正式集合。

## 3. 检索与 Agent 行为

### 3.1 请求/响应

knowledge_base `RetrieveRequest` 新增可选 `feature_key`、`feature_id`；AI-Service 透传 `feature_key/feature_id`。只有显式身份才生成 Milvus 精确表达式，原始 `feature_ref` 不生成 `feature_key` 条件。

`RetrievalHit`/`RetrievalCitation` 返回 `feature_id/display_name/status/feature_key/feature_names/aliases/owner`。候选最多 5 个，不含 snippet 或 raw metadata。

### 3.2 Driver 判定顺序

1. 用户已选择：首轮检索即带 `feature_key + resource_id`，不再靠当前“继续”等文本重新猜名称；选择不在 scope/结果中时返回 `SELECTION_NOT_IN_SCOPE`。
2. 未选择：按现有 scope 取最多 20 个 fused hits，先从已通过 source/domain/resource/visibility 过滤的 citations 中，仅对明确字段式 `feature_ref` 做名称/别名精确匹配；知识库也在 top_k 截断前聚合全部有效 fused hits，避免同 key 多 chunk 挤占其他候选。
3. 唯一 ACTIVE/UNKNOWN 候选：以其 key/resource 再检索一次；第二次无证据时不替换首次证据，避免把有证据的首召结果误清空。
4. 多个 key/resource：`FEATURE_AMBIGUOUS`；同身份同时有 ACTIVE 和 DEPRECATED：`FEATURE_STATUS_CONFLICT`，并展开为 ACTIVE/DEPRECATED 两个真实状态选项。均不调用事实 DraftBuilder。
5. 唯一 DEPRECATED 且问题未明确包含“废弃/历史/旧版本/下线/停用”：`FEATURE_AMBIGUOUS` 澄清；明确要求“历史口径/历史版本/旧版本/废弃口径/下线前”等旧资料时，只有 key/resource 已唯一才保留 DEPRECATED 证据，无历史证据则 `NO_HISTORICAL_EVIDENCE` 降级；若存在多个域/资源，仍先 `FEATURE_AMBIGUOUS`，不按“历史”自动选域。“是否已下线”等状态询问不触发历史证据过滤。回答仍受 claim/证据校验，不能声称当前线上可用。
6. 用户选择携带可选 `status`；Session 校验 token 与候选摘要后写入受控选择，Driver 只使用所选状态的 evidence。旧请求省略 status 时采用 token 中的唯一状态；旧 token 在同身份多状态下不猜测，返回 `SELECTION_STATUS_REQUIRED`。
7. 无明确字段引用、名称未精确命中或无候选：沿用原检索/降级策略；无命中不能推断特征不存在。

资源白名单始终与候选 resource 取交集，不能通过选择扩大权限。Session 注入的 domain/source/visibility 过滤保持不变。

### 3.3 CLARIFY diagnostics

`run.diagnostics` 包含：

- `clarification_question`、`reason_code`、原始 `feature_ref`；
- `selection_required=true`；
- `candidates[]`：`candidate_id/feature_key/resource_id/feature_id/display_name/feature_name/domain/owner/status`；
- Session 结算时追加 `candidate_digest` 和 `selection_token`。

不把 token 发给 AI-Service；token 由 Session 签发。`VALIDATION_FINISHED` 增加可选 `candidate_count`，复用既有 `DEGRADED` 结果枚举，无迁移。

## 4. Web 与飞书选择闭环

### 4.1 token

新增 `feature_assistant/services/feature_selection.py`：

- 标准库 HMAC-SHA256，密钥由 `INTERNAL_SERVICE_TOKEN` 加独立用途域派生；
- 默认 600 秒，`FEATURE_SELECTION_TTL_SECONDS` 可配；
- payload 绑定 conversation、source turn、feature key、resource、候选字段摘要、提问人 open_id/union_id、iat/exp；群聊普通成员只能选择自己发起澄清的候选；
- 常量时间比较；拒绝伪造、过期、跨会话、跨用户、候选变化；
- `INTERNAL_SERVICE_TOKEN` 为空时 fail closed；轮换会使未点击的旧候选失效，需要重新提问；
- token 不写入 Message.raw_payload，也不进入 AgentRequest 或日志。

复用现有 `INTERNAL_SERVICE_TOKEN`，未新增密钥，也未新增 Session 表/列。

### 4.2 Web

`POST /api/v1/chat/messages` 新增可选：

```json
{
  "question": "ignored-by-server-when-selection-present",
  "conversation_id": "conv_...",
  "feature_selection": {
    "feature_key": "derived:profile:user_gender",
    "resource_id": "table_a",
    "status": "ACTIVE",
    "selection_token": "..."
  }
}
```

服务端以 token 和原 Turn/Run 候选为准恢复原问题；请求中的 question 不拼接展示名。选择成功后：

- `Turn.merged_question` 保存原问题；
- 入站 `Message.content` 是受控文本“我选择了上述特征，请继续回答原问题”；
- `Message.raw_payload.feature_selection` 只保存 key/resource/source_turn/selection_ref，不保存 token；
- `ClaimedRun.feature_selection` → `AgentRequest.feature_selection`；
- token 摘要作为默认 `client_request_id`，重复提交返回原 turn，不新建 run。

`GET /api/v1/chat/turns/{turn_id}` 的 `runs[]` 新增 `outcome_type/diagnostics`，但只对 `CLARIFY` 输出白名单字段；候选含 token。其他 outcome 的 diagnostics 对 Web 清空，避免泄露内部检索细节。前端应在 `selection_required=true` 时渲染候选卡片，并把用户选择原样提交。

### 4.3 飞书

- `DeliveryService` 对有候选的特征 CLARIFY 使用 `feature_clarification_card`，其他澄清仍用原回答卡；
- 最多 5 个按钮，展示中文名/特征名、域、资源、状态、owner；
- 按钮 value 含 `action=select_feature`、conversation、source turn、key、resource、token；
- 回调允许会话 owner 或该澄清轮次的原提问人点击；token 再校验具体 user/union，其他成员即使知道 conversation_id 也不能代选；同时校验会话归属、原 turn 属于该会话、token 与候选摘要；
- 有效点击复用 `ConversationService.ask` 创建一个独立选择 Turn/Run；重复点击按 `client_request_id` 幂等；
- 过期/伪造/跨会话/跨用户选择把原卡更新为“选择未生效”，不执行检索；
- 群聊选择立即提交，不进入 30 秒收集窗口，避免结构化控制消息与普通聊天混合。

真实飞书企业应用的按钮样式、回调兼容性和端到端投递仍未联调，不能宣称已通过。

## 5. 失败轨迹评测候选

新增：

```powershell
.\.venv\Scripts\python.exe -m feature_assistant.cli.export_eval_candidates `
  --output .\eval-candidates.jsonl `
  --since 2026-12-01T00:00:00Z `
  --until 2026-12-02T00:00:00Z `
  --limit 500
```

可选 `--conversation-id` 仅用于 WHERE 过滤；`--no-text` 不导出问题、回答、claim 正文、自由文本错误和 RAG 展示名。输出已存在时拒绝覆盖。

来源：`DEGRADED/CLARIFY/HANDOFF`、回答 `feedback=DOWN`、失败 run 的错误/诊断或 `EXECUTION_FAILED/RUN_FAILED` 事件。每条包含 sample_id、时间、渠道、脱敏文本、outcome/error、attempt、validation/RAG/claims/citations/feedback 摘要、建议原因和依据。

规则预分类覆盖 `FEATURE_REF_ERROR`、`RECALL_EMPTY_OR_WRONG`、`VERSION_ERROR`、`EVIDENCE_UNSUPPORTED`、`AMBIGUITY_CLARIFY`、`HANDOFF`、`USER_DOWN`、`OTHER`。这些只是建议，不是人工标签。

每行固定：`schema_version=1`、`review_status=PENDING`、`expected_answer=null`、`human_labels=[]`、`redaction_applied=true`。直接 ID 使用 HMAC 短码；文本脱敏覆盖常见邮箱、手机号、open_id/chat/message 等 ID、URL userinfo、Bearer/Basic、常见 key/JWT 和敏感字段。未导出 raw_payload、完整 snippet/URL 或任意 diagnostics。

导出使用只读查询/事务，不调用模型，不修改业务表。正则和白名单不能保证识别所有自由文本敏感信息，输出仍应按内部评测数据管理并人工抽查。真实 PostgreSQL 查询计划、权限和导出结果尚未验证。

## 6. 实测状态

### 6.1 已执行

- 当前项目 `python -m ruff check feature_assistant ai_service tests`：**All checks passed**。
- 评审整改完成后，最终合并运行新增消歧/token/Web/飞书/评测导出，以及 Agent Driver/Tools/HTTP RAG/契约/意图共 10 个测试文件：`129 passed, 1 warning in 5.27s`（`--noconftest`，WinError 145 临时目录清理 warning 不影响结果）。
- knowledge_base `tests/test_feature_converters.py tests/test_feature_storage.py tests/test_feature_retrieval.py`：通过 `pytest.main` 并显式退出规避测试进程清理挂起，最终 **25 passed, 1 warning in 3.50s**；warning 是 `.pytest_cache` 无写权限。未运行 knowledge_base 全量测试。
- 评测导出独立测试由子任务报告 **8 passed**，并已包含在上述 129 项合并运行中。

### 6.2 未通过/未验证

- 普通 `pytest` 在本机初始化 Alembic 时复现已知沙箱错误：`sqlite3.OperationalError: no such table: main.conversations`，未进入用例。需要在沙箱外执行完整测试和 `alembic upgrade/check`。
- 未运行完整 pytest，因此不声明全量回归通过。
- 未连接真实 PostgreSQL，未验证并发、迁移一致性、导出查询计划。
- 未操作真实 Milvus，未重建集合并验证新字段过滤。
- 未做真实飞书按钮回调/投递联调。
- 未导出真实失败轨迹，也未完成 50–100 条人工标注；本轮只提供候选生成基础。

### 6.3 追加（2026-12-05 Qoder 整改后）

- 沙箱外完整 `pytest`：**420 passed / 0 failed**；`alembic heads` 单 head。历史失败归因见
  [20261205-qoder-review-remediation.md](20261205-qoder-review-remediation.md) §4（模块级 `NOW` deadline 过期 +
  `RunDetail.diagnostics` 不接受 `NULL`）。
- 仍未验证：真实 PostgreSQL 迁移/并发/导出查询计划、真实 Milvus 新集合、真实飞书回调、真实失败轨迹导出与人工标注。

## 7. 独立评审与整改

两轮独立只读评审共发现 4 项 P1 与 1 项残留 P1/P2：DEPRECATED 摘要匹配、跨域历史误选、top_k 截断漏候选、两段名称误删业务前缀、候选名白名单不一致、旧 token 空候选。均已修复并补回归，最终代码终审 PASS、无新增 P0/P1。逐项证据与 AC 结论见 `.trae/specs/feature-disambiguation-eval/review.md`。该 PASS 仅指离线代码验收，不覆盖真实 PG/Milvus/飞书或完整 pytest。

## 8. Qoder 评审整改（2026-12-05 追加）

评审原文：[review/20261205-qoder-union-identity-and-disambiguation-review.md](../review/20261205-qoder-union-identity-and-disambiguation-review.md)；
逐条核对与整改：[20261205-qoder-review-remediation.md](20261205-qoder-review-remediation.md)。本节只追加。

- **B-P1-1 状态确定性**：`_feature_resolution` 不再依赖集合迭代顺序。状态按 `("ACTIVE","DEPRECATED","UNKNOWN")`
  固定顺序排列，未知状态 `sorted()` 追加；同一 key/resource 出现多于一个状态即视为冲突并按序展开为各真实状态选项。
  `UNKNOWN + ACTIVE/DEPRECATED` 从「随机取一个」变为稳定澄清。
- **B-P1-2 导出候选字段对齐**：检索适配器 `_candidate_summary` 新增
  `feature_key/feature_id/display_name/domain/resource_id/status/owner`；导出器白名单改为同名，
  兼容旧事件 `resource` 键并输出为 `resource_id`，另导出 `snippet_chars`。导出样本现在能核对召回对象身份。
- **B-P2-1 诊断掩码**：内部诊断接口对 `diagnostics.candidates[].selection_token` 返回 `***`；不改库内数据。
- **B-P2-2 跨仓空值语义**：`ai_service/feature_identity.py` 新增 `clean_text`，`unknown/null/none/nan/无/未知/空` 归一为空串，
  与 knowledge_base `schemas._MISSING` 一致。
- **B-P2-3 `candidate_count`**：纳入 `_PAYLOAD_RULES["VALIDATION_FINISHED"]`（`optional_nonnegative_int`），
  并把原空断言改为真实断言（缺失/null 放行，非法值报错）；同时修正 `optional_*` 规则此前「缺省即报必填」的行为。
- **B-P2-4 token 状态**：移除 `CONFLICT`，只允许 `None/ACTIVE/DEPRECATED/UNKNOWN`（Driver 已把冲突展开为真实状态）。
- **B-P2-5 飞书授权口径（只改文档）**：代码把 `select_feature` 整体排除在 owner 校验之外，授权完全依赖 token，
  因此「是 owner 但不是原提问人」会被拒绝。以代码为准，本文件 §4 若有「owner 或原提问人」表述以此为准。
- **B-P3-1（只改文档）**：token 无 nonce/单次使用/轮换，重复使用同一 token 命中同一 `selection_request_ref` 幂等键，
  语义是「幂等而非单次有效」。
- **评测交付口径**：本轮交付的是「评测候选生成器」，不是评测闭环（无真实导出、人工标注回流、指标、阈值/CI）。

## 9. 后续建议

1. 在正常环境补跑完整 pytest、Alembic 往返与 `alembic check`；再在 PostgreSQL 测试库验证 Web/飞书选择闭环。
2. 用真实表格补 `feature_id/display_name/status`，建立权威目录接入；派生 key 只能作为过渡。
3. 新集合导入后做 10–20 条同名跨域、废弃、历史问法的检索验收，再评估 Recall@5 和错误分类。
4. 从真实失败轨迹抽样 50–100 条，人工填写 `expected_answer/human_labels`，不要直接把规则建议当标准答案。
