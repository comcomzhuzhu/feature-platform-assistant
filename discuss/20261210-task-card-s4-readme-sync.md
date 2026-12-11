# 任务卡 S4：README 与入口文档同步（2026-12-10）

> 用途：交给另一个开发会话直接执行。目标：把 `README.md` 与相关入口文档从旧架构
> （规则意图 + 八阶段 Phase FSM + shadow/routing 开关）改为当前目标态架构。
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md)（唯一架构设计文档）、
> [docs/AI_SERVICE.md](../docs/AI_SERVICE.md)（R7 已按新架构重写）。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与其他 S 卡的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s4-readme-sync.md（任务卡 S4）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 524 passed

重要：README.md 当前存在其他会话的未提交改动。
  - 先用 git diff README.md 看清他人改了什么；
  - 只修改与「架构/目录树/链路说明/接口」相关的段落，不得回滚或覆盖他人改动；
  - 若他人改动与本卡要改的段落冲突，停手回报，不要自行合并。

提交时只 git add 本卡文件，禁止 git add . / -A。
最终回复给出：改动文件、命令输出末行、冲突与处理方式、未验证项。
```

## 1. 开卡三步与停手条件

1. `git status --porcelain` —— **只记录**；必须先看清 `README.md` 的未提交改动来源。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于 524）。

停手条件：

- 基线门禁不绿；
- `README.md` 的他人未提交改动与本卡要改的段落**直接冲突**（不要自行合并或回滚）；
  （已知：他人改动集中在**打包/部署**段落——vendored knowledge_base、`package.ps1`、SHA256、
  RAG 启动脚本；与本卡要改的目录树/链路/接口/配置段落不重叠，但仍须先 diff 确认）
- 需要修改白名单以外的文件。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

- 旧实现已删除（R7 已核实）：`ai_service/runtime/{driver,intent,model_builder,phases,policy,sop,tools,understanding,workflows}.py`、
  `ai_service/contracts/{agent,claims}.py`、`ai_service/{event_sink,metrics,telemetry,retrieval,catalog}.py`、
  `tests/support/legacy_app.py`。
- 目标态模块：`ai_service/{contracts,understanding,policy,execution,tools,verification,render,runtime,observability}/`；
  `ai_service/runtime/` 下只有 `agent_runtime.py`；
  仍保留的旧顶层模块：`cancellation.py`、`attempt_registry.py`、`http_clients.py`、`utils.py`、`gateway_probe.py`。
- 链路：理解 → 策略 → 执行（含生成）→ 校验 → 渲染 → 结算；**无规则意图层、无 shadow/routing 开关**。
- 三端点：`/v1/agent/execute`、`/healthz`、`/metrics`。
- `docs/AI_SERVICE.md` 已按新架构重写，可作为 README 的对照来源。
- `README.md` 已知问题（R7 记录）：**目录树与生成链路说明仍指向旧文件**。

## 3. 任务

### T1 README 架构与目录树同步

- 目录树：改为目标态模块结构（见 §2），删除已不存在的旧文件条目。
- **必须补上 S1–S3 新增的条目**：`datasets/mock_catalog/`（mock 权威目录）、
  `ai_service/policy/{precondition,sop,scope}.py`、`ai_service/execution/{sop_source,generation}.py`、
  `ai_service/observability/`、`datasets/scripts/import_sop.py`、`datasets/sop/`。
- 链路说明：改为「理解 → 策略 → 执行（含生成）→ 校验 → 渲染 → 结算」。
- 删除/改写所有指向已删除文件的引用（`runtime/driver.py`、`runtime/intent.py`、`contracts/agent.py`、
  `contracts/claims.py`、`retrieval.py`、`catalog.py`、`event_sink.py` 等）。
- 开关说明：删除 `AGENT_UNDERSTAND_SHADOW_ENABLED` / `AGENT_UNDERSTAND_ROUTING_ENABLED`；
  补 `AGENT_UNDERSTAND_TIMEOUT_SECONDS` / `AGENT_GENERATION_TIMEOUT_SECONDS` 等现役配置。

### T2 快速开始与接口段落

- 补 mock 目录启动方式：`python -m datasets.mock_catalog`（默认 `127.0.0.1:8010`，
  `MOCK_CATALOG_TOKEN` 非空时要求 Bearer）；
- 补 SOP 手册来源：`datasets/sop/feature_platform_sop.jsonl` 与飞书手册链接；
- 补现役配置键：`AGENT_UNDERSTAND_TIMEOUT_SECONDS` / `AGENT_GENERATION_TIMEOUT_SECONDS` /
  `AGENT_GENERATION_MAX_TOKENS` / `AGENT_ALLOWED_SOURCE_TYPES`（**必须含 `SOP`**，
  否则 SOP 计划 `DECLINE(PERMISSION_DENIED)`）。

- 启动命令、端口、端点与当前实现一致；
- 「如何接入」段落不得再引用规则意图层或旧 provider；
- 若文中提到「模型 provider / placeholder」等已删除概念，改为当前事实。

### T3 不得把「未接线 / 未验证」写成已实现（硬约束）

以下各项在 README 中必须写成**待接线 / 未验证**，不得表述为已生效功能：

| 项 | 实际状态（2026-12-10 核实） |
| --- | --- |
| 渠道/人群前置门控 | 装配已支持（`StaticSignalProvider.precondition_gate`），但 `ai_service/app.py` **未传规则函数** → 默认不拦截；规则表（渠道白名单 / 停用人群 / 服务时段）待运营提供 |
| JSON mode / structured outputs | 未启用，仅离线可达性验证 |
| 结构化 SOP 证据字段 | 契约已加，但 `LocalSopSource` 仍只写 `snippet`，渲染仍消费固定标签 |
| 真实权威目录 | 未接入，当前为 `datasets/mock_catalog` |
| SOP 真实 KB | 未接入，当前为本地手册供给（`datasets/sop/*.jsonl`） |
| 门控原因码可追溯 | 未写入 `ExecutionPlan` / 事件，仅用于诊断 |
| `deploy/.env.full.example` | 不含 `AGENT_ALLOWED_SOURCE_TYPES`（不阻塞，但需在文档注明以 `.env*.example` 为准） |

### T4 链接与一致性自检

- 校验 README 内所有相对链接目标存在（可写一次性脚本或人工核对，输出核对结论）；
- 与 `docs/AI_SERVICE.md`、`docs/agent-runtime-selection.md` 的模块命名保持一致；
- **不得**把目标态设计（未实施部分）写成已实现。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `README.md`；对照 `docs/AI_SERVICE.md`、`docs/agent-runtime-selection.md` |
| 失败码 | 不适用（文档卡） |
| 验收断言 | 见 T1–T3；全部可判定，禁止「基本一致」这类措辞 |
| 预期哈希 | **不变**：全部代码与数据文件（本卡只改文档）。**允许变**：`README.md`（及必要的入口文档） |
| 不做清单 | 不改任何代码；不覆盖/回滚他人未提交改动；不把目标态写成已实现；不改 `docs/agent-runtime-selection.md` 的设计内容；不打 `dist/` |
| 规格切片 | `docs/AI_SERVICE.md`（R7 重写版）、`docs/agent-runtime-selection.md` §2/§3/§11、`README.md` 现状 |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录） |

## 5. 白名单 / 黑名单 / 预算

白名单：`README.md`（**仅**架构/目录树/链路/接口/配置相关段落）、
`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）。

黑名单：`ai_service/**`（含 `app.py`——门控接线属功能缺口，不在本卡）、`feature_assistant/**`、
`tests/**`、`datasets/**`、`migrations/**`、`docker*`、`deploy/**`、`.env*`、`dist/**`、
`requirements*.txt`、`pyproject.toml`、
`docs/agent-runtime-selection.md`、`docs/AI_SERVICE.md`（只读对照，不改）。

预算：约 150 行文档改动。超预算照实报。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **README 与他人未提交改动冲突时**（推荐 A）：
   - A（推荐）停手回报，列出冲突段落与双方内容；
   - B 只改不冲突的段落，冲突段落留待他人提交后再补。
2. **README 是否保留历史轮次入口**（推荐 A）：
   - A（推荐）保留 `details` 折叠的历史入口，但把其中指向已删除文件的链接改为纯文本说明；
   - B 删除历史入口。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：`ruff` / `pytest` 输出（本卡不应改变结果）。
2. **接口/契约变化**：无（文档卡）。
3. **下一卡已存在的冲突或待裁定项**：README 中仍指向旧实现的残留引用清单（若有）、
   与 `docs/AI_SERVICE.md` 的命名差异（若有）。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手（但 README 冲突要停手）。
3. 基线双保险：pytest 无 failed + 用例数不低于 524；ruff 全绿。
4. 交付门禁：ruff → pytest → 链接核对结论 → 新增 `discuss` 变更记录 →
   `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：本卡不改代码；如发现代码与文档不一致，记录为待办而非自行改代码。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不改代码；不覆盖他人改动；不把目标态写成已实现；不打 `dist/`。
9. 行号漂移：按符号名定位。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
