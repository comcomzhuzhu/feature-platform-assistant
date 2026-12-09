# 任务卡 B：LLM 理解 shadow 竖切实施（2026-12-09）

> 任务来源：[20261208-task-card-understanding-shadow.md](20261208-task-card-understanding-shadow.md)
> 性质：只做 shadow 对照；**结果只记录、不参与路由、不改变线上答案**。
> 未改 `ai_service/runtime/intent.py`、`ai_service/contracts/claims.py`、`ai_service/runtime/workflows.py`；
> 未新增 Agent 框架/第三方依赖；未新增 `AgentEventType`；未改 `CONTRACT_VERSION`（仍为 `2026-12-08`）。

## 1. 开卡检查与基线

- `git status --porcelain`：空（只记录，未作为停手判据）。
- `git rev-parse HEAD`：`9dd79b3dec67476c9983bb3af5ce9353e40f6c68`（只记录）。
- Ruff：`All checks passed!`
- pytest：开卡 **804 passed, 2 warnings in 49.91s**；交付前 **832 passed, 2 warnings in 48.36s**。
- 卡 A 硬前置：A0a/A0b 脚本、A2' 报告、A4a 判定、A2 数据集
  `datasets/intent/intent_cases_population.jsonl` 均存在。

## 2. B1 `ConversationUnderstanding` 契约

新增 `ai_service/runtime/understanding.py`：

- `task_intent`（`TaskIntent`）、`aspects`（`Aspect`）、
  `feature_mentions[]`（`text` / `resolved_name` / `source=current|history`）、
  `resolved_query`（≤500，仅检索用途）、`sop_scenario`（枚举/null）、
  `multi_intent`、`out_of_scope`、`needs_clarification`、
  `clarification_reason`（枚举/null）、`confidence`（0–1）、`provenance=rule|llm`。
- 全部字段有界，`extra="forbid"`；未登记枚举/越界 confidence/超长字符串/错误类型均被拒绝。
- 禁止内容校验覆盖 `resolved_query` 与 `feature_mentions` 的自由文本：
  tool（`search_knowledge/query_feature`）、workflow 名、URL、SQL、
  permission/权限码、肯定/否定存在性结论；命中即 `FORBIDDEN_CONTENT`。
- `resolved_query` 不写回 `AgentRequest.question`，测试断言原请求与输入快照未变。

测试：`tests/test_understanding_contract.py` 16 条。

## 3. B2 shadow 调用（默认关闭）

新增配置（三个 env 模板与 `docs/AI_SERVICE.md` 已同步）：

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `AGENT_UNDERSTAND_SHADOW_ENABLED` | false | 关闭时不发起任何额外模型调用 |
| `AGENT_UNDERSTAND_TIMEOUT_SECONDS` | 3 | 独立超时，不占 `agent_run_budget_seconds` |
| `AGENT_UNDERSTAND_MAX_TOKENS` | 512 | 单次输出上限 |

实现：

- `UnderstandingShadow` 在规则分类后同步调用一次 Chat Completions；
  不增加 `state.budget.model_calls`，不重试。
- 失败原因固定为 `TIMEOUT` / `HTTP_ERROR` / `INVALID_JSON` / `SCHEMA_INVALID` /
  `FORBIDDEN_CONTENT`；失败保留规则结果，抛出均被吞掉，不降级主链路。
- 耗时与 usage 记录到 `understanding_shadow_seconds` /
  `understanding_shadow_tokens`；调用结果记录到 `understanding_shadow_calls`。
  只使用已登记维度 `model` / `result` / `direction`，未扩 `ALLOWED_LABELS`。
- Driver 仅在 `understanding_shadow` 注入时调用；`build_driver` 在开关关闭时传 `None`。
  既有路由分支、Phase、预算、事件语义未改。

测试（`tests/test_understanding_shadow.py`）：

- 开关关闭时 `build_driver` 的 shadow 为 `None`；
- 开关开启时主链路 outcome/answer/claims/evidence/rendered 与关闭时一致；
- 成功、超时、HTTP 500、非法 JSON、schema 非法、禁止内容各有 fallback 用例；
- shadow 调用/记录各 1 次，主链路不变。

## 4. B3 只写日志/指标，不进答案与结算

- shadow 结果不进入 `AgentOutcome`、`AnswerDraft`、claims、citations、renderer；
- 不写 Session 可见 diagnostics，不新增事件类型，不改 `CONTRACT_VERSION`；
- Session `finish_attempt` 对照测试：两次等价 outcome 结算后
  `run.outcome_type`、`message.content`、`run.diagnostics`、claims/citations 数量一致
  （`test_finish_attempt_persists_same_shape_with_equivalent_outcomes`）。

## 5. B4 规则 vs LLM 对照报告

新增 `datasets/scripts/eval_understanding_shadow.py` 与
`datasets/expected/last_understanding_shadow.json`。

数据口径（必须随数字引用）：
**「该窗口 70 条普查 + LLM 预标注经甲方复核；不是线上误判率或长期趋势」**。
窗口内 25/70 为 6 个问题重复，含 12 条问候与 4 条噪声。

实测（`deepseek-chat`，70 条全部比对）：

| 指标 | 结果 |
| --- | ---: |
| 规则 vs LLM 全字段一致率 | **0.2857** |
| task_intent 一致率 | 0.6286 |
| aspects 一致率 | 0.5143 |
| feature_ref 一致率 | 0.6571 |
| needs_clarification 一致率 | 0.8429 |
| out_of_scope 一致率 | 0.9429 |
| fallback / schema 失败 | 0.0 / 0.0 |
| P50 / P95 | 725 ms / 1191 ms |
| tokens（prompt / completion） | 17005 / 6971 |
| **存在性高危差异** | **2** |

### 5.1 下一卡门禁未通过

B4 要求「存在性高危差异必须为 0 才允许进入下一卡」。当前为 **2**：

- `POP-0004`：`用户近1天点击次数是哪个特征？`
  - 规则：`existence`
  - LLM：`definition + lookup`
- `POP-0055`：`实付金额是哪个特征？`
  - 规则：`existence`
  - LLM：`definition + lookup`

两条都是「X 是哪个特征」的识别问法：规则标成存在性，LLM 标成定义/查找。
这可能说明规则把“哪个特征”误判为存在性，也可能说明 shadow 门禁口径需要细化；
本卡**不改规则分类器**（黑名单），也不改门禁定义。结论：
**shadow 实现可交付，但“进入下一卡/灰度/真正路由”被这 2 条高危差异阻塞。**

其余主要差异：规则对“用户性别是什么/怎么计算”等金标问法仍落入低置信
`knowledge_qa`，LLM 给出 `feature_consultation`；aspects 差异最大（0.5143）。

## 6. 改动文件

新增：

- `ai_service/runtime/understanding.py`
- `datasets/scripts/eval_understanding_shadow.py`
- `datasets/expected/last_understanding_shadow.json`
- `tests/test_understanding_contract.py`
- `tests/test_understanding_shadow.py`
- `tests/test_understanding_shadow_eval.py`
- `discuss/20261208-task-card-b-understanding-shadow-implementation.md`

修改：

- `ai_service/runtime/driver.py`（仅新增 shadow 注入与旁路调用）
- `ai_service/settings.py`（3 个配置键）
- `ai_service/app.py`（开关开启时构建 shadow）
- `.env.example`、`.env.production.example`、`deploy/.env.full.example`
- `docs/AI_SERVICE.md`
- `docs/CODE_GUIDE.md`（新增登记行）

未改：`intent.py`、`claims.py`、`workflows.py`、`feature_assistant/**`、`migrations/**`、
`docker*`、`deploy/**`（除 `.env.full.example`）、`requirements*.txt`、`pyproject.toml`。

## 7. 哈希与测试

不可改文件 SHA256 前 12 位（复核）：

```text
f83baf953106 ai_service/runtime/intent.py
c1095b78fe93 ai_service/contracts/claims.py
2f01d49aad60 ai_service/runtime/workflows.py
```

本卡可变/新增文件（实测）：

```text
17430b3fcc12 ai_service/runtime/driver.py
164ea764f122 ai_service/settings.py
da5db9c437a5 ai_service/app.py
f0a7e12a2d5d ai_service/runtime/understanding.py
6b62844eb989 datasets/scripts/eval_understanding_shadow.py
afb88f200f95 datasets/expected/last_understanding_shadow.json
c82e06262202 .env.example
dd6ea13e7a82 .env.production.example
77628867e472 deploy/.env.full.example
84c086bcf8fe docs/AI_SERVICE.md
```

测试：新增 28 条（B1 16、B2/B3 10、B4 2）；全量 **832 passed**；Ruff 通过。

## 8. 未验证项

1. shadow 默认关闭；**未在生产启用**，没有线上 shadow 日志/指标样本。
2. B4 只覆盖 A2 的 70 条普查样本（含重复/问候/噪声），不是线上总体，不得写成
   “线上误判率”或“长期趋势”。
3. 未连接真实 RAG/权威目录/PostgreSQL/飞书；B4 只验证模型网关与规则对照。
4. 单元测试的模型调用使用 fake transport；只有 B4 使用真实 `deepseek-chat`。
5. 真实网关的限流/超时/断连未做压力测试；P95 只代表本次 70 条样本。
6. 存在性高危差异 2 条未解决，**下一卡/灰度/路由不得开工**。

## 9. 下一卡交接

1. **新基线**：`832 passed / 48.36s`；Ruff 全绿；三个不可改文件哈希匹配；B4 报告哈希
   `afb88f200f95`。
2. **接口/契约变化**：
   - 新增 `ConversationUnderstanding`、`FeatureMention` 与 3 个枚举；
   - 新增 3 个配置键（默认关闭/3s/512），三个 env 模板与 AI_SERVICE 已同步；
   - 新增指标 `understanding_shadow_calls/seconds/tokens`，仅使用既有维度；
   - 未新增 `AgentEventType`，未改 `CONTRACT_VERSION`，`driver.py` 既有路由分支未改。
3. **冲突/待裁定**：
   - **存在性高危差异 2 条（POP-0004/POP-0055），下一卡门禁未通过**；
   - 需要决定：修规则把「X 是哪个特征」从 existence 改为 lookup/definition，
     还是细化 shadow 门禁口径；两者都需另开卡（本卡黑名单禁止改 `intent.py`）；
   - 规则 vs LLM 全字段一致率 0.2857、aspects 0.5143，说明理解层差异显著，
     但只能作为 shadow 证据，不能替代 A2 总体误判率或线上效果；
   - B4 P95 1191ms、17005+6971 tokens 是 3s 独立超时下的成本参考，
     不代表开启后主链路 p95；正式启用前需单独预算评估。
