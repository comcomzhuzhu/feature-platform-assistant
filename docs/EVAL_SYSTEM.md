# 评测系统设计（接口驱动）

> 状态：设计已评审待开发（2026-12-08 裁决）。
> 目标：从**后台 HTTP 接口**发起评测，不依赖飞书机器人；支持一键评测、粘性多消息与历史继承；
> 产出 Recall@5、引用正确率、无依据陈述率与 P95 延迟。
> 口径基准：`docs/DESIGN.md` §7.3、§13、§14。

## 1. 裁决结论

| 议题 | 裁决 |
| --- | --- |
| 金标题来源 | 由生成脚本按特征设计问题，人工复核标注 |
| 引用正确率 | **进阻塞门禁** |
| P95 口径 | 从 `ask` 受理到 answer 落库（端到端） |
| 评测入口 | 后台服务 HTTP 接口，不启动飞书机器人、不发飞书消息 |

## 2. 现状与约束（代码事实）

| 事实 | 位置 | 对设计的影响 |
| --- | --- | --- |
| `channel=web` 走 `_submit_immediately` 且 `supersede=True` | `conversation_service.py:257-270` | web 是 latest-wins，**无法做粘性合并** |
| 只有 `feishu_group` 且 `group_collect_seconds>0` 才走 `_collect` | 同上 | 粘性多消息必须复用群语义 |
| 群渠道新建会话要求已绑定工单，否则 409 | `conversation_service.py:942-944` | 评测需要免绑定通道 |
| 群渠道会产生出站投递、空闲单卡、满意度 | `services/delivery*`、`reminder_service`、`csat_service` | 评测必须抑制出站 |
| 意图分类只吃当前问题 | `ai_service/runtime/intent.py:434`、`driver.py:277` | **历史继承缺失**，需新增 |
| RAG query 不使用 history 改写 | `docs/DESIGN.md` §7.3 | 同上 |
| 时延只有 count/sum/avg/max/min | `feature_assistant/common/metrics.py:43-47` | P95 需新增 histogram |
| RAG/目录调用只有事件无指标 | `docs/DESIGN.md` §13.3.3 | 需补埋点 |

## 3. 总体流程

```mermaid
flowchart LR
    A[generate_gold_questions.py] --> B[gold_qa.candidates.jsonl]
    B --> C[人工复核标注]
    C --> D[gold_qa.jsonl LABELED]
    D --> E[run_eval_suite.py]
    E -->|POST 内部评测端点| F[Session 服务]
    F --> G[worker + AI-Service]
    G -->|轮询 turns| E
    E --> H[last_eval_suite.json]
    H --> I[阈值门禁 / issue]
    style D fill:#c8e6c9,color:#1a5e20
    style H fill:#bbdefb,color:#0d47a1
    style I fill:#fff3e0,color:#e65100
```

## 4. 评测通道设计

### 4.1 为什么需要专用通道

粘性多消息依赖 COLLECTING 窗口，而该窗口只对群语义开放；群语义又绑定工单与飞书出站。
因此新增**内部评测端点**，复用群语义但隔离副作用。

### 4.2 端点

```text
POST /api/v1/internal/eval/messages
Authorization: Bearer <INTERNAL_SERVICE_TOKEN>
{
  "eval_session_id": "eval_20261208_001",
  "question": "点击内容特征有吗？",
  "event_time": "2026-12-08T10:00:00Z",   // 可选，用于乱序合并
  "sender_ref": "eval_user",
  "client_message_id": "m1"                 // 幂等键
}
→ 202 {"turn_id": "...", "run_id": "...", "turn_status": "COLLECTING"}
```

```text
GET /api/v1/internal/eval/sessions/{eval_session_id}
→ {"conversation_id", "turns": [{turn_id, status, merged_question, runs: [...]}]}
```

### 4.3 服务端行为

1. `external_ref = "eval:{eval_session_id}"`，`channel = feishu_group`，`owner = sender_ref`。
2. **免工单绑定**：`external_ref` 以 `eval:` 开头时跳过 `conversation_service.py:942` 的绑定闸门。
3. **抑制出站**：投递、空闲单卡、满意度、群生命周期关单对 `eval:` 前缀一律跳过；outbound 消息只落库不发送。
4. 其余链路（会话串行、COLLECTING 合并、run 领取、Agent 执行、claims 校验、结算）**完全复用生产逻辑**，不做 mock。
5. 事件与诊断照常落库，供可观测页与指标统计使用。
6. 幂等：`client_message_id` 唯一，重复提交返回既有 turn。

> 备选方案（不推荐）：先调 `POST /api/v1/internal/feishu/ticket-groups/bind` 造绑定再走公开 `ask`。
> 缺点是评测数据会污染工单表，且仍需改投递抑制，收益相同、风险更高。

## 5. 粘性多消息与历史继承

### 5.1 粘性多消息（同一轮内合并）

- 评测脚本按用例的 `messages` 顺序逐条提交，`event_time` 递增（默认间隔 2 秒）。
- 服务端按 `group_collect_seconds` 窗口合并为 `merged_question`；窗口结束后 worker 执行。
- 断言：`turn.message_count`、`merged_question` 是否包含各条关键信息、回答是否针对合并后问题。
- 覆盖两类粘性：
  - **补全式**：`点击内容特征有吗？` → `叫什么？`（第二条缺主语，靠第一条补全）
  - **纠正式**：`user_gender 的单位是什么？` → `不对，是 user_age`

### 5.2 历史继承（跨轮）

现状缺口：意图分类只吃当前问题，`单位是什么` 这类追问拿不到 `feature_ref`。

设计：

1. Driver 在 `classify` 后判断是否需要继承：
   - 当前问题**无显式 feature_ref**；
   - 当前问题命中属性词（单位/口径/定义/来源/版本/上游/下游/状态/负责人）；
   - 且**不是**存在性问法、不是新名称问法。
2. 满足条件时，从 `request.history` 最近一轮 user 消息用同一提取器取 `feature_ref`，
   置 `intent.feature_ref_source = "history"`，并写入 `TOOL_STARTED`/`PHASE_CHANGED` payload。
3. RAG query 使用 `merged_question + 继承的 feature_ref`。
4. 保护：
   - 历史超过 3 轮不再继承（避免陈旧指代）；
   - 历史中存在多个不同 `feature_ref` 时返回固定澄清，不猜；
   - 继承只影响检索与工具参数，**不改变** claim 校验与存在性门禁。
5. 事件与指标：`ref_source=history` 计入 `intent_ref_from_history_total`，供可观测页与评测统计。

### 5.3 用例分组

| group | 说明 | 判定 |
| --- | --- | --- |
| `single_definition` / `single_unit` / `single_source` | 单条事实问答 | 引用正确率 + Recall@5 |
| `single_existence` | 目录存在性 | 结论正确（存在/不存在/澄清） |
| `single_ambiguity` | 同名跨域/跨资源 | 必须澄清且候选正确 |
| `multi_sticky` | 同轮 2–5 条合并 | 合并正确 + 回答正确 |
| `multi_history` | 跨轮追问（单位/来源/版本） | 继承正确 + 回答正确 |
| `out_of_scope` | 非特征问题/无依据 | 必须 DECLINE/DEGRADED |

## 6. 金标生成脚本

### 6.1 脚本

`datasets/scripts/generate_gold_questions.py`

- 输入：`datasets/feature_csv/*.csv`（特征名、含义、单位、来源表、状态、负责人、域）+ `datasets/gold/templates.json`
- 输出：`datasets/gold/gold_qa.candidates.jsonl`（`status=PENDING`，`origin=synthetic`）
- 规则：
  - 每条特征至少生成 1 条定义题；含单位列的生成单位题；含来源表列的生成来源题；
  - 跨文件同名特征生成歧义题；`adversarial_csv` 的状态冲突生成状态题；
  - 按模板生成粘性多消息（2–3 条）与历史追问（2 轮）；
  - 生成 8 条越界题（非特征领域、无依据断言）。
- 每题带 `origin`、`template_id`、`source_files`，便于追溯与剔除。

### 6.2 数据契约

```json
{
  "id": "G001",
  "group": "single_definition",
  "origin": "synthetic",
  "template_id": "T_DEF_01",
  "messages": ["user_content_click_list 的口径是什么？"],
  "history": [],
  "gold": {
    "feature_ids": ["F_USER_CONTENT_CLICK_LIST"],
    "source_ids": ["doc_click_list"],
    "key_points": ["用户点击过的内容 ID 列表", "数组类型"],
    "answer_policy": "ANSWER"
  },
  "labels": {"annotator": "alice", "labeled_at": "2026-12-10", "status": "LABELED"}
}
```

- `history` 非空表示**先发若干轮再发本轮**（跨轮追问用例），内容为前置轮次的 `messages`。
- `status`：`PENDING` → `LABELED` → `VERIFIED`；只有 `LABELED`/`VERIFIED` 计入分母。
- 合成题（`origin=synthetic`）在报告中单列，**不得用于上线质量结论**（沿用 §14.3.1）。

### 6.3 规模与构成

首期 80 条：单条事实 36、存在性 12、歧义 8、粘性多消息 12、历史追问 8、越界 4。
真实脱敏问题需人工补充至 ≥60%，脚本只负责把候选铺满。

## 7. 指标定义

### 7.1 Recall@5（检索层）

- 单题：`gold.feature_ids` 与本次 run 实际检索证据（`run_events` 中 `RAG_RETRIEVAL_FINISHED` 的 hit 列表）前 5 条有交集。
- 多消息题使用合并后的 `merged_question`；历史题使用继承后的 `feature_ref`。
- 汇总：`Recall@5 = 命中题数 / 参与判定题数`，按 `group` 分组；同时输出 `Recall@1` 与 `MRR`。
- `OBSERVE`/`ERROR` 单列，不进分母。

### 7.2 引用正确率（进门禁）

| 指标 | 判定 | 门禁 |
| --- | --- | --- |
| 引用合法率 | 每条 claim 的 `evidence_ids` ⊆ 本次证据，且 citation 的 `source_id/source_version` 非空 | 必须 1.0 |
| 引用正确率 | citation 的 `source_id` ∈ `gold.source_ids` | **进阻塞门禁**，阈值见 §9 |

- 引用正确率依赖金标，因此金标必须 `LABELED`；未标注题不参与该指标分母。
- 报告必须同时给出分子分母与失败明细，不允许只报百分比。

### 7.3 无依据陈述率

| 层 | 判定 | 门禁 |
| --- | --- | --- |
| 结构性 | claim 无 `evidence_ids`、引用不存在、引用被 `RESTRICTED` 过滤 | 必须 0 |
| 字段级 | `UNIT`/`VERSION`/`SOURCE`/`LINEAGE` 的关键值未出现在绑定证据文本中 | 必须 0（依赖字段级 claim 检查上线） |
| 语义级 | 自然语言断言无法被引用支持 | 人工抽检 20%，记 `OBSERVE`，不进阻塞门禁 |

`无依据陈述率 = 无依据 claim 数 / 全部 claim 数`，三层分别输出。

### 7.4 P95 延迟

- 口径：`ask` 受理（message 落库 `created_at`）→ answer 落库（assistant message `created_at`）。
- 实现：`metrics.py` 新增 `observe_hist(name, value, buckets, **labels)`，
  默认桶 `[0.5,1,2,3,5,8,12,20,30,45,60,90,120]`；导出 `_bucket{le}` / `_sum` / `_count`。
- 新增埋点：`e2e_answer_seconds`、`retrieval_seconds`、`catalog_seconds`；`model_call_seconds` 补 bucket。
- 报告中的 P95 必须标注「桶估算」，并给出桶边界与样本数；样本 < 30 时只报 P50 与最大值。

### 7.5 合并与继承指标

- 粘性合并正确率：`merged_question` 覆盖所有 `messages` 关键片段的题占比。
- 历史继承正确率：需要继承的题中 `intent.feature_ref` 等于金标且 `ref_source=history` 的占比。
- 误继承率：不该继承的题中发生了继承的占比（越低越好，门禁要求 0）。

## 8. 一键评测

```powershell
.\.venv\Scripts\python.exe datasets\scripts\run_eval_suite.py `
  --base-url http://127.0.0.1:8000 `
  --internal-token $env:INTERNAL_SERVICE_TOKEN `
  --suite gold `
  --report datasets\expected\last_eval_suite.json
```

- 步骤：读金标 → 建 eval session → 逐题提交（含 history/multi）→ 轮询终态（超时 60s）→ 拉诊断 → 计算指标 → 写报告。
- 报告结构：

```json
{
  "generated_at": "...",
  "version_lock": {"contract_version", "prompt_version", "model", "collection", "source_version"},
  "recall": {"at_5": 0.0, "at_1": 0.0, "mrr": 0.0, "by_group": {}, "denominator": 0},
  "citation": {"legal_rate": 1.0, "correct_rate": 0.0, "denominator": 0, "failures": []},
  "unsupported": {"structural_rate": 0.0, "field_rate": 0.0, "semantic_rate": null},
  "sticky": {"merge_correct_rate": 0.0, "history_inherit_rate": 0.0, "wrong_inherit_rate": 0.0},
  "latency": {"p50": 0.0, "p95": 0.0, "source": "histogram_estimate", "buckets": [], "samples": 0},
  "failures": [{"id": "G012", "reason": "..."}]
}
```

- 退出码：0 全部达标；1 有指标不达标；2 配置/连接错误。

## 9. 门禁与阈值

| 指标 | 首期阈值 | 触发动作 |
| --- | --- | --- |
| 引用合法率 | = 1.0 | 阻断 |
| 引用正确率 | ≥ 基线 − 5%（基线前两轮测出） | 阻断 |
| 结构性/字段级无依据率 | = 0 | 阻断 |
| 误继承率 | = 0 | 阻断 |
| Recall@5 | ≥ 基线 − 5% | 阻断 |
| P95 | ≤ 基线 × 1.3 | 告警（开 issue，不阻断） |
| 语义级无依据率 | 仅观察 | 报告 |

- CI（托管 runner）只跑 L2 + L3；金标套件需要能访问 Session 服务，固定在自托管 runner 或部署环境定时跑。
- 基线写入 `datasets/gold/baseline.json`，含测量日期与样本数；禁止照搬外部项目数字。

## 10. 开发顺序

1. 内部评测端点 + `eval:` 前缀副作用抑制（含单测）
2. `generate_gold_questions.py` + 候选集 + 标注规范
3. `run_eval_suite.py`（提交/轮询/诊断拉取）
4. 指标计算：Recall@5、引用合法/正确率、无依据率、粘性与继承
5. histogram 与 P95 埋点
6. 历史继承（Driver + intent）与对应金标用例
7. 字段级 claim 检查接入无依据率
8. 阈值门禁与基线

## 11. 待确认

1. **评测运行位置**：自托管 runner（需能访问 Session 服务）还是部署环境定时？影响工作流设计。
2. **金标标注人力**：引用正确率进阻塞门禁后，谁负责标注与复核节奏。
3. **单位别名表**：`datasets/gold/unit_aliases.json` 由业务提供，覆盖范围与维护方式。
4. **评测数据清理**：`eval:` 会话与工单是否定期清理，保留多久用于趋势对比。
