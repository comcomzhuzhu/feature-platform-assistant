# 可观测系统评审与规范（2026-12-07）

> 性质：现状评审 + 规范设计。本轮**未改代码**。
> 规范化结论已固化到 `docs/DESIGN.md` §13；待办已登记到 `docs/HANDOFF.md`。
> 评审依据：`ai_service/`、`feature_assistant/`、`datasets/` 当前代码，以及
> `.trae/specs/agent-run-observability/`（spec/tasks/review）。

## 1. 范围

| 纳入 | 不纳入 |
| --- | --- |
| 三类信号边界（事件 / 指标 / 日志） | 分布式 span、APM 平台选型 |
| 指标命名、必备维度、鉴权、保留期 | 具体告警阈值数值（需基线后设定） |
| 事件类型与 payload 口径、裁剪与脱敏 | 前端诊断页面 |
| 诊断 API 契约与只读边界 | 跨租户聚合看板 |

## 2. 现状：已实现

可观测性此前已按 `.trae/specs/agent-run-observability/spec.md` 实施，并经 R1–R4 四轮
独立评审（R4 `pass`）。已落地能力：

| 能力 | 证据 |
| --- | --- |
| 内部诊断 API，按 `run_id` / `trace_id` 跨 attempt 查询 | `feature_assistant/routers/internal_agent.py` `GET /internal/v1/agent/diagnostics` |
| 9 类结构化事件 | `ai_service/contracts/agent.py` `AgentEventType` |
| trace 上下文（ContextVar）+ 4 个出站 header | `ai_service/telemetry.py` `TraceContext` |
| 事件 payload 32 KiB 预算 + 极端嵌套兜底 | `ai_service/telemetry.py` `bound_event_payload` |
| 候选签名 token 掩码 | `feature_assistant/services/run_diagnostics.py` `_mask_selection_tokens` |
| 进程内指标 + 快照端点 | `feature_assistant/common/metrics.py`、`GET /api/v1/metrics` |
| 健康检查（含 DB 探活与运行模式） | `feature_assistant/routers/health.py` `GET /healthz` |
| 失败轨迹脱敏导出 | `feature_assistant/services/eval_candidate_export.py` |

### 2.1 事件类型（当前全集）

`PHASE_CHANGED`、`TOOL_STARTED`、`TOOL_FINISHED`、`CLAIM_VERIFIED`、
`VALIDATION_FINISHED`、`MODEL_CALL_FINISHED`、`RAG_RETRIEVAL_FINISHED`、
`EXECUTION_FINISHED`、`EXECUTION_FAILED`。

稳定取值：`VALIDATION_RESULTS = {FAIL, REPAIRED, DEGRADED}`；
`MODEL_CALL_STATUSES = {OK, INVALID_OUTPUT, ERROR, DEADLINE}`；
`RAG_DISPOSITIONS = {RETURNED, SOURCE_TYPE_FILTERED, DOMAIN_FILTERED, RESOURCE_FILTERED, VISIBILITY_FILTERED}`。

### 2.2 指标清单（当前全集，均在 Session 侧）

- 计数：`turns_created`、`runs_succeeded`、`runs_failed`、`runs_retried`、
  `handoffs_created`、`handoff_outbox_succeeded`、`handoff_outbox_failed`、
  `handoff_outbox_lease_exhausted`、`delivery_sent`、`delivery_failed`、
  `delivery_cancelled`、`events_received`、`events_recalled`、`events_ignored`、
  `events_unsupported`、`events_failed`、`events_pending_group`、`csat_submitted`
- 时延/数值：`collect_seconds`、`queue_seconds`、`generate_seconds`、`feishu_ack_ms`、`csat_score`
- 派生比率：`run_success_rate`、`delivery_success_rate`、`handoff_rate`

## 3. 现状：缺口

| 编号 | 缺口 | 证据 | 影响 |
| --- | --- | --- | --- |
| O-1 | `GET /api/v1/metrics` **无鉴权** | `feature_assistant/routers/health.py` 该路由无 `dependencies`；对比诊断 API 有 `require_internal_token_dependency` | 公网暴露会泄露运行状况与业务量 |
| O-2 | 指标单实例、重启清零、无持久化 | `feature_assistant/common/metrics.py` 模块 docstring 自述 | 无法回答「昨天成功率」「是否退化」，无法告警 |
| O-3 | 无跨 run 聚合与搜索 | `.trae/specs/agent-run-observability/review.md` CP-U1 扣分点 | 只能单 run 排障，无法按错误码/模型批量定位 |
| O-4 | AI-Service 侧无任何指标 | `ai_service/` 内无 metrics 模块；模型耗时/token 仅存在于事件 | 模型侧退化（耗时、token、失败率）不可观测 |
| O-5 | 指标无维度（label） | `metrics.incr(name)` 仅接受名字 | 无法按渠道 / 模型 / 意图 / outcome 分组分析 |
| O-6 | 完整 pytest 未跑通 | review R4「Known Environment Gap」：357 个 Alembic setup errors | 回归结论不完整；真实 E2E 未验证 |
| O-7 | 无指标命名规范 | 现有名字混用名词与过去分词（`events_received` vs `runs_succeeded`），单位后缀不统一（`_ms` / `_seconds`） | 新增指标会继续发散 |

## 4. 规范

### 4.1 三类信号的职责边界（硬约束）

| 信号 | 载体 | 回答的问题 | 保留期 | 禁止 |
| --- | --- | --- | --- | --- |
| 事件 | `run_events` 表 | 单次 run 内部发生了什么、哪条校验拦截、修复是否成功 | 与 run 同生命周期 | 高频遥测、完整 prompt/响应正文 |
| 指标 | 进程内聚合 → 后续时序库 | 趋势、成功率、耗时分布、是否退化 | 长期（跨重启） | 携带用户/会话标识 |
| 日志 | 标准输出 / 日志平台 | 上下文与异常栈 | 短期 | token、密钥、完整证据正文、用户隐私 |

规则：**能在指标里回答的问题不要写事件；能在事件里回答的问题不要写日志。**
新增观测点先判定属于哪一类，再选载体。

### 4.2 指标规范

1. **命名**：`<domain>_<action>_<unit?>`，全小写 snake_case。
   - 计数用过去分词或名词复数，全项目统一为**过去分词**：`runs_succeeded`、`events_received`。
   - 时延必须带单位后缀，且全项目统一为**秒**（`_seconds`）；现有 `feishu_ack_ms` 需迁移为 `feishu_ack_seconds`。
   - 禁止在名字里编码维度（如 `feishu_delivery_sent`），维度走 label。
2. **必备维度**：所有 run 相关指标必须可按 `channel`（`feishu` / `web`）与
   `outcome_type` 分组；模型相关必须可按 `model` 与 `prompt_version` 分组。
   维度基数必须**有界**（枚举），禁止把 `run_id`、`turn_id`、`trace_id`、用户标识放进维度。
3. **持久化**：进程内聚合只作为**导出源**，不作为查询源。生产必须有时序库承接，
   使指标跨重启可查。进程内实现在替换前保留，替换时保持 `snapshot()` 字段兼容。
4. **派生比率**：`snapshot()` 中的 `*_rate` 属派生值，禁止再被当作计数器 `incr`。
   比率必须能在时序库侧由原始计数器重算，避免双口径。
5. **鉴权**：指标端点与诊断端点同级保护，必须挂内部 token 校验；不得裸露在公网。
   若部署在网关内，网关必须显式拦截，且该结论要写进部署文档而非代码注释。

### 4.3 事件规范

1. 新增事件类型必须同时改：`AgentEventType`、Session 侧 payload 校验、契约测试、`docs/DESIGN.md` §13。
2. 每条事件必须带 `event_id / request_id / trace_id / turn_id / run_id / attempt_no / client_seq`，
   由 Session 分配跨 attempt 稳定的 `seq`。
3. payload 必须经 `bound_event_payload` 出口，单事件 ≤ 32 KiB；裁剪时置 `payload_truncated=true`，
   且不删除 `check_name / result / error_code / status / count` 等必填标量。
4. 错误码必须取自稳定枚举，不得把自由文本当错误码；未知错误归入既有 `error_code` + `detail`。

### 4.4 脱敏与隐私（硬约束）

- 禁止写入事件/日志/指标：API key、`Authorization`、完整 prompt、模型原始响应正文、
  完整未引用 snippet、open_id / union_id / 群 id、用户提问原文（诊断接口按现有归属校验例外）。
- 候选与证据只保留摘要：标识、来源类型、标题、版本、trust、visibility、处置原因、
  snippet 字符数与 SHA-256 前 16 位。
- `Run.diagnostics` 中的签名 token 在**任何**对外出口都必须掩码（现有
  `_mask_selection_tokens` 是唯一实现，新增出口必须复用，不得另写）。

### 4.5 trace 规范

- `trace_id` 在同一 turn 的多次 attempt 间稳定；历史空值按 `turn_id` 兼容，不回写。
- AI-Service → RAG/目录 必须传播 `X-Trace-ID`，并尽可能带 `X-Run-ID / X-Turn-ID / X-Attempt-No`；
  header 不含 principal 或权限信息。
- 新增日志必须带 `trace_id/run_id/turn_id/attempt_no` 前缀（Session 结算日志已带 `trace_id`）。
- 不要求改造飞书入口、worker、DB 访问与全部三方 SDK 的日志。

### 4.6 诊断 API 规范

- 只读：不触发 worker、重试、模型、RAG、事件写入或状态变更。
- 鉴权：复用 `INTERNAL_SERVICE_TOKEN`；缺失/错误 token 返回 401，且**不暴露 run 是否存在**。
- 参数：`run_id` / `trace_id` 二选一，都缺或都给返回 400，不存在返回 404。
- 上界：单次返回的 run / event / claim / citation 数量必须有上限，超限置 `truncated=true`；
  禁止加载无关消息全文或跨 conversation 数据。
- 排序：按 `attempt_no`、事件 `seq` 稳定排序。
- 空值：失败、取消、无答案、无 citation 的 run 返回空集合与 null，**不伪造**答案或引用。

## 5. 落地顺序（建议）

| 序 | 事项 | 对应缺口 | 依赖 |
| --- | --- | --- | --- |
| 1 | `/api/v1/metrics` 加内部 token 鉴权 | O-1 | 无 |
| 2 | 指标命名与单位归一（`feishu_ack_ms` → `_seconds`） | O-7 | 无 |
| 3 | 指标加有界维度（channel / outcome_type / model / prompt_version） | O-5 | 2 |
| 4 | AI-Service 侧补模型调用指标（耗时、token、失败率） | O-4 | 3 |
| 5 | 引入时序库承接指标，进程内仅作导出源 | O-2 | 3、4 |
| 6 | 基于持久化指标配置告警与跨 run 聚合查询 | O-2、O-3 | 5 |
| 7 | 沙箱外补跑完整 pytest 与真实 E2E | O-6 | 外部环境 |

## 6. 限制与未验证

- 本轮未改代码，以上缺口均未修复。
- 完整 `pytest` 在本机沙箱仍受 SQLite Alembic 限制（357 setup errors），未作为回归结论。
- 未接入 Prometheus / OpenTelemetry / Sentry / Langfuse；本文件不构成平台选型结论。
- 告警阈值需在首批基线测出后设定，本文件不给具体数值。
- `knowledge_base` 侧可观测性不在本仓库范围内，未评审。
