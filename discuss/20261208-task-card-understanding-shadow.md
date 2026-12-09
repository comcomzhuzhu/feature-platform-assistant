# 任务卡 B：LLM 理解 shadow 竖切（2026-12-08）

> 用途：交给另一个开发会话直接执行。**本卡只做 shadow 对照**：新增一次有界的 LLM 结构化理解调用，
> 结果**只记录、不参与路由、不改变任何线上答案**。不上单 Agent、不换框架、不动 claims/存在性门禁。
> **本文件是刀卡（可执行）。同目录下 `20261208-task-card-a-*.md` 是卡 A 的规格与执行记录，不是本卡。**
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §8 条件 1（该条明文规定
> 「此时应先升级 intent 到 embedding/LLM + shadow 模式，而不是上 ReAct」）、
> [20261208-single-agent-runtime-selection.md](20261208-single-agent-runtime-selection.md) §6 阶段 1、
> [20261208-intent-routing-review.md](20261208-intent-routing-review.md) §5/§6。
> **硬前置**：本卡依赖任务卡 A（[20261208-task-card-evidence-and-s8-verdict.md](20261208-task-card-evidence-and-s8-verdict.md)）
> 的交付物——A0a（生产总体计数聚合）、A0b（生产抽样脚本 + 标注指南）、A2'（无样本替代指标）、A4a（§8 条件 2–5 与条件 1「修补成本」的判定）、阈值裁定；
> A2（总体样本误判率）与 A3（各层失败率）若未取得，必须有甲方按本卡 §6 裁定项 4 的明确授权才可开工。
> 任一硬前置缺失即停手回报。
> **现状（2026-12-09）**：A0a/A0b 的生产产物已生成（`qoder/last_outcome_distribution.json`、`qoder/population_sample.jsonl`，
> 70 条为该窗口普查），A2 数据集 `datasets/intent/intent_cases_population.jsonl` 已交付并经甲方复核；
> A3 因 `error_code` 68.8% 为 UNKNOWN 仍无法给层失败率。
> **本卡可以开工**；但引用 A2 数字时必须带口径：「该窗口 70 条普查 + LLM 预标注经甲方复核」，
> 不得表述为线上误判率或长期趋势（窗口内 25/70 为 6 个问题重复，含 12 条问候与 4 条噪声）。

## 0. 给新会话的启动提示词（可直接复制）

```text
请在仓库 d:\pyproject\dewu-feature-platform-assistant 中执行
discuss/20261208-task-card-understanding-shadow.md（任务卡 B）。

先读 AGENTS.md、docs/CODE_GUIDE.md、docs/AI_SERVICE.md，以及卡内「规格切片」点名的章节。
先确认任务卡 A 已收口：A0 已交付 datasets/scripts/sample_production_turns.py 与 datasets/intent/annotation_guide.md；
discuss 中有 A4a 的 §8 五条判定表；阈值已由甲方裁定。
若 A2 未取得总体样本（datasets/expected/last_intent_report_population.json 不存在），
必须先拿到甲方按本卡 §6 裁定项 4 的明确授权，否则停手回报。

本卡只做 shadow：新增 LLM 结构化理解调用，结果只记录，不参与路由、不改变线上答案。
不得修改 ai_service/runtime/intent.py、ai_service/contracts/claims.py、ai_service/runtime/workflows.py。
不得引入 Pydantic AI / LangChain / 任何 Agent 框架，不得新增第三方依赖。

完成后运行：
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q
按 AGENTS.md DoD 新增 discuss 变更记录并在 docs/CODE_GUIDE.md 登记一行。
本卡自行提交一次（git commit -F），提交前确认 git status 只含白名单文件。
最终回复给出：改动文件清单、实际命令输出末行、测试名与用例数、未验证项、给下一卡的交接三项。
```

## 1. 开工前三步与停手条件

开卡三步（必须真实执行并把输出写进回报）：

1. `git status --porcelain` —— **只记录，不要求为空**。其他会话的未提交改动**不是**停手理由；
   硬要求只有一条：本会话**不得修改白名单以外的文件**，提交前复核本会话新增/修改的文件是否都在白名单内。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**（HEAD 会因本卡自身提交与并行会话提交而变化，钉死哈希必然误停）。
   判断卡 A 交付情况只看卡 A §9「已交付 / 仍阻塞」。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）、
   `pytest -q`（期望**无 failed**，且用例数**不低于卡 A §9 记录的最新基线**，当前 804）。

停手条件：

- 卡 A 硬前置缺失：A0a（总体聚合脚本）、A0b（抽样脚本 + 标注指南）、A2'（鲁棒性报告）、A4a（§8 判定）、
  A2 数据集 `datasets/intent/intent_cases_population.jsonl` 任一缺失；
- 基线门禁不绿：ruff 报错，或 pytest 出现 failed / 用例数低于卡 A §9 基线；
- 本会话不得不修改**白名单以外**的文件（尤其 `intent.py`、`claims.py`、`workflows.py`、`feature_assistant/**`）才能完成；
- 需要新增 AgentEventType 或改 `CONTRACT_VERSION` 才能记录 shadow 结果（先请甲方裁，见 §6）；
- 需要新增指标维度但未同步 `docs/DESIGN.md` §13.3；
- 真实模型网关不可用且无法用 fake 验证（shadow 只能验证协议与隔离性，**不得声称验证了真实模型效果**）。

**明确不构成停手理由**：工作树非空、HEAD 与卡内任何记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

已实测事实，直接引用：

- 规则分类调用点：`ai_service/runtime/driver.py` 中 `intent = self._classifier.classify(request.question)`
  （只传本轮 question，**不传 history**）；事件发送入口 `AgentDriver._emit(...)`。
- 事件类型枚举：`ai_service/contracts/agent.py` 的 `AgentEventType`（PHASE_CHANGED / TOOL_STARTED / TOOL_FINISHED /
  CLAIM_VERIFIED / VALIDATION_FINISHED / MODEL_CALL_FINISHED / RAG_RETRIEVAL_FINISHED / EXECUTION_FINISHED / EXECUTION_FAILED）；
  `CONTRACT_VERSION` 当前为 `2026-12-08`，双端必须同镜像发布。
- 事件落库校验：`feature_assistant/services/run_event_service.py` 的 `validate_event_payload`（固定事件类型有必需 payload 字段）；
  `ai_service/telemetry.py` 的 `bound_event_payload` 与 `MAX_EVENT_PAYLOAD_BYTES`（超限裁剪并置 `payload_truncated=true`）。
- 指标维度白名单：`ai_service/metrics.py` 的 `ALLOWED_LABELS = {"model","prompt_version","result","direction"}`；
  未登记维度键**直接抛 ValueError**；文件内注释要求新增维度同时更新 `docs/DESIGN.md` §13.3。
- 配置：`ai_service/settings.py` 的 `AIServiceSettings`（`BaseSettings`，`env_file=".env"`，`extra="ignore"`）；
  现有预算字段 `agent_run_budget_seconds=20.0`、`agent_max_model_calls=2`、`agent_max_tool_calls=4`、`agent_max_repairs=1`。
- 模型客户端：`ai_service/runtime/model_builder.py`（`OpenAICompatibleStructuredDraftBuilder`，当前只发 `messages/temperature` 与可选
  `response_format={"type":"json_object"}`，**无 tools/tool_choice**）；共享 client 由 `ai_service/http_clients.py` 注入。
- 不可改文件 sha256（前 12 位）：`intent.py` `f83baf953106`、`claims.py` `c1095b78fe93`、`workflows.py` `2f01d49aad60`。

## 3. 任务

### B1 新增 `ConversationUnderstanding` 契约

- 位置建议：`ai_service/contracts/`（与 `agent.py` 同源真源）或 `ai_service/runtime/understanding.py`；不得放 Session 侧。
- 字段（全部服务端枚举/有界，禁止自由文本外溢）：
  `task_intent`（复用现有 `TaskIntent` 枚举）、`aspects`（复用 `Aspect`）、`feature_mentions[]`（`text` / `resolved_name` / `source ∈ {current, history}`）、
  `resolved_query`（仅用于检索，**不得覆盖原始 question 与输入快照**）、`sop_scenario`（枚举或 null）、
  `multi_intent`(bool)、`out_of_scope`(bool)、`needs_clarification`(bool)、`clarification_reason`（枚举或 null）、
  `confidence`(float, 有界)、`provenance`（`rule` / `llm`）。
- 禁止项校验（必须实现且必须有测试）：输出中**不得**出现 tool name、workflow name、URL、SQL、permission/权限码、
  任何「存在/不存在」事实结论；命中即判校验失败。
- 验收断言：
  1. schema 拒绝未登记枚举值、越界 confidence、超长字符串、非预期类型（各至少一条测试）；
  2. 禁止项四类（tool/URL/SQL/存在性结论）各有拒绝测试；
  3. `resolved_query` 不得替换 `AgentRequest.question`（测试断言请求中的 question 与输入快照未变）。

### B2 shadow 理解调用（默认关闭）

- 新增配置键（默认 **false**）：建议 `AGENT_UNDERSTAND_SHADOW_ENABLED`；另需独立超时与 token 上限
  （建议 `AGENT_UNDERSTAND_TIMEOUT_SECONDS`、`AGENT_UNDERSTAND_MAX_TOKENS`），**不得复用或挤占** `agent_run_budget_seconds` 与
  `agent_max_model_calls` 的既有语义。
- 配置必须同步：`.env.example`、`.env.production.example`、`deploy/.env.full.example` 与 `docs/AI_SERVICE.md`。
- 失败处理：超时 / 非 200 / JSON 非法 / schema 校验失败 / 禁止项命中 → 记 `fallback`，**保留规则结果**，不得抛异常、不得降级主链路、不得重试超过 1 次。
- 验收断言：
  1. 开关关闭时，行为与 HEAD 等价：同一 fixture 下 `classify` 结果、Driver 路由、outcome、answer、citations、claims **完全一致**，
     且**不发起任何额外模型调用**（用 fake 计数器断言 == 0）；
  2. 开关开启时，主链路 outcome/answer/citations/claims 与关闭时**完全一致**（shadow 只旁路记录）；
  3. 上述五种失败各有测试，且主链路结果不受影响；
  4. shadow 调用耗时与 token 必须被记录（供后续预算评估）。

### B3 shadow 结果只写诊断，不进答案

- 默认承载方式（推荐，见 §6 裁定）：AI-Service 内部结构化日志 + 指标，**不新增 AgentEventType、不改 `CONTRACT_VERSION`**。
- 硬约束：shadow 结果**不得**进入 `AnswerDraft`、`claims`、renderer、citations、diagnostics 中会被 Session 落库或被 Web/飞书展示的字段。
- 指标：只允许使用已登记维度；如需新维度（例如 `provenance`），必须先扩 `ai_service/metrics.py` 的 `ALLOWED_LABELS`
  并同步 `docs/DESIGN.md` §13.3，且**保留「未登记维度抛 ValueError」的既有行为**（新增测试锁定）。
- 验收断言：Session 侧 `finish_attempt` 落库内容在开/关 shadow 两种情况下逐字段一致（新增测试）。

### B4 规则 vs LLM 对照报告

- 消费点：新增只读脚本（建议 `datasets/scripts/eval_understanding_shadow.py`），输入为卡 A 的真实样本集。
- 验收断言：
  1. 输出 task/aspect/ref/clarify/out_of_scope 五类「规则 vs LLM」差异与一致率；
  2. 输出 schema 失败率、fallback 率、P50/P95 延迟、token 用量；
  3. 单独输出「存在性高危差异」：LLM 把存在性问法判成非存在性、或反之的条数，必须为 0 才允许进入下一卡；
  4. 报告不得包含密钥、完整问题正文以外的用户标识（按 AGENTS.md §8）。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `AgentDriver` 分类后旁路（不改 `classify` 返回值用途）、`ai_service/metrics.py`、新增对照脚本、Session `finish_attempt`（断言不受影响） |
| 失败码 | shadow 内部 fallback 原因枚举（`TIMEOUT` / `HTTP_ERROR` / `INVALID_JSON` / `SCHEMA_INVALID` / `FORBIDDEN_CONTENT`）；不得复用或污染既有 `error_code` 体系 |
| 验收断言 | 见 B1–B4 编号断言；全部可判定，禁止「正常/合理」措辞 |
| 预期哈希 | **不变**：`ai_service/runtime/intent.py` `f83baf953106`、`ai_service/contracts/claims.py` `c1095b78fe93`、`ai_service/runtime/workflows.py` `2f01d49aad60`（sha256 前 12 位，交付前 `sha256sum` 复核）。**允许变**：`driver.py`、`model_builder.py`、`settings.py`、`ai_service/metrics.py`、新增文件——变更后实测哈希写入回报，不预设 |
| 不做清单 | 不上 Pydantic AI / LangChain / 任何 Agent 框架；不新增第三方依赖；不改规则分类器与静态 workflow 映射；不改 claims/存在性门禁/renderer；不改 Session 侧任何文件；不新增 AgentEventType、不改 `CONTRACT_VERSION`；不建迁移；不打 `dist/`；不做灰度放量；不删旧规则分支；不宣称 shadow 结论等于线上效果 |
| 规格切片 | `docs/agent-runtime-selection.md` §8 条件 1；`discuss/20261208-single-agent-runtime-selection.md` §6 阶段 1；`discuss/20261208-intent-routing-review.md` §5.1（`ConversationUnderstanding` 草案）与 §7（验收指标）；`ai_service/runtime/driver.py` 的 `classify(...)` 调用点与 `_emit`；`ai_service/contracts/agent.py` 的 `TaskIntent`/`Aspect`/`AgentEventType`/`CONTRACT_VERSION`；`ai_service/metrics.py` 的 `ALLOWED_LABELS`；`feature_assistant/services/run_event_service.py` 的 `validate_event_payload`；`ai_service/telemetry.py` 的 `bound_event_payload` |
| 回滚 HEAD | = 任务卡 A 收口提交（由卡 A 回报提供）；本卡不引入迁移与部署副作用，回滚为 `git reset --hard` 到该 HEAD + 关闭 `AGENT_UNDERSTAND_SHADOW_ENABLED`（默认即关闭） |

## 5. 白名单 / 黑名单 / 预算

白名单：

- `ai_service/runtime/understanding.py`（新增）或 `ai_service/contracts/` 下新增契约文件
- `ai_service/runtime/driver.py`（**仅**允许新增旁路 shadow 调用与记录，不得改路由分支与既有 phase 语义）
- `ai_service/runtime/model_builder.py`（仅允许新增理解调用所需的请求构造/复用，不得改 AnswerDraft 链路语义）
- `ai_service/settings.py`（新增配置键）
- `ai_service/metrics.py`（仅允许扩 `ALLOWED_LABELS` 与新增指标名，保留既有校验行为）
- `ai_service/app.py`（如需注入 client/开关）
- `datasets/scripts/eval_understanding_shadow.py`、`datasets/expected/last_understanding_shadow.json`（新增）
- `.env.example`、`.env.production.example`、`deploy/.env.full.example`、`docs/AI_SERVICE.md`、`docs/DESIGN.md` §13.3（仅在新增指标维度时）
- `tests/` 新增测试文件
- `discuss/20261208-<本卡主题>.md`（新增变更记录）、`docs/CODE_GUIDE.md`（新增登记行）

黑名单：`ai_service/runtime/intent.py`、`ai_service/contracts/claims.py`、`ai_service/runtime/workflows.py`、
`ai_service/contracts/agent.py` 的既有字段与 `CONTRACT_VERSION`、`feature_assistant/**`、`migrations/**`、
`docker*`、`deploy/**`（除 `.env.full.example`）、`dist/**`、`requirements*.txt`、`pyproject.toml`。

预算：约 400 行（契约 + 调用 + 配置 + 指标 + 测试）。超预算照实报，不砍断言、不把功能挪到卡外。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **shadow 调用同步还是异步**（推荐 A）：
   - A（推荐）同步调用 + 独立极短超时（建议 3s）+ 超时即丢弃；理由：对照数据完整、实现简单、开关可完全关闭；
     代价是开启期间增加延迟，因此必须独立超时且不得计入 `agent_run_budget_seconds`。
   - B 异步旁路（不占预算）；代价：事件/日志时序与结算错位，对照数据可能不完整。
2. **shadow 结果承载方式**（推荐 A）：
   - A（推荐）只写 AI-Service 内部结构化日志 + 指标；理由：不动事件契约、不 bump `CONTRACT_VERSION`、无双端同镜像发布风险。
   - B 复用 `MODEL_CALL_FINISHED` 扩 payload；需先确认 `validate_event_payload` 必需字段与 `MAX_EVENT_PAYLOAD_BYTES` 是否放得下。
   - C 新增 AgentEventType；需 bump `CONTRACT_VERSION` 且 Session/AI-Service 同镜像发布，本卡不建议。
3. **shadow 是否允许影响澄清**（推荐 A）：
   - A（推荐）完全不允许，本卡只记录；理由：一旦影响澄清就不再是 shadow，无法归因。
   - B 允许在「规则低置信」时用 LLM 结果触发澄清；属于路由变更，应另开卡。
4. **A2 未取得总体样本时是否允许开工**（**已失效**：A2 数据集已于 2026-12-09 交付并经甲方复核，本卡可开工）：
   - 仍需遵守：引用 A2 数字必须带口径「该窗口 70 条普查 + LLM 预标注经甲方复核」，不得写成线上误判率或长期趋势；
   - 若后续把窗口扩到 30 天并重跑 A2，本卡的效果结论需要同步更新。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行（用例数 + 耗时）、`ruff` 结果、三个不可改文件 sha256 复核结果、新增报告 sha256。
2. **接口/契约变化**：`ConversationUnderstanding` 字段与枚举、新增配置键（含默认值与三个 env 模板同步情况）、
   新增指标名与维度（含 DESIGN §13.3 同步情况）、是否改动了 `driver.py` 的既有分支（应为否）。
3. **下一卡已存在的冲突或待裁定项**：规则 vs LLM 五类差异结论、存在性高危差异是否为 0、shadow P95 延迟与 token 成本、
   是否满足进入「灰度/真正路由」的条件、以及仍未验证的项（真实网关、真实 RAG/目录、PostgreSQL、飞书）。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md 通用约定。不通读仓库、不读其他卡（卡 A 的交付物只读结论文件）。
2. 开卡三步必须真实执行：`git status --porcelain`（记录）、`git rev-parse HEAD`（记录）、跑基线门禁（ruff + pytest）；输出进回报。
   **不得**因工作树非空或 HEAD 与卡内记录不符而停手。
3. 基线双保险：pytest 末行格式 + 用例数不低于卡 A §9 基线；ruff 全绿。任一不符即停手。
4. 交付门禁（本项目六段）：`ruff check feature_assistant ai_service tests datasets` → `pytest -q` → 新增测试全绿 →
   新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：三个不可改文件用本卡给定值复核；可变文件与新产物实测后写入回报，**不许猜、不许为「变」而改数据或改断言**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `git add -A`，其他会话的未提交改动不得被本卡带进提交）；
   提交前用 `git status --porcelain` 确认本会话新增/修改的文件都在白名单内；提交信息写清「做了什么 / 为什么 / 未验证项」。
8. 硬规则：不改规则分类器/静态 workflow/claims/存在性门禁；不动迁移；不新增依赖；不写 `dist/`；不提交 `qoder/`；
   不把 fake 验证写成真实模型验证；不宣称 shadow 结论等于线上效果。
9. 行号漂移：按符号名/节标题定位，行号只当入口；发现漂移写进回报，不逐条回写。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
