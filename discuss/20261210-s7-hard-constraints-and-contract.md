# S7：硬约束缺口与契约一致性

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §1（硬约束 2）、§4.3（Evidence）、§8（生成与校验）；
> 任务卡：[20261210-task-card-s7-hard-constraints-and-contract.md](20261210-task-card-s7-hard-constraints-and-contract.md)。
> 结论：**T1–T4 全部完成**；未改 R1 冻结契约既有字段语义，未清理死代码，未补测试缺口之外的内容，未改文档口径与部署配置。

## 1. 开卡记录

| 项 | 值 |
| --- | --- |
| `git status --porcelain` | 非空（其他会话改动，未触碰）：`.gitignore`、`README.md`、`deploy/DEPLOY.flat.md`、`deploy/build_package.py`、`deploy/knowledge_base/start_rag_windows.py`、`pyproject.toml`；未跟踪 `deploy/knowledge_base/kb_src/`、`deploy/package.ps1`、`discuss/20261209-vendor-kb-retrieval.md` |
| `git rev-parse HEAD` | `a870f7cb7ecae7fcb4f0bc30cc16c1c42c0b2b47` |
| 基线 ruff | `All checks passed!` |
| 基线 pytest | `529 passed, 2 warnings in 37.80s` |

卡内 §6 三项均采用推荐项，未触发停手：

1. `sop_inconsistent` → **A 仅告警**（指标计数 + 诊断，不拦截）；
2. Markdown 禁止范围 → **A 最小集合**（标题/列表/链接/代码围栏 + 引用标记）；
3. `CONTRACT_VERSION` → **A 统一为 `2026-12-10`**（`contracts/common.py` 为唯一真源）。

## 2. T1 生成层禁止项 + renderer 兜底剥离

改动：

- `ai_service/execution/generation.py`：`_FORBIDDEN_CLAIM_PATTERNS` 新增两类：
  - `CITATION_MARKER`：`\[\s*S\s*(?:#|\d+)\s*\]`（大小写不敏感），拒绝模型自造 `[S9]`、`[S#]`；
  - `MARKDOWN`：代码围栏 ` ``` `、行首标题 `^#{1,6}\s+`、链接 `[文本](目标)`、行首列表 `^\s*[-*+]\s+`。
- `ai_service/render/renderer.py`：新增 `_strip_model_markup()`，在 `_claims()` 拼接前剥离
  `[S#]`/`[S\d+]`、代码围栏、标题前缀、列表前缀、链接语法（保留链接文本）；
  剥离后为空的 claim 按丢弃处理并计入 `dropped_claims`。

验收对照：

| 断言 | 结果 |
| --- | --- |
| 模型写 `[S9]` / `[S#]` → 生成层拒绝（repair 1 次，仍失败为 `FORBIDDEN_CONTENT`） | `test_generation_rejects_citation_markers_and_markdown`（6 组）、`test_generation_fake_citation_survives_repair_as_failure` |
| 绕过生成层时 renderer 输出不含模型自造标记 | `test_renderer_strips_model_authored_citation_markers` |
| 合法 `[S1]` 仍由 renderer 生成，既有引用断言不回归 | 既有 `tests/test_render_target.py`、`test_agent_runtime_target.py` 全绿 |
| 不误伤 `[注]`、`[0, 1]` 等正常方括号 | `test_renderer_preserves_non_citation_brackets` |

## 3. T2 CONTRACT_VERSION 单一真源

- 真源：`ai_service/contracts/common.py` 的 `CONTRACT_VERSION = "2026-12-10"`（未改值）；
- `ai_service/__init__.py` 改为 `from ai_service.contracts.common import CONTRACT_VERSION` 再导出；
- 全仓核对：`feature_assistant/**` 与 `ai_service/**` 无 `2026-12-08` 残留；
  `ai_service/**` 内 `CONTRACT_VERSION =` 定义仅 `contracts/common.py` 一处
  （由 `test_contract_version_has_single_definition` 静态断言）。

## 4. T3 Evidence.title

- `ai_service/contracts/evidence.py`：新增 `title: str | None = Field(default=None, max_length=255)`；
  与既有 SOP 结构化字段一致，仅 `SOP_RECORD` 可携带（非 SOP 携带即校验失败）；
  缺省 `None`，旧 payload 反序列化不变。
- `ai_service/execution/sop_source.py`：`_evidence()` 填充 `title=record.title`。
- `ai_service/render/renderer.py`：
  - 结构化分支优先 `record.title`，缺失回退 snippet 解析出的标题，再回退 `source_id`；
  - snippet 分支若 `record.title` 存在则覆盖解析标题；
  - `_sop_inconsistent()` 增加标题一致性比对（title 与 snippet 标题同时存在才比较）。

验收对照：`test_sop_evidence_fills_title_from_handbook`、`test_evidence_title_is_optional_and_bounded`、
`test_non_sop_evidence_rejects_title`、`test_renderer_prefers_structured_title_over_snippet`、
`test_renderer_falls_back_to_snippet_title_when_title_missing`；S6 既有 5 条渲染断言全绿。

## 5. T4 sop_inconsistent 指标（仅告警）

- `ai_service/render/renderer.py`：结构化分支检测到不一致时 `metrics.incr("agent_sop_inconsistent")`，
  导出为 `agent_sop_inconsistent_total`（无标签、进程内计数）；
- 策略：**仅告警**，继续按结构化字段渲染并保留 `diagnostics["sop_inconsistent"]=true`，不拦截。

验收对照：`test_sop_inconsistent_increments_metric_without_blocking`、
`test_consistent_sop_does_not_increment_metric`。

## 6. 改动文件与 SHA256（实测）

| 文件 | SHA256 |
| --- | --- |
| `ai_service/__init__.py` | `050409d6e6e526bbe040c659f5ed7e283f8b8b1234578068618de5c01fbe4d66` |
| `ai_service/contracts/evidence.py` | `a36470be1eab2330939183d5ecfbd31e1188ea740a9dd9b0a7ee3b3536d957ce` |
| `ai_service/execution/generation.py` | `8a17c1c81bc48f98dec884c56e4a81d34106a43b1aede86dcf63b3c32df683c9` |
| `ai_service/execution/sop_source.py` | `0b658300d35456b0f39d71bacf36ba21005ecba6d65b9d3b55a3f665866905f2` |
| `ai_service/render/renderer.py` | `75e5f033492725ed3b8b2197e3613372e12d569ff6de62c12b6b0b4603402004` |
| `tests/test_hard_constraints_and_contract.py` | `941fea83c2f1af7c13f3e64fb4ee45b41fd7ab5253fb595e3bccc9cc3ee00af8` |

未改动（`git status` 核对无变化）：`ai_service/contracts/{request,plan,understanding,claim,outcome,event,response}.py`、
`ai_service/policy/**`、`ai_service/understanding/**`、`ai_service/tools/**`、
`ai_service/verification/**`、`ai_service/runtime/**`、`ai_service/app.py`、`datasets/**`、`feature_assistant/**`。

## 7. 测试与门禁

- 新增 `tests/test_hard_constraints_and_contract.py`：13 个测试函数（含参数化共 19 例）；
- 全量 `pytest -q`：`548 passed, 2 warnings in 32.79s`（529 + 19，无 failed）；
- `ruff check feature_assistant ai_service tests datasets`：`All checks passed!`。

## 8. 未验证项

1. 生成层新增禁止项对真实模型输出的误杀率未评估（无真实模型/金标；仅 mock transport 断言）；
2. `agent_sop_inconsistent_total` 未接 Prometheus（S5 T3 遗留：本机无 Prometheus/promtool）；
3. `Evidence.title` 经 Session 侧落库/重导出的端到端链路未联调（T1 属 S5，仍 BLOCKED）；
4. SOP 数据仍为 `datasets/sop/feature_platform_sop.jsonl` 占位手册，真实 KB 未接入。

## 9. 卡间交接

1. **S8（死代码清理）可开始**：`ai_service/tools/rag.py` 的 `sop_mode` 分支仍未清理；`ai_service/__init__.py` 的重复常量已消除。
2. **S9（测试补齐）范围**：真实模型输出误杀率、指标接入告警线、Session 侧 `title` 透传可纳入。
3. **S10（文档同步）**：`docs/agent-runtime-selection.md` §4.3「已知缺口：无 title」与 §8「生成层本地校验拒绝项」「R5 遗留仍缺 title」已于本卡落地，需在原地更新；`docs/AI_SERVICE.md` 同步新增禁止项、title、指标。
