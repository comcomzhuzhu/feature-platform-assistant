# 权威目录 mock 精确核验、降级目录段与 L3 批量回放（2026-12-11）

> 范围：P0-1（mock 作为权威目录）、P0-2（理解层超时）、P0-4（env 死键）、
> 目录核验段在降级路径的补齐，以及 P2 端到端回放扩容。
> 依据：`discuss/20261211-dual-evidence-catalog-section.md`（目录核验段首版）、
> `docs/agent-runtime-selection.md` §6–§8。

## 1. mock 权威目录：精确核验口径

**问题**：`CatalogTool` 明确发 `include_similar: False`（`ai_service/tools/catalog.py`），
但 mock 收下不用，`match_entries` 对任何 token 重叠都返回 >0 分。
后果：不存在的特征名只要与某条记录共享 token 就 `resolved` 非空 →
`CatalogTool` 判 `OK` → renderer 输出「权威目录命中」。
**未收录被报成命中，直接破坏「权威核验」语义。**

**改动**：

- `datasets/mock_catalog/data.py`
  - `_score(ref, entry, *, exact_only=False)`：全等命中（feature_name / feature_id /
    别名，忽略大小写与首尾空白）得 100 分；`exact_only=True` 时其余一律 0 分。
  - `match_entries(..., exact_only=False)`：透传该开关，默认保持旧行为。
- `datasets/mock_catalog/app.py`
  - `resolve` 传 `exact_only=not payload.include_similar`；
    `include_similar=False`（工具默认）走精确核验，`True` 才启用模糊候选。

**不变**：端点、字段、`synthetic_fields` / `synthetic_notice` 标注、
`coverage` 三态语义、`not_found` 判定（空 `resolved` + `complete` + 无缺失分区）。

**影响**：`user_click_list` 这类部分名现在返回 `not_found`，
不再模糊命中 `user_content_click_list`；模糊候选需显式 `include_similar=true`。

## 2. 目录核验段在降级路径的补齐

**问题**：`AnswerRenderer.render` 的 `DEGRADED` 分支在 `_claims` 之前短路，
RAG 降级时目录事实一并消失，与「目录作为非阻断证据、由 renderer 固定输出」的裁定不符。

**改动**：`ai_service/render/renderer.py`

- 新增 `_degraded_with_catalog`：降级时对 **CONSULTATION** 模板追加「目录核验」段，
  目录引用从 `[S1]` 起编，`diagnostics.catalog_check` 照常输出。
- **EXISTENCE 不追加**：其降级文案本身就是目录结论（如
  「权威目录覆盖不完整，无法确认该特征是否存在」），再追加一段会重复表述。
- 复用既有 `_catalog_check`，未新增文案、错误码或诊断值。

## 3. L3 回放扩容（P2）

**harness**：`datasets/scripts/check_agent_replay.py`

- 用例可显式给出 `understanding` / `principal` / `signals` / `history`，
  以及 `catalog.mode` / `rag.mode`；缺省时沿用「按 expect 推导理解结果」的旧行为。
- 目录态：`hit` / `not_found` / `insufficient_coverage` / `not_configured` /
  `timeout` / `denied` / `failed` / `invalid_input` / `response_too_large` /
  `missing_snapshot`；RAG 态：`ok` / `empty` / `coverage_not_reported` /
  `incomplete` / `timeout` / `denied` / `failed` / `not_configured`。
- 夹具与真实工具对齐：目录/RAG 都按 `scope` 做前置拒绝
  （`SCOPE_EMPTY` / `CATALOG_SCOPE_DENIED` / `RAG_SCOPE_DENIED`），不伪造上游调用。
- 生成夹具改用真实 `_skip_reason` 与 `_parse_draft`：跳过判定与禁止项
  （URL / SQL / 工具名 / 存在性措辞 / 引用标记 / Markdown / 未知 evidence_id /
  existence claim kind）按主链路语义生效。
- 断言补齐：`template` / `catalog_check` / `answer_contains` / `answer_excludes` /
  `citations_max`；`claim_kinds` / `evidence_kinds` 改为「声明即检查」。
  **此前 `expect.answer_excludes` 是死断言（未实现），现已生效。**
- 修一处夹具缺陷：`principal.permission_codes` 原用 `or` 兜底，
  显式空列表会被替换成默认值，导致 `SCOPE_EMPTY` 无法复现；改为 `.get(key, default)`。

**用例**：`datasets/scripts/build_l3_replay_cases.py` 按规格矩阵生成，
**期望值取自设计口径而非实现输出**；手写 `L3-*` 基线 6 条由生成器原样保留
（其 id 被 `eval_failure_attribution.py` 与历史报告引用）。

**实测**：65 条（6 legacy + 59 matrix），**65/65 passed**；
`ruff` All checks passed；`pytest` 596 passed。

**已知口径分叉（未修，需另行裁定）**：`datasets/scripts/eval_failure_attribution.py`
把 L3 夹具与意图报告混合归因，扩容后 59 条中 48 条落入 `OTHER` / `unknown_intent`，
`datasets/expected/last_failure_attribution.json` 的既有口径失效。
本次已把该产物还原到 HEAD，未改动脚本。

## 4. 生产 env（已改，未重启）

`.env.production`（不在版本库），现值 → 新值：

| 键 | 现值 | 新值 | 原因 |
| --- | --- | --- | --- |
| `AGENT_ALLOWED_SOURCE_TYPES` | 不含 `PLATFORM_API` | 追加 `PLATFORM_API` | EXISTENCE 需 `_catalog_allowed`；目录证据需通过校验层来源校验 |
| `AGENT_QUERY_FEATURE_ENABLED` | `false` | `true` | 启用目录工具 |
| `CATALOG_BASE_URL` | 空 | `http://192.168.91.1:8010` | 指向主机 mock 进程 |
| `AGENT_UNDERSTAND_TIMEOUT_SECONDS` | 未设（默认 3s） | `8` | 公网 DeepSeek 下 3s 会整轮 `UNDERSTANDING_UNAVAILABLE` |
| `AI_MODEL_TIMEOUT_SECONDS` | `60` | 删除 | 仅 `gateway_probe` 读取，主链路不读，误导运维 |
| `AGENT_MAX_MODEL_CALLS` | `2` | 删除 | 全仓无消费者（模型调用由结构固定为 2） |
| `AGENT_MAX_TOOL_CALLS` | `4` | `2` | `ExecutionPlan.steps` 上限即 2 |

`AGENT_HANDOFF_ENABLED` 保持 `false`（按裁定：仅 web 侧可能进入转人工，暂不接线）。

**未做**：重启 ai-service（需另行授权）；mock 进程启动。

**副作用**：`AI_MODEL_TIMEOUT_SECONDS` 删除后，`gateway_probe` 的探测超时由 60s
回落到默认 12s。

## 5. 启动与验证

```powershell
# 主机起 mock 权威目录（与 RAG 8009 同形态，容器经 192.168.91.1 访问）
.\.venv\Scripts\python.exe -m datasets.mock_catalog --host 0.0.0.0 --port 8010

# 回放
.\.venv\Scripts\python.exe -m datasets.scripts.check_agent_replay
```

mock 的 `MOCK_CATALOG_TOKEN` 留空则不校验 Bearer；需要校验时传 `--token`，
取值与 `CATALOG_READ_TOKEN` 一致（不要写进报告或提交物）。

## 6. 限制

1. mock 只有 `datasets/feature_csv` 的 21 条记录（19 ACTIVE / 1 DEPRECATED / 1 UNKNOWN），
   目录外的特征一律 `not_found`——这正是精确核验的预期，但覆盖面受限于 CSV。
2. `feature_set` / `qps` 仍是确定性伪造字段，响应内以 `SYNTHETIC` 标注。
3. 回放不覆盖真实模型输出与网络时延；生成层禁止项的**误杀率**仍需真实网关联调。
4. 引用总数可能为 6（5 条 claim + 1 条目录），沿用首版限制。
