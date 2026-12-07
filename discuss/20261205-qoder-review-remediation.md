# Qoder 评审（union 身份 + 特征消歧/评测候选）逐条核对与整改

> 日期：2026-12-05
> 性质：变更记录（代码已改）。评审原文：[review/20261205-qoder-union-identity-and-disambiguation-review.md](../review/20261205-qoder-union-identity-and-disambiguation-review.md)
> 范围：只整改经逐条读代码核实成立的缺陷；涉及信任边界与对外契约的条目只记录、不擅自改（见 §5 待决策）。

## 1. 核对结论

评审列出的 P1/P2 逐条读代码核实，**全部成立**（非误报）。已修 11 项，2 项只补文档口径，4 项需决策后处理。

| 编号 | 评审结论 | 核实 | 处理 |
| --- | --- | --- | --- |
| B-P1-1 | 同身份 `UNKNOWN + ACTIVE/DEPRECATED` 时状态取值依赖集合迭代顺序 | 成立 | 已修（固定顺序 + 视为状态冲突并展开） |
| B-P1-2 | 导出候选与检索适配器字段名错配，导出实际只剩 `score` | 成立 | 已修（两侧同名 + 旧 `resource` 键归一 + 补 `snippet_chars`） |
| B-P2-1 | `selection_token` 落 `Run.diagnostics` 且被诊断接口原样返回 | 成立 | 已修（诊断接口掩码，不改库内数据） |
| B-P2-2 | AI-Service 侧缺 knowledge_base `clean_text` 的空值语义 | 成立 | 已修（`unknown/null/none/nan/无/未知/空` → 空串） |
| B-P2-3 | `candidate_count` 未纳入 `_PAYLOAD_RULES`，测试为空断言 | 成立 | 已修（纳入校验 + 真实断言） |
| B-P2-4 | token 允许 `status="CONFLICT"`，与 AgentRequest 契约不符 | 成立（当前不可达） | 已修（移除 `CONFLICT`） |
| B-P2-5 | 飞书选择授权口径与文档不一致 | 成立 | 只补文档（代码行为更安全，不改） |
| B-P3-1 | token 无 nonce/单次使用，只靠幂等键兜底 | 成立 | 只补文档（幂等而非单次有效） |
| A-P1-1 | 绑定回调 TOCTOU，并发首绑静默覆盖；冲突回调覆盖群元数据 | 成立 | 已修（行锁 + 强制刷新 + 只补空值 + 冲突不覆盖） |
| A-P1-3 | 群会话可经网页接口越权注入；`allow_non_owner` 早于验签 | 成立 | **未修，需决策**（见 §5） |
| A-P2-1 | `owner_union_id` 为 NULL 时 `== None` 编译为 `IS NULL`，历史消息全被当成发起人 | 成立 | 已修（只对已知身份生成比较条件） |
| A-P2-2 | 提醒与桥接路径无发起人优先 | 成立 | 已修（reminder / handoff 两处） |
| A-P2-3 | `AskRequest.sender_union_id` 无 `max_length`，PG 报 500 而非 400 | 成立 | 已修（`sender_ref` / `sender_union_id` 均 `max_length=64`） |
| A-P2-4 | `tickets.requester_union_id` 无索引却是 OR 查询条件 | 成立 | 已修（新迁移 `a1c2d3e4f5b6`） |
| A-P2-5 | union 回退不对称（会话有 union、事件无 union 时静默回退 open_id） | 成立 | **未修，需决策**（见 §5） |
| A-P2-6 | 测试缺口（冲突保留、并发首绑、发起人优先排序、历史 NULL 排序） | 成立 | 已补 5 条回归用例（并发首绑仍无法在 SQLite 上验证，见 §4） |
| A-P0-1 | 事件入口 fail-open（明文事件不验签、token 为空即跳过、生产校验不要求） | 成立 | **未修，需决策**（见 §5） |
| A-P1-2 | `dev_header` 下工单只读接口「知道 union_id 即可读」 | 成立 | **未修，需决策**（见 §5） |

## 2. 公开接口与数据契约变化

- `POST /api/v1/chat/messages`：`sender_ref` / `sender_union_id` 增加 `max_length=64`，超长返回 400（此前在 PostgreSQL 上会 500）。
- `GET /internal/v1/agent/diagnostics`：`runs[].diagnostics.candidates[].selection_token` 固定返回 `***`；其余字段不变。
- `RunDetail.diagnostics` 允许 ORM `NULL`（`dict | None`），非 CLARIFY 仍统一输出 `{}`。
- 事件契约：`VALIDATION_FINISHED.candidate_count` 纳入 payload 校验；`optional_*` 规则现在允许字段整体缺省（此前缺省即报「必填」）。
- 检索事件候选摘要（`RAG_RETRIEVAL_FINISHED.candidates[]`）新增 `feature_key / feature_id / display_name / domain / resource_id / status / owner`。
- 评测导出行 `rag.candidates[]` 与上同名；旧事件的 `resource` 键归一为 `resource_id`，新增 `snippet_chars`。
- 新迁移 `a1c2d3e4f5b6`（down revision `f6b7c8d9e0a1`）：仅 DDL，为 `tickets.requester_union_id` 建普通索引；模型同步 `index=True`。
- 绑定回调语义：重复回调**只补空值**，不再覆盖 `group_name / summary / requester_name / oncall_union_ids / group_created_at`；历史 BOUND 工单补 `union_id` 只允许同一 `open_id` 的回调。

## 3. 关键实现选择

- **状态冲突判定**：把 `UNKNOWN` 与 `ACTIVE`/`DEPRECATED` 的组合也纳入冲突，按 `("ACTIVE","DEPRECATED","UNKNOWN")` 固定顺序展开为各真实状态选项，未知状态 `sorted()` 追加。放弃「定义 UNKNOWN 优先级」的做法，因为静默丢弃另一状态证据会让同一提问跨进程给出不同答案。
- **绑定并发**：`SELECT ... FOR UPDATE` + `populate_existing` 强制刷新，使后到者必须看到已提交的 `BOUND`；SQLite（仅测试）忽略 `FOR UPDATE`，唯一约束仍是最终保护。未改为条件 UPDATE，因为会话创建与工单状态需在同一事务内保持一致。
- **冲突回调只补空值**：宁可不刷新群名/值班名单，也不允许「身份是 A、群元数据是 B」的混合记录；代价是建群方改名后需人工订正。
- **发起人优先排序**：只对非空身份生成比较条件；两侧都为空时用 `false()`，退化为纯时间排序。
- **诊断掩码**：只在展示层掩码，不改库内 token（Web/飞书下一轮仍需验签）；token 本身已强制 `exp`。
- **跨仓空值语义**：AI-Service 侧新增 `clean_text`，与 knowledge_base `schemas._MISSING` 保持一致，避免同名输入在两个仓得到不同规范值。

## 4. 实测状态（2026-12-05）

- `ruff check feature_assistant ai_service tests`：通过。
- 沙箱外完整 `pytest`：**420 passed / 0 failed**（此前文档记录的 25–51 个失败已全部归因并修复，见下）。
- `alembic heads`：单 head `a1c2d3e4f5b6`；未在真实 PostgreSQL 上执行 `upgrade` / `check`。
- 定向回归（`--noconftest`）：`test_feature_disambiguation` / `test_feature_selection*` / `test_feishu_feature_selection` / `test_eval_candidate_export` / `test_agent_driver` / `test_agent_tools` / `test_http_rag_retrieval` / `test_agent_contracts` / `test_feature_intent_ref` / `test_run_diagnostics` 共 139 passed。
- A 侧（沙箱外）：`test_ticket_group_binding` / `test_delivery` / `test_handoff_csat_reminder` / `test_tickets` / `test_feishu_events` / `test_feishu_lifecycle` / `test_turn_messages` / `test_run_events` / `test_internal_agent_api` / `test_schema_migration` 共 91 passed。

**历史失败归因（回应评审 §1.3.3）**：全量失败与本轮功能改动无关，共两类，均为测试自身的时间炸弹与一处 schema 回归：

1. `tests/test_structured_draft_builder.py`（25 例）与 `tests/test_http_rag_retrieval.py`（1 例）：模块级 `NOW = utcnow()` + `deadline_at=NOW+30s`，全量回归执行到该文件时 deadline 已过期，模型/工具调用降级为 `MODEL_DEADLINE_EXCEEDED` / `TIMEOUT`。单独跑该文件全部通过，可复现「单跑绿、全量红」。已改为按调用时刻取 `utcnow()`。
2. `RunDetail.diagnostics` 不接受 ORM `NULL`（`test_recalled_message_excluded_from_merge`、`test_retry_notice_created`、`test_close_records_input_messages`）：上一轮把 `diagnostics` 加进 `RunDetail` 时未允许 `None`。已改为 `dict | None` 并由 validator 统一成 dict。

**未验证**：真实 PostgreSQL 上的 `FOR UPDATE` 行为与查询计划、真实 Milvus 新集合、真实飞书租户（`union_id` 主体一致性、卡片回调）、真实失败轨迹导出与人工标注；并发首绑在 SQLite 上无法验证，需 PG 实测。

## 5. 待决策（未改代码）

1. **A-P0-1 事件入口 fail-closed**：是否让 `validate_production_settings` 强制要求 `FEISHU_VERIFICATION_TOKEN` 或 `FEISHU_ENCRYPT_KEY` 至少其一，并在长连接模式下不挂载 HTTP 事件路由？属部署与信任边界变更，且会影响现有本地/测试启动方式。
2. **A-P1-2 工单只读接口**：`dev_header` 下「填入目标 union_id 即可列出其工单」。是否改为仅 `owner_user_id` 匹配、或要求网关/JWT 映射证明 `sub` 是 union_id？
3. **A-P1-3 网页接口注入群会话**：`POST /api/v1/chat/messages` 接受 `channel=feishu_group` + 自报 `sender_ref/sender_union_id`，知道 `chat_id` 即可向已绑定工单群会话写消息并触发 run。可选方案：(a) 该端点拒绝非 web 渠道；(b) 非 web 渠道要求 `is_conversation_owner`；(c) 保持现状、只在网关侧限制。方案 (a)/(b) 会改变现有接口语义并需改测试（如 `tests/test_turn_messages.py` 依赖非发起人群成员经该端点入站）。
4. **A-P2-5 union 回退不对称**：会话有 union 而事件无 union 时静默回退 open_id。收紧后「剥离 union 的事件」将不再命中发起人，可能影响旧事件与历史会话，需确认可接受性。
5. **评测交付口径**：当前是「评测候选生成器」，不是闭环（无真实导出、人工标注回流、指标、阈值/CI）。对外表述需统一。
6. **入库**：本轮与上一轮的关键实现仍未进版本库，评审结论无法绑定提交；是否现在提交由你决定。

## 6. 限制

- 事件入口信任假设未收紧：明文事件不做签名校验、`FEISHU_VERIFICATION_TOKEN` 为空即跳过校验；`union_id` 不是凭证且会经接口回显，因此「谁能冒充发起人」仍取决于入口可信。
- 绑定并发只在 PostgreSQL 上有行锁保证；SQLite 忽略 `FOR UPDATE`。
- 选择 token 仍是「幂等而非单次有效」：无 nonce/轮换，重复使用同一 token 会命中同一 `selection_request_ref` 幂等键。
- 飞书候选卡的选择授权完全依赖 token：`select_feature` 不走 owner 校验，因此「是 owner 但不是原提问人」会被拒绝（与旧文档「owner 或原提问人」表述不同，以代码为准）。
- 诊断接口掩码只覆盖 `diagnostics.candidates[].selection_token`；若未来把 token 写进其他字段需同步处理。
