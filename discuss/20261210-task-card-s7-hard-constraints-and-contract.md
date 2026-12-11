# 任务卡 S7：硬约束缺口与契约一致性（2026-12-10）

> 用途：交给另一个开发会话直接执行。修复验收审计发现的**硬约束违反**与**契约不一致**：
> ① 生成层禁止项缺「引用标记 `[S#]` + Markdown」，模型可伪造引用（**违反硬约束 2**）；
> ② `CONTRACT_VERSION` 两处不一致；③ `Evidence` 缺 `title` 字段；④ `sop_inconsistent` 只有诊断、无告警/拦截。
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §1（硬约束）、§4.3、§8；
> 2026-12-10 全量验收审计结论。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与 S1–S6 的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s7-hard-constraints-and-contract.md（任务卡 S7）
目标设计：docs/agent-runtime-selection.md §1（硬约束）、§4.3（Evidence）、§8（生成与校验）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 529 passed

本卡修复四处已核实的问题（见 §2 证据），全部是代码改动，不需要外部环境。
不得改动 R1 冻结契约的既有字段语义；新增字段必须可选、有界、向后兼容。
提交时只 git add 本卡文件，禁止 git add . / -A。
最终回复给出：改动文件、命令输出末行、测试名与用例数、未验证项。
```

## 1. 开卡三步与停手条件

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于 529）。

停手条件：

- 基线门禁不绿，或需要修改白名单以外的文件；
- 修复会破坏既有断言或既有渲染行为；
- 新增字段会破坏 `Evidence` / `Claim` 的既有反序列化。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（已核实的证据）

1. **模型可伪造引用标记（违反硬约束 2「引用标记由 renderer 生成」）**
   - `ai_service/execution/generation.py:388-411` 的 `_FORBIDDEN_CLAIM_PATTERNS` 只有
     `URL` / `SQL` / `TOOL` / `EXISTENCE` 四类，**不含 `[S#]` 引用标记与 Markdown**；
   - `ai_service/render/renderer.py:309` 直接 `lines.append(claim.text + " " + "".join(claim_markers))`，
     **未剥离** `claim.text` 内模型自造的 `[S9]` 之类标记；
   - 后果：用户可见文本里可能出现模型伪造的引用编号。
2. **`CONTRACT_VERSION` 两处不一致**：`ai_service/__init__.py:3` = `"2026-12-08"`；
   `ai_service/contracts/common.py:12` = `"2026-12-10"`。必须统一为单一真源。
3. **`Evidence` 无 `title` 字段**：SOP 标题仍由 `render/renderer.py` 从 `snippet` 解析
   （并用 `source_id` 兜底）；结构化已由 S6 落地，但标题缺失。
4. **`sop_inconsistent` 只有诊断**：结构化字段与 `snippet` 不一致时只写 `diagnostics`，
   **无告警、无拦截**（`render/renderer.py` 相关分支）。

## 3. 任务

### T1 生成层禁止项补引用标记与 Markdown（最高优先）

- 在生成层**本地校验**增加禁止项：模型自造的引用标记（`[S\d+]`、`[S#]` 等形态）与
  Markdown 结构（标题/列表/链接/代码围栏等，按实际需要界定最小集合）。
- **renderer 侧兜底**：拼接前剥离 `claim.text` 中的引用标记与 Markdown 结构，
  保证「引用标记只由 renderer 生成」这条硬约束在**最终文本**上成立（不只依赖生成层拒绝）。
- 验收断言：
  1. 模型在 `claim.text` 写 `[S9]` / `[S1]` → 生成层拒绝；
  2. 即使绕过生成层（例如 repair 后），renderer 输出**不含**模型自造标记；
  3. 合法引用标记仍由 renderer 正常生成，既有引用断言不回归；
  4. 剥离不得误伤正常文本（含方括号但非引用标记的内容，如 `[注]`）。

### T2 CONTRACT_VERSION 统一

- 收敛为**单一真源**（建议 `ai_service/contracts/common.py`），`ai_service/__init__.py` 改为再导出或引用；
- 值统一为当前契约版本（`2026-12-10`），并确认 Session 侧/文档无旧值残留。
- 验收断言：全仓 `CONTRACT_VERSION` 只有一处定义；`import ai_service` 与 `contracts` 取到同一值。

### T3 Evidence 补 `title`

- 在 `ai_service/contracts/evidence.py` 增加**可选、有界**的 `title`（≤255）；
  不破坏既有字段语义与反序列化。
- `execution/sop_source.py` 填充 `title`（来自手册 `title`）；
- `render` 优先用 `title`，缺失时回退 `snippet` 解析（保持向后兼容，**S6 现有渲染断言不得回归**）。
- 验收断言：SOP 证据带 `title`；渲染优先用 `title`；`title` 缺失时行为与现在一致。

### T4 `sop_inconsistent` 告警或拦截

- 结构化字段与 `snippet` 不一致时，除诊断外补**可观测信号**（指标计数），
  并明确策略：仅告警（默认）还是拦截（需裁定，见 §6）。
- 验收断言：不一致时指标递增；行为策略与裁定一致；既有渲染不回归。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `ai_service/execution/generation.py`、`ai_service/render/renderer.py`、`ai_service/contracts/evidence.py`、`ai_service/contracts/common.py`、`ai_service/__init__.py`、`ai_service/execution/sop_source.py`、`tests/` |
| 失败码 | 不新增错误码；沿用既有 `MODEL_INVALID_OUTPUT` 等 |
| 验收断言 | 见 T1–T4 编号断言；全部可判定 |
| 预期哈希 | **允许变**：`generation.py`、`renderer.py`、`contracts/evidence.py`、`contracts/common.py`、`ai_service/__init__.py`、`execution/sop_source.py`、新增测试。**不变**：`ai_service/contracts/{request,plan,understanding,claim,outcome,event,response}.py`、`ai_service/policy/**`、`ai_service/understanding/**`、`ai_service/tools/**`、`ai_service/verification/**`、`ai_service/runtime/**`、`ai_service/app.py`、`datasets/**`——改后实测写入回报 |
| 不做清单 | 不改 R1 冻结契约的既有字段语义；不破坏 S2/S6 现有 SOP 渲染；不清理死代码（属 S8）；不补测试缺口（属 S9）；不改文档（属 S10）；不改部署配置；不打 `dist/` |
| 规格切片 | `docs/agent-runtime-selection.md` §1（硬约束 2）、§4.3（Evidence）、§8（生成与渲染）；`ai_service/execution/generation.py` 的 `_FORBIDDEN_CLAIM_PATTERNS`；`ai_service/render/renderer.py` 的 claim 拼接与 SOP 渲染；`ai_service/contracts/evidence.py` |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；本卡无迁移、无部署副作用 |

## 5. 白名单 / 黑名单 / 预算

白名单：`ai_service/execution/generation.py`、`ai_service/render/renderer.py`、
`ai_service/contracts/evidence.py`（**仅**新增可选 `title`）、`ai_service/contracts/common.py`、
`ai_service/__init__.py`（**仅** CONTRACT_VERSION 再导出）、`ai_service/execution/sop_source.py`、
`tests/` 新增测试、`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/contracts/{request,plan,understanding,claim,outcome,event,response}.py`、
`ai_service/policy/**`、`ai_service/understanding/**`、`ai_service/tools/**`、
`ai_service/verification/**`、`ai_service/runtime/**`、`ai_service/app.py`、`ai_service/settings.py`、
`datasets/**`、`migrations/**`、`docker*`、`deploy/**`、`.env*`、`dist/**`、
`requirements*.txt`、`pyproject.toml`。

预算：约 300 行（禁止项 + 剥离 + 契约版本 + title + 不一致指标 + 测试）。超预算照实报，不砍断言。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **`sop_inconsistent` 策略**（推荐 A）：
   - A（推荐）**仅告警**（指标计数 + 诊断），不拦截；理由：数据来源单一（本地手册），不一致多为实现漂移。
   - B 拦截（降级）；更安全但可能误伤。
2. **Markdown 禁止范围**（推荐 A）：
   - A（推荐）只禁引用标记 `[S#]` 与结构性 Markdown（标题/列表/链接/代码围栏），保留普通标点；
   - B 禁止全部 Markdown 语法。
3. **CONTRACT_VERSION 取值**（推荐 A）：
   - A（推荐）统一为 `2026-12-10`（当前契约实际版本）；
   - B 另起新版本号（需说明契约变更范围）。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、不可改文件哈希、新增/修改文件哈希。
2. **接口/契约变化**：`Evidence.title` 字段与边界、生成层新增禁止项清单、renderer 剥离规则、
   `CONTRACT_VERSION` 真源位置、是否触碰 R1 冻结契约（应为否）。
3. **下一卡已存在的冲突或待裁定项**：S8（死代码清理）是否可开始、S9（测试补齐）范围、
   S10（文档同步）需要更新的条目。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于 529；ruff 全绿。
4. 交付门禁：ruff → pytest → T1 伪造标记被拒且 renderer 兜底剥离 → CONTRACT_VERSION 单一真源 →
   `title` 双路径单测 → 新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；可变文件与新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不改冻结契约既有语义；不破坏 S2/S6 渲染；剥离不得误伤正常文本；
   不清理死代码/不补测试/不改文档（分属 S8/S9/S10）；不打 `dist/`。
9. 行号漂移：按符号名定位。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
