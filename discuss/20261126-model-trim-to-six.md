# 2026-11-26 变更：数据模型精简为 6 张表

> 关联：[DESIGN.md](../docs/DESIGN.md) 第 6 节、[20261126-data-model-redesign.md](20261126-data-model-redesign.md)
> 迁移：`52d84575eeb7_initial_schema_v2_six_tables.py`（基线重建）

## 决策

初版模型落了 10 张表，但按代码实际使用盘点，其中 4 张没有写入方：

| 表 | 问题 | 处理 |
| --- | --- | --- |
| `conversation_participants` | 只写不读；messages 已有 `sender_type` / `sender_ref` | 删除，参与者从 messages 派生 |
| `run_steps` | 建表未写入；runs 已有耗时、错误、token | 删除，做步骤级 trace 时再迁移新增 |
| `knowledge_sources` | 建表未写入；schema 取决于检索/权限方案 | 删除，接真实检索时迁移新增 |
| `knowledge_documents` | 同上；citations 已有版本快照，不依赖它 | 删除，同上 |

结论：**提前建预留表并不省迁移**（真正落地时字段大概率要改），还会固化错误 schema、增加测试与文档维护面。
精简为 6 张：`conversations` / `messages` / `turns` / `runs` / `tickets` / `citations`。

## 代码变更

- `models/models.py`：删除 4 张表与 `Citation.document_id`；模块说明改为 6 表。
- `models/enums.py`：删除 `ParticipantType/Role`、`RunStepType/Status`、`KnowledgeSyncMode/DocStatus`；
  `KnowledgeSourceType` 保留为引用来源类型。
- `services/conversation_service.py`：删除参与者写入与相关导入。
- `services/run_service.py`：引用落库不再写 `document_id`。
- `models/__init__.py`：仅导出 6 个模型。
- 迁移：删除 `1d9775052bca`，基线重建为 `52d84575eeb7`（6 表 + 部分唯一索引）。
- 测试：`test_schema_migration` 期望表集合改为 6；其余 22 个用例保持通过。

## 后续新增触发条件

| 功能 | 需要新增的表/字段 |
| --- | --- |
| 值班同学读取会话、转人工权限 | 参与者表或按 messages 派生 + 角色规则 |
| 步骤级耗时/工具轨迹 | `run_steps` |
| 真实检索、文档版本对账 | `knowledge_sources` + `knowledge_documents`；`citations.document_id` |
| 向量检索 | 切片表或外部向量库（按选型） |

## 验证

- `alembic upgrade head` 成功，`alembic check` 无漂移。
- `python -m pytest`：**22 passed**。
- 模型表集合：`citations / conversations / messages / runs / tickets / turns`。

## 涉及文件

- 修改：`models/models.py`、`models/enums.py`、`models/__init__.py`、
  `services/conversation_service.py`、`services/run_service.py`、`tests/test_schema_migration.py`、
  DESIGN / README / HANDOFF / 重设计文档 / 渠道文档 / CODE_GUIDE。
- 删除：`migrations/versions/1d9775052bca_initial_schema_v2.py`。
- 新增：`migrations/versions/52d84575eeb7_initial_schema_v2_six_tables.py`、本文。
