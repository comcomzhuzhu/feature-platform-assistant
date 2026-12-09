# 任务卡 D 执行记录：确定性策略层、aspects 过滤与 handoff 一等命令

> 任务卡：[20261209-task-card-policy-layer-and-handoff.md](20261209-task-card-policy-layer-and-handoff.md)
> 执行日期：2026-12-09
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §12.1、§12.4
> 口径：样本数字均来自「该窗口 70 条普查 + LLM 预标注经甲方复核」，
> 不是线上误判率、准确率或长期趋势；窗口内 25/70 为 6 个问题重复，另有 12 条问候、4 条噪声。

## 1. 范围与结论

| 项 | 状态 | 结论 |
| --- | --- | --- |
| T1 确定性策略层 `policy.py` | 完成 | 支持 `ConversationUnderstanding` 与 `IntentResult` 两种输入；枚举/兼容矩阵拒绝、风险分层、固定澄清问题、域外 deny |
| T2 aspects 多标过滤 | 完成 | 多标行 28/70（40%）→ **9/70（12.86%）**，≤20%；17 条 `usage` 全部过滤且可解释；非 deny 行金标 aspects 全保留；存在性高危 0 |
| T3 handoff 一等命令 | 完成 | 显式转人工时 driver 产出 `ReplyType.HANDOFF`；复用既有 `finish_attempt`/outbox；未新增副作用通道 |
| 路由 | 未改 | driver 仍由 `RuleBasedIntentClassifier` 决定 workflow；policy 的 `workflow_id` 不参与本轮选择 |

未改 `claims.py`、`workflows.py`、`intent.py`、`feature_assistant/**`、`CONTRACT_VERSION`、
`AgentEventType`；未新增依赖；未打 `dist/`。

## 2. T1：策略层接口与规则

新增 `ai_service/runtime/policy.py`，纯函数式、无网络/数据库调用。

```python
class PolicyEngine:
    def decide(
        self,
        *,
        understanding: ConversationUnderstanding | None = None,
        intent: IntentResult | None = None,
        question: str = "",
        catalog_available: bool = True,
        retrieval_available: bool = True,
        clarification_failures: int = 0,
    ) -> PolicyDecision: ...
```

`PolicyDecision` 字段：

| 字段 | 说明 |
| --- | --- |
| `workflow_id` | 静态映射的 workflow；`None` 表示拒绝 |
| `aspects` | 过滤后的方面 |
| `needs_clarification` / `clarification_question` | 只能取服务端固定问题 |
| `risk_tier` | `low` / `medium` / `high` |
| `handoff` / `handoff_reason` | 一等转人工命令与服务端固定原因 |
| `deny_reason` | `INTENT_UNKNOWN` / `INTENT_ROUTE_INCOMPATIBLE` / `BUSINESS_QUERY_DISABLED` / `WORKFLOW_DISABLED` / `OUT_OF_SCOPE` |
| `filtered_aspects` | `aspect + reason`，reason 为 `aspect_not_allowed_for_workflow` / `usage_without_integration_context` / `workflow_denied` |

固定澄清问题（常量，不接受模型文本）：

- `CLARIFY_MISSING_SUBJECT`：缺主体；
- `CLARIFY_MULTIPLE_NAMES`：多名称；
- `CLARIFY_MIXED_ASPECTS`：存在性+属性混合。

规则落点：

1. `IntentResult` 走 `validate_compatibility`；非法组合直接 deny，不静默 fallback；
2. 风险分层：`existence`、`request_permission`、`feature_route=unsure`（目录覆盖不确定）为
   `high`；`definition/unit/source/version/lookup/usage/lineage/quality` 为 `medium`；
   `smalltalk/unsupported/business_query` 为 `low`；
3. 多名称 / 存在性+属性混合 / 缺主体 → `needs_clarification=true` + 固定问题；
4. 存在性只保留方面标记，策略层不生成任何“存在/不存在”事实；
5. `out_of_scope` 一律 deny，不降级为 `knowledge_qa`。

## 3. T2：aspects 过滤与实测

白名单（写死）：

| workflow | 允许方面 |
| --- | --- |
| `feature_consultation` | definition、unit、source、version、lookup、usage、lineage、quality、existence |
| `feature_requirement` | definition、usage、source |
| `knowledge_qa` | definition、usage |
| `smalltalk` | 空 |

`usage` 额外规则：必须同时满足「workflow 允许」与「问题含显式接入语义」
（接入/怎么用/用法/调用/使用方式/接入文档/接口/示例/样例/api/sdk），否则以
`usage_without_integration_context` 过滤。只靠 allowlist 无法收敛卡 C 的 17 条 `usage` 多标。

70 条金标实测（LLM aspects 来自已提交 shadow 报告；分歧行取 `llm` 快照，
未分歧行与规则 aspects 相同）：

| 指标 | 过滤前 | 过滤后 |
| --- | --- | --- |
| 多标行 | 28/70（40%） | **9/70（12.86%）** |
| `usage` 多标实例 | 17 | 0（全部进入 `filtered_aspects`） |
| 金标 aspects 保留 | 48/48 | 44/48；4 条缺口全部落在 deny 行 |
| 存在性高危（规则 vs 策略） | 0 | 0 |
| 过滤计数自洽 | — | 每行 `kept + filtered == 去重后输入` |

- 非 deny 行逐行断言 `expected.aspects ⊆ decision.aspects`，召回未下降；
- 剩余 9 条多标：lookup 2（被 deny 的 business_query）、existence 问法上的 definition 5、
  quality 2；均不再包含 `usage`；
- 按策略判定分布：workflow `feature_consultation 43 / smalltalk 15 / knowledge_qa 1 / deny 11`；
  风险 `high 5 / medium 41 / low 24`；deny `OUT_OF_SCOPE 4 / WORKFLOW_DISABLED 5 /
  BUSINESS_QUERY_DISABLED 2`；本窗口无显式转人工样本，handoff 0。

限制：shadow 报告只保留 50 条分歧行与首个 `feature_ref`。本卡用 `all_fields` 一致率
（0.2857 → 20/70 全等）校验分歧未被截断；但多条 mention 无法重建，因此 70 条上的
澄清计数只作参考，不作为验收指标。

## 4. T3：handoff 一等命令

`driver.py` 在 `Phase.ROUTE`（`INTENT_VALID`）之后、既有澄清分支之前新增唯一 policy 调用点：

- policy 判定 `handoff=true` → 构造 `ReplyType.HANDOFF` outcome，携带服务端固定
  `handoff_reason`，`diagnostics.reason_code=POLICY_HANDOFF`、`risk_tier`；
- 直接进入既有 `_finalize`/`verify_outcome`/`render_outcome`，不进入 GATHER，不调用工具或模型；
- Session 侧仍是既有 `finish_attempt` 与 outbox 语义，未新增第二套副作用通道；
  现有 `test_agent_finish.py::test_handoff_without_switch_only_saves_recommendation`
  覆盖 HANDOFF 结算路径。

本轮 driver 只传入 `intent + question`，因此实际生效的是**显式请求人工**规则
（转人工/转接人工/人工客服/真人客服/找人工/要人工/叫人工/人工介入/human agent/handoff）。
policy 同时支持另外两条 §6 裁定项 A 的触发条件：

- 高风险（如 existence）+ 目录与知识库均不可用；
- 连续澄清失败 ≥2 次。

这两条需要运行时可用性/会话状态，当前单点调用拿不到，留给卡 E 在失败点传入；
本卡未改变任何非 handoff 场景的行为。

## 5. 接口/契约变化

- 新增 `ai_service/runtime/policy.py` 与 `PolicyEngine/PolicyDecision`；
- `AgentDriver.__init__` 新增可选 `policy` 参数，默认 `PolicyEngine()`；
- `driver.py` 新增 policy 调用与 HANDOFF 分支，其他分支未改；
- 未改 `CONTRACT_VERSION`、未新增 `AgentEventType`、未改 claims/workflows/intent；
- `docs/AI_SERVICE.md` 不在本卡白名单，未补「确定性策略层」小节；卡 E 接线时需补。

## 6. 未验证

1. LLM 理解未接入路由（卡 E）；策略层对 `ConversationUnderstanding` 的验证目前只到
   离线单测与 shadow 报告回放。
2. 「高风险且目录/RAG 均不可用」「连续澄清失败」两条 handoff 触发条件未在 driver 接线，
   仅策略层单测覆盖。
3. 真实飞书/Web 入口的 HANDOFF 端到端投递、outbox 恢复与人工接手未验证（缺部署环境）。
4. 卡 C 遗留的 20s 预算超限风险（P95 叠加 24.029s、全超时 26s）仍未处理。
5. 70 条窗口的重复/噪声与共享 LLM 偏差限制不变，不能外推为线上分布。

## 7. 哈希与命令

不可改文件复核（sha256 前 12 位，与卡内一致）：

| 文件 | 哈希 |
| --- | --- |
| `ai_service/contracts/claims.py` | `c1095b78fe93` |
| `ai_service/runtime/workflows.py` | `2f01d49aad60` |
| `datasets/intent/intent_cases.jsonl` | `887196a79466` |
| `ai_service/runtime/intent.py` | `acae7034ad30`（卡 C 改后值，未变） |

本卡产物：

| 文件 | 哈希 |
| --- | --- |
| `ai_service/runtime/policy.py` | `be3387866344` |
| `ai_service/runtime/driver.py` | `be9765124140` |
| `datasets/expected/last_intent_report_population.json` | `86e281a7e9a9`（复跑无漂移） |

关键命令：

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe datasets\scripts\eval_intent_confusion.py `
  --cases datasets\intent\intent_cases_population.jsonl `
  --output datasets\expected\last_intent_report_population.json
```

收口门禁：`ruff` All checks passed；`pytest -q` **857 passed**（开卡基线 839）。

## 8. 给卡 E 的交接

1. **策略层接口已稳定**：`PolicyEngine.decide` 同时接受 `ConversationUnderstanding` 与
   `IntentResult`；卡 E 接线时直接传 LLM 理解结果即可，`workflow_id`/`aspects` 可作为
   路由与检索输入，`deny_reason` 与固定澄清问题不要改写成模型文本。
2. **过滤后仍有 9 条多标**：existence 问法上的 definition 5、quality 2、被 deny 的 lookup 2；
   `usage` 噪声已解决。若卡 E 要把 aspects 透传给检索，先决定是否进一步收紧 definition/quality。
3. **handoff 只接了显式请求**：另外两条触发条件需要卡 E 在目录/RAG 失败点与澄清计数处传入；
   同时仍未验证真实渠道投递，且卡 C 的 20s 预算风险仍需在灰度前处理。
