# 2026-12-08 代码 ↔ 设计文档一致性审查

> 范围：`c5eec2f..HEAD`（5 个提交，94 个文件，+7823/−1031），重点为身份收敛、旧链路删除、
> 权威目录存在性问答、评测/CI/部署资产。
> 方法：以 `docs/DESIGN.md`、`docs/AI_SERVICE.md`、`docs/FEATURES.md`、`README.md`、`AGENTS.md`
> 的**当前态陈述**为基准，逐条对照源码、配置模板与工作流；历史 `discuss/`、`review/` 与
> HANDOFF 中带日期的轮次记录不作为基准。
> 限制：未连接真实 PostgreSQL / Milvus / 飞书 / 权威目录，未重新执行 CI；本文只判断
> 文档与代码的一致性，不重复评估业务正确性。

## 1. 结论摘要

本轮代码质量整体收敛良好：身份已唯一化为 JWT、旧 AnswerService/placeholder 链路删除干净、
存在性问答的固定模板与共享校验双端一致、E1–E5 整改有落地证据。

发现 **7 项一致性问题，均为「文档落后于代码」，未发现「代码违反设计约束」的行为缺陷**：

- **2 项组件表过时**：DESIGN §3.2 仍把已删除的 `services/answer` 与旧检索/模型 provider 列为现有组件。
- **1 项状态冲突（影响最大）**：README、FEATURES、DESIGN 四处仍称 CI/L1「尚未实际执行」，
  与 HANDOFF 记录的 2026-12-08 实跑通过直接矛盾。
- **2 项数据模型章节缺失**：DESIGN §6 未收录 `PLATFORM_API`、`EvidenceKind`/`CATALOG_COVERAGE`。
- **2 项评测口径与落地缺口**：版本锁退出码只由工作流前置步骤保证；§14.5 要求的 L3 定期任务未建。

## 2. 变更意图（推断）

作者意图是完成 2026-12-07 审查报告的 D1–D5 + E1–E5 裁决：**删兜底、收敛唯一链路、
新增权威目录驱动的确定性存在性回答**，并把 CI/部署资产补齐。代码侧执行到位；
文档侧只在 `AI_SERVICE.md`、`HANDOFF.md` 做了较完整的同步，`DESIGN.md` 的组件表、
数据模型与评测现状三处未同步。

## 3. 变更与文档同步路径

```mermaid
flowchart TB
    A[2026-12-07 审查裁决 D1-D5 / E1-E5] --> B[代码整改]
    B --> B1[身份: 仅 Bearer JWT]
    B --> B2[删除 AnswerService / placeholder]
    B --> B3[新增 EXISTENCE + CATALOG_COVERAGE]
    B --> B4[CI matrix + 发布包 + verify.sh]

    B --> C[文档同步]
    C --> C1[AI_SERVICE.md 已同步]
    C --> C2[HANDOFF.md 已记录 CI 实跑]
    C --> C3[DESIGN 组件表 未同步]
    C --> C4[DESIGN 数据模型 未同步]
    C --> C5[README/FEATURES/DESIGN 评测状态 未同步]

    C3 -.-> D1[F1/F2 仍列已删除组件]
    C4 -.-> D2[F4/F5 枚举缺 PLATFORM_API 与 CATALOG_COVERAGE]
    C5 -.-> D3[F3 CI 状态三处冲突]

    style B fill:#c8e6c9,color:#1a5e20
    style C1 fill:#c8e6c9,color:#1a5e20
    style C2 fill:#c8e6c9,color:#1a5e20
    style C3 fill:#ffcdd2,color:#b71c1c
    style C4 fill:#ffcdd2,color:#b71c1c
    style C5 fill:#ffcdd2,color:#b71c1c
    style D1 fill:#fff3e0,color:#e65100
    style D2 fill:#fff3e0,color:#e65100
    style D3 fill:#fff3e0,color:#e65100
```

## 4. 问题清单

| 编号 | 级别 | 问题 | 建议 | 位置 |
| --- | --- | --- | --- | --- |
| F1 | 中 | 组件表仍列已删除的 `services/answer` | 改为 `services/run` + AI-Service 落库路径，或删除该行 | [DESIGN.md:90](../docs/DESIGN.md#L90) |
| F2 | 中 | `infrastructure` 行仍写「旧检索/模型 provider」 | 改为「数据库会话与连接」，删除旧 provider 描述 | [DESIGN.md:96](../docs/DESIGN.md#L96) |
| F3 | 中 | 四处文档称 CI/L1 未实跑，与 HANDOFF 实跑记录冲突 | 统一为「2026-12-08 已实跑通过」并附 run 链接 | [README.md:58](../README.md#L58)、[FEATURES.md:75](../docs/FEATURES.md#L75)、[DESIGN.md:729](../docs/DESIGN.md#L729)、[DESIGN.md:983](../docs/DESIGN.md#L983) |
| F4 | 中 | `KnowledgeSourceType` 枚举与知识源表缺 `PLATFORM_API` | §6.3 与 §7.2 补 `PLATFORM_API`（权威目录只读来源） | [DESIGN.md:540](../docs/DESIGN.md#L540)、[DESIGN.md:636](../docs/DESIGN.md#L636-L641) |
| F5 | 中 | DESIGN §6 未记录 `EvidenceKind` / `CATALOG_COVERAGE` | §6.3 新增 EvidenceKind 行，注明否定证据语义 | [DESIGN.md:523](../docs/DESIGN.md#L523-L540) |
| F6 | 低 | 「版本锁缺失 → 退出码 2」实际由工作流前置步骤保证，脚本自身仅警告 | 脚本在 `reproducible=false` 时返回 2，与文档口径对齐 | [check_retrieval.py:234](../datasets/scripts/check_retrieval.py#L234-L240) |
| F7 | 低 | §14.5 要求 L3 定期任务并归档，实际无 L3 工作流 | 明确标注为未落地缺口，或补 `schedule` 工作流 | [DESIGN.md:1042](../docs/DESIGN.md#L1042) |

## 5. 逐项证据

### F1 `services/answer` 已不存在

- 文档：[DESIGN.md:90](../docs/DESIGN.md#L90) — `| services/answer | 检索 → 生成 → 校验 → 落库回答消息与引用 |`
- 代码：`feature_assistant/services/` 现有 16 个模块，无 `answer.py` / `answer_service.py`；
  `9b03c48` 删除 `answer_service.py`、`infrastructure/model_client.py`、`infrastructure/retrieval.py`。
- 影响：维护者按组件表找入口会扑空；实际落库在 `services/run_service.py`（`finish_attempt`）。

### F2 infrastructure 描述过时

- 文档：[DESIGN.md:96](../docs/DESIGN.md#L96) — 「数据库及 Session 侧旧检索/模型 provider；当前主生成链路使用 AI-Service」
- 代码：`feature_assistant/infrastructure/` 仅剩 `db.py`。
- 影响：与 F1 同源，属同一次删除未回写。

### F3 CI 状态三处冲突

- 文档（四处）：
  - [README.md:58](../README.md#L58) — 「CI 工作流已添加……但**尚未实际执行验证**」
  - [FEATURES.md:75](../docs/FEATURES.md#L75) — 「已添加；GitHub Actions **未实际运行**，L1 自托管 runner 未验证」
  - [DESIGN.md:729](../docs/DESIGN.md#L729) — 「CI 工作流已添加但**尚未实际执行**」
  - [DESIGN.md:983](../docs/DESIGN.md#L983) — L1 现状「已有；**自托管门禁未实跑**」
- 事实：[HANDOFF.md:686](../docs/HANDOFF.md#L686-L692)（提交 `c46c642`）记录 2026-12-08
  CI 六个 matrix 组合全绿、L1 在自托管 runner 上 success，并附
  run `48004960145` / `48004960188`。
- 影响：同一项目的现行文档对门禁是否生效给出相反结论，属最容易被外部误读的一项。

### F4 `PLATFORM_API` 未进入数据模型章节

- 文档：[DESIGN.md:540](../docs/DESIGN.md#L540) — `KnowledgeSourceType` 仅
  `FEISHU_DOC / TICKET / CODE / SQL / MANUAL`
- 代码：[enums.py:127](../feature_assistant/models/enums.py#L127) — 新增
  `PLATFORM_API = "PLATFORM_API"`（权威特征平台只读接口）
- 同类遗漏：§7.2 知识源表（[DESIGN.md:636](../docs/DESIGN.md#L636-L641)）也未列该来源。
- 影响：存在性否定证据的 `source_type=PLATFORM_API` 在数据模型章节无出处，只能去 AI_SERVICE.md 查。

### F5 `EvidenceKind` / `CATALOG_COVERAGE` 未进入 §6

- 代码：[agent.py:161](../ai_service/contracts/agent.py#L161-L165) — `EvidenceKind` 含
  `CATALOG_RECORD`、`CATALOG_COVERAGE`
- 已同步：[AI_SERVICE.md:129](../docs/AI_SERVICE.md#L129) 记录新增 `EvidenceKind.CATALOG_COVERAGE` 与 `Aspect.EXISTENCE`
- 缺失：`DESIGN.md` §6（371–620 行）全文未出现 `EvidenceKind`，§6.3 枚举表也无该行。
- 影响：`citations.evidence_kind` 是既有列且新增了取值，数据模型章节应交待其语义与「不支撑非 EXISTENCE claim」的约束。

### F6 版本锁退出码口径

- 文档：[DESIGN.md:1055](../docs/DESIGN.md#L1055) — 「版本锁缺失时该工作流以退出码 2 失败」
- 代码：[check_retrieval.py:234](../datasets/scripts/check_retrieval.py#L234-L240) —
  `reproducible=false` 时只 `print` 警告，最终 `return 1 if failed or errored else 0`
- 工作流：`.github/workflows/eval-l1.yml` 的「校验版本锁配置」步骤在环境变量为空时 `exit 2`，
  该步骤检查的是 `FEATURE_CHUNKS_COLLECTION` / `FEATURE_SOURCE_VERSION`，**不检查报告内的 `version_lock`**
- 影响：经工作流触发时结论成立；但单独运行脚本时会出现「报告不可复现却退出码 0」，
  与 §14.4「不得把不可复现报告当回归结论」的意图存在缝隙。

### F7 L3 定期任务未落地

- 文档：[DESIGN.md:1042](../docs/DESIGN.md#L1042) — 「L3 不进阻塞门禁，但必须有**定期任务**跑并归档报告，失败通知到人」
- 现状：`.github/workflows/` 仅 `ci.yml`（ruff/pytest/L2）与 `eval-l1.yml`（push/每日/手动），
  无 L3 端到端任务；§14.1 已把 L3 标为「缺失」。
- 判定：不是被悄悄忽略，而是「规范已定义、能力未建」；建议在 §14.5 明确写成未落地缺口，避免读者以为有定时 L3。

## 6. 已核对一致（排除项）

以下高风险面已逐项比对，**未发现文档与代码冲突**：

| 面 | 核对结论 |
| --- | --- |
| 身份 fail-closed | DESIGN §8 与 `settings.py:160-183`、`app.py:46` 一致；JWT_SECRET 全环境非空、生产禁签发 |
| 模型必需项 | DESIGN §7.4/§9 与 `ai_service/settings.py:87-92` 一致，placeholder 已无 |
| 指标全集与维度 | DESIGN §13.3.2 列的 18 个计数 + 5 个时延 + 3 个比率，代码均有对应埋点；标签白名单一致 |
| Prometheus 导出 | 计数器 `_total`、数值 `_count/_sum`、不导出 min/max 与比率，与 §13.3.3 一致 |
| 事件契约 | DESIGN §13.2 列出的 9 个 `AgentEventType` 与代码完全一致，payload 经 `bound_event_payload` 出口 |
| L2 评测 | `tests/test_catalog_eval.py` 确有 C01–C10，与 §14.1 描述一致 |
| 版本锁字段 | `not_applicable` 常量与 §14.4 第 5 条一致，字段未省略 |
| 上下文组装 | 最近 10 个轮次（`run_service.py:464`）+ 最多 20 条历史（`execution.py:20`）与 §7.3 一致 |
| 执行租约 | `max(RUN_LEASE_SECONDS, AGENT_RUN_BUDGET_SECONDS + 30)` 与 §10 一致 |
| CLOSED 终态 | 状态机无 CLOSED 出边，提示统一为「新建工单群或联系值班」，与 §6.4/§10 一致 |
| 定性回答约束 | 澄清只接受固定文案（`claims.py:402-414`），Driver 自由串已在白名单内 |
| 部署模板 | 三个 env 模板均无 `AUTH_MODE`/`MODEL_PROVIDER`，且含 `JWT_SECRET`/`MODEL_*`/`INTERNAL_SERVICE_TOKEN` |

## 7. 建议处置顺序

1. **F3**（半小时）：四处措辞统一，附 HANDOFF 的 run 链接；这是对外可验证的门禁结论。
2. **F1/F2**（半小时）：修正 §3.2 组件表两行，避免维护者按图索骥失败。
3. **F4/F5**（半小时）：§6.3 补 `PLATFORM_API` 与 `EvidenceKind` 行，§7.2 补权威目录来源。
4. **F6**（十分钟）：脚本在 `reproducible=false` 时返回 2，与 §14.5 口径对齐。
5. **F7**（决策项）：明确写成未落地缺口，或另立 L3 评测任务。

以上 1–4 均只改文档或一行返回值，不触及业务逻辑；F7 需要产品侧决定是否投入 L3。

## 8. 处理结果（2026-12-08 追加，不改写以上原始发现）

用户裁决：F1–F6 全部修复，F7 补一个 L3 定期工作流。实施记录见
[20261208-l3-replay-gate-and-doc-sync.md](../discuss/20261208-l3-replay-gate-and-doc-sync.md)。

| 项 | 状态 | 处理与剩余验收 |
| --- | --- | --- |
| F1 | 已修复 | DESIGN §3.2 删除 `services/answer` 行；`services/run` 补 `finish_attempt` 落库职责；新增 `services/agent_client` 行 |
| F2 | 已修复 | `infrastructure` 行改为「数据库会话与连接」，明确旧 provider 已全部迁至 AI-Service |
| F3 | 已修复 | README、FEATURES、DESIGN §9 与 §14.1 统一为「2026-12-08 实跑通过」，并写明 L3 每日定时 |
| F4 | 已修复 | DESIGN §6.3 `KnowledgeSourceType` 补 `PLATFORM_API`；§7.2 补「权威特征目录」行与 `source_ref/doc_version` |
| F5 | 已修复 | DESIGN §6.3 新增 `EvidenceKind` 行，注明 `CATALOG_COVERAGE` 只支撑否定 `EXISTENCE` |
| F6 | 已修复 | `check_retrieval.py` 在 `reproducible=false` 时返回 2；空白串也按缺失处理（实测 `RETURN 2`） |
| F7 | 已实现 | 新增 `datasets/l3/agent_replay_cases.jsonl`（6 条）、`datasets/scripts/check_agent_replay.py`、`.github/workflows/eval-l3.yml`（每日 03:10 UTC / 手动，归档 `last_l3_report.json`）；DESIGN §14.1/§14.5 同步 |

**验证边界**：本地 L3 回放 6/6 PASS、`ruff check ai_service feature_assistant tests datasets` 通过、
manifest 与 workflow YAML 解析通过。未执行 GitHub Actions 上的 `eval-l3` 首跑，
未连接真实模型/目录；L3 通过不代表线上质量结论。

