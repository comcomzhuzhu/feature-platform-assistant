# 任务卡 S2：SOP 手册入库与「注册/新增特征」返回手册（2026-12-10）

> 用途：交给另一个开发会话直接执行。目标：让「怎么注册特征 / 新增特征流程」这类咨询
> **直接返回手册总结 + 飞书链接**，不查目录、不查口径 RAG。
> 依据：用户裁定（2026-12-10）——**这类用户不是来咨询特征的，而是甩出离线表或其他数据源，
> 试图新增到线上特征平台**；[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §6/§7/§8。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与其他 S 卡的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s2-sop-handbook.md（任务卡 S2）
目标设计：docs/agent-runtime-selection.md §6（策略层）、§7（工具）、§8（校验与渲染）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 472 passed

核心语义（用户裁定，不得偏离）：
  识别到「怎么注册特征 / 新增特征流程」类咨询时，用户是要把离线表或其他数据源接入特征平台，
  不是来咨询某个特征的 → **不查目录、不查口径 RAG**，直接返回 SOP 手册总结 + 飞书链接。
  SOP 飞书文档：https://my.feishu.cn/wiki/Xdl1wcIeQiPXYnksUI1c8BKZnzd

提交时只 git add 本卡文件，禁止 git add . / -A。
最终回复给出：改动文件、命令输出末行、测试名与用例数、未验证项。
```

## 1. 开卡三步与停手条件

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于 472）。

停手条件：

- 基线门禁不绿，或需要修改白名单以外的文件；
- 实现需要**先查目录**才能返回注册手册（违反用户裁定）；
- 需要伪造 SOP 内容或步骤（手册内容必须来自 `datasets/sop/feature_platform_sop.jsonl` 或飞书文档）。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

- SOP 数据现状：`datasets/sop/feature_platform_sop.jsonl`（4 条）+ `datasets/sop/feature_platform_sop.md`（草稿）。
  每条字段：`scenario` / `title` / `content` / `owner_role` / `entry_url` / `required_fields` /
  `steps` / `prerequisites` / `trust`（`unverified`）/ `visibility`（`INTERNAL`）/ `origin`（`SOP`）/
  `source_version`（`sop-draft-20261205`）/ `status`（`DRAFT`）/ `note`。
  四个场景：`NO_FEATURE`（平台查不到时如何提需求）、`REGISTER_EXISTING`（已有特征如何注册）、
  `SPEC_CHANGE`（口径变更）、`ACCESS_APPLY`（权限申请）。
  **当前 `entry_url` 全为 `null`，`status` 全为 `DRAFT`。**
- **命名不一致（必须修）**：理解层枚举 `SopScenario`（`ai_service/contracts/understanding.py`）为
  `REGISTER_FEATURE` / `CHANGE_DEFINITION` / `REQUEST_PERMISSION` / `ONCALL` / `OTHER`；
  SOP 数据的 `scenario` 为 `NO_FEATURE` / `REGISTER_EXISTING` / `SPEC_CHANGE` / `ACCESS_APPLY`。
  **需要一张显式映射表**，不得靠字符串相似度猜。
- 策略层现状（R3）：`SOP_QUERY_BY_SCENARIO` 给出模板查询词（如 `REGISTER_FEATURE` → 「注册特征SOP」），
  SOP 模板固定为 `[rag]` 且 `source_types` 恰为 `[SOP]`；SOP 集合与文档 ID 仍是占位
  （`kb_sop_chunks_placeholder` / `sop:register_feature:placeholder`）。
- 渲染层现状（R5）：SOP 命中按固定模板渲染（步骤化）；无命中为 `DEGRADED(SOP_NOT_FOUND)`，
  输出「暂无流程记录」，**不得从其他来源拼凑**。
- **飞书手册链接（用户提供）**：`https://my.feishu.cn/wiki/Xdl1wcIeQiPXYnksUI1c8BKZnzd`

## 3. 任务

### T1 SOP 数据补全

- 给 4 个场景填 `entry_url`（注册/新增相关场景用上面的飞书链接；其余场景若同一文档覆盖也用同一链接，
  否则保留 `null` 并在 `note` 注明待补）。
- `status` 从 `DRAFT` 更新为可对外输出的状态（建议 `ACTIVE`），并把 `source_version` 升到
  `sop-20261210`；**保留 `owner_role` 中「待确认」的标注**，不得编造责任人。
- `trust` 若仍为 `unverified`，在 `note` 中说明依据（飞书文档已就绪但未逐条核验）。

### T2 本地手册供给（主路径）+ 切片入库（为 KB 接入准备）

设计并实现「手册 → RAG」的导入方式（写清切片策略与字段映射）：

- **切片粒度建议**：按 `scenario` 一条记录为一个 chunk（结构化字段完整保留），
  或按「触发条件 / 前置条件 / 必填项 / 步骤」分段；**不得**把步骤拆散到无法还原流程。
- **字段映射**：`source_type=SOP`、`source_id=sop:<scenario>`、`source_version`、
  `visibility=INTERNAL`、`trust` 按数据；chunk 正文包含 `title` + `steps` + `required_fields` +
  `entry_url`。
- 产出一个可复跑的导入脚本（建议 `datasets/scripts/import_sop.py`），输入 jsonl、输出 KB 可导入格式；
  **本卡不接真实 KB**，只产出导入产物与脚本。
- 保留占位集合名与文档 ID，直到真实 KB 接入。
- **本地供给是返回手册的主路径**：`datasets/sop/feature_platform_sop.jsonl` 按 `scenario`
  精确取记录，execution 对 SOP 模板的 `rag` 步骤**不发起外部 RAG**（真实 KB 未接入、
  集合仍是占位 `kb_sop_chunks_placeholder`，外部召回必然 `SOP_NOT_FOUND`）；
  R1 契约不变（计划仍是 `[rag]` + `source_types=[SOP]`），只在 execution 内换数据源。
  无匹配 scenario → `EMPTY`，**不伪造 SOP 内容**。

### T3 「注册/新增特征」直接返回手册

- 策略层：识别到 `SopScenario.REGISTER_FEATURE`（怎么注册特征 / 新增特征流程）时，
  **不得先查目录**、不得走口径 RAG；直接产出 SOP 模板计划。
- 映射表（显式）：`REGISTER_FEATURE → REGISTER_EXISTING` 手册；
  `CHANGE_DEFINITION → SPEC_CHANGE`；`REQUEST_PERMISSION → ACCESS_APPLY`；
  `ONCALL` / `OTHER` → 无匹配时按 `NO_FEATURE` 或返回「暂无流程记录」（需在实现中写死并测试）。
- 渲染层：SOP 回答必须包含 **总结（场景 + 步骤 + 必填项）** 与 **飞书链接**；
  链接必须来自 SOP 数据的 `entry_url`，**不得由模型生成**。
- 验收断言：
  1. 「怎么注册特征」「新增特征流程」类问法 → 返回手册总结 + 飞书链接；
  2. 该路径 **catalog 零调用**（用 fake 计数器断言 == 0）；
  3. 链接与 SOP 数据一致，非模型生成；
  4. SOP 无命中时 `DEGRADED(SOP_NOT_FOUND)`，不拼凑其他来源；
  5. 映射表覆盖全部 `SopScenario` 取值，未映射值有明确行为。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `datasets/sop/feature_platform_sop.jsonl`、`ai_service/policy/`（SOP 模板与映射）、`ai_service/render/`（SOP 模板与链接渲染）、`datasets/scripts/import_sop.py`（新增）、`tests/` |
| 失败码 | 不得新增错误码；沿用 `SOP_NOT_FOUND` |
| 验收断言 | 见 T1–T3 编号断言；全部可判定 |
| 预期哈希 | **不变**：`ai_service/contracts/**`、`ai_service/understanding/**`、`ai_service/execution/**`、`ai_service/verification/**`、`ai_service/runtime/agent_runtime.py`、`ai_service/tools/**`。**允许变**：`ai_service/policy/**`、`ai_service/render/**`、`datasets/sop/*.jsonl`、新增导入脚本与测试——改后实测写入回报 |
| 不做清单 | **不得先查目录再决定是否返回手册**（用户裁定）；不得由模型生成飞书链接或步骤；不得编造责任人/审批人；不得把 SOP 内容与口径 RAG 混拼；不接真实 KB；不改部署配置；不打 `dist/` |
| 规格切片 | `docs/agent-runtime-selection.md` §6/§7/§8；`datasets/sop/feature_platform_sop.jsonl` 与 `.md`；`ai_service/contracts/understanding.py` 的 `SopScenario`；`ai_service/policy/` 的 `SOP_QUERY_BY_SCENARIO` 与 SOP 模板；`ai_service/render/` 的 SOP 模板 |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；本卡无迁移、无部署副作用 |

## 5. 白名单 / 黑名单 / 预算

白名单：`datasets/sop/feature_platform_sop.jsonl`（补 `entry_url` / `status` / `source_version` / `note`）、
`datasets/scripts/import_sop.py`（新增）、`ai_service/policy/**`（SOP 模板与映射表）、
`ai_service/render/**`（SOP 渲染与链接）、`tests/` 新增测试、
`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/contracts/**`、`ai_service/understanding/**`、`ai_service/execution/**`、
`ai_service/verification/**`、`ai_service/runtime/**`、`ai_service/tools/**`、`ai_service/app.py`、
`ai_service/settings.py`、`datasets/feature_csv/**`、`datasets/gold/**`、`migrations/**`、
`docker*`、`deploy/**`、`.env*`、`dist/**`、`requirements*.txt`、`pyproject.toml`。

预算：约 350 行（数据补全 + 导入脚本 + 映射表 + 渲染 + 测试）。超预算照实报，不砍断言。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **切片粒度**（推荐 A）：
   - A（推荐）按 `scenario` 一条记录一个 chunk，结构化字段完整保留；理由：流程必须可还原。
   - B 按「触发/前置/必填/步骤」分段；检索更细但可能丢流程完整性。
2. **四个场景是否共用同一飞书链接**（推荐 A）：
   - A（推荐）先用同一链接，差异在总结里体现；理由：用户只给了一个文档链接。
   - B 只给注册相关场景填链接，其余保留 `null` 并在渲染时提示「暂无入口链接」。
3. **`ONCALL` / `OTHER` 的行为**（推荐 A）：
   - A（推荐）返回 `DEGRADED(SOP_NOT_FOUND)`，明确「暂无流程记录」；
   - B 回退到 `NO_FEATURE` 提需求指引。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、不可改文件哈希、新增文件哈希。
2. **接口/契约变化**：`SopScenario → scenario` 映射表、SOP 计划是否仍走 `rag`、
   渲染是否新增链接字段、是否触碰 R1 冻结契约（应为否）。
3. **下一卡已存在的冲突或待裁定项**：占位集合名与文档 ID 何时替换、真实 KB 导入时机、
   以及 S3（契约缺口）是否需要 SOP 结构化字段进 Evidence。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于 472；ruff 全绿。
4. 交付门禁：ruff → pytest → 新增测试全绿 → **catalog 零调用断言通过** → 链接非模型生成 →
   新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；可变文件与新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：**注册/新增特征意图不查目录**；链接与步骤必须来自 SOP 数据；不得编造责任人；
   不得混拼口径 RAG；不接真实 KB；不打 `dist/`。
9. 行号漂移：按符号名定位，行号只当入口。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
