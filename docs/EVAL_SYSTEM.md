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
| 评测通道 | **复用 `feishu_group` 通道**，与生产同一服务链路；不复制消息逻辑 |
| 运行位置 | 自托管 runner（需能访问 Session 服务） |
| 前端技术栈 | 静态页 + 原生 ES Module，由 Session 服务托管 |
| 评测数据保留 | `eval:` 会话与 PENDING 出站保留 **1 个月** |
| 备用模型 | 同供应商 `qwen4-max` |

## 2. 现状与约束（代码事实）

| 事实 | 位置 | 对设计的影响 |
| --- | --- | --- |
| `channel=web` 走 `_submit_immediately` 且 `supersede=True` | `conversation_service.py:257-270` | web 是 latest-wins，**无法做粘性合并** |
| 只有 `feishu_group` 且 `group_collect_seconds>0` 才走 `_collect` | 同上 | 粘性多消息必须复用群语义 |
| 群渠道新建会话要求已绑定工单，否则 409 | `conversation_service.py:942-944` | 评测需要免绑定通道 |
| 群渠道会产生出站投递、空闲单卡、满意度 | `services/delivery*`、`reminder_service`、`csat_service` | 评测必须抑制出站 |
| 意图分类只吃当前问题 | ~~`ai_service/runtime/intent.py:434`、`driver.py:277`~~（**模块已删除**） | **已由理解层 history 指代消解解决**，见 §5.2 |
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

## 4. 评测通道：复用 feishu_group 通道

### 4.1 结论

评测**不复制一套消息逻辑**，也**不使用 web 通道**。统一走 `feishu_group` 通道，
与生产同一条 `ConversationService.ask` 链路；只新增两个内部适配端点（建会话、读状态），
消息提交直接调用现有服务方法。

### 4.2 为什么不用 web 通道

- web 走 `_submit_immediately(supersede=True)`（`conversation_service.py:257-270`），
  连续消息会作废上一轮，**无法验证 COLLECTING 合并**。
- `feishu_group` 在 `group_collect_seconds`（默认 30 秒）窗口内合并，正是粘性多消息语义。
- 两者在意图、检索、目录、claims、结算上完全一致，差异只在前端交互与出站投递；
  因此只测 feishu_group 即可覆盖逻辑功能。

### 4.3 出站抑制（无需改投递代码）

`channels/feishu/client.py` 明确：**未配置 `FEISHU_APP_ID`/`FEISHU_APP_SECRET` 时不创建客户端，
出站消息保持 PENDING**。因此约定：

- 评测环境**不配置飞书应用凭据**，回答、卡片、提醒全部停在 PENDING，不产生任何真实发送；
- 评测不在生产环境运行，避免误发；
- 投递链路不加 `eval:` 分支，保持生产代码唯一。

### 4.4 与工单解耦

`_resolve_conversation` 对 `feishu_group` **新建**会话要求工单已绑定，否则 409
（`conversation_service.py:942-944`）。评测通过内部端点**预建会话**：
`channel=feishu_group`、`external_ref=eval:{eval_session_id}`、`owner=eval_user`。
后续提交命中「按 channel+external_ref 查已有会话」分支（:934-941），不触发绑定闸门，
也不产生 ticket 行。**不修改** `_resolve_conversation` 的生产分支。

### 4.5 端点（已实现）

```text
POST /internal/v1/eval/sessions
Authorization: Bearer <INTERNAL_SERVICE_TOKEN>
{"eval_session_id": "eval_20261208_001"}
→ 201 {"conversation_id": "conv_...", "external_ref": "eval:eval_20261208_001"}
```

```text
POST /internal/v1/eval/messages
Authorization: Bearer <INTERNAL_SERVICE_TOKEN>
{
  "eval_session_id": "eval_20261208_001",
  "question": "点击内容特征有吗？",
  "event_time": "2026-12-08T10:00:00Z",   // 可选，用于乱序合并
  "client_message_id": "m1"                // 幂等键
}
→ 202 {"conversation_id", "turn_id", "message_id", "run_id", "turn_status"}
```

```text
GET /internal/v1/eval/sessions/{eval_session_id}
→ {
  "conversation_id": "...",
  "turns": [{"turn_id", "status", "merged_question", "message_count", "created_at",
             "runs": [{"run_id", "attempt_no", "status", "outcome_type", "last_error"}]}]
}
```

实现要求：`messages` 端点是**薄适配器**，内部构造
`AskRequest(channel=feishu_group, external_ref=eval:{id}, sender_ref=eval_user,
question, event_time, external_message_id=client_message_id)` 并调用
`ConversationService.ask(user_id="eval_user", payload)`；不复制任何会话语义。

代码：`routers/internal_eval.py`、`services/eval_session_service.py`、
`schemas/eval_channel.py`。

### 4.6 幂等、乱序与窗口

- `client_message_id` → `external_message_id`，重复提交返回既有结果。
- `event_time` 递增提交可验证乱序合并；缺省时按到达时间。
- 会话内串行、COLLECTING 封口、run 领取、租约与重试全部沿用生产逻辑。
- **COLLECTING 期间 `merged_question` 为空**，封口后由 `close_collecting_turns` 生成；
  评测必须等待封口（worker 维护轮询）或调用封口后再读快照。
- 评测环境建议把 `GROUP_COLLECT_SECONDS` 调小（如 2 秒）以缩短用例时长；
  粘性用例需在该窗口内连续提交。
- 出站抑制依赖「未配置飞书凭据 → `build_delivery_service` 返回 None」，
  因此评测环境不要配置 `FEISHU_APP_ID`/`FEISHU_APP_SECRET`。


## 5. 粘性多消息与历史继承

### 5.1 粘性多消息（同一轮内合并）

- 评测脚本按用例的 `messages` 顺序逐条提交，`event_time` 递增（默认间隔 2 秒）。
- 服务端按 `group_collect_seconds` 窗口合并为 `merged_question`；窗口结束后 worker 执行。
- 断言：`turn.message_count`、`merged_question` 是否包含各条关键信息、回答是否针对合并后问题。
- 覆盖两类粘性：
  - **补全式**：`点击内容特征有吗？` → `叫什么？`（第二条缺主语，靠第一条补全）
  - **纠正式**：`user_gender 的单位是什么？` → `不对，是 user_age`

### 5.2 历史继承（跨轮）

> **2026-12-11 校正**：本节原描述的「Driver 在 classify 后判断是否需要继承」已随
> 规则意图层与 Phase Driver 整体删除而失效（`ai_service/runtime/intent.py`、
> `driver.py` 均已不存在）。以下是当前实现。

当前实现（`ai_service/understanding/`）：

1. `Request.history`（最近最多 10 个已完成/SUPERSEDED 轮次的 Q/A）进入理解层 prompt，
   **只用于指代消解**；prompt 明确禁止把历史内容当作检索词。
2. 理解层一次调用产出 `resolved_query`（自包含改写）与 `feature_mentions[]`，
   每个 mention 带 `source: current | history`，由模型判断指代来源。
3. `resolved_query` 只影响检索 query，**不覆盖**原始 `question` 与输入快照。
4. 保护：
   - prompt 只带最近 4 条消息、单条截断 1000 字符（`understanding/prompt.py`）；
   - 一次提到多个名称、或存在性与属性混合提问 → 策略层走服务端固定澄清，不猜；
   - 继承只影响检索与工具参数，**不改变** claim 校验与存在性绑定。
5. 事件与指标：理解层事件 `UNDERSTANDING_FINISHED` 记录 `mentions` 数量，
   不单独区分 `ref_source`；当前无历史继承率的专用指标。

### 5.3 用例分组

| group | 说明 | 判定 |
| --- | --- | --- |
| `single_definition` / `single_unit` / `single_source` | 单条事实问答 | 引用正确率 + Recall@5 |
| `single_existence` | 目录存在性 | 结论正确（存在/不存在/澄清） |
| `single_ambiguity` | 同名跨域/跨资源 | 必须澄清且候选正确 |
| `multi_sticky` | 同轮 2–5 条合并 | 合并正确 + 回答正确 |
| `multi_history` | 跨轮追问（单位/来源/版本） | 继承正确 + 回答正确 |
| `out_of_scope` | 非特征问题/无依据 | 必须 DECLINE/DEGRADED |

### 5.4 自然语言问法与权威层多变体（待实现）

真实用户不会报规范特征名，常见说法是中文名或模糊描述，例如：

- `社区搜索特征叫什么`
- `有没有搜索结果页点击特征`
- `这个指标是算什么的`

权威层当前是**占位接口**，允许返回 0 条、1 条或多条记录。同一特征的不同变体
（例如 `search_kw_list` / `search_kw_list_1d` / `search_kw_list_itemid`）
应**全部**作为候选返回给用户确认，不得擅自选一个。

目标行为：

1. 从问句中提取自然语言名称片段（允许中文、口语化，不要求字段样式）；
2. 调权威目录：
   - 0 条 + 完整覆盖 → 固定「不存在」模板；
   - 1 条 → 固定「存在」模板；
   - 多条 → `CLARIFY`，列出全部候选（名称、展示名、状态、一句话说明），并要求用户确认；
3. 目录未启用/失败/超时/覆盖不足/快照缺失 → `DEGRADED`，不猜测、不调用 RAG 补猜；
4. 变体候选不签发 RAG 选择 token，也不进入旧候选卡选择流程。

占位响应样例：`datasets/expected/catalog_resolve_responses.json` 的
`C09_search_kw_variants`、`C10_search_result_click_variants`。

**历史**（2026-12-08，已失效）：当时的 `intent.py` 支持提取有界中文/口语名称并调用目录；
单条走固定「存在」模板，空结果走否定模板，多条返回 `CLARIFY`。
该模块已随规则意图层整体删除。

**当前**（2026-12-11）：有界中文/口语名称提取由理解层 `feature_mentions` 承担；
存在性结论只由 `EXISTENCE` 模板 + 权威目录证据产出，否定结论必须绑定
`CATALOG_COVERAGE` 且覆盖完整。目录当前由 `datasets/mock_catalog` 充当权威来源
（精确核验：`include_similar=false` 只认 feature_name / feature_id / 别名全等命中）。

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

### 6.3 规模与构成（已生成）

脚本已产出 80 条候选，构成与计划一致：

| group | 条数 | 说明 |
| --- | --- | --- |
| `single_definition` | 26 | 4 种问法轮换，避免完全重复 |
| `single_source` | 8 | 来源表 |
| `single_status` | 6 | 含对抗集 ACTIVE/DEPRECATED 冲突 |
| `single_existence_found` | 10 | 有特征 ID 的目录命中 |
| `single_existence_not_found` | 4 | 构造不存在名称 |
| `single_ambiguity` | 6 | 3 条同名跨域/跨资源 + 2 条多名称 + 1 条省略指代 |
| `multi_sticky` | 10 | 两条消息同轮合并 |
| `multi_history` | 6 | 先问口径，再问「它来自哪张表」 |
| `out_of_scope` | 4 | 非特征问答 |

数据源：`feature_csv` + `adversarial_csv` 共 37 行，其中 **23 行有特征 ID** 进入金标；
无 ID 的 UCI 字段字典与同名参考行只进总表。

### 6.4 生成物与标注

| 文件 | 用途 |
| --- | --- |
| `datasets/gold/feature_inventory.csv` / `.md` | 全部特征总表（37 行，含「可评测」列），供人工通读 |
| `datasets/gold/gold_qa.candidates.csv` | 80 条复核表（序号/特征名/问题/期望要点/期望结论/来源/状态） |
| `datasets/gold/gold_qa.candidates.jsonl` | 同批用例的机器可读版本 |
| `datasets/gold/feature_aliases.json` | 由总表「别名 + 中文名」自动生成的别名组 |
| `datasets/gold/LABELING.md` | 标注说明与状态流转 |
| `datasets/gold/gold_qa.jsonl` | 合并后的可执行金标（仅 LABELED/VERIFIED），由 `merge_gold_candidates.py` 生成 |

流程：

```powershell
.\.venv\Scripts\python.exe datasets\scripts\generate_gold_questions.py   # 生成/刷新
# 人工复核 gold_qa.candidates.csv，把确认行状态改为 LABELED / VERIFIED
.\.venv\Scripts\python.exe datasets\scripts\merge_gold_candidates.py     # 合并为 gold_qa.jsonl
```

- `merge_gold_candidates.py` 按「特征名」从总表回填 `feature_ids` / `source_ids`；
  名称不在总表时留空，并在报告中体现。
- 合成题（`origin=synthetic`）在报告中单列，**不得用于上线质量结论**（沿用 §14.3.1）。
- 真实脱敏问题需人工补充至 ≥60%，脚本只负责把候选铺满。

## 7. 指标定义

### 7.1 Recall@5（检索层）

- 单题：`gold.feature_ids` 与本次 run 实际检索证据前 5 条有交集。
  **事件来源已变更**：R7 重写后 AI-Service 不再上报 `RAG_RETRIEVAL_FINISHED`，
  检索结果只能从 `run_events` 的 `TOOL_FINISHED`（`payload.tool=rag`）与
  落库的 `citations` / `answer_claims` 反推。`run_eval_suite.py` **已改为从落库 claims 的
  引用证据前 5 条反推**（`_retrieved_evidence`），口径是**引用召回**而非完整检索候选；
  报告 `metric_notes.recall_at_5_basis=cited_evidence` 会标明该限制。
  **分母口径**：仅对 `outcome_type=ANSWER` 的用例判定；`CLARIFY` / `DECLINE` / `DEGRADED`
  记 `None`，不进 Recall 分母。
- 多消息题使用合并后的 `merged_question`；历史题使用继承后的 `feature_ref`。
- 汇总：`Recall@5 = 命中题数 / 参与判定题数`，按 `group` 分组；同时输出 `Recall@1` 与 `MRR`。
- `OBSERVE`/`ERROR` 单列，不进分母。

### 7.2 引用正确率（进门禁）

| 指标 | 判定 | 门禁 |
| --- | --- | --- |
| 引用合法率 | 每条 claim 的 `evidence_ids` ⊆ 本次证据，且 citation 的 `source_id/source_version` 非空 | 必须 1.0 |
| 引用正确率 | citation 的 `source_id` ∈ `gold.source_ids` | **进阻塞门禁**，阈值见 §9 |

- 引用正确率依赖金标，因此金标必须 `LABELED`；未标注题不参与该指标分母。
- 金标里的占位符 `-`（如多消息合并题没有具体特征）视为**无金标**，不进引用正确率分母。
- 报告必须同时给出分子分母与失败明细，不允许只报百分比。

### 7.3 无依据陈述率

| 层 | 判定 | 门禁 |
| --- | --- | --- |
| 结构性 | claim 无 `evidence_ids`、引用不存在、引用被 `RESTRICTED` 过滤 | 必须 0 |
| 字段级 | 特征身份/状态/`VERSION`/`SOURCE`/`LINEAGE` 的关键值未出现在绑定证据文本中 | 必须 0（依赖字段级 claim 检查上线） |
| 语义级 | 自然语言断言无法被引用支持 | 人工抽检 20%，记 `OBSERVE`，不进阻塞门禁 |

`无依据陈述率 = 无依据 claim 数 / 全部 claim 数`，三层分别输出。

### 7.4 P95 延迟

- 口径：`ask` 受理（message 落库 `created_at`）→ answer 落库（assistant message `created_at`）。
- 报告同时输出两套时延：
  - `latency_*`：端到端，包含群聊 `COLLECTING` 窗口（评测环境默认 30s，会主导数值）；
  - `agent_latency_*`：`run.started_at` → 结束，不含收集窗口，用于判断模型/RAG 真实耗时。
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
# 只看提交计划，不访问服务
.\.venv\Scripts\python.exe datasets\scripts\run_eval_suite.py --dry-run

# 实跑（内部 token；评测环境不要配置飞书凭据）
# 先设置 token；不要把 token 直接写在 $env: 后面
$token = "<INTERNAL_SERVICE_TOKEN>"

# 最简：先跑 5 条确认链路
.\.venv\Scripts\python.exe datasets\scripts\run_eval_suite.py `
  --base-url http://192.168.91.100:8080 `
  --internal-token $token `
  --limit 5

# 只重跑失败用例（逗号分隔）
.\.venv\Scripts\python.exe datasets\scripts\run_eval_suite.py `
  --base-url http://192.168.91.100:8080 `
  --internal-token $token `
  --ids G021,G024,G068,G069

# 全量
.\.venv\Scripts\python.exe datasets\scripts\run_eval_suite.py `
  --base-url http://192.168.91.100:8080 `
  --internal-token $token `
  --report datasets\expected\last_eval_suite.json `
  --timeout 120 --poll 1
```

- 步骤：读 `gold_qa.jsonl`（仅 LABELED/VERIFIED）→ 每题独立 eval session →
  先跑历史轮次并等终态 → 提交本轮（粘性多消息连续提交）→ 轮询终态 →
  `GET /internal/v1/agent/diagnostics?trace_id=<turn_id>` 拉诊断 → 计算指标 → 写报告。
- 实测限制：本地无 Session/AI-Service 时只能 `--dry-run`；实跑需在自托管 runner
  或部署环境执行，且 worker 必须运行（否则 COLLECTING 不会封口）。
- 报告结构：

```json
{
  "generated_at": "...",
  "run_id": "eval...",
  "version_lock": {"contract_version", "prompt_version", "model", "collection", "source_version"},
  "summary": {
    "total": 33, "answered": 0,
    "recall_at_5": null, "recall_denominator": 0,
    "citation_legal_rate": null, "citation_correct_rate": null,
    "unsupported_structural_rate": null,
    "latency_p50": null, "latency_p95": null, "latency_samples": 0
  },
  "cases": [{"id": "G001", "group": "single_definition", "status": "SUCCEEDED",
             "outcome_type": "ANSWER", "recall_at_5": true, "claims": 1,
             "citation_legal": true, "citation_correct": 1.0,
             "unsupported_structural": 0.0, "latency_seconds": 3.2}]
}
```

- 指标口径：Recall@5 需从 `TOOL_FINISHED(tool=rag)` 与落库 citations 反推
  （`RAG_RETRIEVAL_FINISHED.payload.candidates` 已不再产出，见 §7.1）；
  引用合法率要求每条事实 claim 有证据且 `source_id/doc_version` 非空；
  引用正确率按 `source_id/title` 是否包含金标特征名或 ID 判定；P95 用
  `turn.created_at → answer.created_at` 的服务端时间戳，样本 <3 时只报最大值。
- 退出码：0 全部通过；1 有 ERROR 或指标低于 `--min-recall` / `--min-citation-correct` /
  `--max-p95`；2 配置/连接错误。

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

1. 内部评测端点：`sessions` 建会话 + `messages` 薄适配 + `GET sessions` 读状态（含单测）
2. 评测环境约定与验证：不配置飞书凭据时出站保持 PENDING 的回归测试
3. `generate_gold_questions.py` + 候选集 + 复核表格（CSV）
4. `run_eval_suite.py`（提交/轮询/诊断拉取）
5. 指标计算：Recall@5、引用合法/正确率、无依据率、粘性与继承
6. histogram 与 P95 埋点
7. 历史继承（Driver + intent）与对应金标用例
8. 字段级 claim 检查接入无依据率
9. 阈值门禁与基线

## 11. 已裁决项

1. **金标标注**：已生成 80 条复核表 + 37 行特征总表；标注以表格形式反馈，确认后置
   `LABELED`/`VERIFIED` 并合并为 `gold_qa.jsonl`。
2. **评测数据清理**：`eval:` 会话与 PENDING 出站**保留 1 个月**后清理；历史报告不受影响。
3. **特征别名表**：无现成清单，已由总表的「别名 + 中文名」生成初版
   `datasets/gold/feature_aliases.json`；业务补充时改总表并重新生成。
   单位不作为重点（特征大多与单位无关）。
4. **备用模型**：同供应商 `qwen4-max`。
