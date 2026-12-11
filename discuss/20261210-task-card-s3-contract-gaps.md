# 任务卡 S3：契约缺口补齐（渠道门控 / 结构化 SOP 证据 / JSON mode 裁定）（2026-12-10）

> 用途：交给另一个开发会话直接执行。补齐三处契约缺口：
> ① `Request` 加渠道/人群字段并落地 `precondition_gate`；② `Evidence` 加结构化 SOP 字段；
> ③ 裁定并落实 JSON mode / structured outputs。
> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §6（前置门控）、§8（生成与校验）、
> R6 未验证项（`precondition_gate` 只有注入点）。
> **本文件是刀卡（可执行）。同目录其他 `*-task-card-*.md` 是 R1–R7 与其他 S 卡的规格与执行记录，不要执行它们。**

## 0. 给新会话的启动提示词（可直接复制）

```text
仓库：d:\pyproject\dewu-feature-platform-assistant
执行：discuss/20261210-task-card-s3-contract-gaps.md（任务卡 S3）
目标设计：docs/agent-runtime-selection.md §6（前置门控）、§8（生成与校验）

开卡三步（真实执行并写进回报）：
  git status --porcelain     # 只记录，不要求为空
  git rev-parse HEAD         # 只记录，不作为停手判据
  .\.venv\Scripts\python.exe -m ruff check feature_assistant ai_service tests datasets
  .\.venv\Scripts\python.exe -m pytest -q    # 无 failed，当前基线 498 passed

本卡会修改 R1 冻结的契约（Request / Evidence）——必须同步更新契约单测，
不得破坏既有字段语义与已有断言。
提交时只 git add 本卡文件，禁止 git add . / -A。
最终回复给出：改动文件、命令输出末行、测试名与用例数、未验证项。
```

## 1. 开卡三步与停手条件

1. `git status --porcelain` —— **只记录**；硬要求是本会话不得修改白名单以外的文件。
2. `git rev-parse HEAD` —— **只记录，不作为停手判据**。
3. 跑基线门禁：`ruff check feature_assistant ai_service tests datasets`（期望 All checks passed）；
   `pytest -q`（期望**无 failed**，用例数不低于 498）。

停手条件：

- 基线门禁不绿，或需要修改白名单以外的文件；
- 新字段会破坏既有 `Request` / `Evidence` 的反序列化或既有断言；
- JSON mode 启用会阻断拒答/降级路径（**必须实测可达**）。

**明确不构成停手理由**：工作树非空、HEAD 与卡内记录不符、其他会话正在提交。

## 2. 事实锚点（避免重复排查）

- `ai_service/contracts/request.py` 现状：`Request`（request_id / trace_id / turn_id / run_id /
  attempt_no / conversation_id / …）、`PrincipalContext`（principal_id / principal_type / tenant_id /
  permission_codes / allowed_source_types / scope / delegation_ref / credential_ref）、
  `PrincipalScope`（feature_domains / resource_ids / as_of）、`HistoryMessage`、`FeatureSelection`。
  **没有渠道 / 人群 / 时段字段**。
- R6 已实现 `precondition_gate` **注入点**，但因 `Request` 无相关字段，默认未配置门控。
- `ai_service/contracts/evidence.py` 现状：`Evidence`（evidence_id / kind / source_type / source_id /
  source_version / visibility / trust / observed_at / snippet）。
  **没有结构化 SOP 字段**；R5 已记录「SOP 证据只有文本 snippet，责任角色/入口/必填项未进契约」。
- R2/R5a 均**未启用供应商 JSON mode / structured outputs**，只靠 prompt 声明 JSON 输出。
  已知风险：约束解码可能**阻断拒答路径**（拒答也是一段 token 序列）。

## 3. 任务

### T1 Request 渠道/人群字段 + precondition_gate 落地

- 在 `ai_service/contracts/request.py` 增加**可选、有界**字段（不得破坏既有反序列化）：
  - `channel`：枚举（如 `feishu_group` / `feishu_p2p` / `web` / `internal_eval`）；
  - `audience`：人群标识（≤128）；
  - `channel_context`：可选附加上下文（≤512，**不得**放密钥/用户隐私）。
- `PolicySignals.precondition_blocked` 的来源改为**可判定**：由调用方按 `channel` / `audience` /
  时段规则计算后注入；策略层仍只消费布尔值，**不自行实现业务规则**。
- 提供一个**确定性的门控函数**（建议放 `ai_service/policy/`），输入 `Request`、输出是否 blocked +
  原因码；规则必须可枚举、可测试（例如：非白名单渠道、停用时段、只读人群）。
- **门控优先级必须写死并测试**：`precondition_blocked` 优先于 `out_of_scope` 与 SOP 手册返回
  （R3 现状：`policy/engine.py` 中门控判定在最前）；**门控命中时不返回 SOP 手册**，直接 HANDOFF。
  若产品要求「门控命中也给手册链接」，属判定顺序变更，必须先裁定（§6）。
- 验收断言：
  1. 新字段缺失时行为与现在一致（默认不 blocked）；
  2. 门控命中 → `HANDOFF` + `HandoffReason.PRECONDITION_BLOCKED`；
  3. 门控规则可枚举、有单测；不得由模型决定；
  4. `channel_context` 不得携带密钥/隐私（有长度与类型校验，且不进指标维度）。

### T2 Evidence 结构化 SOP 字段（**增强项，非阻塞**）

- S2 已用**固定标签文本**完成手册渲染并可用；本任务是结构化增强，**不得破坏 S2 现有渲染**。
- 在 `ai_service/contracts/evidence.py` 增加**可选**结构化字段（保持 `snippet` 兼容）：
  `sop_scenario` / `owner_role` / `entry_url` / `required_fields[]` / `steps[]` / `prerequisites[]` /
  `sop_status` / `sop_trust`。
- **不得**给 Evidence 增加 `trust` / `visibility` 字段：S1 已在 `CatalogRecord` 加了可选
  `trust` / `visibility`（审计用），Evidence 仍按 R1 契约固定 `authoritative` / `INTERNAL`。
- 约束：字段仅对 `kind=SOP_RECORD` 有意义；其他 kind 必须为空；`entry_url` 必须是 http(s) 且有界；
  `steps` / `required_fields` 有条数与长度上限。
- 验收断言：
  1. 非 SOP 证据携带 SOP 字段 → 校验失败；
  2. `entry_url` 非 http(s) 或超长 → 校验失败；
  3. **S2 现有 SOP 渲染断言全部不回归**（先读 `ai_service/policy/sop.py` 与渲染实现）；
  4. 既有 evidence 断言不回归。

### T4 部署来源放行同步（**SOP 阻塞项**）

- 现状：`PrincipalContext.allowed_source_types` 由 **Session 侧**
  `feature_assistant/common/settings.py` 的 `agent_allowed_source_types` 注入（默认已含 `SOP`）；
  但 `.env.example` 与 `.env.production.example` 的 `AGENT_ALLOWED_SOURCE_TYPES` 显式列了旧五类
  （`FEISHU_DOC` / `TICKET` / `CODE` / `SQL` / `MANUAL`），**不含 `SOP`**。
- 后果：部署 env 显式设置会覆盖默认值 → SOP 计划 `DECLINE(PERMISSION_DENIED)`，手册返回不了。
- 任务：把两个 env 模板的 `AGENT_ALLOWED_SOURCE_TYPES` 补上 `SOP`；**只改这一个变量**，
  不得动其它配置；并在变更记录写明「Session 默认值与 env 模板必须一致」。
- 验收断言：两个模板均含 `SOP`；Session 默认值与模板一致；不引入其它配置改动。

### T3 JSON mode / structured outputs 裁定与落实

- **先做可达性验证**：构造一个「应当拒答/降级」的样本，验证在启用 JSON mode 后该路径仍可达
  （约束解码不得把拒答 token 排除）。
- 结论二选一并落实：
  - **不启用**（默认建议）：在设计文档记录理由与复评触发条件（schema 失败率 > 阈值时重评）；
  - **启用**：必须同时提供「拒答/降级可达」的回归测试，并记录供应商与模型版本。
- 无论哪种，都要给出一个**可观测指标**：理解层与生成层的 schema 失败率（进指标维度）。

## 4. 七项写死

| 项 | 内容 |
| --- | --- |
| 消费点 | `ai_service/contracts/request.py`、`ai_service/contracts/evidence.py`、`ai_service/policy/`（门控函数）、`ai_service/understanding/` 与 `ai_service/execution/generation.py`（JSON mode 开关）、`tests/` |
| 失败码 | 门控原因码必须枚举化；不得新增或改变既有错误码语义 |
| 验收断言 | 见 T1–T3 编号断言；全部可判定 |
| 预期哈希 | **允许变**：`ai_service/contracts/request.py`、`ai_service/contracts/evidence.py`、`ai_service/policy/**`、`ai_service/understanding/**`、`ai_service/execution/generation.py`、新增测试。**不变**：`ai_service/verification/**`、`ai_service/render/**`、`ai_service/runtime/agent_runtime.py`、`ai_service/tools/**`、`datasets/**`——改后实测写入回报 |
| 不做清单 | 不破坏既有契约字段语义与反序列化；不由模型决定门控；不把 `channel_context` 放进指标维度；不放松 claim-evidence 校验；不接真实网关做 JSON mode 验证（无网关时只做离线可达性验证并记录未验证）；不改部署配置；不打 `dist/` |
| 规格切片 | `docs/agent-runtime-selection.md` §6（前置门控）、§8（生成与校验）；`ai_service/contracts/request.py`；`ai_service/contracts/evidence.py`；`ai_service/policy/engine.py` 的 `PolicySignals`；R6 执行记录（`precondition_gate` 注入点） |
| 回滚 HEAD | 开工时记录实际 HEAD（仅记录）；本卡无迁移、无部署副作用 |

## 5. 白名单 / 黑名单 / 预算

白名单：`ai_service/contracts/request.py`、`ai_service/contracts/evidence.py`、
`.env.example` 与 `.env.production.example`（**仅** `AGENT_ALLOWED_SOURCE_TYPES` 一个变量）、
`ai_service/policy/**`、`ai_service/understanding/**`（仅 JSON mode 开关与失败率埋点）、
`ai_service/execution/generation.py`（仅 JSON mode 开关与失败率埋点）、`tests/` 新增测试、
`discuss/20261210-<本卡主题>.md`、`docs/CODE_GUIDE.md`（只新增登记行）、
`docs/agent-runtime-selection.md`（补 §6/§8 对应说明）。

黑名单：`ai_service/verification/**`、`ai_service/render/**`、`ai_service/runtime/**`、
`ai_service/tools/**`、`ai_service/execution/engine.py`、`ai_service/app.py`、`ai_service/settings.py`、
`datasets/**`、`migrations/**`、`docker*`、`deploy/**`、`.env*`、`dist/**`、
`requirements*.txt`、`pyproject.toml`。

预算：约 350 行（两个契约 + 门控函数 + JSON mode 开关与埋点 + 测试）。超预算照实报，不砍断言。

## 6. 待裁定项（选择题，命中即停手请甲方裁）

1. **JSON mode 是否启用**（推荐 A）：
   - A（推荐）**不启用**，记录理由与复评触发条件；理由：约束解码可能阻断拒答路径，而降级/拒答必须可达。
   - B 启用，但必须先证明拒答路径可达并补回归。
2. **门控命中时是否仍返回 SOP 手册**（推荐 A）：
   - A（推荐）**不返回**，直接 HANDOFF；理由：门控是「本次不进入 AI」的安全边界。
   - B 仍返回手册链接（只读信息，不进入 AI 生成）；需改判定顺序并补回归。
3. **门控规则由谁定义**（推荐 A）：
   - A（推荐）本卡只提供确定性门控函数与枚举，规则表由甲方提供（渠道白名单、停用时段、只读人群）；
   - B 本卡按默认规则实现（可能与实际运营策略不符）。
4. **渠道枚举取值**（推荐 A）：
   - A（推荐）`feishu_group` / `feishu_p2p` / `web` / `internal_eval`，后续按需扩；
   - B 由甲方给定完整枚举。

## 7. 卡间交接（收口时必须给出）

1. **新基线**：全量 `pytest -q` 末行、`ruff` 结果、不可改文件哈希、新增/修改文件哈希。
2. **接口/契约变化**：`Request` 新字段与边界、`Evidence` 新字段与约束、门控函数签名与原因码枚举、
   JSON mode 结论与失败率指标名、是否触碰 R1 冻结契约（**是**，需说明兼容策略）。
3. **下一卡已存在的冲突或待裁定项**：门控规则表待甲方提供、JSON mode 复评触发条件、
   S2 的 SOP 渲染是否已能消费结构化字段。

## 8. 会话守则（违反即返工）

1. 只读四类输入：本卡、白名单内文件、卡内点名的规格切片、AGENTS.md。不通读仓库、不读其他卡。
2. 开卡三步必须真实执行并写进回报；**不得**因工作树非空或 HEAD 不符而停手。
3. 基线双保险：pytest 无 failed + 用例数不低于 498；ruff 全绿。
4. 交付门禁：ruff → pytest → 新增测试全绿 → 契约兼容断言通过 → 新增 `discuss` 变更记录 →
   `docs/CODE_GUIDE.md` 登记一行 → 回报五项。
5. 哈希口径：不可改文件用给定值复核；可变文件与新产物实测后写入回报，**不许猜**。
6. 只改白名单文件；需要动黑名单才能完成 → 停手回报。
7. 收口：一次卡一提交；**只 `git add` 白名单文件**（禁止 `git add .` / `-A`）。
8. 硬规则：不破坏既有契约语义；不由模型决定门控；隐私字段不进指标；不放松 claim-evidence 校验；
   无网关时不得声称 JSON mode 已实测；不打 `dist/`。
9. 行号漂移：按符号名定位，行号只当入口。
10. 停手条件见 §1；命中即停手回报，不自行拍板。
11. 状态陈述必须与真实工具调用对齐：没跑过的命令不得写成「已跑/已通过」。
