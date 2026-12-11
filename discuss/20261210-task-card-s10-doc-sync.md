# 任务卡 S10：文档同步（AI_SERVICE / README / FEATURES / ARCHITECTURE）（2026-12-10）

> 用途：交给另一个开发会话直接执行。把四份仍描述旧实现的文档同步到当前代码事实。
> `docs/agent-runtime-selection.md`（唯一设计文档）与 `docs/CODE_GUIDE.md` 已由本轮审计就地修正，
> **不在本卡范围**。
> 依据：2026-12-10 全量验收审计的文档漂移清单。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与 S1–S9 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s10-doc-sync.md（任务卡 S10）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 529 passed

本卡只改文档，不改代码。改前必须先读代码确认事实，不得凭旧文档推断。
README.md 可能有其他会话的未提交改动：先 git diff 确认，冲突则停手回报，不得回滚他人改动。
提交时只 git add 本卡文件，禁止 git add . / -A。
最终回复给出：改动文件与段落、链接核对结论、未验证项。
```

## 1. 开卡三步与停手条件

1. `git status --porcelain` —— **只记录**；`README.md` 有他人改动时必须先 diff 确认。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff` + `pytest`（本卡不应改变结果）。

停手条件：

- 基线门禁不绿（本卡不应导致）；
- `README.md` 他人未提交改动与本卡要改段落**直接冲突**；
- 需要修改白名单以外的文件。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 漂移清单（审计已核实，行号可能已漂移，按符号/段落定位）

### `docs/AI_SERVICE.md`（必须改）

- SOP 仍写「占位集合 / 外部 RAG」→ 改为本地手册供给（`execution/sop_source.py`，不调 RagTool）；
- 「SOP 按行编号」→ 改为结构化优先、snippet 回退（S6 已落地）；
- 事件列表里的 `RETRIEVAL_FINISHED` → 该事件从不 emit，删除或标注为未使用；
- 列出的两个从不 observe 的 histogram（`agent_model_call_seconds` / `agent_tool_seconds`）→ 核对现状后修正；
- 模块表缺 `execution/sop_source.py`、`policy/sop.py`、`policy/precondition.py`、`main.py`；
- 「不再存在开关」的表述与 `settings.py` 残留配置（`ai_model_json_mode_enabled` 等）并存 → 按 S8 结果对齐。

### `README.md`（必须改）

- 「`LocalSopSource` 仍只写 snippet、字段尚未被生产」→ S6 已生产，改为当前事实；
- 目录树缺 `ai_service/settings.py`；docs 树缺 `agent-runtime-selection.md`、`PACKAGING.md` 等 4 份；
- 其余指向已删模块的引用按 S4 之后的新增事实复核。

### `docs/FEATURES.md`（必须改）

- 仍引用已删模块：`AI-Service Driver/retrieval`、`contracts/agent.py`、`agent/intent`、
  `eval_intent_confusion.py`（R7 已删）；流程图仍写「intent/workflow → query_feature」；
- 「Phase」相关表述需按薄状态机更新。

### `docs/ARCHITECTURE.md` §5（建议改）

- 模块表缺 `sop_source.py` / `precondition.py` / `policy/sop.py`；
- tools 行仍写「SOP 受控查询」→ 改为本地手册供给；
- `cancellation.py` 行写「取消判断」→ 按实际职责与 S8 结果对齐。

### `docs/DESIGN.md`（必须改，S8 反馈新增）

- 仍描述已删符号（S8 反馈定位）：`:834` / `:923` / `:935-936` / `:1021`；
- 逐处先读代码确认事实再改；不改写历史结论，只把指向已删实现的描述改为当前事实。

### `docs/HANDOFF.md`（建议改）

- 历史轮次记录中指向已删除实现的条目，标注「已删除」而非直接改写历史（`discuss/` append-only 原则同理）。

## 3. 任务

### T1 逐份同步

- 按 §2 清单逐份修改；**每处改动前先读代码确认事实**（不得凭旧文档或记忆推断）；
- 保持各文档的定位不变：`AI_SERVICE.md` 描述当前实现、`FEATURES.md` 是功能地图、
  `ARCHITECTURE.md` 是端到端时序与模块职责。

### T2 链接与一致性核对

- 核对四份文档内的相对链接目标存在（输出核对结论）；
- 与 `docs/agent-runtime-selection.md` 的模块命名、链路描述保持一致；
- **不得**把未接线/未验证项写成已实现（门控未启用、JSON mode 未启用、真实目录/SOP KB 未接入、
  Prometheus 告警未建）。

### T3 不越界

- 不改 `docs/agent-runtime-selection.md` 与 `docs/CODE_GUIDE.md`（本轮审计已就地修正）；
- 不改 `discuss/`（历史，append-only）；
- 不改代码。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `docs/AI_SERVICE.md`、`README.md`、`docs/FEATURES.md`、`docs/ARCHITECTURE.md`、`docs/DESIGN.md`、`docs/HANDOFF.md`（仅标注） |
| 失败码 | 不适用（文档卡） |
| 验收断言 | 见 T1–T3；每处改动有代码依据、链接核对有结论、不得把未验证写成已实现 |
| 预期哈希 | **不变**：全部代码与数据文件。**允许变**：上述文档 |
| 不做清单 | 不改代码；不改 `docs/agent-runtime-selection.md` 与 `docs/CODE_GUIDE.md`；不改 `discuss/`；不覆盖他人 README 改动；不把未接线/未验证写成已实现；不打 `dist/` |
| 规格切片 | `docs/agent-runtime-selection.md`（对照源）；四份待改文档现状；`ai_service/` 实际模块结构 |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录） |

## 5. 白名单 / 黑名单 / 预算

白名单：`docs/AI_SERVICE.md`、`README.md`（**仅**目录树/链路/接口/配置/状态段落）、
`docs/FEATURES.md`、`docs/ARCHITECTURE.md`、`docs/DESIGN.md`（**仅**指向已删符号的描述）、
`docs/HANDOFF.md`（**仅**加「已删除」标注）、
`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/**`、`feature_assistant/**`、`tests/**`、`datasets/**`、`migrations/**`、
`docker*`、`deploy/**`、`.env*`、`dist/**`、`requirements*.txt`、`pyproject.toml`、
`docs/agent-runtime-selection.md`、`docs/CODE_GUIDE.md`（除登记行）、`discuss/**`。

预算：约 300 行文档改动。超预算照实报。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **`docs/FEATURES.md` 的历史入口**（推荐 A）：
   - A（推荐）保留历史折叠入口，但把指向已删模块的链接改为纯文本说明；
   - B 删除历史入口。
2. **`docs/HANDOFF.md` 历史条目**（推荐 A）：
   - A（推荐）只加「已删除」标注，不改写历史内容；
   - B 不动 HANDOFF。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：`ruff` / `pytest` 输出（应不变）。
2. **接口/契约变化**：无（文档卡）。
3. **下一卡已存在的冲突或待裁定项**：仍指向旧实现的残留引用清单（若有）、
   与 `docs/agent-runtime-selection.md` 的命名差异（若有）。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手（README 冲突要停手）。
3. 基线双保险：pytest 无 failed + 用例数不低于 529；ruff 全绿。
4. 交付门禁：ruff → pytest → 链接核对结论 → 新增 `discuss` 变更记录 →
   `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：本卡不改代码；如发现代码与文档不一致，记录为待办而非自行改代码。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不改代码；不覆盖他人 README 改动；不把未验证写成已实现；不改 `discuss/` 历史；不打 `dist/`。
9. 行号漂移：按符号名/段落定位。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
