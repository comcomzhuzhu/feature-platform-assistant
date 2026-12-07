# 可观测与评测补齐实施（2026-12-07）

> 依据：[20261207-observability-review-and-spec.md](20261207-observability-review-and-spec.md)
> 与 [20261207-eval-system-review-and-spec.md](20261207-eval-system-review-and-spec.md)。
> 规范已固化在 `docs/DESIGN.md` §13、§14；本文件是本轮代码变更记录。

## 1. 范围

| 做 | 不做 |
| --- | --- |
| 指标端点鉴权、指标命名与单位归一、指标有界维度 | 时序库承接、告警阈值、跨 run 聚合查询 |
| L2 权威目录评测用例 C01–C10 | L3 Agent 端到端评测、L4 SOP 评测 |
| L1 评测报告版本锁 | 相关性阈值、Recall@k 等质量指标实现 |
| GitHub Actions：ruff + pytest + L2 门禁；L1 自托管门禁 | 真实 50–100 条人工标注集 |

## 2. 公开接口与数据契约变更

### 2.1 指标 API（破坏性变更）

`feature_assistant/common/metrics.py`：

```python
incr(name: str, value: int = 1, **labels: object) -> None
observe(name: str, value: float, **labels: object) -> None
snapshot() -> dict[str, object]
reset() -> None
```

- 新增 `ALLOWED_LABELS = {channel, outcome_type, model, prompt_version}`；
  传入未登记的维度键**直接抛 `ValueError`**（编程错误，由测试拦截，不静默丢弃）。
- 维度值归一，保证基数有界：
  - `channel`：接受原始 `ChannelType` 值或归一值，输出 `feishu` / `web` / `unknown`
    （`feishu_group` 与 `feishu_p2p` 合并为 `feishu`）；
  - `outcome_type`：只接受 `ReplyType` 值，其余归 `unknown`;
  - `model` / `prompt_version`：截断到 64 字符，空值归 `unknown`。
- `snapshot()` 形状变更：`counters` 与 `timings` 由「名字 → 值」的字典改为
  **序列列表**，每项含 `name` / `labels` / `value`（时延另含 `count` / `avg` / `max` / `min`）。
- `ratios` 口径不变，但改为**跨维度求和后计算**，保证与时序库侧重算一致。

### 2.2 指标端点鉴权

`GET /api/v1/metrics` 现在挂 `require_internal_token_dependency`：
缺失或错误 token 返回 401，与 `GET /internal/v1/agent/diagnostics` 同级保护。

### 2.3 指标命名与单位

`feishu_ack_ms` → `feishu_ack_seconds`，值由毫秒改为秒，与其余时延指标统一。

### 2.4 维度落点

| 指标 | 维度 |
| --- | --- |
| `turns_created` / `collect_seconds` / `queue_seconds` / `runs_failed` / `runs_retried` / `handoffs_created` / `csat_submitted` / `csat_score` | `channel` |
| `runs_succeeded` / `generate_seconds` | `channel` + `outcome_type` + `model` + `prompt_version` |
| `delivery_*` / `events_*` / `feishu_ack_seconds` | `channel`（飞书模块恒为 `feishu`） |
| `handoff_outbox_*` | 无维度（outbox 内部处理，不属 run 生命周期，避免为标签额外查库） |

`prompt_version` 取 `ai_service.telemetry.PROMPT_VERSION`（部署期常量，基数有界）。
`model` 取 `Run.model`；`outcome_type` 取 `AgentOutcome.outcome_type`。

### 2.5 渠道查询

- `RunService._channel_of(conversation_id)`：按会话查渠道，供 claim / 过期回收路径使用。
- `close_collecting_turns` 改为一次查出 `(turn_id, conversation_id)`，
  并**整批**查一次渠道映射，避免逐轮次加查询。

## 3. L2 权威目录评测

新增 `tests/test_catalog_eval.py`，10 条确定性用例，**无模型依赖、可离线**：

| ID | 场景 | 判定 |
| --- | --- | --- |
| C01 | 精确命中 | `ANSWER`，目录证据与 RAG 证据合并，`trust=authoritative` |
| C02 | 合法否定（空 + 覆盖完整） | `DEGRADED` + `reason_code=CATALOG_NOT_FOUND`，固定文案，不含引导词，不调模型 |
| C03 | `complete=false` | `INSUFFICIENT_COVERAGE`，禁止否定 |
| C04 | `missing_partitions` 非空 | 即使 `complete=true` 也禁止否定 |
| C05 | HTTP 404 | 降级且**不得**输出否定提醒（错误码与合法否定 `reason_code` 同名，锁定不混淆） |
| C06 | 5xx | `CATALOG_UPSTREAM_UNAVAILABLE`，`retryable=true`，不否定 |
| C07 | 401/403 | `CATALOG_DENIED`，不否定 |
| C08 | 超时 | `CATALOG_TIMEOUT`，不否定 |
| C09 | 记录无业务版本 | `source_version` 回退 `coverage.snapshot_version` |
| C10 | 目录工具未启用 | 不调用目录，无 `CATALOG_RECORD` 证据 |

C05 是本层最关键的回归保护：目录客户端对 404 使用 `CATALOG_NOT_FOUND` 错误码，
与合法否定的 `reason_code` **同名但语义不同**；用例锁定「失败 ≠ 特征不存在」。

## 4. L1 评测报告版本锁

`datasets/scripts/check_retrieval.py` 与 `smoke_retrieval.py` 报告新增 `version_lock`：

```json
{
  "layer": "L1_retrieval",
  "collection": "...",
  "source_version": "...",
  "model": "not_applicable",
  "prompt_version": "not_applicable",
  "contract_version": "not_applicable",
  "missing": [],
  "reproducible": true
}
```

- 新增参数 `--collection` / `--source-version`（也可用 `FEATURE_CHUNKS_COLLECTION` /
  `FEATURE_SOURCE_VERSION`）。
- L1 不涉及模型与 Agent 契约，对应字段显式写 `not_applicable`，**不省略字段**。
- 缺 `collection` 或 `source_version` 时 `reproducible=false` 并在 stderr 告警，
  该报告不得作为回归结论。

## 5. CI

| 文件 | 触发 | 内容 |
| --- | --- | --- |
| `.github/workflows/ci.yml` | push `main` / PR / 手动 | `lint`（ruff）、`test`（全量 pytest）、`eval-l2`（`tests/test_catalog_eval.py -v`） |
| `.github/workflows/eval-l1.yml` | push `main` / 每日 02:30 UTC / 手动 | 自托管 runner（标签 `kb-milvus`）跑 `check_retrieval.py`，归档报告 |

L1 无法在 GitHub 托管 runner 上跑（需要 Milvus、已导入集合与 knowledge_base 服务），
因此固定在自托管 runner；缺少 runner 或集合时**不会**给出「通过」结论。
版本锁缺失时该工作流直接以退出码 2 失败。

## 6. 实测状态

- `ruff check ai_service feature_assistant tests datasets`：通过。
- `pytest -q`（沙箱外，临时 SQLite + 真实 Alembic 迁移）：**464 passed**。
  其中新增 L2 用例 10 条；原 454 条回归全部通过。
- 未跑：`check_retrieval.py` / `smoke_retrieval.py`（需先起 knowledge_base 与集合）。
- 未跑：GitHub Actions（仓库尚未初始化 git，工作流未实际执行过）。
- 未验证：自托管 runner `kb-milvus` 是否可用；`KB_RETRIEVAL_BASE_URL` 等变量未配置。

## 7. 限制与后续

1. 指标仍是进程内、重启清零；本次只做了维度与鉴权，**未接时序库**，无法告警与看趋势。
2. AI-Service 侧仍无指标模块；`model` / `prompt_version` 目前只体现在 Session 侧
   `runs_succeeded` 与 `generate_seconds`。
3. L3 Agent 端到端与 L4 SOP 评测仍缺失；L1 质量指标（Recall@k 等）仍未实现。
4. `datasets/expected/last_smoke_report.json` 是既有产物，**没有** `version_lock`，
   按新口径属不可复现，需重跑后才有回归效力。
5. 仓库未初始化 git，评测产物与代码无法关联，回归不可追溯。
