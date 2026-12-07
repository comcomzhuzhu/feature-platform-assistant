# 特征规范化、候选消歧与失败评测候选 - 实施计划

## Task 1: 知识库名称/身份/状态契约与导入

- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Description**:
  - 在 `knowledge_base/com/shizhuang/kb/feature_knowledge/schemas.py` 增强 `normalize_name`，增加 `feature_id/display_name/status/feature_key`、状态归一和派生 key 函数。
  - 扩展 `converters.py` 的列映射与表格内容，保留中文名、feature_id、status；未提供正式 ID 时保持空，feature_key 由 domain+规范名派生。
  - 扩展 `storage.py` Milvus scalar schema 与行转换；新集合必须通过显式名称创建，旧集合不做原地迁移。
  - 补充知识库单测：大小写/点号/表前缀/中文、废弃状态、缺失 ID、同名不同域 key、旧表格兼容。
- **Acceptance Criteria Addressed**: AC-1
- **Test Requirements**:
  - `rule` TR-1.1: `User.Click_Cnt_1d`、`user_click_cnt_1d`、`db.table.user_click_cnt_1d` 在明确表前缀规则下得到可解释的一致规范名；不得删除普通业务前缀造成额外合并。
  - `rule` TR-1.2: 状态中英文映射正确；feature_id/display_name 原值保留；无 feature_id 时字段为空且 feature_key 仍可派生。
  - `rule` TR-1.3: Milvus 行包含新增字段，旧样例记录无需新增必填输入即可通过。

## Task 2: 知识库特征过滤与候选聚合 API

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 扩展 `RetrieveRequest/RetrievalHit`：可选 `feature_key`、`feature_id`，返回身份/状态/中文名。
  - `build_filter` 在显式 feature_key 时生成稳定精确表达式；普通 feature_ref 不硬过滤。
  - 在 `retrieve` 后按 key 聚合候选，最多返回 5 个；提供候选列表和解析状态（UNIQUE/AMBIGUOUS/NONE/CONFLICT），同 key 多 chunk 不重复成多个特征。
  - 保证 scope、as_of、visibility 既有语义不变；名称直查和混合召回不因新字段缺失而误过滤。
  - 更新 API 测试与 knowledge_base 文档。
- **Acceptance Criteria Addressed**: AC-2、AC-5
- **Test Requirements**:
  - `rule` TR-2.1: feature_key 表达式正确且与 scope AND；feature_ref 单独存在时无 feature_key 子句。
  - `rule` TR-2.2: 同 key 多 chunk 聚合为一个候选；不同 domain/resource key 不合并；候选最多 5 个且来自 hits。
  - `rule` TR-2.3: ACTIVE/DEPRECATED 同时出现标记 CONFLICT；全 DEPRECATED 状态保留。

## Task 3: 当前项目检索契约与确定性消歧 Driver

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 2
- **Description**:
  - 扩展 AI-Service `RetrievalCitation`、RAG response、SearchKnowledgeInput/Result 或新增 resolve 工具，使 feature_key/候选/status 可从 RAG 传到 Driver。
  - 在 `AgentRequest` 增加可选 `feature_selection`（key、token、source turn），Session 后续传入；意图层输出规范化引用但不臆造身份。
  - Driver 在事实 DraftBuilder 前执行唯一/歧义/废弃判定；唯一 key 时以严格 filter 再检索或使用已限定结果，多候选返回 CLARIFY 和最多 5 个真实候选。
  - 明确历史问题可查询 DEPRECATED；无 feature_ref 的普通问题沿用现有行为；无命中不得推断不存在。
  - 记录解析结果、候选数、选择 key、原因码到现有 RAG/validation 事件。
- **Acceptance Criteria Addressed**: AC-2、AC-3、AC-5
- **Test Requirements**:
  - `rule` TR-3.1: 唯一 ACTIVE 候选执行严格过滤并继续回答；噪声 feature_ref 不硬过滤。
  - `rule` TR-3.2: 跨域/跨资源多候选、状态冲突、唯一 DEPRECATED 非历史问法均 CLARIFY，DraftBuilder 调用 0 次。
  - `rule` TR-3.3: 明确历史/废弃问题不被误拦；所有候选字段来自 provider，模型不能添加候选。
  - `rule` TR-3.4: 旧 AgentRequest 和无选择输入兼容。

## Task 4: 签名 selection token 与 Web 跨轮选择

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 3
- **Description**:
  - 使用标准库 HMAC-SHA256 和现有 internal/JWT 密钥派生独立用途密钥，实现 selection token issue/verify：conversation、source turn、feature_key、候选摘要、过期时间、user 绑定。
  - Web `AskRequest` 增加 `feature_selection`；服务端验证后把结构化选择保存到入站 Message.raw_payload 的受控字段，并传递到 ClaimedRun/worker/AgentRequest。
  - token 无效/过期/跨会话时返回 400/403 的稳定错误或重新澄清，不执行任意 key；重复 client_request_id 保持幂等。
  - 增加必要配置及示例；不新增数据库表/列。
- **Acceptance Criteria Addressed**: AC-4、NFR-3、NFR-6
- **Test Requirements**:
  - `rule` TR-4.1: 有效 token 通过且 AgentRequest.feature_selection.key 正确；伪造、过期、跨 conversation/user、错误候选摘要均拒绝。
  - `rule` TR-4.2: AskRequest 未带 selection 时旧行为不变；选择不拼接进 question；重复提交不创建额外 turn。
  - `rule` TR-4.3: 密钥不出现在响应、日志或 token payload 明文以外的位置；token 不含权限列表和完整证据。

## Task 5: 飞书候选卡与按钮创建下一轮

- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 4
- **Description**:
  - 新增 `feature_clarification_card`，使用与 Web 相同候选和 selection token，展示名称/域/资源/状态/负责人；每按钮携带 action=`select_feature`、conversation_id、source_turn_id、feature_key、selection_token。
  - `DeliveryService` 对 FEATURE_AMBIGUOUS 的 CLARIFY 使用候选卡，而非通用 answer 卡；无候选的普通澄清仍用文本。
  - 飞书回调验证原发起人、会话 active、source turn 与 token，调用 ConversationService.ask 创建下一轮；question 使用受控引导文本，原问题由 parent turn 恢复/传入。
  - 幂等处理重复点击，更新原卡为已选择状态；过期/无效 token 提示重新提问。
  - 补卡片 payload 与回调测试，真实飞书联调列为未验证。
- **Acceptance Criteria Addressed**: AC-4、AC-5
- **Test Requirements**:
  - `rule` TR-5.1: 最多 5 个按钮/选项，value 含稳定 key/token，不含完整 snippet；非原发起人被拒绝。
  - `rule` TR-5.2: 有效点击只创建一个新 turn/run，AskRequest 携带 selection；重复点击不重复创建。
  - `rule` TR-5.3: 过期/跨会话 token 不调用 ask；候选卡在 Web 与飞书使用同一数据。

## Task 6: 失败轨迹脱敏评测候选导出

- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Task 3（可与 4/5 并行）
- **Description**:
  - 新增只读导出服务/CLI，查询 runs/turns/messages/feedback/events/claims/citations，筛选 DEGRADED/CLARIFY/HANDOFF/DOWN，限制时间与数量。
  - 实现直接标识 HMAC 短码、文本敏感模式脱敏、`--no-text`、输出文件防覆盖和 JSONL schema v1。
  - 基于 outcome/error/validation/RAG diagnostics 预分类；所有标签为建议，review_status=PENDING、expected_answer=null。
  - 使用构造内存 SQLite 行或 fake rows 测试，不依赖真实 PG；文档给出在正常环境执行的命令和权限要求。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rule` TR-6.1: 四类来源均能入选，limit/time 过滤生效，导出只读。
  - `rule` TR-6.2: 至少三类预分类正确且记录依据；无失败信号样本不导出。
  - `rule` TR-6.3: 直接 ID 与邮箱/手机号/open_id/群 ID/密钥模式脱敏；`--no-text` 无问题/回答；文件已存在时拒绝覆盖；每行 JSON 可解析。

## Task 7: 文档、全量回归与独立评审整改

- **Status**: `completed`（离线代码/文档/定向测试/独立终审完成；完整 pytest 与真实环境验收限制见 review.md）
- **Priority**: medium
- **Depends On**: Task 1～6
- **Description**:
  - 写 `discuss/20261205-feature-disambiguation.md`，登记 CODE_GUIDE，更新 DESIGN/HANDOFF/README 与环境样例。
  - 记录 Milvus 新集合创建、字段、重导入、切换/回滚；真实 feature_id/status 依赖资料；飞书和 PostgreSQL E2E 未验证项；评测候选需人工标注。
  - 运行两个项目的可行测试和 Ruff，记录完整 pytest 的环境限制。
  - 队列完成后进行一次独立只读评审，逐项核实 AC，整改 actionable findings。
- **Acceptance Criteria Addressed**: AC-7 及全部 AC 独立复核
- **Test Requirements**:
  - `rule` TR-7.1: 文档字段、端点、配置、事件与代码一致；未声称旧集合自动迁移或真实质量提升。
  - `rule` TR-7.2: 当前项目 `python -m ruff check feature_assistant ai_service tests` 通过；knowledge_base 相关 pytest 通过；当前项目新增/受影响定向测试通过。完整 pytest 若受阻保留原始错误。
  - `rule` TR-7.3: 无本轮 Session 迁移、无未声明依赖、无真实密钥/群 ID/open_id 进入测试或文档。
  - `rubric` TR-7.4: 消歧可解释性；1-5；1 = 仍靠模型猜测且选择无法回传，3 = 能展示真实多候选但跨轮或状态语义不完整，5 = 唯一/歧义/废弃策略清晰，Web/飞书选择稳定回传且全程可审计；阈值 >=4；证据为脱敏样例和独立评审。
