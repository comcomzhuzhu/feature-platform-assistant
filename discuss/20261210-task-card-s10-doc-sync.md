# 任务卡 S10：收口——文档同步与残留清理（2026-12-10）

> 用途：交给另一个开发会话直接执行。本卡是 R1–R7 + S1–S9 的**收口卡**，三块内容：
> ① 文档同步（`AI_SERVICE.md` / `README.md` / `FEATURES.md` / `ARCHITECTURE.md` / `DESIGN.md` / `HANDOFF.md`）；
> ② 残留清理（Session 侧死规则 + ai-service 不可达防御分支）；
> ③ 生产 env 死键清理（已获用户授权，2026-12-10）。
> `docs/agent-runtime-selection.md`（唯一设计文档）与 `docs/CODE_GUIDE.md` 已由本轮审计就地修正，**不在本卡范围**。
> 依据：2026-12-10 全量验收审计 + S8/S9 交接。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与 S1–S9 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s10-doc-sync.md（任务卡 S10，收口卡）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 581 passed

本卡三块：文档同步 / 残留清理 / 生产 env 死键清理。
  - 文档改动前必须先读代码确认事实，不得凭旧文档或记忆推断；
  - 残留清理删除前必须 grep 全仓复核引用，删除后全量测试仍绿；
  - env 只删两个已删配置键（AI_MODEL_MAX_RESPONSE_BYTES、AI_MODEL_JSON_MODE_ENABLED），
    不动其它任何键、不重启服务；改前记录现值。
README.md 可能有其他会话未提交改动：先 git diff 确认，冲突则停手回报，不得回滚他人改动。
提交时只 git add 本卡文件，禁止 git add . / -A。
最终回复给出：改动文件与段落、删除清单、env 现值→新值、链接核对结论、未验证项。
```

## 1. 开卡三步与停手条件

1. `git status --porcelain` —— **只记录**；`README.md` 有他人改动时必须先 diff 确认。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于 581）。

停手条件：

- 基线门禁不绿；
- `README.md` 他人未提交改动与本卡要改段落**直接冲突**；
- 删除残留会导致测试变红且无法通过删除对应失效测试解决（不得放宽断言）；
- 需要修改白名单以外的文件。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 任务

### T1 `docs/AI_SERVICE.md` 同步

- SOP 仍写「占位集合 / 外部 RAG」→ 改为本地手册供给（`execution/sop_source.py`，不调 RagTool）；
- 「SOP 按行编号」→ 改为结构化优先、snippet 回退（S6）；
- 事件列表里的 `RETRIEVAL_FINISHED` → 该事件已由 S8 从契约删除，删除该条目；
- 两个从不 observe 的 histogram（`agent_model_call_seconds` / `agent_tool_seconds`）→ S8 已删，核对后修正；
- 模块表缺 `execution/sop_source.py`、`policy/sop.py`、`policy/precondition.py`、`main.py` → 补；
- 「不再存在开关」的表述与 `settings.py` 残留配置 → 按 S8 结果对齐；
- 补 S7 新增：生成层禁止项含引用标记 `[S#]` 与 Markdown、renderer 兜底剥离、`Evidence.title`。

### T2 `README.md` 同步

- 「`LocalSopSource` 仍只写 snippet、字段尚未被生产」→ S6 已生产，改为当前事实；
- 目录树缺 `ai_service/settings.py`；docs 树缺 `agent-runtime-selection.md`、`PACKAGING.md` 等 4 份；
- 其余指向已删模块的引用按 S4 之后的新增事实复核。

### T3 `docs/FEATURES.md` 同步

- 仍引用已删模块：`AI-Service Driver/retrieval`、`contracts/agent.py`、`agent/intent`、
  `eval_intent_confusion.py`（R7 已删）；流程图仍写「intent/workflow → query_feature」；
- 「Phase」相关表述按薄状态机更新。

### T4 `docs/ARCHITECTURE.md` / `docs/DESIGN.md` / `docs/HANDOFF.md`

- `ARCHITECTURE.md` §5：模块表缺 `sop_source.py` / `precondition.py` / `policy/sop.py`；
  tools 行仍写「SOP 受控查询」→ 改为本地手册供给；`cancellation.py` 行写「取消判断」→ 按实际职责对齐；
- `DESIGN.md`：仍描述已删符号的四处（S8 反馈定位 `:834` / `:923` / `:935-936` / `:1021`），
  逐处先读代码确认再改；**不改写历史结论**，只把指向已删实现的描述改为当前事实；
- `HANDOFF.md`：历史轮次记录中指向已删除实现的条目**只加「已删除」标注**，不改写历史内容。

### T5 残留清理

1. **Session 侧死规则**：`feature_assistant/services/run_event_service.py:40` 的
   `"RETRIEVAL_FINISHED": {"status": "str"}` —— 该事件已由 S8 从 ai-service 契约删除、不会再产生。
   **注意**：同文件 `:91` 的 `RAG_RETRIEVAL_FINISHED` 是**另一个键、仍在使用**，**不得误删**。
2. **不可达防御分支**：`ai_service/runtime/agent_runtime.py:185-188` 的
   `if len(plan.steps) > self._budget.max_tool_calls` → `TOOL_BUDGET_EXHAUSTED`。
   已核实不可达：`ExecutionPlan.steps` 契约上限 2，`RuntimeBudget.__post_init__` 强制 `max_tool_calls >= 2`。
   按 §5 裁定项 1 处理（删除或保留并标注）；若删除，`ai_service/render/templates.py:67` 的同名模板条目
   一并处理，并在文档注明「若放宽步骤上限或下调预算，必须恢复该检查」。

### T6 生产 env 死键清理（已获授权）

- 文件：仓库根 `.env.production` 与 `deploy/.env.production`，各含两个已删配置键（S8 核实位于 `:150-151`）：
  - `AI_MODEL_MAX_RESPONSE_BYTES=200000`
  - `AI_MODEL_JSON_MODE_ENABLED=true`
- 任务：**只删除这两行**，不动任何其它键、不重启服务、不改模板
  （`.env.example` / `.env.production.example` 已由 S8 同步）。
- 必须记录：改动前现值、改动后结果、授权来源（用户 2026-12-10 授权纳入本卡）。
- 说明：因 `AIServiceSettings` 为 `extra="ignore"`，多余键原本无副作用；本次仅为消除误导。

## 3. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | 六份文档；`feature_assistant/services/run_event_service.py`（**仅** `RETRIEVAL_FINISHED` 死规则）；`ai_service/runtime/agent_runtime.py` 与 `ai_service/render/templates.py`（**仅** `TOOL_BUDGET_EXHAUSTED`，按裁定）；两个 `.env.production`（**仅**两行死键） |
| 失败码 | 不新增、不改变任何错误码 |
| 验收断言 | 见 T1–T6；文档每处改动有代码依据、链接核对有结论、删除后零引用且全量测试绿、env 只删两行 |
| 预期哈希 | **允许变**：六份文档、`run_event_service.py`、`agent_runtime.py` / `templates.py`（按裁定）、两个 `.env.production`。**不变**：其余全部 `ai_service/**`、`feature_assistant/**`、`datasets/**`、`migrations/**`——改后实测写入回报 |
| 不做清单 | 不改行为语义；不放宽断言；**不删 `RAG_RETRIEVAL_FINISHED`（仍在使用）**；不动 env 的其它键；不重启服务；不改 `docs/agent-runtime-selection.md` 与 `docs/CODE_GUIDE.md`；不改 `discuss/` 历史；不把未接线/未验证写成已实现（门控未启用、JSON mode 未启用、真实目录/SOP KB 未接入、Prometheus 告警未建）；不打 `dist/` |
| 规格切片 | `docs/agent-runtime-selection.md`（对照源）；六份待改文档现状；`ai_service/` 实际模块结构；`feature_assistant/services/run_event_service.py`；`ai_service/runtime/agent_runtime.py` 的预算分支；`ai_service/contracts/plan.py` 的 `steps` 上限 |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；env 改动可按记录恢复原值 |

## 4. 白名单 / 黑名单 / 预算

白名单：`docs/AI_SERVICE.md`、`README.md`（**仅**目录树/链路/接口/配置/状态段落）、
`docs/FEATURES.md`、`docs/ARCHITECTURE.md`、`docs/DESIGN.md`（**仅**指向已删符号的描述）、
`docs/HANDOFF.md`（**仅**加「已删除」标注）、
`feature_assistant/services/run_event_service.py`（**仅** `RETRIEVAL_FINISHED` 死规则）、
`ai_service/runtime/agent_runtime.py` 与 `ai_service/render/templates.py`（**仅** `TOOL_BUDGET_EXHAUSTED`，按裁定）、
`.env.production` 与 `deploy/.env.production`（**仅**删除两行死键）、
`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/**`（除上述 `TOOL_BUDGET_EXHAUSTED` 相关两文件）、
`feature_assistant/**`（除 `run_event_service.py` 的死规则）、`tests/**`、`datasets/**`、
`migrations/**`、`docker*`、`deploy/**`（除 `deploy/.env.production` 的两行死键）、`dist/**`、
`requirements*.txt`、`pyproject.toml`、`docs/agent-runtime-selection.md`、`discuss/**`。

预算：约 350 行（文档改动为主 + 三处小清理）。超预算照实报，不砍断言。

## 5. 待裁定项（选择题，命中即停手请甲方裁）

1. **`TOOL_BUDGET_EXHAUSTED` 不可达分支**（推荐 A）：
   - A（推荐）**删除**分支与模板条目，并在文档注明「若放宽 `ExecutionPlan.steps` 上限或下调
     `max_tool_calls`，必须恢复该检查」；理由：契约已封闭 `steps ≤ 2` 且预算强制 `≥ 2`，分支恒不可达。
   - B 保留并加注释说明「当前不可达的防御」；若判断未来会放宽契约。
2. **README 历史 `details` 折叠入口**（推荐 A）：
   - A（推荐）保留，但把指向已删模块的链接改为纯文本说明；
   - B 删除历史入口。

## 6. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、删除清单、env 现值→新值、哈希复核。
2. **接口/契约变化**：应为零（删除的是死规则与不可达分支）；若有变化必须说明。
3. **剩余待办**：本轮 R1–R7 + S1–S10 收口后仍存在的项——
   S5 的 T1/T2/T3（Session 联调、飞书入口、Prometheus 告警）**仍待授权**；
   真实权威目录与 SOP KB 未接入；`REGISTER_FEATURE` 识别准确率依赖真实模型联调。

## 7. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手（README 冲突要停手）。
3. 基线双保险：pytest 无 failed + 用例数不低于 581；ruff 全绿。
4. 交付门禁：ruff → pytest → 链接核对结论 → 已删符号零引用 grep 结论 → env 只删两行且已记录现值 →
   新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不改行为语义；不放宽断言；**不误删 `RAG_RETRIEVAL_FINISHED`**；不动 env 其它键；
   不重启服务；不覆盖他人 README 改动；不把未验证写成已实现；不改 `discuss/` 历史；不打 `dist/`。
9. 行号漂移：按符号名/段落定位。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
