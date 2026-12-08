# 2026-12-08 金标评测、可观测/评测系统与模型加固设计（已裁决）

> **本文已被取代**：2026-12-08 用户裁决后，落地设计拆分到
> [docs/EVAL_SYSTEM.md](../docs/EVAL_SYSTEM.md)、[docs/OBSERVABILITY_FRONTEND.md](../docs/OBSERVABILITY_FRONTEND.md)、
> [docs/MODEL_HARDENING.md](../docs/MODEL_HARDENING.md)。本文保留作决策过程记录，
> 实现口径以三份 docs 文档为准。
> 裁决：金标题由生成脚本按特征设计；引用正确率进阻塞门禁；P95 从 `ask` 受理算；
> fallback 不跨供应商；上下文预算用字符估算；单位别名近似等价；
> 评测从后台 HTTP 接口发起，不启动飞书机器人。


## 1. 结论先行

三项能力当前状态：

| 项 | 现状 | 缺口 |
| --- | --- | --- |
| 3. 50–100 条金标问答与质量指标 | **基本缺失** | 无人工金标集、无 Recall@5/引用正确率/无依据陈述率计算、无 P95、无多消息（粘性）样本 |
| 4. 可观测 / 评测系统 | **部分具备** | 有进程内指标 + Prometheus 导出 + 事件 + L1/L2/L3 门禁；缺 P95 分位、RAG/目录指标、告警看板、质量指标聚合与趋势 |
| 5. 模型 fallback / 上下文预算 / 字段级 claim | **缺失或半成品** | 单模型无主备；无 token 预算只有条数/字符上限；claim 仅 VERSION 有专项值校验，UNIT/SOURCE/LINEAGE 未做字段级一致性 |

## 2. 现状核查（证据）

### 2.1 已有资产

| 资产 | 位置 | 规模与判定方式 |
| --- | --- | --- |
| L1 检索断言 | `datasets/expected/retrieval_cases.jsonl` | 26 条；`expect.min_hits` + `expect.identities`，确定性断言，不输出 Recall |
| 检索冒烟 | `datasets/expected/smoke_questions.jsonl` | 25 条；`expect_any_key` |
| L2 权威目录 | `tests/test_catalog_eval.py` | C01–C10，pytest 判定 |
| L3 Agent 回放 | `datasets/l3/agent_replay_cases.jsonl` | 6 条；录制夹具，断言 outcome/claim/evidence/工具调用 |
| 失败候选导出 | `feature_assistant/services/eval_candidate_export.py`、`export_eval_candidates.py` | 从失败 run 导出 `PENDING` 复核候选，`is_human_label=false`；reason code 含 `EVIDENCE_UNSUPPORTED`/`RECALL_EMPTY_OR_WRONG` |
| 指标 | `feature_assistant/common/metrics.py`、`ai_service/metrics.py` | 计数器 + 时延（count/sum/avg/max/min）+ 派生比率；`/metrics` Prometheus 导出 |
| 事件 | `run_events` 表 | 9 类事件，含工具、校验、模型调用、检索结论 |
| 门槛工作流 | `ci.yml`、`eval-l1.yml`、`eval-l3.yml` | ruff/pytest/L2 + L1 自托管 + L3 每日回放 |

### 2.2 缺口（按项）

**3. 金标与质量指标**

- `datasets/manifest.json` 只有合成数据与一份公开字段字典；**无 `human_labels`/`expected_answer` 字段，无标注后导入流程**。
- 没有任何代码计算 Recall@k；L1 只做逐条断言，报告 `summary` 是 passed/failed/errored 计数。
- 引用正确率、无依据陈述率无实现；`eval_candidate_export` 只导出候选，不聚合指标。
- 时延只有 count/sum/avg/max/min，**无 histogram/bucket，无法算 P95**（`metrics.py` 的 `_Timing` 仅四字段）。
- 评测集全部是单条问题；系统的多消息合并在 `turns.collect_until` + `turn_messages`，但**没有多消息/粘性样本**，也没有 `merged_question` 的金标。

**4. 可观测 / 评测系统**

- 有 Prometheus 导出与可选叠加层，但无告警规则、无看板、无跨 run 聚合查询。
- RAG 检索与权威目录调用**只有事件没有指标**（`DESIGN.md` §13.3.3 自述）。
- 评测侧有四个分散入口（L1 脚本、L2 pytest、L3 脚本、CI 工作流），**没有统一报告格式与趋势视图**，无法回答「本周比上周差多少」。

**5. 模型加固**

- `ai_service/settings.py` 只有单组 `MODEL_BASE_URL/API_KEY/NAME`；`build_draft_builder` 只构建一个 `OpenAICompatibleStructuredDraftBuilder`，**无备用模型、无主备切换**。
- 上下文只按条数与字符上限裁剪：`history[-20:]`、单条 `[:8000]`、`inputs[:100]`（`feature_assistant/agent/execution.py`），**无 token 预算、无按预算丢弃整轮的策略**；`DESIGN.md` §7.3 已注明未实现。
- `claims.py` 对 `ClaimKind.VERSION` 有专项校验，其余 kind 只校验 `evidence_ids` 存在与信任/版本，**没有「UNIT/SOURCE/LINEAGE 的字段值必须出现在绑定证据中」的检查**。

## 3. 总体设计

```mermaid
flowchart LR
    subgraph A["数据与标注"]
        A1[失败候选导出 PENDING] --> A2[人工标注]
        A3[业务方提供真实问题] --> A2
        A2 --> A4[gold Q&A 集 JSONL]
    end
    subgraph B["指标计算"]
        A4 --> B1[L1 检索指标 Recall@5]
        A4 --> B2[端到端指标 引用/无依据]
        B1 --> B4[统一报告 report.json]
        B2 --> B4
    end
    subgraph C["运行时信号"]
        C1[metrics 计数器] --> C3[P95 histogram]
        C2[run_events 轨迹] --> C4[分段时延]
        C3 --> B4
        C4 --> B4
    end
    subgraph D["门禁与趋势"]
        B4 --> D1[CI 阈值门禁]
        B4 --> D2[趋势快照]
        D1 --> D3[回归阻断]
    end
    style A4 fill:#c8e6c9,color:#1a5e20
    style B4 fill:#bbdefb,color:#0d47a1
    style D3 fill:#fff3e0,color:#e65100
```

## 4. 模块 A：金标问答集

### 4.1 数据契约

新增 `datasets/gold/gold_qa.jsonl`，一行一题：

```json
{
  "id": "G001",
  "group": "single_definition",
  "messages": ["user_content_click_list 的口径是什么？"],
  "gold": {
    "feature_ids": ["F_USER_CONTENT_CLICK_LIST"],
    "source_ids": ["doc_click_list"],
    "key_points": ["表示用户点击过的内容 ID 列表", "类型为数组"],
    "answer_policy": "ANSWER"
  },
  "labels": {"annotator": "alice", "labeled_at": "2026-12-10", "status": "LABELED"}
}
```

- `messages` 为 1–5 条，长度 >1 即**粘性多消息**，评测时按 `COLLECTING` 语义合并成 `merged_question` 再提交。
- `group` 固定枚举：`single_definition` / `single_unit` / `single_existence` / `single_ambiguity` /
  `multi_sticky` / `multi_supplement` / `out_of_scope`。
- `gold.answer_policy` 限定该题应为 `ANSWER` / `CLARIFY` / `DEGRADED` / `DECLINE`，用于判定策略是否正确。
- `status`：`PENDING` → `LABELED` → `VERIFIED`（双人一致）；未 `LABELED` 不进入分母。

### 4.2 样本构成（合计 80 条，首期）

| 分组 | 条数 | 来源 |
| --- | --- | --- |
| 单条-定义/口径 | 24 | 业务方真实问题 + 现有合成特征 |
| 单条-单位/版本/来源 | 12 | 同上 |
| 单条-存在性 | 12 | 目录命中 8 + 确认不存在 4 |
| 单条-歧义澄清 | 8 | 同名跨域/跨资源 |
| 粘性多消息 | 16 | 2–5 条补全式提问（首条模糊、后续补充） |
| 越界/拒答 | 8 | 非特征问题、无依据问题 |

- 其中 **真实脱敏问题 ≥ 60%**；合成题只作补充，且在报告里单列，不混算。
- 多消息样本必须标注每条消息的时间顺序与是否应合并（例如间隔 40 秒应新开轮次，间隔 3 秒应合并）。

### 4.3 标注流程

```mermaid
sequenceDiagram
    participant Ops as 运营/值班
    participant CLI as export_eval_candidates
    participant Rev as 标注人
    participant CI as 评测流水线
    CLI->>Ops: 导出失败 run 候选 PENDING
    Ops->>Rev: 分派真实问题
    Rev->>Rev: 补 gold.feature_ids/key_points/answer_policy
    Rev->>CI: 合入 gold_qa.jsonl 且 status=LABELED
    CI->>CI: 计算指标 + 阈值判定
    CI-->>Rev: 失败明细回传
```

- 复用现有 `export_eval_candidates.py` 产出候选题干；新增 `datasets/scripts/merge_gold_candidates.py`
  把候选转换为 `PENDING` 草稿，人工补 `gold` 字段后置 `LABELED`。
- 标注规范（`datasets/gold/LABELING.md`）写明：什么算 key point、歧义题如何标正确候选、无依据如何标。

## 5. 模块 B：指标定义

### 5.1 Recall@5（L1）

- 单题：`gold.feature_ids` 与检索前 5 条 hit 的 `feature_id` 有交集即命中。
- 汇总：`Recall@5 = 命中题数 / 参与判定的题数`，按 `group` 分组输出；多消息题先用 `merged_question` 检索。
- 同时输出 `Recall@1` 与 `MRR` 作辅助，不单独设阈值。
- 分母必须等于参与判定题数，`OBSERVE`/`ERROR` 单列，不计入分母。

### 5.2 引用正确率

拆成两层，避免把机械检查和人工判断混在一起：

| 指标 | 判定 | 性质 |
| --- | --- | --- |
| 引用合法率 | 每条 claim 的 `evidence_ids` ⊆ 本次 run 证据，且 citation 的 `source_id/source_version` 非空 | 确定性，可自动算 |
| 引用正确率 | citation 的 `source_id` ∈ `gold.source_ids`，且 claim 的 key point 能在该 citation 文本中找到 | 依赖金标，确定性匹配 + 人工抽检 |

- 首期门禁用**引用合法率**（100% 要求）；**引用正确率**作为周报指标，人工抽检 20% 校准。

### 5.3 无依据陈述率

- 定义：`无依据 claim 数 / 全部 claim 数`。
- 判定：
  1. 结构性无依据：claim 无 `evidence_ids`、引用不存在、引用被 `RESTRICTED` 过滤 —— 自动判定，必须为 0；
  2. 字段级无依据：`UNIT`/`VERSION`/`SOURCE` claim 的关键值未出现在绑定证据文本中 —— 自动判定（见模块 E）；
  3. 语义无依据：自然语言断言无法被引用支持 —— 人工抽检，只作参考，不进阻塞门禁。
- 首期以 1+2 为门禁口径，3 记为 `OBSERVE`。

### 5.4 P95 延迟

需要新增 histogram（当前只有 count/sum/max/min）：

- `metrics.py` 增加 `observe_hist(name, value, buckets=..., **labels)`，导出 `_bucket{le=...}` /
  `_sum` / `_count`；默认桶 `[0.1,0.25,0.5,1,2,3.5,5,7.5,10,15,20,30,60]`。
- 新增/改造埋点：
  - `e2e_answer_seconds`：`ask` 受理到 answer 落库（Session 侧）；
  - `retrieval_seconds`、`catalog_seconds`：补齐 RAG/目录指标（当前只有事件）；
  - `model_call_seconds` 已有，补 bucket 导出。
- P95 由 Prometheus `histogram_quantile(0.95, ...)` 或报告脚本从桶边界估算；报告必须写明是**桶估算值**。
- 同步在 `DESIGN.md` §13.3.1 增补 histogram 契约与桶边界。

## 6. 模块 C：统一评测报告

新增 `datasets/scripts/run_eval_suite.py`，一次产出：

```json
{
  "generated_at": "...",
  "version_lock": {"contract_version": "...", "prompt_version": "...", "model": "...", "collection": "..."},
  "l1": {"recall_at_5": 0.0, "recall_at_1": 0.0, "by_group": {}, "detail": []},
  "l2": {"cases": 10, "passed": 10},
  "l3": {"cases": 6, "passed": 6},
  "quality": {"citation_legal_rate": 1.0, "citation_correct_rate": null, "unsupported_rate": 0.0, "sample": 0},
  "latency": {"p50": null, "p95": null, "source": "histogram_estimate"}
}
```

- 单入口聚合 L1/L2/L3 与质量指标，落 `datasets/expected/last_eval_suite.json`。
- CI 只在 `main` 上跑 L2/L3；L1/质量指标由自托管 runner 的定时任务跑，阈值失败时开 issue 而不是阻断合并（避免外部依赖抖动误伤）。
- 阈值首期：`citation_legal_rate == 1.0`、结构性 `unsupported_rate == 0`、`Recall@5 >= 基线 - 5%`、`P95 <= 基线 × 1.3`；基线在前两轮跑完后写入配置，不照搬外部数字。

## 7. 模块 D：模型 fallback

### 7.1 原则

- 只允许**真实模型之间**主备，不恢复 placeholder/空草稿兜底。
- 只对**可重试错误**切换：超时、连接失败、429、5xx。
- 校验失败（claim 不合法）**不切换**——那是确定性问题，换模型只会掩盖。
- 单次请求最多一次 fallback，总模型调用仍受 `AGENT_MAX_MODEL_CALLS` 约束。

### 7.2 配置与行为

```text
MODEL_NAME / MODEL_BASE_URL / MODEL_API_KEY                 # 主模型，必需
MODEL_FALLBACK_NAME / _BASE_URL / _API_KEY                  # 可选，三项同填或全空
MODEL_FALLBACK_ON = timeout,connect,http_429,http_5xx        # 默认
```

- `build_draft_builder` 返回带 fallback 的包装器：主模型失败且错误在允许集合内 → 记 `model_call` 事件
  `result=ERROR` + `fallback=true` → 调备用模型一次。
- `Run.model` 与指标 `model` 标签记录**实际成功**的模型名；事件保留主模型失败原因。
- 备用模型也失败 → 现有 DEGRADED 路径，错误码保持稳定（新增 `MODEL_FALLBACK_EXHAUSTED`）。
- 不新增数据库迁移：`runs.model` 是字符串列。

## 8. 模块 E：上下文预算与字段级 claim

### 8.1 上下文预算

- 新增 `AGENT_CONTEXT_MAX_CHARS`（默认 12000，约等于 4k–6k token 的保守估算）与
  `AGENT_CONTEXT_MIN_HISTORY_TURNS`（默认 2，保证最近两轮不被裁）。
- 构造顺序：本轮 question + inputs → 最近 2 轮 → 由新到旧追加历史，直到达到预算；
  **按整轮丢弃**，不截断单条消息中段（单条仍保留现有 8000 字符硬上限）。
- 被裁剪时：`AgentRequest.diagnostics` 不适合放请求侧，改为事件
  `PHASE_CHANGED` payload 增加 `context_truncated=true` 与 `dropped_history_turns=N`。
- 字符预算不引入 tokenizer 依赖；若后续需要精确 token，可换 `tiktoken` 但必须固定版本并计入版本锁。

### 8.2 字段级 claim 检查

对 `UNIT`/`VERSION`/`SOURCE`/`LINEAGE` 增加确定性校验：

| kind | 要求 |
| --- | --- |
| UNIT | claim 文本中的单位 token（NFKC、小写、去空格后）必须出现在至少一条绑定证据的 `snippet/title` 中 |
| VERSION | 沿用现有专项校验，并统一走同一 normalizer |
| SOURCE | claim 提到的来源名/表名必须出现在绑定证据文本或 `source_id` 中 |
| LINEAGE | 上游/下游名称必须出现在绑定证据文本中 |

- 不通过 → 触发一次既有 REPAIR 预算；仍不通过 → `DEGRADED`，错误码 `CLAIM_FIELD_UNSUPPORTED`。
- 该检查只做「值是否出现」的机械判断，不替代语义支持；避免把「相关但不等价」判成通过，
  因此匹配基于**完整 token**（英文单词边界、中文按连续片段），不做模糊匹配。
- 需要新增测试矩阵：每个 kind 的命中/未命中/大小写/全角半角/单位别名样本。

## 9. 数据与迁移影响

| 项 | 影响 |
| --- | --- |
| 数据库 | **无迁移**；`runs.model`、`run_events.payload`、`citations` 列均够用 |
| 公开 API | 无变化；评测报告为仓库内 JSON，不进 API |
| 新增文件 | `datasets/gold/`、`run_eval_suite.py`、`merge_gold_candidates.py`、`LABELING.md` |
| 配置 | 新增 `MODEL_FALLBACK_*`、`AGENT_CONTEXT_MAX_CHARS`、`AGENT_CONTEXT_MIN_HISTORY_TURNS` |
| 兼容性 | fallback 与预算都是可选项；未配置时行为与当前一致 |

## 10. 分期与验收

| 期 | 内容 | 验收 |
| --- | --- | --- |
| P1 | 金标契约 + 80 条样本 + Recall@5 + 引用合法率/无依据率（结构性） | `run_eval_suite.py` 输出完整报告；金标题 ≥80，`LABELED` 100% |
| P1 | histogram 与 P95 埋点、RAG/目录指标 | Prometheus 抓取可见 `_bucket`；报告给出 P95 桶估算与源码说明 |
| P2 | 字段级 claim 检查（UNIT/VERSION/SOURCE/LINEAGE）+ 测试矩阵 | 每 kind 正反样本通过；伪造值稳定 DEGRADED |
| P2 | 上下文预算 | 超预算请求按整轮丢弃；事件含 `context_truncated` |
| P3 | 模型 fallback | 超时/5xx 触发一次备用；校验失败不切换；指标记录实际模型 |
| P3 | 统一门禁与趋势 | 定时跑报告、阈值告警开 issue；连续两周趋势可对比 |

## 11. 待拍板

1. **金标来源**：真实脱敏问题由谁提供、多久给一批？只靠失败候选导出可能偏向失败分布。
2. **引用正确率是否进阻塞门禁**：需要人工金标，若进 CI 必须有稳定标注人力。
3. **P95 口径**：端到端从 `ask` 受理算，还是从 run 领取算？建议前者，与用户感知一致。
4. **fallback 是否允许跨供应商**：跨供应商会改变输出风格与合规边界，需确认。
5. **上下文预算单位**：先用字符保守估算，还是引入 tokenizer 并固定版本？
6. **字段级检查的严格度**：单位别名（如「次/天」与「次每日」）是否视为等价，需要业务给定别名表。
