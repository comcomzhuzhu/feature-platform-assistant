# 特征规范化、候选消歧与失败评测候选 - 需求规格

## Overview

- **Summary**：把 `feature_ref` 从单一、易受噪声影响的名称提示，升级为“规范化名称 → 真实检索候选 → 唯一身份硬过滤 / 多候选 CLARIFY → 稳定选择进入下一轮”的闭环；同时把 DEGRADED/CLARIFY/HANDOFF/点踩回答导出为脱敏、待人工标注的评测候选 JSONL。
- **Purpose**：提升字段名、中文名、别名和跨域特征的召回确定性；避免在多个同名/跨域/废弃候选中猜测并生成事实答案；让真实失败轨迹可进入后续质量评测。
- **Target Users**：查询特征口径的算法/产品同学、研发值班、知识库维护者、质量评测人员。

## 现状判断

| 建议 | 现状 | 结论 |
| --- | --- | --- |
| 大小写/下划线/点号/表名前缀归一化 | knowledge_base `normalize_name` 仅小写、非法字符转 `_`、合并下划线；未去表名前缀，未统一 `.` 与 `_` 的等价边界；Session 意图只返回原始 `feature_ref` | 需增强并共享规则 |
| 特征名/中文名/别名/业务域 | 已有 `feature_names/aliases/feature_domain/owner`；中文名可能混在 aliases，缺少独立 `display_name`、`feature_id`、状态与权威目录语义 | 需补结构化字段和导入映射 |
| 同名/跨域/历史废弃区分 | 有 domain/resource/trust/status 文本，但 status 只影响 trust；检索不按稳定特征身份聚合，也无歧义判定 | 需候选聚合、状态与消歧 |
| `feature_ref` 同时增强 query 与 metadata filter | 当前只增强 query/名称直查，明确不做硬过滤；scope filter 与 feature_ref 无关 | 仅“唯一确定/用户已选”时硬过滤，噪声仍只增强 |
| 无法唯一确定时不生成事实答案 | 当前无候选歧义检测；多候选会一起进入模型，可能混合口径 | 需 CLARIFY 提前返回，不调用事实生成 |
| 澄清候选卡片与稳定选择 | 有通用按钮和订单选项式交互基础，但无特征候选卡、无 selected_feature 契约、无跨轮传递 | 需 Web + 飞书完整选择闭环 |
| 失败轨迹反哺评测 | 已有 run events、outcome/diagnostics、answer claims/citations 和 Message.feedback；无筛选、脱敏、预分类、JSONL 导出 | 需只读导出 CLI，不自动生成标准答案 |

## Goals

1. 建立确定性的特征引用规范化与候选身份模型，兼容平台真实 `feature_id` 和无目录时的派生身份。
2. 候选只能来自真实知识库 hits，不让模型编造；区分 ACTIVE/DEPRECATED/UNKNOWN、业务域、资源表、负责人和来源版本。
3. 唯一、可用且与用户限定 scope 一致的候选可用于 `feature_key` metadata filter；多候选或冲突时返回可选择的 CLARIFY。
4. Web 与飞书用户选择后，下一轮携带经过服务端校验/签名的稳定候选身份，而非仅展示文本。
5. 支持从真实失败与负反馈生成去标识化、可追溯的评测候选，并按可解释规则预分类。

## Non-Goals

- 不建设完整权威特征平台、实时特征目录、血缘图或在线特征值查询。
- 不自动判定“哪个同名特征才是用户想要的”，不通过向量相似度强行消除所有歧义。
- 不把派生 `feature_key` 宣称为平台正式 feature_id；不保证旧 Milvus 集合原地拥有新字段。
- 不做自动标准答案生成、自动 RAGAS 评分、批量回放平台或质量指标看板。
- 不新增用户级文档 ACL；候选仍受既有 scope/visibility 过滤。
- 不改变工单/HANDOFF 状态机、会话 latest-wins、租约和消息幂等语义。
- 不在本机操作真实 Milvus/PostgreSQL 数据或重建正式集合。

## User-Confirmed Scope

- 完整闭环含飞书按钮和 Web 结构化选择。
- 评测输出为“脱敏、待人工标注候选 JSONL”，不是完整评测平台。
- 新字段通过新集合名和重建/重导入说明上线；不假装旧集合兼容新 metadata 列。

## Functional Requirements

### FR-1：名称规范化与结构化元数据

- 提供共享的规范化函数：Unicode NFKC、大小写统一、空白/不可见字符清理、点号与下划线边界统一、重复分隔符合并；去掉可配置的常见表名前缀（至少支持 `table.column` 最后一段），但不得盲目删除包含业务含义的前缀。
- 保留原始展示名；规范化只用于匹配和过滤。
- `FeatureKnowledgeRecord` 增加可选：`feature_id`、`display_name`、`status`、`deprecated` 语义可由 status 推导、`feature_key`（或等价稳定身份）。
- Excel/CSV 映射支持 feature_id、display_name/中文名、status/状态；未提供时不得编造正式 ID。
- 状态至少归一为 `ACTIVE / DEPRECATED / UNKNOWN`；“废弃/下线/deprecated”映射 DEPRECATED，“启用/在线/active”映射 ACTIVE，其余 UNKNOWN。
- 同一来源、同一规范名的多行重复仍按现有导入错误处理；不同来源/表的同名特征不得被错误合并为同一身份。

### FR-2：知识库检索返回特征身份与候选

- Milvus schema 增加 `feature_id/display_name/status/feature_key` 等所需字段；新集合必须显式命名，文档给出重建和切换步骤。
- `RetrieveRequest` 增加可选 `feature_key` 与 `selected_feature_id`（或统一 `feature_identity`）；`feature_ref` 保持可选自然语言/字段引用。
- 当且仅当请求带有已解析的 `feature_key` 时，将其作为硬过滤；原始 `feature_ref` 仍只做 query/名称增强，不直接硬过滤。
- `RetrievalHit` 返回上述身份、状态、domain、resource、owner、score 等；检索响应增加去重后的候选列表与 `ambiguous`/解析元数据（可放在 coverage 的受控扩展中，但推荐显式字段）。
- 候选按 `feature_key` 聚合多个 chunk；展示名、domain、resource、owner、status、代表性 source/version 必须来自 hits，不允许模型生成。
- 同一 key 下存在 ACTIVE 与 DEPRECATED 冲突时标记状态冲突，不得静默选择“最新”。

### FR-3：Agent 唯一解析、歧义澄清与严格过滤

- 意图层保留原始 `feature_ref`，同时提供规范化引用；中文显示名可由候选召回辅助解析，但不得把任意中文短语当作确定身份。
- 在事实生成前增加特征解析步骤：先按现有召回获取候选，再决定：
  1. 无明确字段引用/无候选：沿用现有检索与回答策略，不得仅凭“无命中”判断特征不存在；
  2. 原始引用只匹配一个可用 key：将该 key 用于后续严格过滤和 query 增强；
  3. 多个不同 key、同 key 状态冲突、或唯一候选已 DEPRECATED 且用户未明确询问历史：返回 CLARIFY，不生成事实答案；
  4. 用户已选择有效 key：严格按该 key 检索；若选择无效/过期/不在当前会话或 scope 中，返回可重新选择的 CLARIFY 或稳定错误，不回退到猜测。
- 若用户问题明确询问“废弃/历史/旧版本”，DEPRECATED 候选可以作为目标资料回答，但 VERSION/status 必须基于证据，不得声称当前线上仍可用。
- 候选最多 5 个，按 ACTIVE 优先、精确名称、score/来源可信度等确定性规则排序；排序不改变用户选择的身份。
- CLARIFY outcome 的 diagnostics 必须包含 `reason_code=FEATURE_AMBIGUOUS`、原始引用、候选列表和 selection token；答案文本由服务端渲染为“你指的是以下哪个特征？”及编号/域/表/状态/负责人。
- 候选卡片与 API 输出使用同一候选数据；不把内部 source snippet、完整 raw metadata 或 principal 暴露给普通用户。
- 解析过程和选择结果写入结构化事件/诊断 payload，复用现有 RAG/阶段事件，不新增数据库迁移。

### FR-4：Web 结构化选择与飞书按钮跨轮闭环

- Web `AskRequest` 增加可选 `feature_selection`，包含 `feature_key` 与 `selection_token`；不得只接受用户拼回的展示名称。
- 服务端校验 token 的签名、过期时间、conversation_id、turn_id、候选 key 集合和用户/会话绑定；校验通过后把选择写入本轮结构化输入，不写入或伪造用户自然语言。
- 飞书候选卡每个按钮携带 selection token、conversation_id、原 turn_id 和 feature_key；卡片回调只允许原发起人操作，并复用 `ConversationService.ask` 创建下一轮。
- 飞书按钮创建的新轮次 question 使用明确但简短的系统引导文本（例如“我选择了上述特征，请继续回答原问题”），同时在 `AskRequest.feature_selection` 中携带选择；原问题从父 turn/历史中恢复，不要求用户重新输入完整问题。
- 重复点击同一 token/按钮必须幂等：返回已提交状态或原卡片更新，不创建重复问题/run；token 过期时提示重新提问，不执行检索。
- worker 将结构化选择传入 `AgentRequest`；AI-Service 不信任客户端自报的任意 key，必须能验证 Session 生成的 selection context（内部 token + 签名/摘要或等价可信机制）。
- 选择后仍执行 scope/visibility 和证据校验；token 不是 ACL 通行证。

### FR-5：失败轨迹导出为待人工标注 JSONL

- 提供只读 CLI/脚本，按时间范围、limit、conversation 可选过滤，从 PostgreSQL 导出 DEGRADED、CLARIFY、HANDOFF、answer message feedback=DOWN 的样本。
- 每条候选包含：稳定 sample_id、创建时间、渠道（不含用户标识）、脱敏问题/回答、outcome/error_code、run/attempt、repair/validation 摘要、RAG 命中/过滤/coverage 摘要、claims/citations 摘要、feedback、建议分类。
- 默认删除/替换 user_id/open_id/chat_id/conversation_id/message_id/run_id 等直接标识；内部关联 ID 可使用 HMAC/哈希短码，原文中的邮箱、手机号、open_id、群 ID、URL 凭据和密钥模式必须脱敏。
- 自动预分类至少覆盖：`FEATURE_REF_ERROR`、`RECALL_EMPTY_OR_WRONG`、`VERSION_ERROR`、`EVIDENCE_UNSUPPORTED`、`AMBIGUITY_CLARIFY`、`HANDOFF`、`USER_DOWN`、`OTHER`；一条样本可有多个 reason，并记录分类依据，不把规则猜测写成人工标签。
- 输出 JSONL 每行包含 `schema_version=1`、`review_status=PENDING`、`expected_answer=null`、`human_labels=[]`、`redaction_applied=true`；支持 `--output`，默认不覆盖已有文件。
- 不连接真实模型自动打分，不把失败样本自动当作标准答案；导出过程不修改业务表。

### FR-6：测试、文档与上线边界

- knowledge_base 增加规范化、导入映射、候选聚合/过滤测试；当前项目增加意图、消歧、token、Web/飞书回调、worker 传递、脱敏导出测试。
- 新增 `discuss/20261205-feature-disambiguation.md`，并在 `docs/CODE_GUIDE.md` 登记；同步 `docs/DESIGN.md`、`docs/HANDOFF.md`、`README.md`、`.env.example` / `.env.production.example`（如新增配置）。
- 文档写清 Milvus 新集合重建/重导入、selection token 密钥配置与轮换、旧数据限制、评测候选不是正式 benchmark。
- 运行可行的 Ruff、knowledge_base pytest 和当前项目定向测试；完整 pytest 若受 Alembic 沙箱限制须如实记录。

## Non-Functional Requirements

- **NFR-1**：确定性优先；业务同义词通过导入别名/配置获得，不在代码中硬编码具体业务特征名。
- **NFR-2**：所有候选与 citation 一样受 source/domain/resource/visibility 过滤；token 不得扩大权限。
- **NFR-3**：选择 token 使用现有可用密码学依赖或标准库 HMAC，不明文保存密钥；默认短时有效（建议 10 分钟），常量时间比较，拒绝错误/过期/跨会话重放。
- **NFR-4**：导出默认安全：不包含密钥、真实用户/群标识和完整敏感 raw_payload；原始问题/回答仅在必要范围保留并脱敏，提供 `--no-text` 只导出元数据的选项。
- **NFR-5**：兼容旧 AgentRequest/旧事件/无选择输入；新增字段均可选，契约版本按破坏性影响决定是否升级。
- **NFR-6**：不新增 Session 数据库迁移；若实现发现必须持久化 token/选择表，应先暂停并更新规格取得确认。
- **NFR-7**：导出为低频运维工具，使用短事务/分批读取，不在 API 请求中同步扫描全表或调用外部模型。

## Constraints

- 当前助手与 `d:\pyproject\knowledge_base` 是两个项目；知识库改动需遵守其现有风格和依赖，当前项目遵守 AGENTS.md 的文档 DoD。
- 运行时 PostgreSQL；pytest 使用临时 SQLite。沙箱内完整 Alembic 测试仍可能报 `no such table`。
- 真实 `feature_id`、状态和中文名依赖实际 Excel 列；未提供时只能使用派生身份/UNKNOWN，不能伪造数据质量。
- 飞书卡片实际按钮回调需测试企业联调；本轮自动化测试只能验证 payload/路由/服务调用，不能宣称真实飞书端到端已通过。
- 不提交 Git commit，不回滚无关工作区改动。

## Assumptions

1. 同一 `feature_key` 可聚合多个来源 chunks；其生成规则为 `domain|normalized_name`，domain 为空时使用 `_default`，并加可读前缀以避免与真实 ID 冲突。
2. 真实 `feature_id` 存在时优先作为稳定身份；没有时才使用派生 key。选择 token 同时绑定 key、原 turn 和候选摘要，服务端无需新表即可验证。
3. 父问题可从原 turn 的 merged_question 获取；群聊收集窗口中的多消息仍以原 turn 为准。
4. 评测导出可以在有 PostgreSQL 访问权限的正常环境执行；本机若无可用数据库，仅以构造数据的单测验证，不宣称真实导出已运行。

## Acceptance Criteria

### AC-1：名称规范化与元数据导入

- **Type**: `rule`
- **Given**: 名称包含大小写、点号、重复下划线、空白、`db.table.column`，以及带 feature_id/display_name/status 的表格
- **When**: 规范化并转换/导入记录
- **Then**: 等价名称得到一致规范值，展示名保持原样；feature_id/中文名/状态被保留，废弃状态正确映射；缺少正式 ID 时不编造
- **Pass Condition**: 知识库规范化和表格映射测试通过，旧样例仍可转换
- **Evidence**: knowledge_base pytest、脱敏构造记录断言

### AC-2：唯一候选才使用 feature_key 硬过滤

- **Type**: `rule`
- **Given**: 原始 feature_ref 有噪声、唯一可用 key、用户已选 key 三种请求
- **When**: 构造检索 filter 并执行
- **Then**: 原始噪声 ref 不产生 feature_key 硬过滤；唯一解析/已选 key 生成正确表达式；scope 条件继续生效
- **Pass Condition**: filter 表达式和 mock Milvus 查询测试通过，无 `in [[]]` 等非法结构
- **Evidence**: `test_feature_retrieval.py`、检索 API 契约测试

### AC-3：多候选或不确定状态不生成事实答案

- **Type**: `rule`
- **Given**: 同名跨域、同域不同资源、ACTIVE/DEPRECATED 冲突、唯一 DEPRECATED 且未问历史、用户明确问历史
- **When**: 执行 Agent
- **Then**: 前四类按规格返回 CLARIFY 或允许的历史路径，不调用事实 DraftBuilder；候选来自 hits；明确历史问题可继续并受证据约束
- **Pass Condition**: Driver 测试断言 outcome、reason、候选数量和模型调用次数；无证据时不伪造候选
- **Evidence**: `test_feature_disambiguation.py`、Driver 回归

### AC-4：Web/飞书选择以稳定身份进入下一轮

- **Type**: `rule`
- **Given**: 有效/过期/伪造/跨 conversation/重复的 selection token，以及 Web 和飞书请求
- **When**: 提交选择或点击按钮
- **Then**: 有效选择生成新 turn/run 并把 feature_key 传入 AgentRequest；无效选择被拒绝且不执行任意 key；重复点击不重复创建；非发起人不能操作
- **Pass Condition**: token 单测、AskRequest/worker 传递测试、飞书回调测试通过
- **Evidence**: API/服务/渠道测试与请求 payload 断言

### AC-5：候选卡片和 API 数据真实且不泄露内部信息

- **Type**: `rule`
- **Given**: 多个真实 hits 聚合出的候选
- **When**: 渲染 CLARIFY、Web 响应或飞书卡片
- **Then**: 每项含 key/token/展示名/domain/resource/status/owner（缺失为 null/空），最多 5 项；不出现模型编造项、完整 snippet、Authorization 或 raw metadata
- **Pass Condition**: 卡片与 API schema 测试通过，敏感 negative assertion 成立
- **Evidence**: 卡片/API 测试和脱敏样例

### AC-6：失败轨迹可导出为脱敏待标注 JSONL

- **Type**: `rule`
- **Given**: 构造的 DEGRADED/CLARIFY/HANDOFF/DOWN 数据、敏感文本和直接标识
- **When**: 运行导出器（测试数据库或 fake rows）
- **Then**: 样本被筛选、预分类并写为逐行合法 JSON；默认 PENDING、expected_answer=null；直接标识和敏感文本被脱敏；`--no-text` 不输出问题/回答；重复运行默认不覆盖
- **Pass Condition**: 导出器测试覆盖四类来源、至少三种 reason、脱敏和文件保护；只读查询不更新数据
- **Evidence**: `test_eval_candidate_export.py`、样例行

### AC-7：回归、文档与实测边界

- **Type**: `rule`
- **Given**: 两个项目的实现与文档
- **When**: 运行 Ruff、knowledge_base pytest、当前项目定向测试并核对文档
- **Then**: 可行测试通过；CODE_GUIDE/DESIGN/HANDOFF/README/变更文档一致；说明新 Milvus 集合、token 配置、旧数据限制和未完成的真实飞书/PG/E2E
- **Pass Condition**: 命令结果如实记录，无全量通过或真实数据导出的不实声明；独立评审无阻断 finding
- **Evidence**: 测试输出、变更文档、独立 review.md
