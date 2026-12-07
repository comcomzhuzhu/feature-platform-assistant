# 评测系统评审与规范（2026-12-07）

> 性质：现状评审 + 规范设计。本轮**未改代码**。
> 规范化结论已固化到 `docs/DESIGN.md` §14；待办已登记到 `docs/HANDOFF.md`。
> 评审依据：`datasets/`、`tests/`、`feature_assistant/services/eval_candidate_export.py`
> 当前代码，以及 `datasets/manifest.json`、`.trae/specs/feature-knowledge-rag/spec.md`。

## 1. 范围

| 纳入 | 不纳入 |
| --- | --- |
| 评测分层（L1 检索 / L2 权威目录 / L3 Agent 端到端 / L4 SOP） | 具体基线数值与阈值（需真实样本后设定） |
| 指标定义、判定口径、退出码 | 外部评测框架选型结论 |
| 数据集来源、脱敏、版本锁与可复现 | 人工标注流程的排期 |
| CI 接入方式 | 标注平台建设 |

## 2. 现状：已实现

| 能力 | 证据 |
| --- | --- |
| 检索层结构化断言评测器 | `datasets/scripts/check_retrieval.py`（26 条用例：24 normal + 2 adversarial） |
| 检索层问题级冒烟评测器 | `datasets/scripts/smoke_retrieval.py` + `datasets/expected/smoke_questions.jsonl`（25 条） |
| 最近一次冒烟结果 | `datasets/expected/last_smoke_report.json`：25 条 → 23 passed / 0 failed / 0 errored / 2 observed，集合 `kb_feature_chunks_evidence_20261205` |
| 数据集构建与导入脚本 | `datasets/scripts/build_dataset.py`、`datasets/scripts/import_features.py` |
| 数据政策与导入契约 | `datasets/manifest.json`（`source_policy`、`import_contract`、`layered_design`） |
| 失败轨迹脱敏导出 | `feature_assistant/services/eval_candidate_export.py` + `feature_assistant/cli/export_eval_candidates.py` |
| 双端契约 golden fixture | `tests/fixtures/agent_contract_golden.json`（`tests/test_agent_contracts.py` 往返断言） |
| 单元/集成测试 | `tests/`（Agent 契约、Driver、工具、目录、SOP 渲染、RAG 检索等） |

### 2.1 当前判定维度

- `check_retrieval.py`：`min_hits` / `max_hits`、`snippet_contains`、`identities` / `forbid_identities`、
  `status_present` / `forbid_status_present`、`forbid_keys`、`all_resources_in`、`all_domains_in`、
  `candidate_status`、`resolution_states`，另有 `observe_only` 只观察不判定。
- `smoke_retrieval.py`：`expect_any_key` / `expect_all_keys`、`min_distinct_resources`。
- 退出码：0 全部通过；1 有失败或错误；2 请求/配置错误。

## 3. 现状：缺口

| 编号 | 缺口 | 证据 | 影响 |
| --- | --- | --- | --- |
| E-1 | **只覆盖检索层** | `check_retrieval.py` docstring：「只验证检索层，不经过 Session / AI-Service / 模型」 | 意图识别、工具选择、claim 校验、拒答/降级/转人工判定**零评测** |
| E-2 | **无 CI** | 仓库无 `.github/`、`.gitlab-ci.yml`、`azure-pipelines.yml`、`Makefile`、`.pre-commit-config.yaml`、`tox.ini` | 评测需人工起 `knowledge_base` 再跑 CLI；退出码不接任何流水线，回归无法防 |
| E-3 | **数据大部分合成** | `datasets/manifest.json` `source_policy`：仅 `00_uci_online_retail_fields.csv` 为公开字段字典（UCI, CC BY 4.0），其余全部合成，表名/负责人/ID 均虚构 | 23/25 通过率不代表真实召回质量；不能用它做上线结论 |
| E-4 | **无相关性阈值** | `manifest.json` `no_relevance_threshold`：「无关 query 也可能返回最近邻；空结果断言应使用不可能的 resource_ids」 | 真实「无此特征」判定不可测；合法否定结论无法评测 |
| E-5 | **质量指标只有文档没有代码** | Recall@k / 引用正确率 / faithfulness 仅见于 `.trae/specs/feature-knowledge-rag/spec.md` FR-20 与 `discuss/20261205-ai-agent-architecture-research.md`；代码无实现 | 无法量化回答质量与幻觉率 |
| E-6 | **不可复现** | 无模型版本锁、无集合版本锁（集合名靠人工约定）；`last_*_report.json` 为产物但仓库**未初始化 git**，产物与代码无法关联 | 两次结果不可比，回归不可追溯 |
| E-7 | **权威目录链路无评测用例** | `manifest.json` `layered_design.catalog`：`catalog_resolve_responses.json` 只是伪接口响应样例；`discuss/20261205-catalog-and-sop-implementation.md` §7 列的 C01–C10 未写入 `datasets/` | 已实现的合法否定/覆盖不足/404 不当否定口径无回归保护 |
| E-8 | **SOP 无评测** | `manifest.json` `layered_design.sop`：KB 尚无 `source_type=SOP`，种子 JSONL 无法导入当前 table 路径 | SOP 场景路由与模板渲染无评测 |
| E-9 | **真实样本未积累** | `docs/HANDOFF.md`：「积累 50–100 条后再做 Recall@5/引用正确性回放」 | 端到端质量基线不存在 |

## 4. 规范

### 4.1 分层（硬约束）

评测按四层组织，**每层独立判定、独立退出码**，不得跨层混算通过率。

| 层 | 对象 | 依赖 | 判定方式 | 现状 |
| --- | --- | --- | --- | --- |
| L1 检索 | `knowledge_base` `POST /retrieve` | 起 KB 服务 | 确定性断言（命中/过滤/歧义/冲突/状态） | 已有 |
| L2 权威目录 | `query_feature` 工具与目录适配器 | **无需真实后端**（用契约夹具） | 确定性断言（resolve/合法否定/覆盖不足/404 不当否定） | 缺失 |
| L3 Agent 端到端 | Session + AI-Service + 模型 | 固定模型版本 + 录制回放 | 意图分流、工具选择、claim 引用正确性、拒答/降级/转人工 | 缺失 |
| L4 SOP | SOP 集合 + 意图路由 + 模板渲染 | KB 支持 `source_type=SOP` | 场景路由正确、固定分节齐全、缺字段如实待确认 | 缺失 |

规则：**L1/L2 必须无模型依赖且可离线跑**（确定性、CI 门禁）；L3 允许依赖模型，但必须固定
模型与 prompt 版本，并对核心样本重复运行以暴露非确定性。

### 4.2 指标定义

| 指标 | 层 | 定义 | 判定 |
| --- | --- | --- | --- |
| Recall@k | L1 | 期望 key 出现在前 k 个 hit 中的用例占比 | 确定性 |
| 过滤正确率 | L1 | 禁止身份/越界 resource/越界 domain 未出现的用例占比 | 确定性 |
| 歧义判定正确率 | L1 | `resolution.state` 与候选状态符合预期 | 确定性 |
| 否定结论正确率 | L2 | 该否定的否定、不该否定的未否定（含 404/5xx 不当否定） | 确定性 |
| 覆盖不足降级率 | L2 | `complete=false` / `missing_partitions` 必然降级 | 确定性 |
| 工具选择正确率 | L3 | 意图 → 工具调用序列符合预期 | 录制回放 |
| claim 支持率 | L3 | 通过校验的 claim 占模型产出 claim 的比例 | 确定性（校验器输出） |
| 引用正确率 | L3 | claim 绑定的 citation 与人工金标一致 | 需人工金标 |
| 拒答/降级正确率 | L3 | 应拒答时拒答、不应拒答时不拒答 | 需人工金标 |
| 答非所问率 | L3 | 回答未覆盖问题要点 | 需人工金标 |

规则：
1. 指标**必须区分「确定性可判」与「需人工金标」**，不得把规则猜测写成人工标签。
2. 阈值必须在首批基线测出后设定，**禁止直接照搬外部项目数字**。
3. LLM 评分器只能作参考，不能替代人工金标与确定性安全测试。
4. 报告必须同时给出分母与失败用例明细，不允许只报一个百分比。

### 4.3 数据集规范

1. **来源标注强制**：每个数据文件必须在 `manifest.json` 标注 `public` / `synthetic`，
   合成数据不得用于上线质量结论。
2. **真实样本**：脱敏后进入 `datasets/`，人工补 `expected_answer` / `human_labels`，
   状态标记 `PENDING` → `LABELED`；未标注样本不参与通过率计算。
3. **相关性阈值**：必须显式定义「无关 query」的判定方式。在 KB 未提供阈值前，
   不得把「返回了最近邻」当作「命中」；空结果断言必须显式说明构造方式。
4. **版本锁**：评测报告必须记录 `collection`、`source_version`、模型名、`prompt_version`、
   `contract_version`；缺任一项的报告视为不可复现，不作回归结论。
5. **对抗集独立**：`adversarial` 用例（如同身份状态冲突）不与 normal 混算，
   单独集合、单独报告。

### 4.4 判定与退出码规范

1. 三态：`PASS` / `FAIL` / `OBSERVE`（只观察不判定）/ `ERROR`（请求或配置错误）。
   `OBSERVE` 不计入失败，但必须出现在报告里。
2. 退出码：0 全部非 observe 通过；1 有 FAIL 或 ERROR；2 配置/请求错误。
3. 报告必须落盘为 JSON，包含每条用例的 `id / scenario / status / failures / hit_count` 与
   `summary`，且 `summary` 分母口径与实际参与判定的用例数一致。
4. **禁止**把「未跑」「跳过」记为通过；未跑项必须在报告里显式列出。

### 4.5 CI 规范

1. L1 与 L2 必须进 CI 门禁：起 `knowledge_base`（固定集合）→ 跑 `check_retrieval.py`
   与 L2 用例 → 退出码非 0 即阻断。
2. L3 不进阻塞门禁，但必须有**定期任务**跑并归档报告，失败通知到人。
3. 门禁必须同时跑 `ruff` 与 `pytest`（当前 pytest 受沙箱限制，需在具备 PostgreSQL/迁移
   环境的 runner 上执行）。
4. 评测产物（`last_*_report.json`）应纳入版本控制或归档，使回归可追溯。

### 4.6 脱敏规范

- 导出真实轨迹必须脱敏：不得出现真实 app secret、API key、群 id、open_id / union_id、
  用户隐私与生产连接串。
- 导出只读，不触发 worker、重试、模型、RAG 或任何状态变更。
- 规则预分类只作**候选标签**，必须标 `PENDING`，不得当作人工标注或标准答案。

## 5. 落地顺序（建议）

| 序 | 事项 | 对应缺口 | 依赖 |
| --- | --- | --- | --- |
| 1 | 补 L2 权威目录评测用例（否定/覆盖不足/404 不当否定/证据合并） | E-1、E-7 | 无（可离线） |
| 2 | L1 评测接 CI 门禁（含 ruff + pytest） | E-2 | CI 环境 |
| 3 | 评测报告补版本锁字段（collection / model / prompt / contract） | E-6 | 无 |
| 4 | 定义并实现 L1 指标聚合（Recall@k、过滤正确率、歧义正确率） | E-5 | 3 |
| 5 | 积累真实脱敏样本并人工标注，目标 50–100 条 | E-3、E-9 | 生产只读权限 |
| 6 | 建 L3 端到端评测（录制回放 + 固定模型版本） | E-1、E-5 | 5 |
| 7 | KB 支持 `source_type=SOP` 后建 L4 评测 | E-8 | KB 改造 |

## 6. 限制与未验证

- 本轮未改代码，以上缺口均未修复；未新增任何评测用例。
- 未接入任何 CI；未跑过 `check_retrieval.py` / `smoke_retrieval.py`（需先起 `knowledge_base`）。
- `last_smoke_report.json` 为既有产物，本轮未重跑、未校验其时效性。
- 未做 Recall@k、引用正确率、faithfulness 等质量评测；无基线数值。
- 未使用 Ragas / DeepEval 等外部框架；`discuss/20261205-ai-agent-architecture-research.md`
  中的框架对比仅为调研结论，不构成本项目选型。
- `knowledge_base` 侧检索质量与集合状态不在本仓库范围内，未评审。
