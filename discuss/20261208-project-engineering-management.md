# 中大型项目管理方法与 GitHub 工具调研：角色、流程、文档、模块和定期清理

> 日期：2026-12-08
> 类型：外部工具调研 + 本项目适配建议（未实施）
> 数据口径：Star、许可证与最近推送时间来自 GitHub REST API 于 2026-12-08 的快照；用法以各项目当时官方 README/文档为准。Star 是热度指标，不等于质量、安全性或与本项目的适配度。动态数字后续会变化。
> 核验限制：未在本项目安装或试运行下列第三方工具；配置片段是候选方案，不是已验证的最终配置。BMAD、Task Master 等仓库的 GitHub License 识别结果与 README 表述可能不同，正式引入前必须读取其 LICENSE 与依赖许可证。

## 1. 结论摘要

本项目不需要再引入一个“超级 Agent”或 Backstage 式开发者门户。当前已有：

- `AGENTS.md`：目录边界、依赖方向、DoD、测试和密钥规则；
- `docs/`：当前态文档；
- `discuss/`：只追加的历史变更与调研；
- `review/`：独立评审记录；
- `.trae/specs/`：规格、任务和评审闭环；
- GitHub Actions：Ruff、pytest、L2 的 Python 3.12/3.13 matrix，以及自托管 L1。

真正缺少的是四件事：

1. **跨会话的唯一任务入口和优先级**：开发、评审、部署会话各自掌握局部状态，缺少全局 Backlog、在制品限制和交接协议。
2. **角色与交接契约**：没有明确谁可以改代码、谁独立复核、谁允许发布，以及一次交接必须携带哪些证据。
3. **可机械执行的一致性门禁**：架构依赖、依赖卫生、死代码、覆盖率、文档链接和版本元数据主要依赖人工自觉。
4. **固定清理节奏**：没有每周文档校准、每月依赖/死代码清理、每季度归档与删除的例行机制。

推荐采用“**GitHub Issues/Projects 作为任务事实源 + 现有 spec/review 作为复杂变更工作区 + 轻量质量门禁 + 定期清理**”的组合。Spec Kit、OpenSpec、BMAD、Task Master 都是可选增强，不应同时引入，否则会与现有 `.trae/specs/`、`discuss/` 和 `CODE_GUIDE.md` 形成第二套事实源。

## 2. 本项目现状与具体漂移证据

### 2.1 已有基础

| 机制 | 现状 | 判断 |
| --- | --- | --- |
| Agent 行为规范 | `AGENTS.md` 已规定目录边界、单向依赖、文档 DoD、测试命令、数据库和密钥规则 | 应继续作为唯一硬规范，不必再复制一份到多个 Agent 配置 |
| 文档分层 | `docs/` 11 份；`discuss/` 审计时 75 份；`review/` 4 份；`.trae/specs/` 4 个目录 | 当前态/历史态方向正确，但历史数量增长快，需要全局索引与归档节奏 |
| 文档总索引 | `docs/CODE_GUIDE.md` 已登记现行文档、调研和变更记录 | 应增加“负责人、最后核验日期、适用版本、归档状态”字段 |
| 复杂变更 | 已有 `spec.md`、`tasks.md`、`review.md` 和 R1–R19 评审历史 | 适合复杂变更，但不适合承载所有日常任务和全局优先级 |
| CI/CD | `.github/workflows/ci.yml`、`eval-l1.yml`、`eval-l3.yml`；2026-12-08 CI 六个 matrix 组合实跑通过 | 已超过多数小型项目，不必先搭建重型平台 |
| 代码质量 | Ruff 仅启用 `E/F`；无 mypy/pyright、import-linter、deptry、vulture、覆盖率门禁 | 下一步优先补“架构与依赖”，而非继续增加自然语言规范 |

### 2.2 已发现的漂移

1. `pyproject.toml` 的项目描述仍是“项目骨架，未接入 AI”，版本为 `0.1.0`；`feature_assistant/__init__.py` 已是 `0.2.3`。这是可机械检测的元数据漂移。
2. `docs/DESIGN.md` 顶部实现状态停留在 2026-12-07 的飞书联调描述，未在摘要中概括 2026-12-08 的 JWT-only、旧 AnswerService 删除和 D4 存在性问答；正文是否完整更新需要按章节核对。
3. README 曾多次手工复制部署包 SHA256，导致评审看到过期值。SHA 应只以构建生成的 `.sha256` 旁路文件或 Release 资产为权威源，README 不宜反复硬编码。
4. `feature_assistant/routers/internal_agent.py` 直接导入 `infrastructure.db` 与 `models`，`internal_feishu.py` 直接导入 `models`。因此不能立刻启用“routers 禁止导入 models/infrastructure”的全量架构门禁；应先建立基线、列出例外，再决定是调整代码还是正式登记内部路由例外。
5. 评审提到的“全量 pytest 547 errors”和旧 zip SHA 是历史记录；当前 `docs/FEATURES.md` 与 README 已更新，历史 `discuss/` 不应为了“看起来最新”被改写。问题不是所有旧文字都要删除，而是**当前态摘要与历史记录必须有明确边界**。

## 3. 分角色：各司其职与交接契约

### 3.1 推荐的最小角色集

中大型团队可以拆成七个角色；本项目一人多岗时也应在**不同会话中切换角色**，避免同一个会话同时实现、验收和批准发布。

| 角色 | 主要职责 | 有权修改 | 必须产出 | 明确不做 |
| --- | --- | --- | --- | --- |
| 产品/需求负责人（PO） | 业务优先级、范围、验收口径、取舍 | Issue、验收标准 | 背景、目标、非目标、优先级、验收条件 | 不直接要求跳过测试 |
| 技术负责人/协调者（Tech Lead） | 任务分派、架构边界、依赖方向、技术方案、Review 指派 | ADR、任务拆分、架构规则 | 任务卡、影响模块、风险、DoR/DoD 判定 | 不把未澄清问题直接丢给开发会话 |
| 开发（Dev） | 小步实现、测试、同步当前态文档 | 指定模块与测试 | 代码、测试、变更记录、实测证据 | 不扩大范围、不自行关闭评审问题 |
| 独立评审（Reviewer） | 只读复核、伪造/绕过/回归探针、分级问题 | 评审报告；默认不改实现 | `pass/fail/blocked`、可复现证据、问题级别 | 不把建议当 blocker，不替开发悄悄修完 |
| 测试/质量（QA） | 全量回归、迁移一致性、边界与真实语料评测 | 测试与评测资产 | 测试报告、未验证边界、误报清单 | 不用删除有效断言换取通过 |
| 发布/运维（Release） | 打包、配置、备份、部署、verify、回滚 | 部署脚本与发布记录 | 包 SHA、版本、部署结果、回滚点 | 不把未提交工作区产物当正式发布 |
| 文档管理员（Docs Steward） | 索引、链接、当前态/历史态、归档和过期文件 | `docs/`、索引、归档指针 | 文档漂移清单、归档/删除清单 | 不重写历史评审和变更事实 |

### 3.2 会话分工规则

建议固定三类入口，而不是按“主 review/主 deploy/主开发”各自维护一套待办：

- **协调会话**：唯一允许改变任务优先级、状态和负责人的会话；每次只维护一个当前迭代。
- **执行会话**：从一张任务卡开始，完成后提交证据并停止；不自行领取下一张无关任务。
- **评审/发布会话**：只读输入固定 commit、任务卡和验收标准；输出结论后回到协调会话。

同时在制品上限建议：

- 进行中的开发任务最多 **1 个**；
- 等待独立评审最多 **1 个**；
- 等待发布最多 **1 个**；
- 真实语料评测、长期重构和工具调研放在 Backlog，不打断当前交付。

### 3.3 统一任务卡模板

任务可放在 GitHub Issue；复杂任务在 `.trae/specs/<slug>/tasks.md` 展开，但 Issue 必须链接到 spec，且 Issue 是状态与优先级的唯一入口。

```markdown
## 任务：<一句话目标>

- ID / 优先级：
- 负责人角色 / 执行会话：
- 状态：Backlog / Ready / In Progress / Review / Blocked / Done
- 关联 Issue / PR / commit：
- 关联 spec / ADR / discuss：
- 影响模块：
- 背景与复现证据：
- 范围（本次做什么）：
- 非目标（明确不做什么）：
- 验收标准：
- 测试要求：
- 数据库/契约/配置/部署影响：
- 文档同步要求：
- 实测证据与未验证边界：
- 回滚方式：
```

**DoR（进入开发的条件）**：目标、非目标、验收标准、影响模块、测试方式齐全；涉及多模块、数据库、公开契约或安全边界时已有 spec/ADR。

**DoD（完成条件）**：代码、测试、当前态文档、`discuss/` 变更记录、`CODE_GUIDE.md` 索引、Ruff、相关 pytest、实际验证证据齐全；评审 actionable 项已关闭；未验证项明确写出。

### 3.4 会话交接模板

```text
任务 ID：
当前 commit / 分支：
已完成：
正在做：
下一步唯一动作：
验收标准：
已运行命令与结果：
失败现象 / 错误码 / 日志位置：
不要修改的文件或模块：
已知环境限制：
需要谁决策：
相关 spec / review / discuss 链接：
```

交接时禁止只写“继续修”“测试基本通过”。必须给出可复核的命令、commit、错误码和未验证项。

## 4. GitHub 工具清单与使用方式

以下 Star 为 2026-12-08 API 快照，取整显示；精确值可能已变化。

### 4.1 AI 规格、任务与角色编排

| 工具 | Star | 许可证/活跃度 | 用途与官方用法 | 本项目建议 |
| --- | ---: | --- | --- | --- |
| [github/spec-kit](https://github.com/github/spec-kit) | 154,475 | MIT；当日有推送 | 规格驱动开发。`uv tool install specify-cli`；`specify init my-project --integration copilot`；在 Agent 中依次运行 `/speckit-constitution`、`/speckit-specify`、`/speckit-plan`、`/speckit-tasks`、`/speckit-implement`、`/speckit-converge`[cite:1] | **暂不引入**。现有 TRAE spec 流程已覆盖核心思想；若更换 Agent 或需要跨工具标准命令，再评估迁移 |
| [Fission-AI/OpenSpec](https://github.com/Fission-AI/OpenSpec) | 76,668 | MIT；当日有推送 | 面向 AI 编码助手的规格变更管理。需要 Node.js 22.20+；`npm install -g @fission-ai/openspec@latest`，项目内 `openspec init`；用 `/openspec-propose`、`/openspec-apply-change`、`/openspec-archive-change` 完成提案、实施和归档[cite:2] | **备选**。其“变更目录 + 归档”值得借鉴；不要与现有 `.trae/specs/` 同时作为事实源 |
| [bmad-code-org/BMAD-METHOD](https://github.com/bmad-code-org/BMAD-METHOD) | 56,354 | API 未识别许可证，README 自称 MIT；当日有推送 | 完整敏捷角色与工作流，v7 由 Chief of Staff 协调专家 Agent。需要 Node 22+、uv、Git；交互安装 `npx bmad-method`，或 `npx bmad-method install -m method -t claude-code -y`[cite:3] | **暂不引入**。角色齐全但体系重，适合多角色大型团队；本项目先采用第 3 节的轻量 RACI |
| [eyaltoledano/claude-task-master](https://github.com/eyaltoledano/claude-task-master) | 28,607 | API 未识别许可证；2026-12-02 有推送 | AI 任务分解与 MCP 任务管理。`npm install -g task-master-ai`；`task-master init`；把 PRD 放到 `.taskmaster/docs/prd.txt` 后 `task-master parse-prd your-prd.txt`[cite:4] | **不建议与 Issue/Projects 叠加**。只有需要把大 PRD 自动拆成大量子任务时才试用 |
| [agentsmd/agents.md](https://github.com/agentsmd/agents.md) | 25,913 | MIT；2026-09-10 有推送 | 指导编码 Agent 的开放格式，核心就是仓库中的 `AGENTS.md`[cite:5] | **已经采用**。保持为唯一硬规范入口，可在其中链接角色卡和 DoD |
| [architecture-decision-record/architecture-decision-record](https://github.com/architecture-decision-record/architecture-decision-record) | 17,610 | API 未识别许可证；2026-12-04 有推送 | ADR 示例、模板与组织方式合集；无需安装服务，通常每个决策一个 Markdown 文件，记录背景、选项、决定和后果[cite:7] | **建议采用轻量 ADR**。用于 JWT-only、不引入框架、模块边界等不易从代码看出“为什么”的决策 |
| [github/awesome-copilot](https://github.com/github/awesome-copilot) | 41,934 | MIT；当日有推送 | 社区维护的 Copilot instructions、agents、skills 与配置集合[cite:6] | **仅作模板参考**。复制前审查内容与许可证，不直接安装整包 |

### 4.2 架构、依赖、死代码与测试

| 工具 | Star | 许可证/活跃度 | 用途与官方用法 | 本项目建议 |
| --- | ---: | --- | --- | --- |
| [pre-commit/pre-commit](https://github.com/pre-commit/pre-commit) | 15,730 | MIT；2026-11-09 有推送 | Git 提交前统一执行 Ruff 等钩子。`pip install pre-commit`；在 `.pre-commit-config.yaml` 配置仓库和 `rev`；`pre-commit install`；`pre-commit autoupdate`[cite:8] | **建议引入**。先只跑 Ruff、空白/冲突标记和本地快速检查，不把全量 pytest 放每次提交 |
| [import-linter/import-linter](https://github.com/import-linter/import-linter) | 1,289 | BSD-2-Clause；2026-12-01 有推送 | 用配置禁止模块依赖、定义分层/独立/保护契约，并提供架构浏览 UI。安装后在 `pyproject.toml` 或 setup.cfg 配置 contracts，运行 `lint-imports`[cite:9] | **优先试点**。先只检查已确认无违反的边界；routers→models/infrastructure 先登记基线，避免一启用就全红 |
| [osprey-oss/deptry](https://github.com/osprey-oss/deptry) | 1,520 | MIT；当日有推送 | 查找未使用、缺失和传递依赖。必须安装在项目专用虚拟环境，在项目根运行 `deptry .`；可在 `[tool.deptry]` 配置排除项[cite:10] | **先报告后门禁**。本项目有运行时/开发依赖、锁文件和动态导入，需人工确认误报 |
| [jendrikseipp/vulture](https://github.com/jendrikseipp/vulture) | 5,038 | MIT；2026-12-06 有推送 | 查找 Python 死代码。`pip install vulture`；`vulture feature_assistant ai_service --min-confidence 80`；100 表示仅高置信项；可用 `--make-whitelist` 生成白名单[cite:11] | **每月清理使用**。FastAPI 路由、Pydantic 校验器、枚举和动态加载需白名单；不得仅凭一次输出删代码 |
| [pytest-dev/pytest-cov](https://github.com/pytest-dev/pytest-cov) | 2,085 | MIT；2026-10-18 有推送 | pytest 覆盖率插件。`pytest --cov=feature_assistant --cov=ai_service --cov-report=term-missing --cov-report=xml`[cite:12] | **建议先采集基线**。覆盖核心 services/claims/driver，不建议一开始设全局 80%；基线稳定后只对增量或关键模块设阈值 |
| [python/mypy](https://github.com/python/mypy) | 20,757 | 以仓库 LICENSE 为准；当日有推送 | Python 可选静态类型检查，支持逐步放宽[cite:20] | **中期引入**。先对 `ai_service/contracts`、services 新代码检查，不直接全仓 strict |
| [microsoft/pyright](https://github.com/microsoft/pyright) | 15,779 | 以仓库 LICENSE 为准；当日有推送 | 静态类型检查，适合编辑器与 CI[cite:21] | 与 mypy **二选一**，避免双工具重复告警；先用同一批文件比较误报和速度 |

### 4.3 文档、依赖更新、发布与安全

| 工具 | Star | 许可证/活跃度 | 用途与官方用法 | 本项目建议 |
| --- | ---: | --- | --- | --- |
| [lycheeverse/lychee](https://github.com/lycheeverse/lychee) | 4,189 | Apache-2.0；2026-12-07 有推送 | 快速检查 Markdown/HTML/RST 中的链接，支持离线。可用 Cargo、Docker 或发行包安装；`lychee --offline --no-progress 'docs/**/*.md' 'README.md' 'AGENTS.md'`[cite:13] | **建议引入本地相对链接检查**。外部 URL 易受网络和限流影响，应单独定时任务并允许缓存 |
| [lycheeverse/lychee-action](https://github.com/lycheeverse/lychee-action) | 534 | Apache-2.0；2026-07-09 有推送 | GitHub Actions 封装，官方示例使用 `lycheeverse/lychee-action@v2`，`args` 指定输入，`fail: true` 可设为失败门禁[cite:14] | **先 `fail: false` 产出基线**，清理存量后再对 `docs/`、README、AGENTS 的本地链接设阻断 |
| [renovatebot/renovate](https://github.com/renovatebot/renovate) | 23,427 | AGPL-3.0；当日有推送 | 自动检测依赖更新并创建 PR，可分组、定时、合并安全更新。安装 Mend Renovate GitHub App 或自托管后提交 `renovate.json`，继承 `config:recommended`[cite:15] | **可选**。依赖不多时可先用 GitHub 原生 Dependabot；不要同时开启两套更新 PR |
| [googleapis/release-please](https://github.com/googleapis/release-please) | 7,847 | Apache-2.0；2026-12-04 有推送 | 按 Conventional Commits 自动生成 Release PR、CHANGELOG 和版本标签；Action 为 `googleapis/release-please-action`[cite:16] | **有固定发版节奏后再引入**。当前版本号手工维护，先统一 `feature_assistant.__version__` 与 `pyproject.toml` |
| [ossf/scorecard](https://github.com/ossf/scorecard) | 5,909 | Apache-2.0；当日有推送 | 评估开源项目安全健康度，如分支保护、依赖更新、令牌权限等；有 `ossf/scorecard-action`[cite:18] | **公开仓库可跑一次基线**；内部私有仓库优先级低 |
| [reviewdog/reviewdog](https://github.com/reviewdog/reviewdog) | 9,793 | MIT；2026-12-07 有推送 | 把任意分析工具的结果以 PR review comment 展示，支持多种 CI[cite:19] | **可选**。只有当 mypy/vulture/import-linter 噪音需要逐行评论时引入；否则直接看 CI 日志更简单 |

### 4.4 暂不建议部署的平台

| 工具 | Star | 定位 | 不优先的原因 |
| --- | ---: | --- | --- |
| [backstage/backstage](https://github.com/backstage/backstage) | 35,003 | 企业开发者门户，统一服务目录、文档和插件[cite:17] | 需要独立前端/后端、数据库、插件和持续运维。当前单仓库、单团队，GitHub + `CODE_GUIDE.md` 成本更低；只有服务数量达到数十个、跨团队需要统一目录时再评估 |

### 4.5 不需安装工具的 GitHub 原生能力

- **Issues + Projects**：作为 Backlog、迭代看板和优先级唯一事实源；支持状态、负责人、标签、里程碑和自定义字段[cite:22]。
- **Issue/PR 模板**：在 `.github/ISSUE_TEMPLATE/` 放 Bug、任务、评审交接模板，在 `.github/pull_request_template.md` 放 DoD 清单。
- **CODEOWNERS**：在 `.github/CODEOWNERS` 指定 `ai_service/`、`feature_assistant/`、`migrations/`、`deploy/`、`docs/` 的评审责任人；可自动请求 review[cite:23]。
- **Dependabot**：检查 GitHub Actions 与 Python 依赖更新；配置 `.github/dependabot.yml` 即可[cite:24]。
- **分支保护/ruleset**：要求 CI 通过、至少一名独立 reviewer、禁止直接修改已发布迁移；是否禁止管理员直推由团队规模决定[cite:25]。

## 5. 开发规范化：统一状态流与变更分级

### 5.1 任务状态流

```text
Backlog → Ready → In Progress → Review → Blocked / Done
                              ↘ Changes Requested ↗
Done → Released
```

规则：

- 只有协调角色能调整优先级；开发会话不能自行从 Backlog 拉新任务。
- `Blocked` 必须写清阻塞原因、需要谁决策、已尝试动作，不能作为无限期搁置状态。
- `Review` 必须绑定 commit 和验收标准；评审结论只允许 `pass / fail / blocked`。
- `Done` 表示代码与文档已合入并通过约定测试；`Released` 表示部署包/部署环境已验证，两者分开。
- 每次只允许一个实施任务处于 `In Progress`，避免多个会话同时改同一批文件。

### 5.2 变更分级

| 级别 | 示例 | 流程 |
| --- | --- | --- |
| 轻量 | 文案、链接、小范围明确 bug、测试补充 | Issue/任务卡 + 测试 + PR/提交，可无需完整 spec |
| 标准 | 新服务、新接口、渠道行为、部署脚本、较大重构 | 任务卡 + 影响分析 + 当前态文档 + 独立评审 |
| 高风险 | 数据库迁移、状态机、并发/租约、鉴权、公开契约、存在性结论门禁 | 必须 spec/ADR + 迁移与回滚说明 + 独立评审 + 全量测试 + CI |
| 发布 | 打包、环境变量、生产配置、数据迁移 | 发布清单 + 版本/SHA + 备份与回滚 + 部署后 verify |

### 5.3 分支与提交

- 高风险变更使用 `feat/<issue>-<slug>`、`fix/<issue>-<slug>` 分支和 PR；低风险文档变更可按现有习惯直接提交 `main`。
- commit 建议采用 Conventional Commits：`feat:`、`fix:`、`test:`、`docs:`、`chore:`、`refactor:`；若未来启用 release-please，再统一校验。
- 一个 PR 只解决一个任务；格式化、重命名、死代码删除与行为修改分开提交，便于 review 和回滚。
- 不把 `dist/`、真实 `.env*`、个人笔记、临时调研缓存提交；现有 `dist/` 与敏感文件忽略规则继续保留。

## 6. 模块化：先建立基线，再逐步收紧

### 6.1 模块契约

继续以 `AGENTS.md` 的目录边界为规范，并补充三条可检查原则：

1. `routers` 只做参数校验、鉴权入口和调用 service；不直接写复杂 ORM 查询或外部调用。
2. `services` 承载业务事务编排；外部模型、检索、飞书与目录调用不得占用数据库事务。
3. `ai_service` 保持独立执行服务边界；跨端共享契约必须有唯一来源和兼容性测试，禁止双端复制后各自演化。

### 6.2 import-linter 分阶段落地

- **第 1 步**：安装并只为已经满足的边界添加 contract，确保 CI 立即全绿。
- **第 2 步**：对现存例外生成基线清单，例如内部路由直接访问 models/infrastructure；明确“改代码”还是“登记为例外”，不要为了过门禁把规则写得形同虚设。
- **第 3 步**：新代码禁止新增违规；存量例外按模块逐步消除。
- **第 4 步**：再增加分层、独立性和私有模块契约。

示例仅表示配置形态，正式启用前必须用当前代码验证：

```toml
# pyproject.toml
[tool.importlinter]
root_packages = ["ai_service", "feature_assistant"]

# [[tool.importlinter.contracts]]
# name = "AI-Service 不依赖 Session 实现"
# type = "forbidden"
# source_modules = ["ai_service"]
# forbidden_modules = ["feature_assistant"]
```

运行：

```powershell
.\.venv\Scripts\python.exe -m pip install import-linter
lint-imports
```

### 6.3 类型、依赖与死代码

- Ruff 继续负责快速风格和常见错误；mypy/pyright 只选一个，先覆盖契约与新增/修改文件。
- deptry 先输出未使用、缺失、传递依赖清单，再区分运行时、测试、脚本和动态导入，最后才进入 CI。
- vulture 每月运行一次，按“确认无路由/反射/枚举/动态引用 → 搜索引用 → 小批删除 → 全量测试”处理；不得直接按工具输出批量删除。
- 覆盖率只用于发现未测试路径，不用于证明业务正确。优先覆盖状态机、结算、鉴权、claims、目录 coverage 和迁移不变式。

## 7. 文档化与防漂移：建立“事实源等级”

### 7.1 四类文档不要混写

| 等级 | 位置 | 职责 | 更新方式 |
| --- | --- | --- | --- |
| L0 硬规范 | `AGENTS.md` | 所有 Agent/开发者必须遵守的边界与 DoD | 谨慎修改，文末记录原因 |
| L1 当前态 | `README.md`、`docs/` | 当前真实代码、接口、部署与验收状态 | 随代码原地更新 |
| L2 工作态 | `.trae/specs/`、Issue、ADR | 正在进行的需求、任务、决策和评审 | 任务完成后闭环；复杂决策沉淀 ADR |
| L3 历史态 | `discuss/`、`review/` | 当时的调研、变更和评审事实 | 只追加；失效时追加取代关系，不篡改原文 |

### 7.2 索引字段建议

`docs/CODE_GUIDE.md` 的现行文档表可逐步增加：

| 文档 | 负责人角色 | 最后核验日期 | 对应版本/commit | 状态 | 替代/归档位置 |
| --- | --- | --- | --- | --- | --- |

无需为每份历史 discuss 维护这些字段；只对 `docs/` 现行文档和重要 ADR 维护。

### 7.3 可机械检查的漂移项

建议新增一个轻量 `scripts/check_project_metadata.py`（正式实施时再创建），检查：

1. `pyproject.toml` 的 `project.version` 与 `feature_assistant.__version__` 一致；
2. `pyproject.toml` 描述不含“骨架/未接入 AI”等过时状态，或改为中性项目描述；
3. `README.md`、`AGENTS.md`、`docs/` 中的本地 Markdown 链接和锚点存在；
4. `CODE_GUIDE.md` 中登记的现行文档路径存在；
5. 新代码变更对应的 `discuss/` 文档和索引行存在（可在 PR 检查中按标签豁免纯文档/依赖 bot）；
6. 文档中的“最近更新”日期不晚于实际核验日期；无法自动判断内容正确性，只检查格式和明显过期。

**不要尝试用脚本判断所有业务描述是否正确。** 内容仍需负责人在里程碑评审中按代码核对。

### 7.4 部署包 SHA 的正确处理

- 构建脚本生成的 `.sha256` 是权威值；Release 发布时把 zip 与 `.sha256` 一并上传。
- README 只保留包名、构建命令和校验命令，不反复复制易过期的 SHA。
- 若必须在文档记录某次候选包 SHA，应放在该次 `discuss/` 变更记录中，并注明对应的 commit 和“候选/已发布”状态。

### 7.5 过期文件删除规则

删除前必须满足：

1. 确认没有生产导入、脚本引用、CI 引用、文档链接或迁移依赖；
2. 区分“历史记录”与“现行文件”：历史 discuss/review 不因为结论被取代而删除；
3. 失效的现行设计文档先在顶部写“已被 X 取代”，再移动到 `discuss/archive/` 或删除，并更新 `CODE_GUIDE.md`；
4. 死代码、未使用依赖和过期配置分开小批删除，每批跑相关测试；
5. 删除提交说明依据和回滚方式，不做顺手大规模重构。

## 8. 定期 Review、总结与清理节奏

| 频率 | 时长建议 | 参与角色 | 动作 | 输出 |
| --- | --- | --- | --- | --- |
| 每个 PR | 10–30 分钟 | 开发 + 评审 | 看范围、测试、契约、文档和迁移；CI 必须通过 | review 结论、修复项 |
| 每周 | 30–45 分钟 | 协调者 + 各会话负责人 | 清理 Issue 状态；检查 Blocked/WIP；核对本周 commit 与 `docs/HANDOFF.md`、`FEATURES.md`、README；列出漂移 | 本周总结、下周唯一优先事项、文档修正任务 |
| 每月 | 60–90 分钟 | 技术负责人 + QA/Docs | deptry/vulture/覆盖率报告；Dependabot/Renovate PR；检查过期分支、临时文件、失效链接、设计待开发文档 | 清理 PR、依赖更新 PR、归档清单 |
| 每个版本/里程碑 | 半天内按规模安排 | 全体角色 | 全量回归、迁移与回滚演练、发布包校验、ADR 复盘、更新当前态文档与已知限制 | Release Notes、验收报告、下一里程碑 Backlog |
| 每季度 | 按需 | 技术负责人 + 产品 | 评估模块边界是否仍合理、是否拆分服务/仓库、是否引入 Backstage 等平台；归档不再活跃的 spec | 架构评审、保留/拆分/归档决策 |

每周总结只回答五个问题：

1. 本周实际完成了什么，证据 commit/PR 是什么？
2. 哪些任务仍 Blocked，需要谁决策？
3. 哪些当前态文档与代码不一致？
4. 哪些验证仍未做，不能宣称通过？
5. 下周只推进哪一个最高优先级任务？

## 9. 建议的四周期落地计划

### 第 1 周：先解决“任务无人统一分派”

- 启用 GitHub Issues + Projects，建立 Backlog/Ready/In Progress/Review/Blocked/Done 列。
- 添加 Bug、开发任务、评审交接三个 Issue 模板和 PR DoD 模板。
- 在 `AGENTS.md` 增加“协调会话唯一维护任务状态、执行会话按任务卡交接、WIP=1”的规则。
- 为 `ai_service/`、`feature_assistant/`、`migrations/`、`deploy/`、`docs/` 添加 CODEOWNERS（若只有一人，也先写清楚，后续扩员直接生效）。
- 修正 `pyproject.toml` 版本与过时描述；README 停止硬编码候选包 SHA。

**验收**：所有在做任务都能在 Board 找到唯一状态和负责人；新会话仅凭任务卡和交接模板即可继续。

### 第 2 周：补文档与提交门禁

- 引入 pre-commit，先跑 Ruff 和基础文件检查。
- 引入 lychee 本地相对链接检查，先报告后阻断。
- 增加元数据/索引一致性脚本与测试。
- 建立 `docs/` 文档负责人和最后核验日期；先覆盖 README、DESIGN、AI_SERVICE、FEATURES、HANDOFF、PACKAGING。

**验收**：错误版本、失效本地链接和缺失索引能在 CI 或本地提交前被发现。

### 第 3 周：补架构、依赖和测试基线

- 配置 import-linter 已满足的边界，登记 router 直接访问 models/infrastructure 的现存例外。
- 采集 pytest-cov 基线，识别核心未覆盖路径。
- 运行 deptry 与 vulture，只产出报告和人工确认清单，不立即批量删除。
- 选择 mypy 或 pyright，在一个契约模块试点。

**验收**：架构边界有自动化检查；依赖/死代码清单经过误报分类；覆盖率基线可追踪。

### 第 4 周：建立节奏与发布闭环

- 开始每周 30 分钟文档/任务 Review，每月一次清理。
- 配置 Dependabot 或 Renovate 二选一。
- 高风险变更强制 PR + 独立评审 + CI；评估分支保护规则。
- 对已被取代的当前态设计文档添加归档指针，清理过期分支和临时文件。
- 若版本发布频繁，再评估 release-please；若服务/仓库数量显著增长，再评估 Backstage。

**验收**：形成固定周/月/版本节奏，不依赖某个会话的上下文记忆。

## 10. 不建议同时做的事情

- 同时启用 Spec Kit、OpenSpec、BMAD、Task Master：会产生多套任务和规格事实源。
- 把全部历史 discuss/review 改写成“最新状态”：会破坏审计证据；应追加闭环说明并更新当前态文档。
- 一开始就全仓 strict mypy、全量覆盖率门槛、vulture 零告警：容易产生大量误报和形式化修补。
- 为单仓库部署 Backstage：平台运维成本高于当前收益。
- 让评审会话直接改实现后自行判定 pass：应保持实现与验收分离。
- 用 Star 数决定引入：应先看是否解决已证实的问题、许可证、维护活跃度、CI 成本和团队学习成本。

## Sources

<a id="cite-1"></a>[cite:1] [github/spec-kit — GitHub](https://github.com/github/spec-kit)；[官方 README](https://raw.githubusercontent.com/github/spec-kit/main/README.md)。

<a id="cite-2"></a>[cite:2] [Fission-AI/OpenSpec — GitHub](https://github.com/Fission-AI/OpenSpec)；[官方 README](https://raw.githubusercontent.com/Fission-AI/OpenSpec/main/README.md)。

<a id="cite-3"></a>[cite:3] [bmad-code-org/BMAD-METHOD — GitHub](https://github.com/bmad-code-org/BMAD-METHOD)；[官方 README](https://raw.githubusercontent.com/bmad-code-org/BMAD-METHOD/main/README.md)。

<a id="cite-4"></a>[cite:4] [eyaltoledano/claude-task-master — GitHub](https://github.com/eyaltoledano/claude-task-master)；[官方 README](https://raw.githubusercontent.com/eyaltoledano/claude-task-master/main/README.md)。

<a id="cite-5"></a>[cite:5] [agentsmd/agents.md — GitHub](https://github.com/agentsmd/agents.md)。

<a id="cite-6"></a>[cite:6] [github/awesome-copilot — GitHub](https://github.com/github/awesome-copilot)。

<a id="cite-7"></a>[cite:7] [architecture-decision-record/architecture-decision-record — GitHub](https://github.com/architecture-decision-record/architecture-decision-record)。ADR 模板与示例集合，适合记录“为什么选/不选某方案”；无需安装服务。

<a id="cite-8"></a>[cite:8] [pre-commit/pre-commit — GitHub](https://github.com/pre-commit/pre-commit)。

<a id="cite-9"></a>[cite:9] [import-linter/import-linter — GitHub](https://github.com/import-linter/import-linter)；[官方文档](https://import-linter.readthedocs.io/en/stable/)。

<a id="cite-10"></a>[cite:10] [osprey-oss/deptry — GitHub](https://github.com/osprey-oss/deptry)；[官方 README](https://raw.githubusercontent.com/osprey-oss/deptry/main/README.md)。

<a id="cite-11"></a>[cite:11] [jendrikseipp/vulture — GitHub](https://github.com/jendrikseipp/vulture)；[官方 README](https://raw.githubusercontent.com/jendrikseipp/vulture/main/README.md)。

<a id="cite-12"></a>[cite:12] [pytest-dev/pytest-cov — GitHub](https://github.com/pytest-dev/pytest-cov)。

<a id="cite-13"></a>[cite:13] [lycheeverse/lychee — GitHub](https://github.com/lycheeverse/lychee)；[官方 README](https://raw.githubusercontent.com/lycheeverse/lychee/master/README.md)。

<a id="cite-14"></a>[cite:14] [lycheeverse/lychee-action — GitHub](https://github.com/lycheeverse/lychee-action)；[官方 README](https://raw.githubusercontent.com/lycheeverse/lychee-action/master/README.md)。

<a id="cite-15"></a>[cite:15] [renovatebot/renovate — GitHub](https://github.com/renovatebot/renovate)；[Renovate 文档](https://docs.renovatebot.com/)。

<a id="cite-16"></a>[cite:16] [googleapis/release-please — GitHub](https://github.com/googleapis/release-please)；[release-please-action](https://github.com/googleapis/release-please-action)。

<a id="cite-17"></a>[cite:17] [backstage/backstage — GitHub](https://github.com/backstage/backstage)。

<a id="cite-18"></a>[cite:18] [ossf/scorecard — GitHub](https://github.com/ossf/scorecard)。

<a id="cite-19"></a>[cite:19] [reviewdog/reviewdog — GitHub](https://github.com/reviewdog/reviewdog)。

<a id="cite-20"></a>[cite:20] [python/mypy — GitHub](https://github.com/python/mypy)。

<a id="cite-21"></a>[cite:21] [microsoft/pyright — GitHub](https://github.com/microsoft/pyright)。

<a id="cite-22"></a>[cite:22] [GitHub Projects 文档](https://docs.github.com/en/issues/planning-and-tracking-with-projects)。

<a id="cite-23"></a>[cite:23] [About code owners — GitHub Docs](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners)。

<a id="cite-24"></a>[cite:24] [Working with Dependabot — GitHub Docs](https://docs.github.com/en/code-security/dependabot/working-with-dependabot)。

<a id="cite-25"></a>[cite:25] [About protected branches — GitHub Docs](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)。
