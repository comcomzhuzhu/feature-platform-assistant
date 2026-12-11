# S3：契约缺口补齐（渠道门控 / 结构化 SOP 证据 / JSON mode 裁定）

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §6/§8；
> 任务卡：[20261210-task-card-s3-contract-gaps.md](20261210-task-card-s3-contract-gaps.md)。
> 本卡修改 R1 冻结契约（Request / Evidence），全部为**可选字段**，旧请求/旧证据反序列化不变。

## 1. 开卡记录

| 项 | 值 |
| --- | --- |
| `git status --porcelain` | 非空（其他会话改动，未触碰）：`.gitignore`、`README.md`、`deploy/DEPLOY.flat.md`、`deploy/build_package.py`、`deploy/knowledge_base/start_rag_windows.py`、`pyproject.toml`；未跟踪 `deploy/knowledge_base/kb_src/`、`deploy/package.ps1`、`discuss/20261209-vendor-kb-retrieval.md` |
| `git rev-parse HEAD` | `df8f0ecf08d72a08810fb01dbfe5eebfca66bda2` |
| 基线 ruff | `All checks passed!` |
| 基线 pytest | `498 passed, 2 warnings in 31.68s` |

## 2. 待裁定项决策

| 编号 | 选择 |
| --- | --- |
| §6-1 JSON mode | **A 不启用**；记录理由与复评触发条件，离线验证拒答/降级可达 |
| §6-2 门控命中是否返回 SOP | **A 不返回**，直接 `HANDOFF(PRECONDITION_BLOCKED)` |
| §6-3 门控规则由谁定义 | **A 本卡只提供确定性函数与枚举，规则表由调用方提供**；默认空规则不拦截 |
| §6-4 渠道枚举 | **A `feishu_group` / `feishu_p2p` / `web` / `internal_eval`** |

## 3. T1 Request 渠道/人群字段 + 前置门控

### 3.1 契约字段

`ai_service/contracts/request.py`：

| 字段 | 边界 | 说明 |
| --- | --- | --- |
| `channel` | 枚举，可选 | `feishu_group` / `feishu_p2p` / `web` / `internal_eval` |
| `audience` | ≤128，可选 | 人群标识 |
| `channel_context` | ≤512，可选 | 附加上下文；拒绝 `Bearer ...`、`sk-...`、`api_key=`、`password=`、`secret=`、`token=` 等凭据模式 |

- 全部可选；旧请求不带这些字段时行为与现在一致（默认不 blocked）；
- `channel_context` 已确认不在指标允许维度中（`metrics.incr(..., channel_context=...)` 抛
  `ValueError`），且不进入任何指标/日志字段。

### 3.2 确定性门控

新增 `ai_service/policy/precondition.py`：

- `PreconditionRules`：`allowed_channels` / `blocked_audiences` / `service_hours` /
  `timezone_offset_minutes`（默认 +480，避免依赖 tzdata）；
- `evaluate_precondition(request, *, rules=None, now=None) -> PreconditionDecision`：
  渠道 → 人群 → 时段，首个命中即返回；
- `PreconditionReason`：`CHANNEL_NOT_ALLOWED` / `AUDIENCE_BLOCKED` / `OUTSIDE_SERVICE_HOURS`；
- `build_precondition_gate(rules, *, clock=utcnow)`：适配
  `StaticSignalProvider(precondition_gate=...)`；
- 默认空规则不拦截；模型不参与门控。

### 3.3 优先级

`policy/engine.py` 顺序固定：

```text
显式转人工 → precondition_blocked → out_of_scope / 澄清 / SOP / 其他
```

- 门控命中 → `HANDOFF(HandoffReason.PRECONDITION_BLOCKED)`；
- **不返回 SOP 手册**，即使 `sop_scenario=REGISTER_FEATURE`；
- 测试覆盖「门控 > out_of_scope」「门控 > SOP」与「默认信号仍 DECLINE」。

## 4. T2 Evidence 结构化 SOP 字段

`ai_service/contracts/evidence.py` 新增可选字段：

`sop_scenario` / `owner_role` / `entry_url` / `required_fields[]` / `steps[]` /
`prerequisites[]` / `sop_status` / `sop_trust`。

约束：

- 仅 `kind=SOP_RECORD` 可携带；其他 kind 任一字段非空即 `ValidationError`；
- `entry_url` 必须 http(s)，≤512；
- 列表 ≤50 条，单条 1–500 字符，不得为空；
- `snippet` 保留，旧证据完全兼容；
- **未**给 Evidence 增加 `trust` / `visibility` 字段。

**S2 渲染不回归**：渲染仍消费固定标签 `snippet`；结构化字段当前为契约就绪，
`LocalSopSource` 尚未填充（本卡白名单不含 `execution/sop_source.py`），
留待下一卡消费。全量 S2 测试通过。

## 5. T3 JSON mode 裁定

**结论：不启用**。

理由：

- 约束解码可能阻断拒答/降级 token；拒答与降级必须始终可达；
- 当前 prompt 声明 JSON + 本地 schema/禁止项校验已能覆盖；
- 无真实网关，无法完成 JSON mode 开启后的真实回归。

离线可达性验证：

- 理解层返回 `task_intent=unsupported` → 策略层 `DECLINE`；
- 生成层 `SCHEMA_INVALID` → 校验层 `DEGRADED(MODEL_INVALID_OUTPUT)`；
- 理解/生成请求 payload 均无 `response_format`，`AIServiceSettings().ai_model_json_mode_enabled=False`。

可观测指标：

| 指标 | 维度 | 用途 |
| --- | --- | --- |
| `agent_understanding` | `result` + `error_code` | 理解层成功/失败总量 |
| `agent_schema_failures` | `stage` + `error_code` | INVALID_JSON / SCHEMA_INVALID 失败数 |
| `agent_generation` | `result`（runtime 既有） | 生成层调用总量 |

schema 失败率 = `agent_schema_failures{stage}` ÷ 对应层调用总量。
复评触发：持续 >5% 且样本 ≥100，或供应商提供 refusal-safe structured outputs。

## 6. T4 部署来源放行

`.env.example` 与 `.env.production.example` 的
`AGENT_ALLOWED_SOURCE_TYPES` 已补 `"SOP"`，只改这一个变量：

```text
AGENT_ALLOWED_SOURCE_TYPES=["FEISHU_DOC","TICKET","CODE","SQL","MANUAL","SOP"]
```

与 `feature_assistant/common/settings.py` 的默认值一致，避免部署 env 覆盖后
SOP 计划 `DECLINE(PERMISSION_DENIED)`。

## 7. 测试

新增 `tests/test_contract_gaps_s3.py`，**26 passed**：

| 分组 | 测试 |
| --- | --- |
| Request | `test_request_new_fields_are_optional_and_bounded`、`test_channel_type_enum_is_closed`、`test_channel_context_cannot_enter_metrics_labels` |
| 门控 | `test_default_gate_allows_old_and_new_requests`、`test_channel_rule_blocks_missing_or_unlisted_channel`、`test_audience_rule_blocks_configured_audience`、`test_service_hours_use_injected_clock_and_fixed_offset`、`test_gate_builder_feeds_static_signal_provider` |
| 优先级 | `test_precondition_blocked_precedes_out_of_scope_and_sop`、`test_default_signals_keep_out_of_scope_decline` |
| Evidence | `test_structured_sop_fields_are_valid_on_sop_record`、`test_non_sop_evidence_rejects_structured_sop_fields`（8 参数化）、`test_sop_entry_url_must_be_http_and_bounded`、`test_sop_lists_have_count_and_item_bounds`、`test_minimal_evidence_without_sop_fields_still_validates` |
| JSON mode | `test_understanding_schema_failure_metric`、`test_generation_schema_failure_metric_and_no_json_mode`、`test_refusal_and_degraded_paths_are_reachable` |
| T4 | `test_env_templates_allow_sop_source` |

既有契约测试、S2 SOP 测试、校验/渲染测试全部通过。

## 8. 交付门禁

- `ruff check feature_assistant ai_service tests datasets`：`All checks passed!`
- `pytest -q`：`524 passed, 2 warnings in 28.84s`（基线 498 + 新增 26）

## 9. 哈希

| 文件 | SHA-256 |
| --- | --- |
| `ai_service/contracts/request.py` | `d0350b0c4e64520c4ce2668b811cd4d3f873f7a4d7cfd3eef8b0f047084614ac` |
| `ai_service/contracts/evidence.py` | `cc674b1e2f6d01d8fac29db283c3de1c60be107195e37e1d7dcbb4e909e83b89` |
| `ai_service/policy/precondition.py` | `fd241533fccd45d701e136346df04d16451636a998f995d6352605f7b61d2bc4` |
| `ai_service/policy/engine.py` | `b3ff3bd108e08b142f610472d82beeca4c2359ee05f03ff9dc4b6f0471c37661` |
| `ai_service/policy/__init__.py` | `57368534c8097f496e5537f50ebb3db088ecbfabe6649b7dc03e3469c23f45b1` |
| `ai_service/understanding/service.py` | `34b906c78307279564e047e2318d7b1e63a32fde915ae73724dbaa3d71523664` |
| `ai_service/execution/generation.py` | `1ca85f7434120f91a29196247eadbe90a62c8f25f553a3a96e5bfc57780702d0` |
| `.env.example` | `acb5a0f2e891f23b793c58f90665c1acc2f7ee8db60fe68607d55f959b7e6128` |
| `.env.production.example` | `89dba969241447118027bb2cf974ab1263d6104a27b35f755d510701febcc1ab` |
| `tests/test_contract_gaps_s3.py` | `3d30e254c7284403223987b8ce5a3c6252f5864f86c042dc694be8aea021d6f1` |

不可改文件复核：`ai_service/verification`、`ai_service/render`、`ai_service/runtime`、
`ai_service/tools`、`datasets` 无 diff；`pyproject.toml` 为开卡前已存在改动。

## 10. 未验证项与下一卡冲突

1. **门控规则表未提供**：本卡只提供函数与枚举；渠道白名单、停用人群、服务时段需甲方/运营给出。
2. **app 装配未接线**：`precondition_gate` 已可注入 `StaticSignalProvider`，但 `ai_service/app.py`
   在卡内黑名单；当前生产入口仍未配置门控，需下一卡接线。
3. **JSON mode 未接真实网关**：只做离线可达性验证；供应商与模型版本未实测。
4. **结构化 SOP 字段未被生产**：`LocalSopSource` 仍只写 `snippet`；S2 渲染仍消费固定标签，
   结构化字段待下一卡填充并切换渲染。
5. **Evidence 未加 trust/visibility**：按卡要求保持 R1 契约；目录审计字段仍在 CatalogRecord。
6. 门控原因码只用于诊断，未写入 `ExecutionPlan`/事件；如需可追溯需另加诊断通道。
7. `.env` 模板已补 SOP，但其他部署文件（`deploy/.env.full.example` 等）是否含同名变量未在本卡范围。
