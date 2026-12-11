# 任务卡 S6：结构化 SOP 字段生产（2026-12-10）

> 用途：交给另一个开发会话直接执行。补齐 S3 遗留的**纯代码**功能缺口：
> 结构化 SOP 证据字段生产（契约已加，但 `LocalSopSource` 仍只写 `snippet`）。
> **门控接线已取消**：用户裁定当前所有渠道/人群/时段均可使用，无门控需求；
> 已实现的 `precondition_gate` 扩展点保留但**不接线、不配规则**（见 §2）。
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §6（前置门控）、§8（校验与渲染）；
> S2/S3 执行记录。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与 S1–S5 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s6-gate-wiring-and-sop-evidence.md（任务卡 S6）
目标设计：docs/agent-runtime-selection.md §6（前置门控）、§8（校验与渲染）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 524 passed

本卡是纯代码改动，不需要外部环境或授权。
**不做门控接线**（用户裁定：当前所有渠道/人群/时段均可使用，无门控需求）；
已实现的 precondition_gate 扩展点保留不动，但不得接线、不得配规则、不得编造运营规则。

提交时只 git add 本卡文件，禁止 git add . / -A。
最终回复给出：改动文件、命令输出末行、测试名与用例数、未验证项。
```

## 1. 开卡三步与停手条件

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于 524）。

停手条件：

- 基线门禁不绿，或需要修改白名单以外的文件；
- 接线或字段填充会**破坏 S2 现有 SOP 渲染断言**（必须先跑基线确认）；
- 需要编造运营门控规则（规则内容必须留空待运营提供）。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

- **门控扩展点保留但不启用**（用户裁定 2026-12-10：当前所有渠道/人群/时段均可使用）：
  `ai_service/runtime/agent_runtime.py:72-87` 的 `StaticSignalProvider` 有
  `precondition_gate: Callable[[Request], bool] | None = None`，`ai_service/app.py:139-142`
  未传该参数 → `precondition_blocked` 恒为 `False`（全放行）；
  `ai_service/policy/precondition.py`（S3 新增）与 `HandoffReason.PRECONDITION_BLOCKED` 保留。
  **本卡不得接线、不得配规则、不得编造运营规则**；设计文档标注为「未启用扩展点」。
- **结构化 SOP 字段现状**：`ai_service/contracts/evidence.py`（S3 T2）已加可选字段
  `sop_scenario` / `owner_role` / `entry_url` / `required_fields[]` / `steps[]` / `prerequisites[]` /
  `sop_status` / `sop_trust`；`ai_service/execution/sop_source.py` 的 `SopRecord` **已有**
  `entry_url` / `required_fields` / `steps` 等数据（`:52-54`、`:93-102`），
  但其 `_evidence()` **仍只写 `snippet`**，结构化字段未填。
- 渲染现状：`ai_service/render/renderer.py` 的 `_sop()` 从 `outcome.evidence` 取 `SOP_RECORD`，
  并用 `_parse_sop_sections(record.snippet)` 解析固定标签文本。
- **不得**给 Evidence 加 `trust` / `visibility`（S1 已在 `CatalogRecord` 加可选审计字段；
  Evidence 仍按 R1 固定 `authoritative` / `INTERNAL`）。

## 3. 任务

### T1 结构化 SOP 字段生产

- `LocalSopSource._evidence()` 填充结构化字段：`sop_scenario` / `owner_role` / `entry_url` /
  `required_fields` / `steps` / `prerequisites` / `sop_status` / `sop_trust`；
  **保留 `snippet`**（向后兼容，且 S2 渲染当前依赖它）。
- `render` 侧：**优先消费结构化字段**，结构化字段缺失时回退到 `snippet` 解析；
  **S2 现有 SOP 渲染断言不得变红**（必须先跑基线确认）。
- 约束：结构化字段仅对 `kind=SOP_RECORD` 有意义；`entry_url` 必须 http(s) 且有界；
  `steps` / `required_fields` 有条数与长度上限（沿用 S3 契约约束）。
- 验收断言：
  1. 本地手册产出的 `SOP_RECORD` 证据携带结构化字段，且与 jsonl 数据一致；
  2. 渲染在结构化字段存在时使用结构化字段，缺失时回退 snippet，两条路径都有单测；
  3. **S2 现有 SOP 渲染与 `SOP_NOT_FOUND` 断言全部不回归**；
  4. 非 SOP 证据不得携带 SOP 字段（契约校验仍生效）。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `ai_service/execution/sop_source.py`、`ai_service/render/renderer.py`、`tests/` |
| 失败码 | 不新增错误码；沿用 `SOP_NOT_FOUND` |
| 验收断言 | 见 T1 编号断言；全部可判定 |
| 预期哈希 | **允许变**：`ai_service/execution/sop_source.py`、`ai_service/render/renderer.py`、新增测试。**不变**：`ai_service/contracts/**`（S3 已加字段，本卡只填充不改契约）、`ai_service/understanding/**`、`ai_service/policy/**`、`ai_service/tools/**`、`ai_service/runtime/**`、`ai_service/app.py`、`datasets/**`——改后实测写入回报 |
| 不做清单 | **不接线门控、不配门控规则、不编造运营规则**；不改 `ExecutionPlan` 冻结字段与事件契约；不给 Evidence 加 `trust` / `visibility`；不破坏 S2 现有 SOP 渲染；不接真实目录/KB；不改部署配置；不打 `dist/` |
| 规格切片 | `docs/agent-runtime-selection.md` §8（校验与渲染）；`ai_service/execution/sop_source.py`；`ai_service/render/renderer.py` 的 `_sop`；`ai_service/contracts/evidence.py`（S3 已加字段） |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；本卡无迁移、无部署副作用 |

## 5. 白名单 / 黑名单 / 预算

白名单：`ai_service/execution/sop_source.py`、`ai_service/render/renderer.py`、`tests/` 新增测试、
`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/contracts/**`、`ai_service/understanding/**`、`ai_service/policy/engine.py`、
`ai_service/policy/sop.py`、`ai_service/policy/scope.py`、`ai_service/tools/**`、
`ai_service/execution/engine.py`、`ai_service/execution/generation.py`、
`ai_service/verification/**`、`ai_service/runtime/agent_runtime.py`（除必要接线外）、
`datasets/**`、`migrations/**`、`docker*`、`deploy/**`、`.env*`、`dist/**`、
`requirements*.txt`、`pyproject.toml`。

预算：约 200 行（字段填充 + 渲染双路径 + 测试）。超预算照实报，不砍断言。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **渲染双路径的优先级**（推荐 A）：
   - A（推荐）结构化字段存在时优先用结构化字段，缺失时回退 `snippet` 解析；理由：向后兼容 S2。
   - B 只用结构化字段，`snippet` 仅保留为审计；需确认无回归。
2. **结构化字段与 `snippet` 不一致时**（推荐 A）：
   - A（推荐）以结构化字段为准，并在诊断里记录不一致；
   - B 以 `snippet` 为准（保守）。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、不可改文件哈希、新增/修改文件哈希。
2. **接口/契约变化**：门控规则表结构与配置入口、`LocalSopSource` 填充的字段清单、
   渲染双路径（结构化优先 / snippet 回退）、是否触碰冻结契约（应为否）。
3. **下一卡已存在的冲突或待裁定项**：门控扩展点保留但不启用（未来有需求再另开卡）、
   S5（联调与运维）的前置是否满足、以及 `tools/rag.py` 的 `sop_mode` 死代码是否已清理。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于 524；ruff 全绿。
4. 交付门禁：ruff → pytest → **S2 SOP 渲染与 SOP_NOT_FOUND 断言不回归** →
   结构化与 snippet 双路径单测通过 → 新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；可变文件与新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：**不接线门控、不配规则、不编造运营规则**；不改冻结契约与事件契约；
   不给 Evidence 加 trust/visibility；不破坏 S2 渲染；不接真实目录/KB；不打 `dist/`。
9. 行号漂移：按符号名定位。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
