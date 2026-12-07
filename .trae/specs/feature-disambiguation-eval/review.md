# 独立评审记录：特征消歧与失败评测候选

> 日期：2026-12-05  
> 方式：独立只读 Agent 评审 + 主流程逐项核对/修复 + 定向测试  
> 范围：本项目与 `d:\pyproject\knowledge_base` 本轮改动  
> 结论：**代码终审 PASS，无未关闭 P0/P1；离线 AC-1～AC-7 通过。真实 PostgreSQL/Milvus/飞书 E2E 与完整 pytest 仍为 BLOCKED，不能视为生产验收完成。**

## 1. 评审发现与关闭证据

### 第一轮：FAIL（4 项 P1）

| 编号 | 问题 | 修复 | 复核 |
| --- | --- | --- | --- |
| P1-1 | 同 key/resource 的 DEPRECATED 候选回查只匹配 key/resource，可能取到 ACTIVE，导致摘要不一致、合法选择被拒 | `ConversationService._validate_feature_selection` 在 claims.status 非空时同时匹配状态；新增 DEPRECATED Web 选择及旧客户端省略 status 的幂等测试 | 已关闭 |
| P1-2 | 历史问法在跨域歧义中先过滤为 DEPRECATED，可能自动选择某个域 | 先统计 key/resource；仅唯一身份允许按历史意图收敛状态，多身份继续 CLARIFY；新增跨域历史测试 | 已关闭 |
| P1-3 | top_k=5 截断发生在候选聚合前，同 key 多 chunk 可能挤掉其他特征 | Driver 候选检索 top_k=20；knowledge_base 在 top_k 截断前聚合全部有效 fused hits；新增 retrieval 聚合测试 | 已关闭 |
| P1-4 | 任意两段名称被当成表前缀，误删 `User.Feature` 的业务前缀 | 三段 `db.table.column` 取最后一段；两段仅当左段登记 `FEATURE_QUALIFIER_PREFIXES` 时去前缀；两个项目共用配置；补默认/白名单测试 | 已关闭 |

### 第二轮：1 项残留 P1 + 1 项 P2

- **P1：候选名归一未使用表前缀白名单。** 已在 `_feature_resolution` 中同时对引用与 `feature_names/aliases` 传入同一前缀集合；新增 `db.user_gender` Driver 测试，终审确认关闭。
- **P2：旧无 status token 遇多状态时可能得到空候选。** 已在 `status_required` 时返回同 key/resource 的 ACTIVE/DEPRECATED 可选项；测试断言两个状态，终审确认关闭。
- 修复过程中出现的 `status_required` 初始化位置错误已修正，完整 Driver 回归通过，未保留 `if False`/占位代码。

## 2. AC 逐项结论

| AC | 离线结论 | 证据与边界 |
| --- | --- | --- |
| AC-1 名称/元数据 | PASS | knowledge_base 规范化、配置化两段前缀、feature_id/display_name/status、缺失 ID 不伪造；相关 25 项测试通过 |
| AC-2 唯一才硬过滤 | PASS | 原始 feature_ref 不硬过滤；显式 key/resource 过滤与 scope AND；候选聚合先于 top_k 截断 |
| AC-3 不确定不生成事实答案 | PASS（离线） | 多 key/resource、状态冲突、唯一 DEPRECATED、跨域历史均有 Driver 测试；DraftBuilder 0 次；历史证据按状态与 evidence_id 精确裁剪。真实召回质量未评测 |
| AC-4 Web/飞书稳定选择 | PASS（离线） | HMAC 绑定会话/原 turn/用户或 union/key/resource/status/候选摘要；过期、篡改、跨会话/用户、重复提交、DEPRECATED 回查均有测试；真实飞书未联调 |
| AC-5 真实候选与最小泄露 | PASS | 最多 5 项，来自已过滤 citations；Web 白名单投影，飞书不含 snippet/raw metadata/token 以外的内部证据字段 |
| AC-6 脱敏评测 JSONL | PASS（离线） | 8 项导出测试覆盖四类来源、筛选、预分类、脱敏、`--no-text`、防覆盖、只读与 CLI；真实 PG 导出未运行，脱敏仍需人工抽查 |
| AC-7 回归/文档/评审 | PASS（离线流程） | Ruff 全绿；本项目 129 项定向测试、knowledge_base 25 项测试通过；CHANGE/DESIGN/HANDOFF/README/CODE_GUIDE/环境样例已更新；本评审记录与 tasks 状态补齐 |

## 3. 最终实测

- 本项目：

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests
# All checks passed!

.\.venv\Scripts\python.exe -m pytest --noconftest `
  tests/test_feature_disambiguation.py tests/test_feature_selection.py `
  tests/test_feature_selection_flow.py tests/test_feishu_feature_selection.py `
  tests/test_eval_candidate_export.py tests/test_agent_driver.py `
  tests/test_agent_tools.py tests/test_http_rag_retrieval.py `
  tests/test_agent_contracts.py tests/test_feature_intent_ref.py -q
# 129 passed, 1 warning in 5.27s
```

- knowledge_base：

```text
tests/test_feature_converters.py
tests/test_feature_storage.py
tests/test_feature_retrieval.py
=> 25 passed, 1 warning in 3.50s
```

warning 分别为临时目录清理（WinError 145）与 `.pytest_cache` 无写权限，不影响上述测试断言。

## 4. 未完成的真实环境验收

以下项目不能标记为通过：

1. 普通完整 `pytest`：本机 Alembic 初始化复现已知沙箱错误 `sqlite3.OperationalError: no such table: main.conversations`，未进入用例；需在沙箱外运行完整 pytest、Alembic upgrade/check。
2. PostgreSQL：未验证迁移一致性、并发/幂等、只读导出查询计划与真实数据导出。
3. Milvus：未创建新集合、重导入或验证新字段的真实过滤；旧集合必须按文档换新名称重建。
4. 飞书：未进行真实企业应用卡片样式、回调和端到端投递联调。
5. 质量闭环：未导出真实失败轨迹，未完成 50–100 条人工标注，也未测量 Recall@5 或回答正确率提升。

因此，本轮交付是**可测试的功能闭环与离线验收通过**，不是生产上线或质量提升的实证结论。

## 5. 追加：2026-12-05 Qoder 评审发现的边界（已整改）

Qoder 独立评审（`review/20261205-qoder-union-identity-and-disambiguation-review.md`）指出本评审 PASS 的三条边界，均成立并已处理：

1. 本 PASS 只覆盖离线代码验收，未覆盖真实 PG/Milvus/飞书与完整 pytest —— 完整 pytest 已在沙箱外跑通（420 passed），其余仍未验证。
2. 未覆盖「评测集是否闭环」：AC-6 依据导出器测试，而导出候选字段错配（B-P1-2）恰在「导出物是否可用于评测」这一层，测试无法发现。已对齐字段并补「导出候选含 feature_key / 检索摘要含身份字段」断言。
3. 「测试全绿但仍可出错」：B-P1-1（状态集合顺序）与 B-P2-3（空断言）已分别补确定性用例与真实断言。

整改明细见 `discuss/20261205-qoder-review-remediation.md`。评测交付口径：本轮是「评测候选生成器」，不是评测闭环。
