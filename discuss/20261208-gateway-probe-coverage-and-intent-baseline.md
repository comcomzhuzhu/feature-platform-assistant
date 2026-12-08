# 网关 tool calling 探针、RAG coverage 三态、共享 HTTP client 与意图混淆基线

> 日期：2026-12-08
> 性质：阶段 0 能力探针 + 低风险运行修复 + 意图评测基线；**未替换 Agent 框架、未改路由策略、未新增迁移**
> 依据：[20261208-single-agent-runtime-selection.md](20261208-single-agent-runtime-selection.md) §6 阶段 0、
> §3.4/§3.6；[20261208-intent-routing-review.md](20261208-intent-routing-review.md) §7/§8。
> 本轮只做三件低风险、可立即验证的事，并标注选型文档冲突，不做架构迁移。

## 1. 范围与结论

| 项 | 本轮状态 | 说明 |
| --- | --- | --- |
| 网关 tool calling 探针（阶段 0） | 已实现，离线自检通过；**真实网关未验证** | 当前环境无 `MODEL_API_KEY`，不宣称线上支持 tool calling |
| RAG coverage 语义 | 已修正为三态 | 空结果不再只有 `NO_EVIDENCE`；明确不完整归 `INSUFFICIENT_COVERAGE` |
| 共享 httpx client | 已实现 | lifespan 创建/关闭，四类网络边界各自复用连接 |
| 意图混淆矩阵与误判率 | 已建立可复跑基线 | 64 条问法 + 7 条陈述句；样本以合成/回归为主，不代表真实线上误报率 |
| 文档冲突标注 | 已完成 | `docs/agent-runtime-selection.md` 顶部标注“已被 20261208 提案挑战（待确认）” |

## 2. 公开接口与用法

### 2.1 网关探针 `ai_service/gateway_probe.py`

```powershell
# 默认：MockTransport 离线自检，不访问网络
.\.venv\Scripts\python.exe -m ai_service.gateway_probe

# 真实网关：读取 MODEL_BASE_URL / MODEL_API_KEY / MODEL_NAME
.\.venv\Scripts\python.exe -m ai_service.gateway_probe --live

# 写入脱敏报告
.\.venv\Scripts\python.exe -m ai_service.gateway_probe --live --output qoder/gateway-probe.json
```

探测内容：第一轮 `tools/tool_choice` 是否返回合法 `tool_calls` 与参数 JSON；第二轮把
`role=tool` 结果回传后是否返回文本；记录 HTTP 状态、耗时与 usage。

输出契约（节选）：

```json
{
  "probe_version": "gateway-tool-calling-v1",
  "mode": "live",
  "overall": "passed | unsupported | failed | inconclusive",
  "checks": [{"name": "first_tool_call", "status": "passed", "http_status": 200}],
  "privacy": "不包含密钥、请求问题、工具参数值或响应正文"
}
```

退出码：`0` 表示全部通过；`1` 表示未通过/不支持；缺少 key 时以提示退出且不发请求。
限制：只代表网关当前模型与 base_url 的协议行为，不代表 Pydantic AI/OpenAI Agents SDK 的
全部兼容性；不支持并行工具调用时按串行处理即可。

### 2.2 RAG coverage 归一化 `normalize_rag_coverage`

`ai_service/runtime/tools.py` 新增纯函数，输入上游 `coverage`（任意类型），输出：

```json
{
  "state": "COMPLETE | INCOMPLETE | NOT_REPORTED",
  "complete": true,
  "missing_partitions": [],
  "partial_failure": false,
  "reasons": ["coverage_not_reported"]
}
```

判定规则：

- `COMPLETE`：`complete is True`、`missing_partitions` 为合法 list 且为空、
  无 `partial_failure/degraded_reasons/partial_failures`；
- `INCOMPLETE`：明确 `complete=false`、缺失分区非空、部分失败、字段类型非法或非 dict；
- `NOT_REPORTED`：完全没提供 coverage 或空对象。

行为变化：

- 无证据 + `INCOMPLETE` → `ToolResult.error_code=INSUFFICIENT_COVERAGE`，
  Driver 返回 `INSUFFICIENT_COVERAGE` 降级；
- 无证据 + `COMPLETE` → `NO_EVIDENCE`，只表示“当前范围未找到证据”，不表示不存在；
- 无证据 + `NOT_REPORTED` → 保留 `NO_EVIDENCE`，兼容旧静态适配器；
- 唯一候选精确二次检索若返回 `INSUFFICIENT_COVERAGE`，不再用首轮证据继续强答。

`coverage_state` 同时写入 `ToolResult.coverage.queried_scope` 与
`RAG_RETRIEVAL_FINISHED` 事件，便于评测导出归因。RAG 空结果永远不能生成
`EXISTENCE` 否定结论；否定仍只由权威目录完整 coverage 支撑。

### 2.3 共享 HTTP client `ai_service/http_clients.py`

`SharedHttpClients` 在 AI-Service lifespan 中创建四个 `httpx.AsyncClient`：

| 实例 | 使用方 | `trust_env` |
| --- | --- | --- |
| `model` | `OpenAICompatibleStructuredDraftBuilder` | `AI_MODEL_TRUST_ENV_PROXY` |
| `rag` | `HttpRagRetrieval` | `RAG_TRUST_ENV_PROXY` |
| `catalog` | `HttpCatalogClient` | `CATALOG_TRUST_ENV_PROXY` |
| `internal` | `HttpEventSink` / `HttpLeaseChecker` | 保持历史默认 `true` |

- 单次请求超时仍按各自 deadline 计算，共享实例只复用连接；
- 注入的 client 不由适配器关闭；lifespan 退出统一 `close()`；
- 测试/脚本直接调用 builder 且无 request 时，退回组件内部短生命周期 client，
  避免跨事件循环复用导致 “Event loop is closed”。

### 2.4 意图混淆基线

新增：

- `datasets/intent/intent_cases.jsonl`：64 条问法 + 7 条 R1–R18 绕过陈述句；
- `datasets/scripts/eval_intent_confusion.py`：只调用真实 `RuleBasedIntentClassifier`，
  不复制业务规则、不提供查询改写或期望修正入口；
- `tests/test_intent_confusion_eval.py`：数据集唯一性、失败保留、脚本不篡改期望；
- 报告默认写入 `datasets/expected/last_intent_report.json`。

评测口径：task 混淆矩阵与 macro-F1、aspect 必须命中召回、`forbidden_aspects` 误标率、
feature_ref 精确/召回、澄清漏判/过度、域外召回、存在性高危漏判。陈述句样本单独统计，
不计入问法准确率，也不等同于 claims 绕过成功。

## 3. 2026-12-08 首轮实测基线

数据集：64 条问法（33 条金标 + 31 条 R7–R19 回归）+ 7 条陈述句。

| 指标 | 结果 |
| --- | --- |
| 至少一个标注维度不符 | 20 / 64 = 0.3125 |
| task macro-F1 | 0.6818（feature_consultation 15 对、14 被分为 knowledge_qa） |
| definition aspect 召回 | 13 / 28 = 0.4643 |
| existence aspect 召回 | 27 / 27 = 1.0 |
| “不得误判存在性”样本 | 33 条，误标 0 |
| feature_ref | precision 1.0、recall 0.9655（34 条可评测） |
| 澄清 | recall 0.8333、过度澄清 0 |
| 域外 | 4 条全部漏判（仍为 knowledge_qa） |
| 跨轮样本 | 4 条均未使用 history（分类器本就不接收 history） |
| 陈述句存在性方面观察 | 7 条中 3 条命中 existence，仅表示路由形态，不代表绕过成功 |

主要失败类别（全部保留在报告 `failures` 中，不删除样本换绿）：

1. 金标 `definition` 问法（“是什么/怎么计算/怎么算”）被低置信 `knowledge_qa` 吞掉；
2. 域外（天气/写诗/预算/组织架构）没有 `out_of_scope`；
3. “这个特征的口径是什么”缺主体但未澄清；
4. 多轮省略句没有历史继承。

**这些是测量结果，不是本轮修复范围。** 是否调整词表/优先级应作为独立任务评估，
避免再次陷入“为措辞无限打补丁”。

## 4. 影响与兼容性

- 无数据库迁移、无表/列/索引变化；
- `AgentRequest/AgentOutcome/Coverage` 契约字段未变；`queried_scope` 新增只读诊断键；
- 对真实 HTTP RAG：缺 coverage 的旧部署仍为 `NO_EVIDENCE`；显式 `complete=false` 的
  部署会从 `NO_EVIDENCE` 变为 `INSUFFICIENT_COVERAGE`，语义更准确；
- 对静态测试适配器：保持 `complete=False` 与 `NO_EVIDENCE` 行为，避免历史断言被无意义改写；
- 共享 client 不改变超时、重试、鉴权与错误映射。

## 5. 实测状态与未验证边界

- 新增测试：`test_gateway_probe.py`、`test_rag_coverage.py`、`test_ai_http_clients.py`、
  `test_intent_confusion_eval.py`；
- Ruff 通过；定向回归通过（详见最终汇报的全量 pytest）；
- **真实模型网关 tool calling 未验证**：本环境无 `MODEL_API_KEY`，`--live` 未执行；
- 未连接真实 RAG/权威目录/PostgreSQL/Milvus/飞书，未做 Docker 构建；
- 意图基线样本以合成与历史回归为主，**不是线上真实问法分布，也不是线上误报率**；
- 选型文档冲突仅做标注，未拍板是否引入 LLM 理解或单 Agent。
