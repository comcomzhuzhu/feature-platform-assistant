# S6：结构化 SOP 字段生产与渲染双路径

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §8；
> 任务卡：[20261210-task-card-s6-gate-wiring-and-sop-evidence.md](20261210-task-card-s6-gate-wiring-and-sop-evidence.md)。
> 本卡只做纯代码：`LocalSopSource` 填充结构化 SOP 字段，renderer 优先结构化、缺失回退 snippet。
> **不做门控接线**（用户裁定：当前所有渠道/人群/时段均可用）；`precondition_gate` 扩展点保留不动。

## 1. 开卡记录

| 项 | 值 |
| --- | --- |
| `git status --porcelain` | 非空（其他会话改动，未触碰）：`.gitignore`、`README.md`、`deploy/DEPLOY.flat.md`、`deploy/build_package.py`、`deploy/knowledge_base/start_rag_windows.py`、`pyproject.toml`；未跟踪 `deploy/knowledge_base/kb_src/`、`deploy/package.ps1`、`discuss/20261209-vendor-kb-retrieval.md` |
| `git rev-parse HEAD` | `78b9c632e30a0425edd4462f2810ddcbc923c388` |
| 基线 ruff | `All checks passed!` |
| 基线 pytest | `524 passed, 2 warnings in 31.71s` |

## 2. 待裁定项决策

| 编号 | 选择 |
| --- | --- |
| §6-1 渲染双路径优先级 | **A 结构化字段存在时优先；缺失回退 snippet 解析** |
| §6-2 结构化与 snippet 不一致 | **A 结构化字段为准，诊断记录 `sop_inconsistent=true`** |

门控接线：**不做**。`StaticSignalProvider.precondition_gate` 与
`policy/precondition.py` 保留为未启用扩展点；`app.py` 未传规则函数，`precondition_blocked`
恒为 `False`，不存在任何运营规则。

## 3. T1 结构化字段生产

`ai_service/execution/sop_source.py` 的 `LocalSopSource._evidence()` 现在填充：

`sop_scenario` / `owner_role` / `entry_url` / `required_fields` / `steps` /
`prerequisites` / `sop_status` / `sop_trust`，全部来自 `datasets/sop/feature_platform_sop.jsonl`；
`snippet` 保留（向后兼容，S2 渲染与审计仍可用）。

未改 `Evidence` 字段定义，未给 Evidence 增加 `trust` / `visibility`。

## 4. 渲染双路径

`ai_service/render/renderer.py`：

- `_has_structured_sop(evidence)`：任一结构化字段非空即走结构化路径；
- `_sop_sections_from_evidence(evidence)`：把字段转成固定标签（前置条件/必填项/步骤/入口链接/负责人角色）；
- 标题：契约没有 title 字段，仍从 `snippet` 的 `标题：` 取；缺失时用 `source_id` 兜底；
- `_safe_sop_url`：只展示 http(s) 链接；
- `_sop_inconsistent(evidence, snippet_sections)`：结构化字段与 snippet 同时存在且
  前置条件/必填项/步骤/入口链接不一致时置 `true`，渲染仍以结构化字段为准；
- 诊断新增 `sop_source`（`structured` / `snippet`）与 `sop_inconsistent`。

S2 既有路径：无结构化字段的 `SOP_RECORD` 仍走 `snippet` 解析/编号，断言不变。

## 5. 测试

新增 `tests/test_sop_structured_evidence.py`，**5 passed**：

| 测试 | 覆盖 |
| --- | --- |
| `test_local_sop_evidence_populates_structured_fields` | 本地手册产出的 SOP_RECORD 字段与 jsonl 一致，snippet 保留 |
| `test_renderer_prefers_structured_fields_when_present` | 结构化优先；旧 snippet 内容不出现；`sop_inconsistent=true` |
| `test_renderer_falls_back_to_snippet_when_structured_missing` | 无结构化字段时回退 snippet 解析 |
| `test_renderer_structured_without_title_falls_back_to_source_id` | 无 snippet 标题时用 source_id 兜底 |
| `test_structured_fields_remain_optional_for_existing_evidence` | 既有证据不带字段仍可渲染 |

回归：

- `tests/test_sop_handbook.py` + `tests/test_render_target.py` + 新增测试：**47 passed**；
- `SOP_NOT_FOUND`、S2 渲染标题/必填项/步骤/飞书链接断言全部通过；
- 非 SOP 证据携带 SOP 字段的契约拒绝由 S3 测试继续覆盖。

## 6. 交付门禁

- `ruff check feature_assistant ai_service tests datasets`：`All checks passed!`
- `pytest -q`：`529 passed, 2 warnings in 32.31s`（基线 524 + 新增 5）

## 7. 哈希

| 文件 | SHA-256 |
| --- | --- |
| `ai_service/execution/sop_source.py` | `dd7bf91ed1151ac9aa20ab3197c2ff374c96c5f0e9cb960731bebdd4407fadd1` |
| `ai_service/render/renderer.py` | `2023062efc8df416c31e0e73eaa20d948e34548a63a316d9d7c3d3f71085ac3d` |
| `tests/test_sop_structured_evidence.py` | `26ef5569d0bf92d4b865ac42bd070cc51e427c90d30ffbc40bd3b76213438e6e` |

不可改文件复核：`ai_service/contracts`、`understanding`、`policy`、`tools`、`runtime`、
`app.py`、`datasets` 无 diff；README 等他人改动未触碰。

## 8. 未验证项与下一卡

1. **门控未接线**：按用户裁定保留扩展点，未配规则；未来有需求另行开卡。
2. 标题仍从 snippet 取（Evidence 契约无 title 字段）；若后续要完全结构化，需另评估契约扩展。
3. 结构化与 snippet 不一致只有诊断 `sop_inconsistent`，没有告警/拦截。
4. 真实 SOP KB 未接入；`tools/rag.py` 的 `sop_mode` 分支仍存在但 SOP 执行路径不再调用，
   本卡未清理（属 tools 黑名单）。
5. 未做真实模型/端到端联调；渲染输入为构造/本地手册证据。
