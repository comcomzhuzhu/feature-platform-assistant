# 任务卡 S1：目录契约扩展与 mock 权威后端（2026-12-10）

> 用途：交给另一个开发会话直接执行。目标：把权威目录从「伪接口」变成**可联调的 mock 后端**，
> 并补齐业务需要的目录字段（特征含义 / 特征集 / QPS / 资源 ID / 粒度 / 窗口 / 类型 / 单位 / 文档链接）。
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §7（工具层）；
> 现状 `ai_service/tools/catalog.py` 的 `CatalogRecord` 契约。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与其他 S 卡的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s1-catalog-contract-and-mock-backend.md（任务卡 S1）
目标设计：docs/agent-runtime-selection.md §7（执行层与工具）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 472 passed

本卡不改理解/策略/生成/校验/渲染语义，只做「目录契约扩展 + mock 后端 + 联调」。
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
- 扩字段会破坏既有 `not_found` / `INSUFFICIENT_COVERAGE` / `CATALOG_MISSING_SNAPSHOT` 语义；
- mock 后端需要伪造**权威事实**（不得伪造：只能伪造明确标注为 SYNTHETIC 的字段）。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

- 目录工具现状：`ai_service/tools/catalog.py`
  - 路径常量 `CATALOG_RESOLVE_PATH = "/api/v1/catalog/features/resolve"`；
  - `CatalogRecord` 现字段：`feature_id` / `feature_name` / `display_name` / `aliases` / `status` /
    `version` / `owner` / `domain` / `storage`（`type` / `offline_table` / `online_index`）/
    `lineage`（`upstream` / `downstream`）；
  - `_CatalogCoveragePayload`：`complete` / `queried_scopes` / `missing_partitions` /
    `snapshot_version` / `as_of`；
  - `_CatalogResponse`：`resolved[]` + `coverage`；
  - **否定结论的唯一合法条件**（R4 已实现，不得放宽）：HTTP 200 + `resolved` 为空 +
    `coverage.complete=true` + 无缺失分区 + 有快照版本；覆盖不足 → `FAILED(INSUFFICIENT_COVERAGE)`；
    快照缺失 → `CATALOG_MISSING_SNAPSHOT`；404/401/403/超时**一律不解释为不存在**。
- 数据源（已确认可用）：`datasets/feature_csv/*.csv` 共 22 列——
  特征名、特征ID、中文名、别名、**特征含义**、单位、数据类型、统计粒度、统计窗口、来源表、来源字段、
  加工逻辑、负责人、业务域、**资源ID**、状态、可信等级、可见范围、更新时间、资料版本、文档链接、数据来源标记。
  数据标记为 `SYNTHETIC-仅用于检索联调-非真实业务口径`，**不得当作真实业务口径对外输出**。
  汇总表 `datasets/gold/feature_inventory.csv`（37 行，13 列）。
- **模糊匹配必须是 token 匹配，不是子串**：用户举例 `user_click_list`，实际数据是
  `user_content_click_list`（`F_USER_CONTENT_CLICK_LIST`）——纯子串不命中。
  按 `_` / `.` 分词后做 token 匹配（`user` + `click` + `list` 全部命中即返回）。
- 目录工具的 scope 过滤是**前置**的：空范围 / 来源不允许 / 多资源或业务域限制 → 直接拒绝，不发 HTTP。

## 3. 任务

### T1 目录契约扩展

在 `ai_service/tools/catalog.py` 的 `CatalogRecord` 增加（全部**可选、有界**，`extra="ignore"` 保持不变）：

| 字段 | 类型 | 来源 |
| --- | --- | --- |
| `description` | str ≤ 2000 | 特征含义 |
| `feature_set` | str ≤ 255 | **需伪造**（确定性生成，标注 SYNTHETIC） |
| `qps` | int ≥ 0 | **需伪造**（确定性生成，标注 SYNTHETIC） |
| `resource_id` | str ≤ 255 | 资源ID |
| `granularity` | str ≤ 64 | 统计粒度 |
| `window` | str ≤ 64 | 统计窗口 |
| `data_type` | str ≤ 64 | 数据类型 |
| `unit` | str ≤ 32 | 单位 |
| `doc_url` | str ≤ 512 | 文档链接 |

**约束**：不得改动既有字段语义；不得放宽 `not_found` / coverage 判定；新增字段缺失时工具必须仍能工作
（真实后端可能不返回）。

### T2 mock 权威后端

- 位置建议：`datasets/mock_catalog/`（服务脚本 + 数据加载），不污染 `ai_service/`。
- 端点：
  - `POST /api/v1/catalog/features/resolve` —— 与工具契约一致；
  - `GET /health`。
- 行为：
  - 从 `datasets/feature_csv/*.csv` 加载；
  - **token 模糊匹配**（见 §2），支持按 `feature_name` / `aliases` / `feature_id` 匹配；
  - 返回 `resolved[]`（上限 20）+ `coverage`（`complete=true`、`missing_partitions=[]`、
    `snapshot_version` 固定值如 `mock-catalog-20261210`、`as_of`）；
  - 未命中时 `resolved=[]` 且 coverage 仍完整 → 工具可合法产出「不存在」；
  - 支持按 `resource_ids` / `feature_domains` 过滤（与工具的 scope 前置过滤配合）。
- 伪造字段：`feature_set` 与 `qps` 用**确定性**规则生成（如按 `feature_id` 哈希），并在响应或文档中
  明确标注为 SYNTHETIC。
- **不得**伪造权威事实（状态、存储位置、负责人必须来自 CSV）。

### T3 联调与测试

- 用 mock 后端跑通 `CatalogTool` 的完整路径：命中 / 未命中（合法否定）/ 覆盖不足 / 快照缺失 /
  401 / 超时。
- 测试必须覆盖：
  1. token 模糊匹配：`user_click_list` → 命中 `user_content_click_list`；
  2. 精确名命中与多候选返回；
  3. 未命中 + 完整 coverage → `not_found=true`；
  4. 覆盖不足 → `INSUFFICIENT_COVERAGE`；快照缺失 → `CATALOG_MISSING_SNAPSHOT`；
  5. 401/超时 → 不解释为不存在；
  6. 新增字段缺失时工具仍可用；
  7. scope 前置过滤：空范围 / 不允许来源 → 不发 HTTP。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `ai_service/tools/catalog.py`（`CatalogRecord` 与响应解析）、`datasets/mock_catalog/`（新增）、`tests/` |
| 失败码 | 不得新增或改变既有语义：`INSUFFICIENT_COVERAGE` / `CATALOG_MISSING_SNAPSHOT` / `CATALOG_SCOPE_DENIED` / `CATALOG_DENIED` |
| 验收断言 | 见 T1–T3 编号断言；全部可判定 |
| 预期哈希 | **不变**：`ai_service/contracts/*`（R1 冻结契约）、`ai_service/policy/*`、`ai_service/understanding/*`、`ai_service/execution/*`、`ai_service/verification/*`、`ai_service/render/*`、`ai_service/runtime/agent_runtime.py`。**允许变**：`ai_service/tools/catalog.py`、新增 mock 目录、新增测试——改后实测写入回报 |
| 不做清单 | 不改理解/策略/生成/校验/渲染语义；不改 `not_found` 与 coverage 判定；不伪造权威事实（状态/存储/负责人）；不把 SYNTHETIC 数据当真实口径对外；不接真实目录（本卡只做 mock）；不改部署配置；不打 `dist/` |
| 规格切片 | `docs/agent-runtime-selection.md` §7；`ai_service/tools/catalog.py` 全文；`ai_service/tools/base.py` 的 `ToolResult` / `CatalogCoverage`；`datasets/feature_csv/*.csv` 表头 |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；本卡无迁移、无部署副作用 |

## 5. 白名单 / 黑名单 / 预算

白名单：`ai_service/tools/catalog.py`、`datasets/mock_catalog/`（新增）、`tests/` 新增测试、
`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）、
`docs/agent-runtime-selection.md`（仅在需要说明新字段时补 §7）。

黑名单：`ai_service/contracts/**`、`ai_service/policy/**`、`ai_service/understanding/**`、
`ai_service/execution/**`、`ai_service/verification/**`、`ai_service/render/**`、
`ai_service/runtime/**`、`ai_service/app.py`、`ai_service/settings.py`、`migrations/**`、
`docker*`、`deploy/**`、`.env*`、`dist/**`、`requirements*.txt`、`pyproject.toml`、
`datasets/feature_csv/**`（数据只读）、`datasets/gold/**`（数据只读）。

预算：约 400 行（契约字段 + mock 服务 + 测试）。超预算照实报，不砍断言。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **mock 后端的运行形态**（推荐 A）：
   - A（推荐）独立 FastAPI 脚本（`python -m datasets.mock_catalog`），与 ai-service 分进程；
     理由：与真实后端形态一致，可验证 HTTP 语义（状态码、超时、401）。
   - B 用 `httpx.MockTransport` 在测试内模拟；改动小但不覆盖真实 HTTP 行为。
2. **feature_set / QPS 的伪造规则**（推荐 A）：
   - A（推荐）按 `feature_id` 哈希确定性生成，并在响应与文档标注 SYNTHETIC；
   - B 由甲方提供真实值表。
3. **是否同时补 `trust` / `visibility` 字段**（推荐 A）：
   - A（推荐）从 CSV 的「可信等级」「可见范围」映射（`trusted` / `INTERNAL`）；
   - B 保持现状不补。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、不可改文件哈希、新增文件哈希。
2. **接口/契约变化**：`CatalogRecord` 新增字段清单与边界、mock 端点与启动方式、
   是否触碰 R1 冻结契约（应为否）。
3. **下一卡已存在的冲突或待裁定项**：mock 启动命令与端口、SYNTHETIC 标注位置、
   以及 S2（SOP）是否需要目录结果（**按用户裁定：注册/新增特征意图不查目录**）。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于 472；ruff 全绿。
4. 交付门禁：ruff → pytest → 新增测试全绿 → token 模糊匹配与否定语义断言通过 →
   新增 `discuss` 变更记录 → `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；可变文件与新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不改既有否定/coverage 语义；不伪造权威事实；SYNTHETIC 数据必须标注；
   不得把 mock 当真实目录对外；不打 `dist/`。
9. 行号漂移：按符号名定位，行号只当入口。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
