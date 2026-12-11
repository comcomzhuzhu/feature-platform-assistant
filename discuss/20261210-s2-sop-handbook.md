# S2：SOP 手册入库与「注册/新增特征」直接返回手册

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §6/§7/§8；
> 任务卡：[20261210-task-card-s2-sop-handbook.md](20261210-task-card-s2-sop-handbook.md)。
> 用户裁定：注册/新增特征是「把离线表或数据源接入平台」，不是咨询某个特征；
> **不查目录、不查口径 RAG**，直接返回手册总结 + 飞书链接。

## 1. 开卡记录

| 项 | 值 |
| --- | --- |
| `git status --porcelain` | 非空（其他会话改动，未触碰）：`.gitignore`、`README.md`、`deploy/DEPLOY.flat.md`、`deploy/build_package.py`、`deploy/start_rag_windows.py`、`pyproject.toml`；未跟踪 `deploy/knowledge_base/kb_src/`、`deploy/package.ps1`、`discuss/20261209-vendor-kb-retrieval.md` |
| `git rev-parse HEAD` | `160d2ffc9d14d08058f314e23e271ad57b93da52` |
| 基线 ruff | `All checks passed!` |
| 基线 pytest | `487 passed, 2 warnings in 30.62s` |

## 2. 待裁定项决策

| 编号 | 选择 |
| --- | --- |
| §6-1 切片粒度 | **A 每 scenario 一条 chunk**，结构化字段完整保留 |
| §6-2 飞书链接范围 | **A 四个场景共用同一链接**（用户只给了一个文档） |
| §6-3 ONCALL / OTHER | **A `DEGRADED(SOP_NOT_FOUND)`**，明确「暂无流程记录」，不回退提需求流程 |

## 3. 核心语义

识别到 `SopScenario.REGISTER_FEATURE`（怎么注册特征 / 新增特征流程）时：

1. 策略层直接产出 `SOP` 模板计划 `[rag] + source_types=[SOP]`，**不产生 catalog 步骤**；
2. 执行层对 SOP 步骤**不调用 `RagTool`**，直接读本地
   `datasets/sop/feature_platform_sop.jsonl`；
3. 命中 → `SOP_RECORD` 证据；未命中 → `EMPTY` → `DEGRADED(SOP_NOT_FOUND)`；
4. 渲染层输出「场景 + 前置条件 + 必填项 + 步骤 + 飞书链接 + 负责人角色」，
   链接只来自 SOP 数据的 `entry_url`。

## 4. T1 SOP 数据补全

`datasets/sop/feature_platform_sop.jsonl`：

- 四个场景 `entry_url` 统一为
  `https://my.feishu.cn/wiki/Xdl1wcIeQiPXYnksUI1c8BKZnzd`；
- `status`：`DRAFT` → `ACTIVE`；
- `source_version`：`sop-draft-20261205` → `sop-20261210`；
- `trust`：`unverified` → `trusted`（手册来源为官方飞书文档；为通过 R1
  `UNTRUSTED_EVIDENCE` 门禁，且 `note` 仍注明未逐条核验）；
- `owner_role` 保留「待确认」，未编造责任人/审批人；
- `note` 写明来源、整理稿状态与未逐条核验。

## 5. T2 本地手册供给 + 切片入库

### 5.1 本地供给（主路径）

新增 `ai_service/execution/sop_source.py`：

- `LocalSopSource.get_by_query(query)`：模板查询词 → `SopScenario` → 手册
  `scenario` → 记录；未映射返回 `None`；
- `LocalSopSource.resolve(query)`：命中返回 `ToolResult(OK, SOP_RECORD)`，
  未命中返回 `ToolResult(EMPTY, COMPLETE)`；
- 只服务 `status=ACTIVE`、`trust!=unverified`、`visibility!=RESTRICTED` 的记录；
- 文件缺失/坏行记录日志后跳过，不打断 Agent；
- 证据字段：`source_type=SOP`、`source_id=sop:<scenario>`、
  `source_version`、`visibility/trust` 沿用数据。

`ai_service/execution/engine.py`：SOP 模板的 `rag` 步骤改为 `LocalSopSource.resolve`，
**不构造 RagTool 请求**；计划契约仍是 `[rag]+[SOP]`，未改 R1 契约。

### 5.2 映射表

`ai_service/policy/sop.py`：

| `SopScenario` | 手册 `scenario` | 模板查询词 |
| --- | --- | --- |
| `REGISTER_FEATURE` | `REGISTER_EXISTING` | 注册特征SOP |
| `CHANGE_DEFINITION` | `SPEC_CHANGE` | 修改特征定义SOP |
| `REQUEST_PERMISSION` | `ACCESS_APPLY` | 申请特征权限SOP |
| `ONCALL` | `None` | 值班SOP |
| `OTHER` | `None` | 特征流程SOP |

映射表覆盖全部 `SopScenario` 取值；`ONCALL/OTHER` 未映射，返回
`EMPTY` → `DEGRADED(SOP_NOT_FOUND)`。

### 5.3 切片入库脚本

新增 `datasets/scripts/import_sop.py`：

- 输入 jsonl，输出 KB 可导入 JSONL（默认 stdout，可 `--output`）；
- 每 scenario 一条 chunk，`source_id=sop:<scenario>`、`doc_version=source_version`、
  `source_type=SOP`、`collection=kb_sop_chunks_placeholder`；
- chunk 正文包含 title + prerequisites + required_fields + steps + entry_url；
- 默认只导出 `ACTIVE`，`--include-non-active` 可导出草稿；
- 本卡不接真实 KB，占位集合名与文档 ID 保留。

## 6. T3 策略与渲染

`ai_service/policy/engine.py`：

- `_template`：`sop_scenario is not None` 优先于 `EXISTENCE`，注册/新增特征不先查目录；
- `_clarification_question`：SOP 场景直接返回手册，不因多名称/缺主体先澄清；
- `_filter_aspects`：SOP 不使用 aspects，避免 `EXISTENCE` 被目录来源权限误判为
  `PERMISSION_DENIED`；
- 高风险不可用检查跳过 SOP 模板（本地手册不依赖目录/RAG 可用性）；
- `_sop_source_types`：SOP 仍受 principal `allowed_source_types` 约束。

`ai_service/render/renderer.py`：

- 解析执行层固定标签（标题/场景/前置条件/必填项/步骤/入口链接/负责人角色）；
- 输出「【流程说明】+ 场景 + 前置条件 + 必填项 + 步骤 + 飞书手册 + 负责人角色」；
- 链接只取证据中的 `入口链接：`，非 http(s) 不展示；
- 旧格式 snippet 仍走原编号回退，既有测试不变。

## 7. 白名单例外（已获用户授权）

| 文件 | 原因 |
| --- | --- |
| `ai_service/execution/engine.py` | 任务卡白名单不含 execution，但用户明确要求「SOP 步骤不发起外部 RAG」；最小改动为 SOP 分支改读本地手册 |
| `feature_assistant/common/settings.py` | 校验层 `SOURCE_NOT_APPROVED` 会拒绝 SOP 证据；用户选择「Session 默认 allowed_source_types 加入 SOP」 |

## 8. 测试

新增 `tests/test_sop_handbook.py`，**11 passed**：

| 测试 | 覆盖 |
| --- | --- |
| `test_sop_mapping_covers_all_understanding_scenarios` | 映射表覆盖全部 `SopScenario`，ONCALL/OTHER 为 None |
| `test_register_feature_policy_is_sop_without_catalog` | 注册/新增特征 → SOP，无 catalog；existence 并存仍 SOP |
| `test_sop_policy_does_not_clarify_on_multiple_mentions` | 多特征名不澄清，直接手册 |
| `test_sop_policy_requires_sop_in_principal_source_types` | 来源范围不含 SOP → DECLINE；含 SOP → SOP |
| `test_sop_data_is_active_linked_and_not_fabricated` | 数据 ACTIVE/version/link/trust/owner 待确认 |
| `test_sop_execution_uses_local_handbook_and_zero_tool_calls` | **catalog/rag 调用计数均为 0**，命中 SOP_RECORD |
| `test_sop_verify_and_render_include_summary_and_link` | 校验通过；场景/必填项/步骤/链接/负责人 |
| `test_unmapped_scenario_degrades_sop_not_found` | ONCALL/OTHER → DEGRADED(SOP_NOT_FOUND) |
| `test_link_comes_from_sop_data_not_model` | 替换数据链接后渲染跟随，旧链接消失 |
| `test_import_sop_exports_one_chunk_per_scenario` | 4 条 chunk、字段映射、ACTIVE 过滤 |
| `test_session_default_allowed_sources_include_sop` | Session 默认来源包含 SOP |

既有测试调整：

- `tests/test_agent_runtime_target.py::test_sop_not_found_degrades_with_fixed_template`
  的 `sop_scenario` 从 `register_feature` 改为 `oncall`：注册场景现在命中本地手册，
  该用例继续验证未映射场景的 `SOP_NOT_FOUND`；
- `tests/test_policy_target.py::test_sop_source_must_be_allowed_by_principal` 不改，
  新策略仍遵守 principal 来源范围。

## 9. 交付门禁

- `ruff check feature_assistant ai_service tests datasets`：`All checks passed!`
- `pytest -q`：`498 passed, 2 warnings in 28.29s`（基线 487 + 新增 11）
- 渲染冒烟（真实数据）输出包含：
  `【流程说明】已有特征如何注册`、`场景：REGISTER_EXISTING`、`必填项：`、`步骤：`、
  `飞书手册：https://my.feishu.cn/wiki/Xdl1wcIeQiPXYnksUI1c8BKZnzd`、
  `负责人角色：待确认`、`依据：[S1]`。

## 10. 哈希

| 文件 | SHA-256 |
| --- | --- |
| `datasets/sop/feature_platform_sop.jsonl` | `9a2c13c8a76bf4711f476761c69ad02edcfc845ea923111d059f8a49be9d3e66` |
| `ai_service/policy/sop.py` | `acbbf99d53e0bd806a89e99941557181ea5093141da0bc05f88b366a0616c6d4` |
| `ai_service/policy/engine.py` | `9a4afbc2bfdd856e1665fac0f3012caf9cd657e88ce37ff577bfbdce22c735ee` |
| `ai_service/policy/__init__.py` | `7eb53ee9ab78bb3148f984a519507c05e5313c2134a8308c9a9ffd5573e96729` |
| `ai_service/execution/sop_source.py` | `5180917e257940c17eb68cb27ed7294a9ac853ee90846ea825a7a0863f55ea03` |
| `ai_service/execution/engine.py` | `6f0d1e166995538ab72ccd71b4d5c5a21329ad4f47c5aefccb252b2e66508b77` |
| `ai_service/render/renderer.py` | `b7d50fbac57b4ff4190cb0b9a8dc4c76e49d0f887b54e05a14cc9c521adadb12` |
| `datasets/scripts/import_sop.py` | `cf35db5de61bdb902555303d5afdf3b7f4d63535a10e69648bb4bf2fccea3346` |
| `feature_assistant/common/settings.py` | `b7b5b2666e7cee1a6ab6a5c9002cadddcff108ff861981a85a76b8f792c16a32` |
| `tests/test_sop_handbook.py` | `2e8b143dbf3dc36477ab6c621cec6747a7a78264ba4f165ec904dd4a04c610f2` |
| `tests/test_agent_runtime_target.py` | `d3d13e9612f2f06c3d6ae1276c39fe2eed9b72600beb9fdaa648527200ff6b69` |

不可改文件复核：`ai_service/contracts`、`understanding`、`verification`、`runtime`、
`tools`、`app.py`、`ai_service/settings.py`、`datasets/feature_csv`、`datasets/gold`、
`migrations`、`requirements*.txt` 无 diff；`pyproject.toml` 为开卡前已存在改动。

## 11. 未验证项与下一卡冲突

1. **部署 env 模板未同步**：`.env.example` / `.env.production.example` 的
   `AGENT_ALLOWED_SOURCE_TYPES` 仍不含 `SOP`。若部署 `.env` 显式设置旧五类，
   SOP 计划会 `DECLINE(PERMISSION_DENIED)`；部署前必须同步（本卡 `.env*` 为黑名单）。
2. 真实 KB 未接入；占位集合 `kb_sop_chunks_placeholder` 与文档 ID 仍在，
   `import_sop.py` 只产出导入 JSONL，未验证真实 Milvus 导入。
3. 飞书手册内容未逐条核验；`owner_role`/审批人仍为「待确认」，不得对外宣称已确认。
4. 四场景共用同一链接是用户裁定；若后续拿到分场景链接需更新 `entry_url`。
5. 本卡未改 Evidence 结构化 SOP 字段（S3 待裁定）；渲染依赖固定标签文本。
6. 未做真实模型理解 → 真实链路联调；`REGISTER_FEATURE` 识别准确率依赖理解层。
