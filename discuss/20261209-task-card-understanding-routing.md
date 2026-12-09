# 任务卡 E：理解层接线（LLM 结构化理解 + 规则快路径/fallback，默认关闭）（2026-12-09）

> 用途：交给另一个开发会话直接执行。**本卡把理解层从规则切换为 LLM 结构化理解**，由新开关控制，
> **默认关闭**；规则分类器保留为快路径与 fallback。**硬前置：任务卡 D 已收口**（`PolicyEngine` 可用）。
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §12.1、§12.4、§12.5；
> 卡 D 交接见 [20261209-task-card-policy-layer-and-handoff.md](20261209-task-card-policy-layer-and-handoff.md) 与其执行记录。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是卡 A–D/F 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261209-task-card-understanding-routing.md（任务卡 E）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，用例数不低于当前基线

只读本卡 + 白名单文件 + 卡内点名的规格切片 + AGENTS.md；不通读仓库、不读其他卡。

硬前置：任务卡 D 已收口（ai_service/runtime/policy.py 的 PolicyEngine.decide 可用）。
若不存在则停手回报，不得自行实现策略层。

本卡只做「理解层接线 + 开关 + handoff 运行时信号接线」，不做灰度放量、不改预算（那是卡 F）。
不得修改 ai_service/runtime/policy.py 的语义（只调用）、ai_service/contracts/claims.py、
ai_service/runtime/workflows.py、ai_service/runtime/intent.py。
提交时只 git add 白名单文件，禁止 git add . / -A。
```

## 1. 开卡三步与停手条件

开卡三步（必须真实执行并把输出写进回报）：

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于当前基线）。

停手条件：

- 任务卡 D 未收口（`ai_service/runtime/policy.py` 不存在或 `PolicyEngine.decide` 不可用）；
- 基线门禁不绿，或需要修改白名单以外的文件；
- 开关关闭时无法做到与当前行为**逐字节一致**；
- 接线后存在性高危差异 >0，或金标指标劣于规则基线；
- 需要改 `policy.py` 语义、`claims.py`、`workflows.py`、`intent.py`、`feature_assistant/**` 或 `CONTRACT_VERSION` 才能完成。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

**策略层（卡 D 已交付，只调用不改）**

- `ai_service/runtime/policy.py`：`PolicyEngine.decide(*, understanding=None, intent=None, question="",
  catalog_available=True, retrieval_available=True, clarification_failures=0) -> PolicyDecision`。
  **必须且只能**提供 `understanding` 或 `intent` 之一，同时提供或都不提供会抛 `ValueError`；
  `question` 只用于 usage 接入语义与显式转人工判定，**不参与 workflow 选择**。
- `PolicyDecision` 含 `workflow_id` / `aspects`（已过滤）/ `needs_clarification` /
  `clarification_question`（**服务端固定问题**）/ `risk_tier` / `handoff` / `handoff_reason` /
  `deny_reason` / `filtered_aspects`；枚举为 `RiskTier` / `DenyReason` / `FilterReason`。
- handoff 三条触发（`_handoff_reason`）：① 问题含显式转人工提示；② `risk=HIGH` 且
  `catalog_available=False` 且 `retrieval_available=False`；③ `clarification_failures >= 2`。
- **当前 driver 只让 ① 生效**：`driver.py` 已调用 `self._policy.decide(...)`（传 `intent`），
  但 `catalog_available` / `retrieval_available` / `clarification_failures` 仍是默认值，
  ②③ 需要在目录/RAG 失败点与澄清计数处传入运行时信号（见 T4）。
- aspects 过滤后**仍有多标 9 条**：existence 问法上的 `definition` 5、`quality` 2、被 deny 的 `lookup` 2；
  `usage` 噪声已解决。

**理解层与配置**

- 路由现状：`driver.py` 的 `intent = self._classifier.classify(request.question)`；
  shadow 在 `_run_understanding_shadow` 旁路执行，**不参与路由**。
- `ai_service/runtime/understanding.py`：`ConversationUnderstanding` 契约 + `UnderstandingShadow.understand()`，
  已具备超时、schema 校验、禁止项拒绝（工具名/URL/SQL/存在性结论）与 fallback 记录。
- 配置：`settings.py` 的 `agent_understand_shadow_enabled`（默认 false）、
  `agent_understand_timeout_seconds=3.0`、`agent_understand_max_tokens=512`。

**实测与限制（必须随数字一起引用）**

- 70 条金标（该窗口普查 + LLM 预标注经甲方复核，**不是线上误判率**）：LLM 理解 task 0.829 /
  aspects 召回 1.000 / forbidden 违规 0 / feature_ref 21/21 / 澄清 0.929 / 域外 0.929 / 存在性漏判 0/5；
  shadow P50 682ms / P95 1029ms。
- shadow 报告**只保留首个 `feature_ref`**，多 mention 无法重建 → 报告里的澄清计数**仅作参考**。
- 卡 C 预算风险未处理：P95 叠加 24.029s、全超时 26s，均 > 20s 预算 → **灰度前必须由卡 F 处理**；
  本卡不改预算，但接线会叠加理解层耗时。
- 不可改文件 sha256（前 12 位）：`contracts/claims.py` `c1095b78fe93`、`runtime/workflows.py` `2f01d49aad60`。

## 3. 任务

### T1 路由接线（默认关闭）

- 新增开关 `AGENT_UNDERSTAND_ROUTING_ENABLED`（**默认 false**），同步 `ai_service/settings.py`、
  `.env.example`、`.env.production.example`、`deploy/.env.full.example`、`docs/AI_SERVICE.md`。
- `driver` 路由顺序（写死）：
  1. **规则快路径**：问候、显式命令、候选选择回调、高精度存在性句式 → `PolicyEngine.decide(intent=...)`；
  2. 否则调用 LLM 结构化理解（复用 `UnderstandingShadow` 的调用与校验）→ `PolicyEngine.decide(understanding=...)`；
  3. LLM 超时 / 非 200 / JSON 非法 / schema 失败 / 禁止项命中 → **fallback 到规则分类器** →
     `PolicyEngine.decide(intent=...)`。
- 澄清问题**必须**使用策略层返回的服务端固定问题，**不得**改写成模型文本；
  `workflow_id` / `deny_reason` 按现有枚举使用，不得自造。
- 必须记录 `provenance ∈ {rule_fastpath, llm, rule_fallback}`、耗时、token、fallback 原因（进事件/指标，不进答案）。

### T2 不回归与安全断言

- 验收断言：
  1. **开关关闭时行为与当前逐字节一致**：同一 fixture 下 workflow、outcome、answer、citations、claims 完全相同，
     且不发起任何额外模型调用（fake 计数器 == 0）；
  2. 开关开启时：存在性高危差异 **0**；金标上 task / aspects / needs_clarification / out_of_scope **不劣于规则基线**；
  3. LLM 失败时必须 fallback 到规则，且**不得**降级主链路、不得抛未捕获异常；
  4. 策略层拒绝（`deny_reason`）与 handoff 分支仍按卡 D 语义工作；
  5. **不得**把策略层过滤后的 aspects 透传到检索过滤（保持现状），除非按 §6 裁定项 4 决定；
  6. 新增回归测试覆盖：快路径命中、LLM 正常、LLM 超时 fallback、禁止项 fallback、开关关闭等价性。

### T3 端到端隔离验证

- 在真实飞书 / Web 入口开启开关，验证 answer / citations / claims 与关闭时逐字段一致；
  同时验证 HANDOFF 投递、outbox 恢复与人工接手链路。
- **无部署环境时只记录未验证项与所需环境，不得编造结果**（卡 C/D 已记为未验证）。

### T4 handoff 运行时信号接线

- 在目录调用失败点、RAG 失败点与澄清计数处，向 `PolicyEngine.decide` 传入
  `catalog_available` / `retrieval_available` / `clarification_failures`，使 ②③ 两条触发条件真正生效。
- 不得改变策略层语义；信号来源必须可追溯（写进事件或日志）。
- 预算不足时按「**超预算照实报、不砍断言**」处理：把 T4 记入未验证项，
  **不得**为了塞进本卡而削弱 T1–T3 的断言。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `driver.py` 路由入口与 policy 调用点、`ai_service/runtime/understanding.py`（仅必要调整）、`ai_service/settings.py`、`ai_service/app.py`（注入）、`tests/` |
| 失败码 | 理解层 fallback 原因沿用 `ShadowFallbackReason`；策略层沿用 `DenyReason`；不得污染既有 `error_code` 体系 |
| 验收断言 | 见 T1–T4 编号断言；全部可判定 |
| 预期哈希 | **不变**：`contracts/claims.py` `c1095b78fe93`、`runtime/workflows.py` `2f01d49aad60`、`datasets/intent/intent_cases.jsonl` `887196a79466`、`ai_service/runtime/policy.py`（只调用不改）。**允许变**：`driver.py`、`settings.py`、`app.py`、`understanding.py`、env 模板、docs、新增测试——改后实测写入回报 |
| 不做清单 | 不做灰度放量、不改预算与超时（卡 F）；不改 `policy.py` 语义、不收紧 aspects 过滤规则（除非裁定）；不改 `claims.py` / `workflows.py` / `intent.py`；不改 `feature_assistant/**`；不改 `CONTRACT_VERSION`、不新增 `AgentEventType`；不新增依赖、不引入 Agent 框架；不得让模型输出工具名/URL/SQL/存在性结论；不得把澄清问题改写成模型文本；不打 `dist/` |
| 规格切片 | `docs/agent-runtime-selection.md` §12.1/§12.4/§12.5；`ai_service/runtime/policy.py` 的 `PolicyEngine.decide` 与 `_handoff_reason`；`ai_service/runtime/driver.py` 的 `classify(...)`、`self._policy.decide(...)` 与 `_run_understanding_shadow`；`ai_service/runtime/understanding.py`；`discuss/20261209-intent-lookup-fix-and-shadow-followup.md`（实测数字） |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；回滚 = `git reset --hard` 到开工 HEAD + 关闭 `AGENT_UNDERSTAND_ROUTING_ENABLED`（默认即关闭） |

## 5. 白名单 / 黑名单 / 预算

白名单：`ai_service/runtime/driver.py`、`ai_service/runtime/understanding.py`（仅必要调整）、
`ai_service/settings.py`、`ai_service/app.py`、`.env.example`、`.env.production.example`、
`deploy/.env.full.example`、`docs/AI_SERVICE.md`、`tests/` 新增测试、
`discuss/20261209-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/runtime/policy.py`（**只调用，不得改语义**）、`ai_service/contracts/claims.py`、
`ai_service/runtime/workflows.py`、`ai_service/runtime/intent.py`、
`ai_service/contracts/agent.py` 的既有字段与 `CONTRACT_VERSION`、`feature_assistant/**`、`migrations/**`、
`docker*`、`deploy/**`（除 `.env.full.example`）、`dist/**`、`requirements*.txt`、`pyproject.toml`、
`datasets/intent/intent_cases.jsonl` 与其报告。

预算：约 400 行（接线 + 开关 + handoff 信号 + 测试）。超预算照实报，不砍断言、不把功能挪到卡外。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **规则快路径范围**（推荐 A）：
   - A（推荐）问候、显式命令、候选选择回调、高精度存在性句式；理由：已有稳定规则且存在性必须保持高精度。
   - B 只保留问候与显式命令；存在性也交给 LLM 理解（风险更高）。
2. **fallback 是否允许二次 LLM 重试**（推荐 A）：
   - A（推荐）不重试，直接 fallback 规则；理由：延迟可预测，避免预算被吃掉。
   - B 允许一次重试；需在卡 F 预算里预留。
3. **provenance 记录位置**（推荐 A）：
   - A（推荐）写事件与指标（不进展答案与公开 diagnostics）；理由：可观测且不泄漏。
   - B 写入 `AgentOutcome.diagnostics`；会进 Session 落库，需评估公开投影。
4. **是否继续收紧 `definition` / `quality` 多标**（推荐 A）：
   - A（推荐）本卡不收紧，接线后用 70 条金标复测；理由：收紧会掉「必须命中方面」的召回，
     且多标集中在 existence 问法上，需先看接线后的实际影响。
   - B 本卡即收紧；需同时给出召回不降的证据。
5. **T4 handoff 信号接线是否纳入本卡**（推荐 A）：
   - A（推荐）纳入；理由：与本卡同改 `driver.py`，拆卡会产生冲突。
   - B 拆成独立卡；需接受两卡并行改 `driver.py` 的冲突风险。

## 7. 卡间交接（收口时必须给出，作为卡 F 的输入）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、不可改文件哈希、新增文件哈希。
2. **接口/契约变化**：新开关名与默认值、路由顺序、provenance 取值、fallback 原因枚举、
   handoff 信号的传入点、是否触碰 `CONTRACT_VERSION`（应为否）。
3. **下一卡已存在的冲突或待裁定项**：开关开启后的金标指标、存在性高危是否为 0、
   T4 是否完成、端到端隔离与 HANDOFF 投递是否已验证、以及**卡 F 必须处理的 20s 预算风险**
   （P95 叠加 24.029s / 全超时 26s）与 `error_code` UNKNOWN 68.8%。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于基线；ruff 全绿。
4. 交付门禁：ruff → pytest → 新增测试全绿 → 开关关闭等价性断言通过 → 存在性高危 0 →
   新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；可变文件与新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不改路由以外的语义、不改 `policy.py` 语义、不动 claims/存在性门禁、不改 `CONTRACT_VERSION`、
   不新增依赖、不打 `dist/`；不得让模型输出工具名/URL/SQL/存在性结论；不得把澄清问题改写成模型文本；
   不得用放宽断言换绿；预算不足时只记录未验证，不得砍 T1–T3 断言。
9. 行号漂移：按符号名定位，行号只当入口。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
