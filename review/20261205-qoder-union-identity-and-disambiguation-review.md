# 2026-12-05 Qoder 评审：工单发起人 union_id 身份 + 特征消歧与失败评测候选

> 评审人：Qoder（独立只读评审，非本轮实现者）
> 日期：2026-12-05
> 范围：
> - 功能 A：[discuss/20261205-ticket-requester-union-identity.md](../discuss/20261205-ticket-requester-union-identity.md)、[discuss/20261202-ticket-group-binding-design.md](../discuss/20261202-ticket-group-binding-design.md)
> - 功能 B：[discuss/20261205-feature-disambiguation.md](../discuss/20261205-feature-disambiguation.md)、[docs/CODE_GUIDE.md](../docs/CODE_GUIDE.md)、[.trae/specs/feature-disambiguation-eval/{spec,tasks,review}.md](../.trae/specs/feature-disambiguation-eval/review.md)
> 方法：通读文档 → 亲自读关键代码（迁移、绑定服务、事件入口、鉴权、选择 token、导出器、Driver 消歧段）→ 两路只读代码取证（union 链路 / 消歧+评测链路）交叉核对。**本轮未运行 pytest、未执行迁移、未连接 PostgreSQL/Milvus/飞书**，所有测试结论均为引用文档自述。
> 性质：只读评审，未修改任何生产代码；本文件为评审产出，不进入 `docs/` 现行文档。

## 0. 总体结论

| 功能 | 代码评审 | 生产验收 | 一句话理由 |
| --- | --- | --- | --- |
| A 工单发起人 union_id | 有条件通过 | **BLOCKED** | 文档 7 项声称 6 项 CONFIRMED、1 项 PARTIAL；但事件入口 fail-open、绑定回调有 TOCTOU、群会话可被越权注入 |
| B 特征消歧 + 失败评测候选 | 有条件通过 | **BLOCKED** | 文档 10 项声称 9 项 CONFIRMED、1 项 PARTIAL；但 Driver 状态选择不确定、导出候选字段错配、评测闭环只到「部分基础」 |

评分（10 分制，均为我按下列维度的主观判断，非既有口径）：

| 维度 | A union_id | B 消歧/评测 | 说明 |
| --- | --- | --- | --- |
| 契约与文档一致性 | 8.5 | 9.0 | 两份变更文档与代码吻合度高，B 的规格/AC/评审三件套齐全 |
| 身份与安全 | 5.5 | 8.0 | A 把鉴权锚点换成非机密跨应用 ID，但入口信任边界未收紧 |
| 正确性/确定性 | 7.0 | 6.5 | A 的绑定并发与回复目标排序、B 的状态集合顺序与导出字段 |
| 测试覆盖 | 7.0 | 7.5 | 均为 fake/内存 SQLite，无真实 PG/Milvus/飞书；A 缺冲突与并发用例 |
| 可运维/上线准备 | 5.0 | 5.0 | 均未跑全量 pytest、未验真实实例、核心代码未进版本库 |

---

## 1. 功能 A：工单发起人改用 union_id 识别

### 1.1 文档声称逐条核对

| # | 文档声称 | 结论 | 证据 |
| --- | --- | --- | --- |
| 1 | 新迁移 `f6b7c8d9e0a1`，down revision `e1a2b3c4d5f6`，仅 DDL、7 个新列、2 个普通索引、不回填、不改历史 revision | CONFIRMED | [f6b7c8d9e0a1_ticket_requester_union_identity.py:20-21](../migrations/versions/f6b7c8d9e0a1_ticket_requester_union_identity.py#L20)、[:29-57](../migrations/versions/f6b7c8d9e0a1_ticket_requester_union_identity.py#L29)、[:60-77](../migrations/versions/f6b7c8d9e0a1_ticket_requester_union_identity.py#L60)；revision 链单头；新索引为非唯一普通索引，故不需要 `sqlite_where`/`postgresql_where`（仅部分唯一索引需要，见 `b3e7d1c9a5f2_ticket_group_binding.py:47-48`） |
| 2 | 绑定回调字段、长度限制、HMAC+timestamp+nonce、幂等与冲突规则、响应新增 `requester_union_id` | CONFIRMED | 鉴权 [internal_feishu.py:44-80](../feature_assistant/routers/internal_feishu.py#L44)；字段与长度 [schemas/__init__.py:319-344](../feature_assistant/schemas/__init__.py#L319)（`initiator_union_id` 1..64 必填、`oncall_union_ids` ≤100 且去空白去重、`group_created_at` 转 naive UTC）；冲突保留原值并告警 [ticket_group_service.py:115-141](../feature_assistant/services/ticket_group_service.py#L115)；响应字段 [internal_feishu.py:127](../feature_assistant/routers/internal_feishu.py#L127) |
| 3 | 消息解析 `sender.sender_id.union_id`、卡片解析 `operator.union_id`；5 个 schema 增 union 字段；入站与输入快照落 `sender_union_id` | CONFIRMED | [events.py:153](../feature_assistant/channels/feishu/events.py#L153)、[:583](../feature_assistant/channels/feishu/events.py#L583)；schema [schemas/__init__.py:89-91,122,220,260,360-362](../feature_assistant/schemas/__init__.py#L89)；落库 [conversation_service.py:578,648,719](../feature_assistant/services/conversation_service.py#L578)、[run_service.py:232](../feature_assistant/services/run_service.py#L232)、[handoff_service.py:296](../feature_assistant/services/handoff_service.py#L296) |
| 4 | 群聊触发：`mentioned_bot` → 收；`ACTIVE and is_owner` → 收；否则忽略；`is_owner` 两边都有 union 比 union，否则回退 open_id；`oncall_union_ids` 不参与触发 | CONFIRMED | [events.py:478-498](../feature_assistant/channels/feishu/events.py#L478)；[conversation_service.py:71-84](../feature_assistant/services/conversation_service.py#L71)（`if conversation.owner_union_id and union_id: 比 union；else 比 open_id`）；[conversation_service.py:796-822](../feature_assistant/services/conversation_service.py#L796)；`oncall_union_ids` 只在 [ticket_group_service.py:108-111](../feature_assistant/services/ticket_group_service.py#L108) 写入，从不参与判定 |
| 5 | 工单只读接口按 `owner_user_id` **或** `requester_union_id` 匹配 | CONFIRMED | [routers/tickets.py:19,28](../feature_assistant/routers/tickets.py#L19) → [ticket_service.py:28-31,47-50](../feature_assistant/services/ticket_service.py#L28)（`or_(owner_user_id == user_id, requester_union_id == user_id)` + `bind_status == BOUND`） |
| 6 | 删除全局配置 `FEISHU_TICKET_GROUP_ONCALL_OPEN_IDS` | CONFIRMED | `settings.py` 已移除该字段，`.env.example` / `.env.production.example` / `docker-compose.yml` / `Dockerfile` / `deploy.sh` / `README.md` / `docs/` 均无残留；仅历史 `discuss/20261202-*` 与旧 `dist/` 发布包提及 |
| 7 | 同步适配 `/收集`、文本问答、非文本、CLOSED/HANDOFF 提示、卡片解决与 CSAT、旧桥接发起人识别、回复目标「优先发起人最后一条」 | **PARTIAL** | 前六项均有对应改造（[events.py:408,421-429,456,529,551,700,715,743](../feature_assistant/channels/feishu/events.py#L408)、[handoff_service.py:281-283](../feature_assistant/services/handoff_service.py#L281)）；回复目标排序只在 [delivery.py:279-297](../feature_assistant/channels/feishu/delivery.py#L279) 实现，[reminder_service.py:113-127](../feature_assistant/services/reminder_service.py#L113) 与 [handoff_service.py:173-182,361-370](../feature_assistant/services/handoff_service.py#L173) 仍只按时间排序，无发起人优先 |

### 1.2 发现

#### A-P0-1 事件入口 fail-open，而 union_id 恰好是非机密的跨应用稳定标识

- 现象：明文事件（无 `encrypt` 字段）**完全不做签名校验**；verification token 为空时校验整段被跳过。
  [channels.py:80-102](../feature_assistant/routers/channels.py#L80)：只有 `payload.get("encrypt")` 为真才 `_verify_signature`；token 判断写成 `if settings.feishu_verification_token and token != ...`，配置为空即视为通过。
- 默认值与样例：`feishu_verification_token: str | None = None`（[settings.py:127](../feature_assistant/common/settings.py#L127)），`.env.example:107` 与 `.env.production.example:86` 都是空值。
- 生产校验不设防：[settings.py:166-191](../feature_assistant/common/settings.py#L166) 的 `validate_production_settings` 只要求 `INTERNAL_SERVICE_TOKEN`、`JWT_SECRET`、`DATABASE_URL`，既不要求 `FEISHU_VERIFICATION_TOKEN`/`FEISHU_ENCRYPT_KEY`，也不拒绝 `auth_mode=dev_header`（默认即 `dev_header`，[settings.py:38](../feature_assistant/common/settings.py#L38)）。
- 启动告警还会被抑制：[app.py:62-69](../feature_assistant/app.py#L62) 仅在 `feishu_app_id` 已配 **且** 长连接关闭时告警；长连接模式下 HTTP 路由仍然挂载，告警却不再出现。
- 影响：本次把「谁能冒充发起人」的判定从应用内 `open_id` 换成跨应用 `union_id`，而 `union_id` 不是凭证、且会通过 `TicketDetail.requester_union_id`、`MessageDetail.sender_union_id` 等接口回显。任意能访问该端点的调用方只要知道 `chat_id` + `union_id`，即可伪造消息事件获得免 @ 收集，或伪造 `card.action.trigger`（[events.py:583-605](../feature_assistant/channels/feishu/events.py#L583) → [ticket_group_service.py:160-189](../feature_assistant/services/ticket_group_service.py#L160)）把工单置 `RESOLVED`、会话置 `CLOSED`。
- 判定：这是既有入口缺陷，但**本次改动放大了它的影响面**，且变更文档 §5「限制」完全没有记录该信任假设。
- 建议（不代改）：生产 fail-closed —— `validate_production_settings` 要求 `FEISHU_VERIFICATION_TOKEN` 或 `FEISHU_ENCRYPT_KEY` 至少其一，长连接模式下直接不挂载 HTTP 事件路由；同时把「事件来源可信」写进变更文档的限制与上线检查项。

#### A-P1-1 绑定回调存在 TOCTOU，并发首绑会静默覆盖发起人

- [ticket_group_service.py:100-158](../feature_assistant/services/ticket_group_service.py#L100)：先 `ensure_pending_ticket` 普通 `select`（[:41-44](../feature_assistant/services/ticket_group_service.py#L41)），无 `FOR UPDATE`、无条件 UPDATE；两个并发首回调都读到 `PENDING`，都会执行 [:151](../feature_assistant/services/ticket_group_service.py#L151) `ticket.requester_union_id = requester_union_id`，后提交者覆盖前者，且**不会打冲突告警**（告警只在读取时已是 `BOUND` 的分支 [:121-128](../feature_assistant/services/ticket_group_service.py#L121)）。
- `_get_or_create_conversation` 的 `IntegrityError` 回退（[:256-265](../feature_assistant/services/ticket_group_service.py#L256)）只返回已存在会话，不会补 `owner_union_id`。
- 附带问题：冲突重回调会保留原 `requester_union_id`，但仍无条件覆盖 `group_name`/`summary`/`requester_name`/`oncall_union_ids`/`group_created_at`（[:103-113](../feature_assistant/services/ticket_group_service.py#L103)），形成「身份是 A 的、群名和值班名单是 B 的」混合记录。
- 建议：绑定走 `SELECT ... FOR UPDATE` 或条件 UPDATE（`WHERE bind_status='PENDING'`）抢占；冲突时整单拒绝刷新或明确只刷新白名单字段。

#### A-P1-2 工单只读接口的身份匹配等价于「知道 union_id 即可读」

- [ticket_service.py:28-31,47-50](../feature_assistant/services/ticket_service.py#L28) 把 `X-User-Id`/JWT `sub` 同时与 `owner_user_id`、`requester_union_id` 做字符串相等匹配。
- 默认 `auth_mode=dev_header`（[settings.py:38](../feature_assistant/common/settings.py#L38)）+ [auth.py:22-30](../feature_assistant/services/auth.py#L22) 原样信任 `X-User-Id`，因此任何调用方填入目标 `union_id` 即可列出并读取其全部已绑定工单；即便切到 `jwt`，也没有任何映射能证明 `sub` 就是一个 `union_id`（与 `conversation_owner_filter` 的命名空间混用同源，[conversation_service.py:87-92](../feature_assistant/services/conversation_service.py#L87)）。
- 文档 §5 已诚实写明「只是身份字符串匹配，不构成完整 SSO/角色 ACL」，但没有写明**默认鉴权模式下它可被直接利用**。README:394 与 DESIGN:639 只提示 `dev_header` 需置于网关后，未覆盖本接口。

#### A-P1-3 群会话可经网页接口越权注入（既有缺陷，但与本轮身份模型直接冲突）

- `POST /api/v1/chat/messages` 接受 `channel=feishu_group` + `external_ref`（[schemas/__init__.py:69-72](../feature_assistant/schemas/__init__.py#L69)，README:256 明确飞书渠道必须带 `external_ref`）。
- [conversation_service.py:921-932](../feature_assistant/services/conversation_service.py#L921)：非 web 渠道按 `channel + external_ref` 取到会话后**直接返回，不做 owner/群成员校验**（只有 `conversation_id` 分支在 [:902-905](../feature_assistant/services/conversation_service.py#L902) 校验）。因此知道 `chat_id` 的调用方可向已绑定工单群会话写入消息并触发 run。
- 同时 `sender_ref`/`sender_union_id` 取自请求体（[:146-156](../feature_assistant/services/conversation_service.py#L146)），非 web 渠道还会据此回填 `conversation.owner_union_id`（[:167-175](../feature_assistant/services/conversation_service.py#L167)，`feishu_group` 被显式排除）。
- 鉴权顺序瑕疵：`allow_non_owner=payload.feature_selection is not None`（[:165](../feature_assistant/services/conversation_service.py#L165)）在 token 校验（[:179](../feature_assistant/services/conversation_service.py#L179) 之后）之前就跳过 owner 校验。目前靠 token 校验兜底（token 绑定 user/union），未构成实际越权，但顺序应改为「先验 token 再解析会话」。

#### A-P2 级

| 编号 | 问题 | 证据 |
| --- | --- | --- |
| A-P2-1 | 「优先发起人最后一条消息」在历史会话上失效：`owner_union_id` 为 NULL 时 `Message.sender_union_id == None` 编译为 `IS NULL`，所有历史消息都被排到「发起人」位 | [delivery.py:273-297](../feature_assistant/channels/feishu/delivery.py#L273) |
| A-P2-2 | 提醒与桥接路径的回复目标仍无发起人优先 | [reminder_service.py:113-127](../feature_assistant/services/reminder_service.py#L113)、[handoff_service.py:173-182,361-370](../feature_assistant/services/handoff_service.py#L173) |
| A-P2-3 | `AskRequest.sender_union_id` 无 `max_length`，列是 `String(64)`，PostgreSQL 上会报错而非 400 | [schemas/__init__.py:89-91](../feature_assistant/schemas/__init__.py#L89) vs [models.py:197](../feature_assistant/models/models.py#L197) |
| A-P2-4 | `tickets.requester_union_id` 无索引，却是两个工单查询的 OR 条件 | [f6b7c8d9e0a1:37-39](../migrations/versions/f6b7c8d9e0a1_ticket_requester_union_identity.py#L37) vs [ticket_service.py:28-31](../feature_assistant/services/ticket_service.py#L28) |
| A-P2-5 | 回退不对称：会话有 union 而事件无 union 时，`is_conversation_owner` 静默回退 open_id，剥离 union 的事件仍可命中发起人 | [conversation_service.py:71-84](../feature_assistant/services/conversation_service.py#L71) |

#### A-P2-6 测试缺口

已有覆盖：跨应用发起人免 @、union 不同即使 open_id 相同也不收集、值班 union 只记录不免 @（[test_feishu_events.py:121-202](../tests/test_feishu_events.py#L121)）；卡片解决按 `operator.union_id` 放行/拒绝（[test_feishu_lifecycle.py:325-366](../tests/test_feishu_lifecycle.py#L325)）；绑定写入 `requester_union_id`/`requester_name`/`oncall_union_ids`/`group_created_at`（[test_ticket_group_binding.py:111-129](../tests/test_ticket_group_binding.py#L111)）；工单按 union 查询（[test_tickets.py:60-78](../tests/test_tickets.py#L60)）。

未覆盖：冲突回调「保留原 `requester_union_id`」这条规则本身（[test_ticket_group_binding.py:132-143](../tests/test_ticket_group_binding.py#L132) 只断言 `owner_user_id`）、并发首绑、`delivery.py` 发起人优先排序、历史 NULL union 会话的排序行为。

### 1.3 文档与规范问题

1. [20261202-ticket-group-binding-design.md:423](../discuss/20261202-ticket-group-binding-design.md#L423) 仍把 `FEISHU_TICKET_GROUP_ONCALL_OPEN_IDS` 列为「新增配置」，与本轮「已删除」冲突；文首 2026-12-05 增量说明只覆盖身份口径，建议在 §8.6 就地标注「已被 20261205 删除」。
2. 同文 §15「已核对当前代码：飞书会话键仍为 `chat_id:thread_root`……文字命令关单路径仍存在」（[:580](../discuss/20261202-ticket-group-binding-design.md#L580)）与 [CODE_GUIDE.md:35](../docs/CODE_GUIDE.md#L35)「Phase 1–3 已实施」已不一致。`discuss/` 不改写历史，但该结论句应加「实施后已失效」标注，否则读者会按过期结论动手。
3. 变更文档 §6 自述「最终一轮 56 passed / 2 failed」「全量 351 passed / 51 failed」。诚实记录值得肯定，但 **51 个失败**在合并前应有归因清单（至少按测试文件聚合），「与本次改动路径无关」目前只是断言。我无法在沙箱内复现，未做独立验证。
4. 变更文档 §5「限制」缺少事件入口信任假设、绑定并发语义、工单查询在 `dev_header` 下的可利用性三条。

---

## 2. 功能 B：特征规范化、候选消歧与失败评测候选

### 2.1 文档声称逐条核对

| # | 文档声称 | 结论 | 证据 |
| --- | --- | --- | --- |
| 1 | 规范化：NFKC/小写/非法字符转 `_`/合并重复；三段取最后一段，两段仅在左段登记 `FEATURE_QUALIFIER_PREFIXES` 时去前缀；原始 `feature_ref` 只做 query 增强，不做硬过滤 | CONFIRMED（跨仓有偏差） | AI-Service [feature_identity.py:17-32](../ai_service/feature_identity.py#L17)、前缀配置 [ai_service/settings.py:39-47](../ai_service/settings.py#L39)；knowledge_base `schemas.py:52-55,68-85`、`config.py:106-110`；两侧默认前缀集合均为空（`.env.example:65`、`.env.production.example:71`）；原始 ref 只进 query：[driver.py:781-788](../ai_service/runtime/driver.py#L781)、KB `retrieval.py:335-356`（名称表达式是独立 `client.query` 路径，向量路径只用 `expr`） |
| 2 | `feature_id` 缺失保持空串不伪造；`display_name` 可回落首个 alias；`status` 三值；`feature_key` = `id:<id>` 或 `derived:<domain\|_default>:<norm>`；完整身份 = key+resource；废弃不降低 trust | CONFIRMED | KB `schemas.py:120-123,161-170`；`retrieval.py:208-210,232-240`；trust 为独立排序轴 `retrieval.py:251-259,283-291`；[driver.py:1014-1020](../ai_service/runtime/driver.py#L1014) |
| 3 | 四个新 scalar 字段，旧集合不可只改环境变量继续用；本轮未建真实集合 | CONFIRMED | KB `storage.py:24-50` 新增字段、`:57-63` 拒绝回退到 `CHUNKS_COLLECTION`；knowledge_base `.env` 无任何 `FEATURE_*` 键（只有 `.env.example:13`） |
| 4 | `RetrieveRequest` 增 `feature_key`/`feature_id`，AI-Service 透传；仅显式身份生成精确表达式；候选最多 5、不含 snippet | CONFIRMED | KB `retrieval.py:46-48`、`api.py:65`、`retrieval.py:165-168`；[ai_service/retrieval.py:322-329](../ai_service/retrieval.py#L322)；上限 `retrieval.py:134,292`，`FeatureCandidate` 无 snippet（`retrieval.py:112-129`） |
| 5 | Driver 七步判定顺序（含二次检索不覆盖首轮证据、历史问法仅在身份唯一时收敛、状态冲突展开为两个真实状态、`SELECTION_NOT_IN_SCOPE`/`SELECTION_STATUS_REQUIRED`、候选聚合先于 top_k 截断） | CONFIRMED（一处确定性缺陷见 B-P1-1） | [driver.py:301-322](../ai_service/runtime/driver.py#L301)、[:335-350](../ai_service/runtime/driver.py#L335)、[:351-379](../ai_service/runtime/driver.py#L351)、[:381-429](../ai_service/runtime/driver.py#L381)、[:430-471](../ai_service/runtime/driver.py#L430)、[:473-502](../ai_service/runtime/driver.py#L473)（`:499` 保留首轮证据）、[:785](../ai_service/runtime/driver.py#L785) `top_k=20` + KB `retrieval.py:417-434` 聚合先截断、[:1156-1178](../ai_service/runtime/driver.py#L1156) |
| 6 | CLARIFY diagnostics 字段、`candidate_digest`/`selection_token` 由 Session 结算追加、`candidate_count`、无迁移 | CONFIRMED（`candidate_count` 未被校验） | [driver.py:1189-1215](../ai_service/runtime/driver.py#L1189)、[:1229](../ai_service/runtime/driver.py#L1229)；[run_service.py:871-926](../feature_assistant/services/run_service.py#L871)；`migrations/versions/` 无新增；`candidate_count` 不在 [run_event_service.py:46-53](../feature_assistant/services/run_event_service.py#L46) 的 `_PAYLOAD_RULES` |
| 7 | 选择 token：HMAC-SHA256 + 独立用途域、默认 600s、绑定会话/原轮次/key/resource/候选摘要/用户与 union、常量时间比较、空密钥 fail-closed、不入 `raw_payload`/AgentRequest/日志 | CONFIRMED | [feature_selection.py:66-73](../feature_assistant/services/feature_selection.py#L66)、[:85-88](../feature_assistant/services/feature_selection.py#L85)、[:91-122](../feature_assistant/services/feature_selection.py#L91)、[:125-217](../feature_assistant/services/feature_selection.py#L125)；TTL 来自 [settings.py:58](../feature_assistant/common/settings.py#L58)；`raw_payload` 过滤 `feature_selection`/`selection_token`（[conversation_service.py:180-188](../feature_assistant/services/conversation_service.py#L180)） |
| 8 | Web：恢复原问题、不拼接展示名、受控入站文本、token 摘要做幂等键、turn 详情只对 CLARIFY 输出白名单 | CONFIRMED | [schemas/__init__.py:61-67,183-209](../feature_assistant/schemas/__init__.py#L61)（非 CLARIFY 的 diagnostics 被清空，候选经 `FeatureCandidateDetail` 重校验）；[conversation_service.py:189-230](../feature_assistant/services/conversation_service.py#L189)、[:997-1059](../feature_assistant/services/conversation_service.py#L997)；幂等 [models.py:125-132](../feature_assistant/models/models.py#L125) |
| 9 | 飞书：候选卡最多 5 按钮、按钮带 token、回调校验、重复点击幂等、无效点击更新卡片、群选择立即提交不进 30 秒窗口 | PARTIAL（口径与文档不一致） | 卡片 [cards.py:237-282](../feature_assistant/channels/feishu/cards.py#L237)；回调 [events.py:631-692](../feature_assistant/channels/feishu/events.py#L631)、幂等 [:658-669](../feature_assistant/channels/feishu/events.py#L658)、失效卡片 [:770-776](../feature_assistant/channels/feishu/events.py#L770)；立即提交 [conversation_service.py:253-257](../feature_assistant/services/conversation_service.py#L253)。**但**文档写「会话 owner **或** 原提问人可点」，代码在 [events.py:605](../feature_assistant/channels/feishu/events.py#L605) 把 `select_feature` 整体排除在 owner 校验之外，授权 100% 依赖 token，因此「是 owner 但不是原提问人」会被拒（[test_feishu_feature_selection.py:175-186](../tests/test_feishu_feature_selection.py#L175) 正是断言这一点）。行为更安全，但与文档表述不符 |
| 10 | 评测导出 CLI：六个参数、拒绝覆盖、四类来源、预分类、固定行字段、直接 ID 用 HMAC 短码、脱敏、只读 | CONFIRMED（字段错配见 B-P1-2） | [cli/export_eval_candidates.py:37-56,63-66](../feature_assistant/cli/export_eval_candidates.py#L37)；[eval_candidate_export.py:38-46](../feature_assistant/services/eval_candidate_export.py#L38)、[:91-124](../feature_assistant/services/eval_candidate_export.py#L91)、[:290-299](../feature_assistant/services/eval_candidate_export.py#L290)、[:301-341](../feature_assistant/services/eval_candidate_export.py#L301)、[:701-777](../feature_assistant/services/eval_candidate_export.py#L701)（`is_human_label=False`、`review_status=PENDING`） |

### 2.2 「失败轨迹进入评测集」三态判定：**B（已有部分基础），不是 C**

按「完全没有 / 已有部分基础 / 已有完整闭环」三态严格判定，当前是 **B**。判定依据是闭环要素逐项缺失，而不是「有没有落库」或「有没有导出脚本」：

| 闭环要素 | 状态 | 证据 |
| --- | --- | --- |
| 失败轨迹可追溯（run events / diagnostics / claims / feedback 落库） | 有 | [run_event_service.py](../feature_assistant/services/run_event_service.py)、[run_service.py:817-822](../feature_assistant/services/run_service.py#L817) |
| 筛选 + 脱敏 + 预分类 + JSONL 导出器 | 有 | [cli/export_eval_candidates.py](../feature_assistant/cli/export_eval_candidates.py)、[eval_candidate_export.py](../feature_assistant/services/eval_candidate_export.py) |
| 真实导出跑过一次 | **无** | 仓库内只有 pytest 临时产物（`qoder/tmp/pytest-of-alex/...jsonl`），变更文档 §6.2 自述「未导出真实失败轨迹」 |
| 人工标注回流 | **无** | `human_labels` 与 `expected_answer` 只在 [eval_candidate_export.py:773-774](../feature_assistant/services/eval_candidate_export.py#L773) 被硬编码为 `[]`/`None`；全仓 `.py` 中除这两行外无任何读写 |
| 指标计算（Recall@5 / 引用正确性 / 分类准确率） | **无** | 全仓 `.py` 无 `recall@`/`precision`/`f1`/`eval_metric` 之类实现 |
| 阈值 / 回归门禁 / CI | **无** | 无 |
| 反哺提示词、参数或阈值 | **无** | `SUGGESTED_REASONS`（[:38-46](../feature_assistant/services/eval_candidate_export.py#L38)）是静态元组，只用于排序输出 |

结论：**run event 落库 + 只读导出器 = 可评测的数据基础，不等于评测闭环**。文档 §8 与 HANDOFF:508-509 也把标注与指标列为后续，因此这不是隐瞒，而是**功能命名与交付边界需要更明确**：本轮交付的是「评测候选生成器」，「失败轨迹进入评测集」若按闭环理解则尚未达成。

### 2.3 发现

#### B-P1-1 同身份 UNKNOWN+ACTIVE 时状态取值不确定，会静默丢证据

- [driver.py:1048-1055](../ai_service/runtime/driver.py#L1048)：`statuses = set(...)` 后 `raw_status = next(iter(statuses))`；`CONFLICT` 只在 `{"ACTIVE","DEPRECATED"}.issubset(statuses)` 时触发。
- 因此 `UNKNOWN + ACTIVE`（或 `UNKNOWN + DEPRECATED`）会走 `next(iter(set))`，取值依赖集合迭代顺序；Python 字符串哈希默认随机化，跨进程/重启结果可能不同。
- 该状态随后用于二次检索的 `_filter_result_by_status`（[:483-486](../ai_service/runtime/driver.py#L483)、[:1109-1124](../ai_service/runtime/driver.py#L1109)），另一状态的证据会被静默丢弃，且同一次提问在不同进程可能给出不同答案或不同候选。
- 建议：把 `UNKNOWN` 与 `ACTIVE`/`DEPRECATED` 的组合也纳入显式冲突（或定义确定性优先级并写测试），禁止依赖集合顺序。

#### B-P1-2 导出行的 `rag.candidates` 实际只剩 `score`，评测集看不到召回了什么

- 导出白名单是 `("feature_key","display_name","domain","resource","status")` + `score` + `exact_name_match`（[eval_candidate_export.py:832-850](../feature_assistant/services/eval_candidate_export.py#L832)）。
- 而事件里的 `candidates` 由 [tools.py:311](../ai_service/runtime/tools.py#L311) 写入 `_candidate_summary`，字段是 `source_id/source_type/title/doc_version/score/trust/visibility/disposition/snippet_chars/snippet_sha256_16`（[tools.py:402-416](../ai_service/runtime/tools.py#L402)）。
- 两侧只有 `score` 重叠 → 导出行的候选条目实际形如 `{"score": 0.42}`，`feature_key`/`display_name`/`domain`/`resource`/`status` 永远为空。
- 影响：`RECALL_EMPTY_OR_WRONG` 这一类预分类在导出样本里**没有可核对的召回证据**，后续也无法用导出行直接算 Recall@5，必须回查原始事件。这是评测交付物的核心可用性缺口。
- 建议：两侧字段名对齐（推荐在 `_candidate_summary` 补 `feature_key/display_name/domain/resource_id/status`，或让导出器按 `source_id` 侧写映射），并补一条「导出候选含 feature_key」的断言。

#### B-P2 级

| 编号 | 问题 | 证据 |
| --- | --- | --- |
| B-P2-1 | 选择 token 落库长期留存：`selection_token` 写入 `Run.diagnostics`（[run_service.py:922](../feature_assistant/services/run_service.py#L922)），内部诊断 API 原样返回（[run_diagnostics.py:327](../feature_assistant/services/run_diagnostics.py#L327)）。文档只承诺「不入 raw_payload / AgentRequest / 日志」，未覆盖持久化。风险有限（验签时强制 `exp`，[feature_selection.py:161](../feature_assistant/services/feature_selection.py#L161)），但属于数据卫生问题，建议诊断接口对 token 做掩码或单独字段授权 |
| B-P2-2 | 跨仓规范化不完全一致：knowledge_base 先过 `clean_text()`（`unknown/null/none/nan/无/未知/空` → 空串），AI-Service 侧没有这一步，同名输入在两个仓可能得到不同规范值 | KB `schemas.py:22-32,68` vs [ai_service/feature_identity.py:17](../ai_service/feature_identity.py#L17) |
| B-P2-3 | `candidate_count` 未纳入 `_PAYLOAD_RULES["VALIDATION_FINISHED"]`，字段从不被类型校验；对应测试只断言「未知键被忽略」，是空断言 | [run_event_service.py:46-53](../feature_assistant/services/run_event_service.py#L46) vs [test_feature_disambiguation.py:405-418](../tests/test_feature_disambiguation.py#L405) |
| B-P2-4 | token 允许 `status="CONFLICT"`（[feature_selection.py:203](../feature_assistant/services/feature_selection.py#L203)），但 `FeatureSelection.status` 是 `Literal["ACTIVE","DEPRECATED","UNKNOWN"] \| None`（[agent.py:103](../ai_service/contracts/agent.py#L103)）。当前不可达（Driver 会把冲突展开为两个真实状态），属潜在校验失败 |
| B-P2-5 | 飞书选择授权口径与文档不一致（见 2.1 第 9 项），需二选一：改文档或补 owner 分支 |
| B-P3-1 | 无 nonce/单次使用/轮换，重放只靠 `selection_request_ref` + `(conversation, client_request_id)` 唯一约束兜底；文档应写明「幂等而非单次有效」 | [feature_selection.py:85-88](../feature_assistant/services/feature_selection.py#L85)、[models.py:125-132](../feature_assistant/models/models.py#L125) |

#### 已核实为「做对了」的高风险规则

- 候选只来自真实、已过滤的 hits，无编造：[tools.py:298-338](../ai_service/runtime/tools.py#L298) → [driver.py:1015](../ai_service/runtime/driver.py#L1015)。
- 无命中不推断特征不存在：[:343-350](../ai_service/runtime/driver.py#L343) `NO_EVIDENCE` 降级、[:1168-1169](../ai_service/runtime/driver.py#L1168)。
- 选择不能扩大权限：`_filter_result_by_status` 只收窄已过滤结果（[:1109-1124](../ai_service/runtime/driver.py#L1109)），scope 在 [:302-307](../ai_service/runtime/driver.py#L302)、[:802-814](../ai_service/runtime/driver.py#L802)、[tools.py:396-397](../ai_service/runtime/tools.py#L396) 强制。
- Web 白名单未泄露 token 或检索内部细节：[schemas/__init__.py:183-209](../feature_assistant/schemas/__init__.py#L183)。

### 2.4 既有独立评审（`.trae/.../review.md`）的结论边界

该评审给出「代码终审 PASS，无未关闭 P0/P1」，我认可它在**代码级**的判断，但需要补三条边界：

1. 它的 PASS 明确限定「离线代码验收」，未覆盖真实 PG/Milvus/飞书，也未覆盖完整 pytest（其 §4 已列明），这点诚实。
2. 它**没有覆盖本功能的第三项交付（评测集）是否闭环**：AC-6 判 PASS 的依据是导出器测试，而导出器字段错配（B-P1-2）恰好落在「导出物是否可用于评测」这一层，测试无法发现。
3. B-P1-1（状态集合顺序）与 B-P2-3（空断言）属于「测试全绿但仍可出错」的类别，说明 Driver 消歧段的断言应增加跨进程确定性校验与字段存在性校验。

### 2.5 测试覆盖实况

| 文件 | 实际断言内容 | 缺口 |
| --- | --- | --- |
| [test_feature_disambiguation.py](../tests/test_feature_disambiguation.py)（418 行） | 16 个 Driver 用例，基于 fake `CapturingRetrieval` 手工构造 `RetrievalCitation`；覆盖唯一收敛、噪声 ref、白名单前缀、多资源澄清、ACTIVE+DEPRECATED 展开、仅 DEPRECATED 证据、历史收敛/不收敛、状态询问、null resource 非通配、status 必填、越界选择、≤5 上限 | 无真实 Milvus/BGE/HTTP；无 UNKNOWN+ACTIVE 组合；`:405` 为空断言 |
| [test_feature_selection.py](../tests/test_feature_selection.py)（135 行） | 5 个纯单测：有效 token 与稳定 `selection_request_ref`（且 ref 不含 token）、伪造/跨会话/跨用户参数化、过期、union 优先、空密钥 fail-closed | 无重放/轮换用例 |
| [test_feature_selection_flow.py](../tests/test_feature_selection_flow.py)（340 行） | 3 个 SQLite 集成：Web 签发→选择进入 agent、DEPRECATED 状态候选、伪造/跨会话不建 turn | 无并发/重复 token 竞态 |
| [test_feishu_feature_selection.py](../tests/test_feishu_feature_selection.py)（194 行） | 3 个：卡片 ≤5 且无 snippet；有效点击恰好 1 个选择 turn、重复点击幂等、`merged_question` 为原问题、入站文本受控；非 owner + 过期 token 不建 turn | 无真实飞书回调；无跨会话卡片用例 |
| [test_eval_candidate_export.py](../tests/test_eval_candidate_export.py)（730 行） | 8 个：四类来源+分类+行结构+脱敏、`--no-text` 与 HMAC fail-closed、since/until/limit/conversation 与只读、失败无 outcome 与 EXECUTION_FAILED、防覆盖、CLI fail-closed、CLI 写 JSONL、`redact_text` 模式 | 全部内存 SQLite；无真实 PG 导出；无「导出候选含 feature_key」断言；无标注回流 |
| [test_feature_intent_ref.py](../tests/test_feature_intent_ref.py)（18 行） | 2 个正则用例：普通英文词不当 ref、字段式 ref 可提取 | — |

knowledge_base 侧 `test_feature_retrieval.py`（硬过滤仅在已解析时、domain/resource/status 聚合、先聚合后截断）均基于 `FakeMilvus`。

两个仓库都没有：真实集合重建、真实 BGE-M3 召回质量、真实飞书 E2E、PostgreSQL 导出、标注→指标→阈值的任何回路。

---

## 3. 两个功能共同的问题

1. **核心代码尚未进版本库。** `ai_service/`、`.trae/`、`review/`、`feature_assistant/schemas/`、`feature_assistant/cli/`、`services/feature_selection.py`、`services/eval_candidate_export.py`、两个新迁移与 20+ 测试文件均为 untracked；两个功能的关键实现目前只存在于工作区。合并前应先入库，否则评审结论无法绑定到具体提交。
2. **全量回归未跑。** 两份文档都记录了沙箱 `no such table: main.conversations` 限制，并明确不声明全量通过（处理得当）。但功能 A 自述 351 passed / 51 failed，这一量级需要归因清单而非一句「与本次无关」。
3. **生产门禁（两项功能共用，均未满足）**：
   - 沙箱外完整 `ruff check feature_assistant ai_service tests` + `pytest` + `alembic upgrade head`/`alembic check`；
   - PostgreSQL 测试库上的绑定幂等/并发、选择闭环与导出查询计划；
   - 真实 Milvus 新集合重建与 10–20 条同名跨域/废弃/历史问法检索验收；
   - 真实飞书租户：确认 bot1/bot2 同一服务商主体、消息与卡片事件确实返回 `union_id`、候选卡按钮回调与投递；
   - 评测：从真实失败轨迹抽样 50–100 条人工标注，再谈 Recall@5 与引用正确性。

---

## 4. 建议处理顺序（仅建议，未改动代码）

1. **先堵信任边界**：A-P0-1（事件入口 fail-closed / 长连接下不挂 HTTP 路由）、A-P1-2（工单查询在 `dev_header` 下的可利用性）、A-P1-3（`external_ref` 群会话无 owner 校验）。这三条决定「能不能对外暴露」，优先级高于功能细节。
2. **再修确定性缺陷**：A-P1-1（绑定并发与冲突覆盖范围）、B-P1-1（状态集合顺序）、B-P1-2（导出候选字段错配）。每条都应配一条能在当前测试体系下失败的回归用例。
3. **然后补文档口径**：20261202 设计稿 §8.6 过期配置行与 §15 过期代码结论；B 的飞书「owner 或原提问人」表述；两份变更文档的「限制」补齐信任假设与并发语义。
4. **最后做验收**：先入库 → 沙箱外全量测试 → PG/Milvus/飞书真实联调 → 评测标注。B 的第三项交付在真实标注完成前，不应按「评测闭环」对外表述。

## 5. 我未验证的事项

- 未运行任何测试、迁移或导出命令；文档中的 passed/failed 数字均为引用。
- 未连接 PostgreSQL / Milvus / 飞书，未核对真实租户的 `union_id` 主体一致性与事件字段。
- 未逐行通读 `ai_service/runtime/driver.py` 全文（664+ 行）与 `eval_candidate_export.py`（915 行）的每一段；上述结论基于消歧段、状态判定段、导出行构造段与适配器候选摘要段的定向阅读加两路取证交叉核对，可能仍有未覆盖分支。
- knowledge_base 侧结论来自取证代理的定向阅读，我未亲自复核其每一处行号。
