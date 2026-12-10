# R1：冻结目标契约与目录骨架

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §4；
> 实施计划：[discuss/20261210-llm-replaces-rule-intent.md](20261210-llm-replaces-rule-intent.md) 卡 R1。
> 性质：整体重写第一张刀卡。只新增目标态契约与空骨架，不接线、不修改现网执行链路。

## 1. 范围

- 在 `ai_service/contracts/` 下冻结 Request / Understanding / ExecutionPlan / Evidence /
  Claim / Outcome / Event 七类契约；
- 新建 `understanding/`、`policy/`、`execution/`、`tools/`、`verification/`、`render/`、
  `observability/` 空骨架（`runtime/` 已存在，保留给 R6 替换）；
- 旧 `contracts/agent.py`、`contracts/claims.py` 与 `runtime/*` 继续服务当前链路，R7 收口时删除。

## 2. 公开接口

| 模块 | 导出 | 用途 |
| --- | --- | --- |
| `contracts/common.py` | `CONTRACT_VERSION`、`ContractModel`、`normalize_naive_utc` | 公共基类与 naive UTC 归一 |
| `contracts/request.py` | `Request`、`PrincipalContext`、`PrincipalScope`、`HistoryMessage`、`FeatureSelection` | 单次 attempt 输入快照 |
| `contracts/understanding.py` | `Understanding`、`TaskIntent`、`Aspect`、`FeatureMention`、`MentionSource`、`SopScenario`、`ClarificationReason` | LLM 唯一结构化产出 |
| `contracts/plan.py` | `ExecutionPlan`、`PlanTemplate`、`CatalogStep`、`RagStep`、`RiskTier`、`FilteredAspect`、`DenyReason`、`HandoffReason`、`ClarificationQuestion` | 策略层唯一产物 |
| `contracts/evidence.py` | `Evidence`、`EvidenceKind`、`SourceType`、`Visibility`、`Trust` | 可被 claim 引用的证据 |
| `contracts/claim.py` | `Claim`、`ClaimKind`、`AnswerDraft` | 模型结构化事实单元 |
| `contracts/outcome.py` | `Outcome`、`OutcomeType` | 单次 attempt 结算形状 |
| `contracts/event.py` | `Event`、`EventAck`、`EventType` | 执行轨迹与 durable ack |
| `contracts/__init__.py` | 上述公开类型统一导出 | 契约唯一真源入口 |

## 3. 关键数据契约与裁定

1. **理解层禁止项**：`resolved_query`、`feature_mentions[].text`、`resolved_name`
   命中 URL、SQL、工具名（`catalog`/`rag`/`sop`/`query_feature`/`search_knowledge`）、
   workflow 名、权限码或「存在/不存在」结论即校验失败；`provenance` 固定为 `llm`。
2. **步骤工具封闭为 `catalog` / `rag`**：按设计 §6/§7，SOP 不是独立检索系统，
   用 `rag` 步骤 + `source_types=[SOP]` 表达；输入 `tool=sop` 会在判别式联合处失败。
3. **模板与步骤白名单**：`EXISTENCE` 只允许单 `catalog` 且 `risk_tier=high`；
   `CONSULTATION` 只允许 `[rag]` 或 `[catalog, rag]`；`SOP` 只允许单个 SOP 来源的
   `rag`；`CLARIFY`/`DECLINE`/`HANDOFF`/`SMALLTALK` 无步骤。
4. **决策通道封闭**：澄清问题只允许出现在 `CLARIFY` 且必须取服务端固定枚举；
   `deny_reason` 只允许出现在 `DECLINE`；`handoff`/`handoff_reason` 只允许出现在 `HANDOFF`。
5. **可追溯**：`filtered_aspects` 与 `aspects` 不得重叠、不得重复。
6. **证据来源矩阵**：目录证据必须是 `PLATFORM_API` + `authoritative`；
   `SOP_RECORD` 必须来自 `SOP`；`RAG_CHUNK` 不得使用 `PLATFORM_API`；
   `source_version` 必填，统一 naive UTC。
7. **Outcome 形状**：只有 `ANSWER` 携带 draft 与证据；非事实 outcome 携带即失败；
   claim 引用的 evidence id 必须存在。

## 4. 目录骨架

```text
ai_service/
  understanding/   R2：LLM 结构化理解
  policy/          R3：Understanding → ExecutionPlan
  execution/       R4：按 plan 调用工具、聚合证据
  tools/           R4：catalog / rag（SOP 走 rag 受控查询）
  verification/    R5：claims × evidence 判定
  render/          R5：确定性文案
  observability/   R6：事件、有界指标、trace
```

骨架只有包级 docstring，声明职责与禁止项，不含占位实现。

## 5. 与旧契约的关系

- 新契约模块不导入 `contracts/agent.py` 或 `contracts/claims.py`，R7 可直接删除旧文件；
- `contracts/__init__.py` 只导出目标态类型；旧代码仍按 `from ai_service.contracts import agent`
  导入，不受影响；
- 共享契约（`feature_assistant/schemas/agent_runtime.py`）本卡不改，Session 侧接线在 R6/R7 处理。

## 6. 实测状态

- 契约单测：`tests/test_agent_target_contracts.py`，22 个用例通过（枚举封闭、必填、
  禁止项、类型/长度边界、时间归一）；
- `ruff check feature_assistant ai_service tests datasets`：通过；
- `pytest -q`：全量结果见提交记录（本卡未改旧链路）。

## 7. 未验证项

- 新契约尚未接入 app / runtime / Session，端到端不可用（开发阶段预期）；
- `deploy/` 打包白名单与 `.env` 配置未涉及，R7 统一处理；
- 旧 `contracts/agent.py` / `claims.py` 与新契约的字段差异需在 R2–R7 逐卡对齐，
  本卡不做兼容层。
