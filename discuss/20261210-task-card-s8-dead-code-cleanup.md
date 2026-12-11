# 任务卡 S8：死代码与残留清理（2026-12-10）

> 用途：交给另一个开发会话直接执行。清理验收审计确认的死代码、未使用配置与残留：
> `tools/rag.py` 的 `sop_mode` 分支、从不 emit 的事件类型、无调用方的方法、从不 observe 的指标、
> 无消费者的配置项、过期重复常量、残留测试文件名。
> 依据：2026-12-10 全量验收审计结论；[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §3/§7/§10。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与 S1–S7 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s8-dead-code-cleanup.md（任务卡 S8）
目标设计：docs/agent-runtime-selection.md §3（模块与职责）、§7（工具）、§10（可观测）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 548 passed

本卡只做删除与收敛，不改行为语义。**删除前必须用 grep 复核引用**，
删除后全量测试必须仍绿；任何「删了测试就红」的情况要停手回报，不得放宽断言。
提交时只 git add 本卡文件，禁止 git add . / -A。
最终回复给出：删除清单、连带修改、命令输出末行、测试名与用例数、未验证项。
```

## 1. 开卡三步与停手条件

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于 548）。

停手条件：

- 基线门禁不绿；
- 删除任一项会导致测试变红且**无法通过删除对应失效测试解决**（不要放宽断言）；
- 需要修改白名单以外的文件。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 待清理清单（审计已核实，删除前仍需 grep 复核）

| 项 | 位置 | 说明 |
| --- | --- | --- |
| `sop_mode` 死代码 | `ai_service/tools/rag.py`（含 `SOP_COLLECTION_PLACEHOLDER` / `SOP_DOCUMENT_PLACEHOLDER`） | SOP 执行路径走 `execution/sop_source.py`，`RagTool.retrieve` 唯一生产调用点不覆盖 SOP；仍被 `tests/test_tools_target.py`、`datasets/scripts/import_sop.py` 引用，需连带处理 |
| 从不 emit 的事件类型 | `ai_service/contracts/event.py` 的 `RETRIEVAL_FINISHED` | 无 emit 点 |
| 无调用方方法 | `ai_service/cancellation.py` 的 `is_cancelled`；`ai_service/observability/trace.py` 的 `log_fields` | 需 grep 确认 |
| 从不 observe 的指标 | `ai_service/observability/metrics.py` 的 `agent_model_call_seconds` / `agent_tool_seconds` | 声明但全仓无 observe（`agent_stage_seconds` 在 `runtime/agent_runtime.py:400` 有 observe，**不是**死代码；S7 新增的 `agent_sop_inconsistent` 在 `render/renderer.py:235` 有 incr，**不是**死代码） |
| 无消费者配置 | `ai_service/settings.py`：`ai_model_max_response_bytes`、`ai_model_json_mode_enabled`（`.env.example` 仍暴露）、`feature_qualifier_prefixes(_set)`、`agent_run_budget_seconds`、`ai_service_(request\|connect)_timeout_seconds` | 需逐项 grep 确认是否真无消费者 |
| ~~过期重复常量~~ | ~~`ai_service/__init__.py` 的 `CONTRACT_VERSION`~~ | **S7 已消除**（`__init__.py:3` 改为 `from ai_service.contracts.common import CONTRACT_VERSION`），本卡跳过 |
| 残留测试文件名 | `tests/test_understanding_shadow.py`（内容已是主链路） | 重命名为与内容一致的文件名 |

## 3. 任务

### T1 逐项复核与删除

- 对 §2 每一项：先 `grep` 全仓（含 `tests/`、`datasets/`、`docs/`）确认引用，再删除；
- 连带处理：`sop_mode` 删除后，`tests/test_tools_target.py` 中只测该分支的用例与
  `datasets/scripts/import_sop.py` 的占位常量引用必须同步处理（**不得留下指向已删符号的引用**）；
- 无消费者配置：若 `.env.example` / `.env.production.example` 仍暴露，**同步删除模板条目**。

### T2 收敛与命名

- `tests/test_understanding_shadow.py` 重命名为与内容一致的名字，并更新引用；
- 删除后确认无孤儿 import、无空 `__init__` 导出、无失效文档链接。

### T3 验证

- 全量 `ruff` + `pytest` 绿；
- grep 复核：已删符号在 `ai_service/`、`tests/`、`datasets/`、`docs/` 中**零引用**。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `ai_service/tools/rag.py`、`ai_service/contracts/event.py`、`ai_service/cancellation.py`、`ai_service/observability/{trace,metrics}.py`、`ai_service/settings.py`、`tests/`、`datasets/scripts/import_sop.py`、`.env.example` / `.env.production.example`（仅删除已删配置条目） |
| 失败码 | 不新增、不改变任何错误码 |
| 验收断言 | 见 T1–T3；删除后零引用、全量测试绿、模板与代码一致 |
| 预期哈希 | **允许变**：§2 列出的全部文件、连带测试与脚本、两个 env 模板（仅删条目）。**不变**：其余全部 `ai_service/**`、`datasets/**`（除 `import_sop.py`）、`docs/**`（文档同步属 S10）——改后实测写入回报 |
| 不做清单 | 不改任何行为语义；不放宽断言；不删除仍有消费者的配置；不改契约字段；不同步文档（属 S10）；不补测试（属 S9）；不改部署配置（除删除已删配置的模板条目）；不打 `dist/` |
| 规格切片 | `docs/agent-runtime-selection.md` §3、§7、§10；`ai_service/tools/rag.py`；`ai_service/execution/engine.py`（确认 SOP 短路）；`ai_service/contracts/event.py`；`ai_service/settings.py` |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；本卡无迁移、无部署副作用 |

## 5. 白名单 / 黑名单 / 预算

白名单：`ai_service/tools/rag.py`、`ai_service/contracts/event.py`、`ai_service/cancellation.py`、
`ai_service/observability/trace.py`、`ai_service/observability/metrics.py`、`ai_service/settings.py`、
`ai_service/__init__.py`（仅 CONTRACT_VERSION 重复时）、`tests/`（删除/重命名失效测试）、
`datasets/scripts/import_sop.py`、`.env.example` 与 `.env.production.example`（**仅**删除已删配置条目）、
`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/contracts/{request,plan,understanding,claim,outcome,evidence,response}.py`、
`ai_service/policy/**`、`ai_service/understanding/**`、`ai_service/execution/**`、
`ai_service/verification/**`、`ai_service/render/**`、`ai_service/runtime/**`、`ai_service/app.py`、
`ai_service/tools/{base,catalog}.py`、`datasets/sop/**`、`datasets/feature_csv/**`、`migrations/**`、
`docker*`、`deploy/**`、`dist/**`、`requirements*.txt`、`pyproject.toml`、`docs/**`。

预算：约 200 行改动（以删除为主）。超预算照实报。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **无消费者配置是否删除**（推荐 A）：
   - A（推荐）删除，并同步删除 env 模板条目；理由：不留误导性配置。
   - B 保留并加注释说明「预留」；若判断未来会用。
2. **`import_sop.py` 的去留**（推荐 A）：
   - A（推荐）保留脚本但删除对已删占位常量的引用（它仍是未来 KB 导入的准备）；
   - B 一并删除，未来需要时重写。
3. **测试文件重命名**（推荐 A）：
   - A（推荐）重命名为与内容一致；
   - B 保留旧名（避免改动引用）。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、删除清单与连带修改、哈希复核。
2. **接口/契约变化**：删除的符号清单、env 模板删除的条目、测试重命名映射；应无新增接口。
3. **下一卡已存在的冲突或待裁定项**：S9（测试补齐）范围是否受删除影响、S10（文档同步）需更新的条目。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于 548；ruff 全绿。
4. 交付门禁：ruff → pytest → 已删符号零引用 grep 结论 → 新增 `discuss` 变更记录 →
   `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不改行为语义、不放宽断言、不删仍有消费者的配置、不同步文档、不补测试、不打 `dist/`。
9. 行号漂移：按符号名定位。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
