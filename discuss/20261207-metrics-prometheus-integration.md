# 指标对接时序库（Prometheus 导出）与 AI-Service 模型调用指标

> 日期：2026-12-07
> 类型：变更记录（代码 + 部署叠加层）
> 依据：[20261207-observability-review-and-spec.md](20261207-observability-review-and-spec.md)（缺口 O-1~O-7）、
> [20261207-observability-and-eval-implementation.md](20261207-observability-and-eval-implementation.md)（P0 已实施部分）
> 规范：`docs/DESIGN.md` §13

## 1. 范围

只做「把已有进程内指标导出给时序库」和「补 AI-Service 侧模型调用指标」两件事：

1. Session 侧 `feature_assistant/common/metrics.py` 新增 Prometheus text exposition 渲染，
   `GET /metrics` 暴露该渲染结果（内部 token 保护）。
2. AI-Service 新增 `ai_service/metrics.py`（独立模块，不依赖 Session 侧），
   在 `OpenAICompatibleStructuredDraftBuilder` 记录模型调用次数、耗时与 token，
   `GET /metrics` 暴露（内部 token 保护）。
3. 新增抓取配置 `deploy/prometheus/prometheus.yml` 与可选叠加层 `docker-compose.prometheus.yml`；
   默认 `docker-compose.yml` **不变**，不叠加时行为与之前一致。

不做：告警规则、Grafana 面板、RAG/权威目录调用指标、指标持久化到业务库、OTel 追踪。

## 2. 公开接口

### 2.1 `feature_assistant/common/metrics.py`

```python
PROMETHEUS_CONTENT_TYPE: str            # "text/plain; version=0.0.4; charset=utf-8"
render_prometheus() -> str              # 无样本时返回空串
```

`incr` / `observe` / `snapshot` / `reset` 签名不变；新增**指标名校验**
（`^[a-zA-Z_:][a-zA-Z0-9_:]*$`），非法名字抛 `ValueError`——与既有「未登记维度键抛错」一致，
属编程错误，由测试拦截。理由：Prometheus 遇到非法指标名会拒绝**整次抓取**，
在写入时失败比在抓取时静默丢全部指标更安全。

### 2.2 `GET /metrics`（Session，`feature_assistant/routers/health.py`）

- 鉴权：`require_internal_token_dependency`，缺失或错误 token 返回 401。
- 响应：`200` + `Content-Type: text/plain; version=0.0.4; charset=utf-8`。
- 与既有 `GET /api/v1/metrics`（JSON 快照）**同源同鉴权**，两者读同一份进程内聚合。

### 2.3 `ai_service/metrics.py` 与 `GET /metrics`（AI-Service，`ai_service/app.py`）

```python
PROMETHEUS_CONTENT_TYPE: str
ALLOWED_LABELS = {model, prompt_version, result, direction}
incr(name: str, value: int = 1, **labels: object) -> None
observe(name: str, value: float, **labels: object) -> None
reset() -> None
render_prometheus() -> str
```

- 维度有界：`result` 只接受 `ok` / `error`；`direction` 只接受 `input` / `output`；
  `model` / `prompt_version` 截断 64 字符；未登记维度键抛 `ValueError`。
- 端点鉴权复用 `require_internal_token`，与 `/v1/agent/execute` 同级。

### 2.4 模型调用埋点

`OpenAICompatibleStructuredDraftBuilder.build_with_metadata` 拆为薄封装 + `_call_model`：

| 指标 | 类型 | 维度 | 说明 |
| --- | --- | --- | --- |
| `model_calls` | counter | `model` + `prompt_version` + `result` | 每次真实调用记 1；`result` ∈ {`ok`, `error`} |
| `model_call_seconds` | summary | 同上 | 从发起到返回/抛错的墙钟秒 |
| `model_tokens` | counter | `model` + `prompt_version` + `direction` | 仅在 usage 存在时记录，缺失不写 0 |

- 无证据（`evidence` 为空）时**不发起调用也不记指标**。
- 失败路径 `except Exception` 只记录后原样抛出，指标不改变调用语义与错误码。
- 成功时 `model` 取响应里的 `model`（缺失回退配置值），失败时取配置值。

## 3. 数据契约（exposition 映射）

| 进程内 | 导出 | 说明 |
| --- | --- | --- |
| 计数器 `<name>` | `<name>_total`（`# TYPE ... counter`） | 符合 Prometheus 计数命名约定 |
| 数值样本 `<name>` | `<name>_count` + `<name>_sum`（`# TYPE ... summary`） | 可在时序库算 avg / rate |
| `timings` 的 `min` / `max` | **不导出** | 只在 `snapshot()` JSON 里保留 |
| `ratios`（`*_rate`） | **不导出** | 派生值，必须由原始计数器在时序库侧重算 |

- 标签值转义：`\` → `\\`、`"` → `\"`、换行 → `\n`；无维度时不输出空花括号。
- 同一指标族的样本按名字分组连续输出，`# HELP` / `# TYPE` 每族一次。
- 维度集合与 `snapshot()` 完全一致（同一份 `_counters` / `_timings`），两条出口不会漂移。

## 4. 部署

```powershell
# 宿主机准备（token 文件不入库，deploy/prometheus/credentials/ 已被 .gitignore 排除）
mkdir -p /opt/feature-assistant/prometheus
mkdir -p deploy/prometheus/credentials
printf '%s' "$INTERNAL_SERVICE_TOKEN" > deploy/prometheus/credentials/internal_service_token
docker compose -f docker-compose.yml -f docker-compose.prometheus.yml up -d
```

- Prometheus 以 `authorization.credentials_file` 读取 Bearer token，配置文件内**不含密钥**。
- 抓取目标走 compose 内部网络：`app:8000`、`ai-service:8100`；Prometheus 自身只绑定 `127.0.0.1:9090`。
- 默认保留 15 天（`--storage.tsdb.retention.time=15d`），数据目录 `${PROMETHEUS_DATA_DIR}`。

## 5. 取舍

| 选择 | 原因 | 放弃的方案 / 代价 |
| --- | --- | --- |
| 手写 text exposition，不引入 `prometheus_client` | 只导出 counter + summary，格式简单且可单测；不新增运行时依赖 | 放弃 client 的 histogram / multiprocess 支持；后续要分位数时需自行加 bucket 或改用 client |
| 指标名写入时校验 | 非法名字会让整次抓取被拒 | 极小风险：新增非法名会直接抛错（由测试拦截） |
| AI-Service 独立 `metrics.py` | AI-Service 不得依赖 Session 侧模块 | 与 Session 侧模块有约 60 行重复渲染逻辑 |
| 不导出 min/max 与比率 | 避免同一口径两处实现 | 极值只能查 `/api/v1/metrics` JSON |
| Prometheus 作为可选叠加层 | 不改变默认部署与既有端口 | 需要显式 `-f` 叠加才生效 |

## 6. 限制

- 指标仍是**单实例进程内聚合**，重启清零；跨重启趋势依赖时序库是否已部署并抓取。
- 无 histogram bucket，无法在时序库算 P95；只有 `_count` / `_sum`。
- AI-Service 侧只覆盖**模型调用**；RAG 检索与权威目录调用仍只有事件（`RAG_RETRIEVAL_FINISHED` 等），无指标。
- 未配置告警规则与看板；`ratios` 需使用时序库查询或 recording rule 自行重算。
- 抓取端与业务端共用 `INTERNAL_SERVICE_TOKEN`，轮换 token 需同步更新 credentials 文件。

## 7. 实测状态

- `ruff check ai_service feature_assistant tests datasets`：All checks passed。
- `pytest -q`（沙箱外）：**473 passed**（本次新增 9 条：
  `tests/test_metrics_prometheus.py` 5 条、`tests/test_ai_service_metrics.py` 4 条）。
- 新增用例覆盖：counter/summary 渲染、标签转义、空样本、非法指标名抛错、
  `/metrics` 401/200 与 content-type、模型成功调用记 calls/seconds/tokens、
  失败调用记 `result="error"` 且不记 token、无证据不记指标。
- **未实测**：真实 Prometheus 抓取与 `docker compose -f ... -f docker-compose.prometheus.yml` 启动；
  需在部署环境验证 credentials 挂载与抓取连通性。
