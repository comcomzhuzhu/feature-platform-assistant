# 任务卡 S5：跨服务联调、飞书入口与运维就绪（2026-12-10）

> 用途：交给另一个开发会话直接执行。目标：把已重写完成的 ai-service 接到真实链路上——
> Session↔AI-Service 联调、飞书入口验证、指标接 Prometheus 与告警线、打包 zip 实际构建。
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §9/§10、
> R6 未验证项（未做真实 Session 联调、指标未接 Prometheus）、R7 未验证项（zip 未构建）。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与其他 S 卡的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s5-integration-and-ops.md（任务卡 S5）
目标设计：docs/agent-runtime-selection.md §9（Runtime）、§10（可观测与评测）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 529 passed

本卡涉及真实环境：生产/准生产写操作、配置变更、重启、放量都必须先拿到甲方逐项授权并记录现值；
缺访问权限时停手回报，不得用本机或测试结果冒充真实结论。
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
- 缺 Session Service / 飞书测试群 / 部署环境访问权限 → 停手回报并列明所需条件；
- 任何步骤需要写生产数据、改生产配置、重启服务或放量，而**未获甲方逐项授权**。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

- ai-service 三端点：`/v1/agent/execute`、`/healthz`、`/metrics`；Bearer 鉴权；
  事件为 NDJSON + durable ack；租约检查点：理解前、工具前、生成前、结算前。
- 指标（R6 已实现）：`agent_stage_seconds`（histogram）、`agent_verification{error_code}`、
  `agent_dropped_claims_total`、`agent_truncated_citations_total`；**进程内、重启清零，未接 Prometheus**。
- R6 未验证：未做真实 Session Service 联调（NDJSON/ack 端点与结算响应按既有协议假设）；
  Session 侧 dispatch marker 与新 app 的配合未实测；未在真实模型/RAG/目录网关下实测时延与预算余量。
- R7 未验证：打包 zip 未实际构建，仅静态同步了清单与文档。
- 目录与 SOP 仍是 mock/占位（S1/S2 负责），本卡联调时按当时状态记录，**不得**把占位当真实后端。
- **门控默认全放行**（用户裁定：所有渠道/人群/时段均可使用）：`StaticSignalProvider.precondition_gate`
  为 `None`，`precondition_blocked` 恒为 `False`；联调时**不得**把「未拦截」误判为故障，
  也不得自行接线或编造门控规则。
- **JSON mode 未启用**（仅离线可达性验证）；联调记录须注明，供应商/模型版本未实测。
- **env 口径**：`AGENT_ALLOWED_SOURCE_TYPES` 以 `.env.example` / `.env.production.example` 为准
  （已含 `SOP`）；`deploy/.env.full.example` **不含**该变量——T4 打包核对须写明这一差异，
  不得据此判定配置缺失。
- **S6 遗留项（联调时必须记录为待办，不得自行修复）**：
  1. `ai_service/tools/rag.py` 的 `sop_mode` 分支（构造 `collection=kb_sop_chunks_placeholder`
     的外部请求）**已成死代码**——SOP 执行路径走 `LocalSopSource`，不再调用 RagTool；
     但 `tools/**` 在本卡黑名单，**不得清理**，只记录；
  2. `Evidence` 契约**无 `title` 字段**，SOP 标题仍从 `snippet` 解析；完全结构化需另行评估
     契约扩展（属新卡）；
  3. 结构化字段与 `snippet` 不一致**只有诊断、无告警或拦截**；若要纳入 T3 告警线，
     需先确认对应指标存在，否则只记录为待办。

## 3. 任务

### T1 Session↔AI-Service 联调

- 用真实（或准生产）Session Service 跑通一次完整 attempt：
  租约预检 → execute → NDJSON 事件上报与 ack → 结算响应 → Session 落库。
- 必须核对：事件端点路径与鉴权、ack 语义、结算响应字段、dispatch marker 配合、失败与重试行为。
- 验收断言：
  1. 一次成功 attempt 端到端落库，事件序列完整（六段）；
  2. ack 失败时 ai-service 终止执行且不产生副作用；
  3. 租约失效/取消时返回 `CANCELLED`，不再调用模型或工具；
  4. 结算响应字段与 Session 侧契约一致（不一致必须记录并停手，不得自行改协议）。

### T2 飞书入口验证

- 在真实飞书工单群跑通：建群绑定 → @机器人提问 → 回答卡片 → 反馈按钮 → 空闲「是否解决」卡 → 点击关单。
- 验收断言：
  1. 事件入口（HTTP 回调或长连接）与代码配置一致；
  2. 未绑定群只登记 PENDING、不建会话不回复；
  3. 回答卡片、引用、反馈与关单按钮可用；
  4. 群解散/机器人被移出后关单；
  5. **不得**在报告中出现真实 app secret / token / 真实群或用户 ID。

### T3 指标接 Prometheus 与告警线

- 把 `/metrics` 接入 Prometheus（抓取配置、token 走 credentials file、不入库）；
- 定义告警线（至少）：存在性违规必须为 0、DEGRADED 率、追问率、澄清率、理解层与生成层 P95、
  成本、事件失败率。
- **注意**：`agent_stage_seconds` 是 histogram bucket，**桶上界 ≠ 精确 P95**；
  告警阈值必须写明所用桶与误差方向。
- 验收断言：抓取成功、指标可查询、告警规则可加载（`promtool check` 或等价校验）。

### T4 打包 zip 实际构建

- 按 `deploy/build_deploy_zip.py` 与 `docs/PACKAGING.md` 实际构建一次发布包；
- 核对：包含新模块目录（`contracts/ understanding/ policy/ execution/ tools/ verification/ render/ runtime/ observability/`）、
  不含真实 env 与密钥、SHA256 生成、清单与文档一致。
- 验收断言：zip 可解压、关键文件齐全、无真实凭据、`.sha256` 匹配。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | Session Service、飞书开放平台、Prometheus、`deploy/build_deploy_zip.py`、`docs/PACKAGING.md` |
| 失败码 | 不新增错误码；联调发现的不一致记录为待办，不得自行改协议 |
| 验收断言 | 见 T1–T4 编号断言；全部可判定 |
| 预期哈希 | **不变**：`ai_service/**` 全部模块（本卡不改 ai-service 代码）。**允许变**：`deploy/**`、`docs/PACKAGING.md`、Prometheus 配置、部署 env 模板——改后实测写入回报 |
| 不做清单 | 不改 ai-service 代码（**含不清理 `tools/rag.py` 的 `sop_mode` 死代码**）；不改协议（发现不一致只记录）；**不放量**；不在生产跑测试数据；不擅自改生产配置或重启；报告不得含真实密钥/群/用户 ID；不把 mock/占位当真实后端；不打 `dist/`（T4 的构建产物按既有约定处理，不提交真实 env） |
| 规格切片 | `docs/agent-runtime-selection.md` §9/§10；`ai_service/app.py`；`ai_service/observability/`；`deploy/build_deploy_zip.py`；`docs/PACKAGING.md`；R6/R7 执行记录 |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；生产侧回滚 = 恢复配置现值 + 回退部署版本 |

## 5. 白名单 / 黑名单 / 预算

白名单：`deploy/**`（打包脚本、Prometheus 配置、env 模板）、`docs/PACKAGING.md`、
`docs/agent-runtime-selection.md`（仅补 §10 的 Prometheus/告警落地点）、
`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）、`tests/`（仅联调脚本，不改 ai-service 逻辑）。

黑名单：`ai_service/**`、`feature_assistant/**`（协议不一致只记录）、`datasets/**`、`migrations/**`、
`dist/**`（产物不入库）、`requirements*.txt`、`pyproject.toml`、生产 `.env`（只读）。

预算：约 250 行（联调脚本 + Prometheus 配置 + 告警规则 + 打包核对）。超预算照实报。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **联调环境**（推荐 A）：
   - A（推荐）准生产/测试环境优先，生产只做只读核对；
   - B 直接在生产联调；风险高。
2. **飞书投递是否验证**（推荐 A）：
   - A（推荐）验证真实投递（回答卡片、反馈、关单）；
   - B 只验证事件入口与触发判定，投递用测试群。
3. **告警线阈值**（推荐 A）：
   - A（推荐）先只落规则与抓取，阈值由甲方给定；
   - B 本卡给建议阈值；会引入不可追溯的数字。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：`ruff` / `pytest` 输出（应不变）、打包产物 SHA256、Prometheus 抓取验证结论。
2. **接口/契约变化**：联调发现的协议不一致清单（若有）、新增运维配置项。
3. **下一卡已存在的冲突或待裁定项**：mock 目录/占位 SOP 何时替换为真实后端、
   告警阈值待定、以及是否具备放量条件（**放量不在本卡范围**）。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于 529；ruff 全绿。
4. 交付门禁：ruff → pytest → T1–T4 逐项有结论（含未验证标记）→ 新增 `discuss` 变更记录 →
   `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：**生产只读优先**；写操作/配置变更/重启/放量必须逐项授权并记录现值；
   不得在生产跑测试数据；不得用本机或测试结果冒充真实结论；报告不得含真实密钥、token、真实群/用户 ID；
   不得把 mock/占位当真实后端。
9. 行号漂移：按符号名定位。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
