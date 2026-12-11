# S8：死代码与残留清理

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §3（模块与职责）、§7（工具）、§10（可观测）；
> 任务卡：[20261210-task-card-s8-dead-code-cleanup.md](20261210-task-card-s8-dead-code-cleanup.md)。
> 结论：**待清理清单 6 项全部处理**；只做删除与收敛，未改行为语义、未放宽既有断言、未新增接口、未同步文档（属 S10）、未补测试（属 S9）。

## 1. 开卡记录

| 项 | 值 |
| --- | --- |
| `git status --porcelain` | 非空（其他会话改动，未触碰）：`.gitignore`、`README.md`、`deploy/DEPLOY.flat.md`、`deploy/build_package.py`、`deploy/knowledge_base/start_rag_windows.py`、`pyproject.toml`；未跟踪 `deploy/knowledge_base/kb_src/`、`deploy/package.ps1`、`discuss/20261209-vendor-kb-retrieval.md` |
| `git rev-parse HEAD` | `33a56dda65b7e275c16e0bde3fd81ae4a2cd1aae` |
| 基线 ruff | `All checks passed!` |
| 基线 pytest | `548 passed, 2 warnings in 37.25s` |

卡内 §6 三项均采用推荐项，未触发停手：

1. 无消费者配置 → **A 删除**（同步删除对应 env 模板条目；仍有消费者的 env key 保留）；
2. `import_sop.py` → **A 保留脚本，删除对已删占位常量的引用**（改为脚本内 `DEFAULT_COLLECTION`）；
3. 测试文件重命名 → **A 重命名为与内容一致**。

## 2. 删除清单与 grep 复核

| 项 | 删除内容 | 全仓 grep 复核（删除前） | 连带修改 |
| --- | --- | --- | --- |
| SOP 死代码 | `ai_service/tools/rag.py` 的 `sop_mode` 分支、`SOP_COLLECTION_PLACEHOLDER`、`SOP_DOCUMENT_PLACEHOLDER`、`_to_evidence(..., sop_mode=)` 参数 | `sop_mode` 仅 `rag.py`；两个常量另见 `ai_service/tools/__init__.py`、`tests/test_tools_target.py`、`datasets/scripts/import_sop.py`（无其他生产消费者） | `tools/__init__.py` 移除两个再导出；`test_tools_target.py` 删除只测占位分支的 `test_sop_uses_placeholder_collection_and_sop_record` 与 import；`import_sop.py` 改用脚本内 `DEFAULT_COLLECTION = "kb_sop_chunks_placeholder"`（导出行为不变） |
| 从不 emit 的事件 | `ai_service/contracts/event.py` 的 `EventType.RETRIEVAL_FINISHED` | 无 emit 点；测试仅 `test_agent_target_contracts.py` 的事件集合断言 | 更新该断言集合（去掉 `RETRIEVAL_FINISHED`） |
| 无调用方方法 | `ai_service/cancellation.py` 的 `HttpLeaseChecker.is_cancelled`（含仅由其写入的 `self.reason` 属性）；`ai_service/observability/trace.py` 的 `TraceContext.log_fields` | `is_cancelled` / `log_fields` 在 `ai_service/`、`tests/`、`datasets/` 零调用；其余匹配仅为同名无关测试函数与历史文档 | 无 |
| 从不 observe 的指标 | `ai_service/observability/metrics.py` 的 `agent_model_call_seconds`、`agent_tool_seconds`（`HISTOGRAM_METRICS` 只保留 `agent_stage_seconds`） | 两名称无 `metrics.observe`；`agent_stage_seconds` 有 observe（保留），S7 的 `agent_sop_inconsistent` 有 incr（保留） | 无 |
| 无消费者配置 | `ai_service/settings.py` 删除 `ai_model_max_response_bytes`、`ai_model_json_mode_enabled`、`feature_qualifier_prefixes` 及 `feature_qualifier_prefix_set` 属性、`agent_run_budget_seconds`、`ai_service_request_timeout_seconds`、`ai_service_connect_timeout_seconds` | `ai_service/`、`tests/`、`datasets/` 无生产读取（`agent_run_budget_seconds` 仅被预算测试引用）；同名的 Session 侧 `feature_assistant/common/settings.py` 字段与 KB 的 `FEATURE_QUALIFIER_PREFIXES` 是**不同消费者**，不受影响 | `.env.example` / `.env.production.example` 删除 `AI_MODEL_MAX_RESPONSE_BYTES`、`AI_MODEL_JSON_MODE_ENABLED`；`test_contract_gaps_s3.py` 删除 `ai_model_json_mode_enabled` 断言与 import；`test_runtime_budget_settings.py` 的预算断言改用 `Settings().agent_run_budget_seconds`（同一 env key，断言不放宽） |
| 残留测试文件名 | `tests/test_understanding_shadow.py` | 无代码 import 该文件；仅历史 `discuss/` 提及 | `git mv` 为 `tests/test_understanding_main_chain.py`（内容已是主链路 LLM 理解） |

**保留的 env key（仍有消费者，不删）**：

- `AGENT_RUN_BUDGET_SECONDS`：Session `feature_assistant/common/settings.py` 与部署脚本消费；
- `AI_SERVICE_REQUEST_TIMEOUT_SECONDS` / `AI_SERVICE_CONNECT_TIMEOUT_SECONDS`：Session `agent_client` 消费；
- `FEATURE_QUALIFIER_PREFIXES`：knowledge_base（`deploy/knowledge_base/**`、`docker-compose.rag.yml`、`deploy/docker-compose.full.yml`）消费。

`ai_service/tools/__init__.py` 不在白名单列举中，但属于卡内 T2「无孤儿 import、无空 `__init__` 导出」的必要连带修改，且不在黑名单，已一并处理。

## 3. 删除后零引用 grep 结论

在 `ai_service/`、`tests/`、`datasets/` 对以下符号检索：**零引用**。

`sop_mode`、`SOP_COLLECTION_PLACEHOLDER`、`SOP_DOCUMENT_PLACEHOLDER`、`RETRIEVAL_FINISHED`（精确名）、
`is_cancelled`（方法名）、`log_fields`、`agent_model_call_seconds`、`agent_tool_seconds`、
`ai_model_max_response_bytes`、`ai_model_json_mode_enabled`、`feature_qualifier_prefixes`、
`feature_qualifier_prefix_set`、`ai_service_request_timeout_seconds`（ai_service 内）、
`ai_service_connect_timeout_seconds`（ai_service 内）、`agent_run_budget_seconds`（ai_service 内）。

剩余匹配均非被删符号：

- `tests/test_eval_candidate_export.py`、`datasets/scripts/run_eval_suite.py` 的 `RAG_RETRIEVAL_FINISHED`（Session 事件，未删）；
- `tests/test_feishu_lifecycle.py::test_all_recalled_turn_is_cancelled`（无关测试名）；
- `tests/test_runtime_budget_settings.py`、`tests/test_review_fixes.py` 的 Session 侧 `agent_run_budget_seconds` / `ai_service_request_timeout_seconds`（Session 配置，保留）。

`docs/` 仍有被删符号描述（本卡明确不同步文档），已列为 S10 待办，见 §6。

## 4. 改动文件与 SHA256（实测）

| 文件 | SHA256 |
| --- | --- |
| `ai_service/tools/rag.py` | `cba9adb2a39a8e6b6631f15b3ebd6a8a08aaddcd4c333c14d082f84972968622` |
| `ai_service/tools/__init__.py` | `6e13e01b784baa89284392920e6f7ed7a4156ceaa1115b5aca6a22c1fdf5207c` |
| `ai_service/contracts/event.py` | `14374202bc153b1f86826bf38b85a123a3e83c83913969870243dd404128b43e` |
| `ai_service/cancellation.py` | `4b3199af008e5ca470296f3530ee660961ce0be69a804a4e702dacb771ffb63b` |
| `ai_service/observability/trace.py` | `14a428689f4ffef7028ee2ad93ec5db031af78b176879c3a5729f53d7d972cb4` |
| `ai_service/observability/metrics.py` | `472b125a775b6df6ee8c888efd8af8da809ec48474ac6a92077495879729dae9` |
| `ai_service/settings.py` | `2bb555bd1ed57a67f9f925bb2343da4174e08869ce0f6da0c6cb32e6fab3dc00` |
| `tests/test_tools_target.py` | `8cedce16441b715c6fc2e495187cb6ecd99dfb1e0628eeec9a9ea3fa508eea53` |
| `tests/test_agent_target_contracts.py` | `a62dbfe7665dc2b56f7ed6c2b0d51ca17460c43765f5ef33c799fbf229730c56` |
| `tests/test_contract_gaps_s3.py` | `57dc1879fd7a7e91d4a7c83ed09025281bbd5e3cb0b69f6b511864cd874218ed` |
| `tests/test_runtime_budget_settings.py` | `098331ec724f1daa91f031bebc42e7405bdfc55a968309738a4cd3fbcfe4c250` |
| `tests/test_understanding_main_chain.py`（由 `test_understanding_shadow.py` 重命名） | `0df7a7efef6ddc8f786b2746f3436155d4f5512a53d37f38cd44c8e1a3251ffb` |
| `datasets/scripts/import_sop.py` | `47d822b00e53094b627ad5235e8d4835c92421cc42194c188389b106b98b1fda` |
| `.env.example` | `807e315fb52a1a788c7573e9912b0aa63f3ed6470b9576a927cb03293794751e` |
| `.env.production.example` | `74c7c9e7d90ced3266bb1ca85f2ac6b0f3b60423a83785dd6ae0494ea9e0b9bf` |

未改动：`ai_service/contracts/{request,plan,understanding,claim,outcome,evidence,response}.py`、
`policy/**`、`understanding/**`、`execution/**`、`verification/**`、`render/**`、`runtime/**`、
`app.py`、`tools/{base,catalog}.py`、`feature_assistant/**`、`datasets/`（除 `import_sop.py`）、`docs/**`、`deploy/**`。

## 5. 测试与门禁

- 全量 `ruff check feature_assistant ai_service tests datasets`：`All checks passed!`；
- 全量 `pytest -q`：`547 passed, 2 warnings in 41.75s`（基线 548，删除 1 条只测占位分支的失效用例，其余全绿）；
- 受影响定向用例：`121 passed`（tools/契约/gaps/budget/理解主链路/生产配置/app/边界）。

## 6. 卡间交接

1. **S9（测试补齐）**：删除 `test_sop_uses_placeholder_collection_and_sop_record` 后，RagTool 不再有 SOP 来源用例；若未来重开 SOP 外部召回需补回归。预算测试改从 Session 配置取 budget，跨服务单调关系断言保持不变。
2. **S10（文档同步）需更新**：
   - `docs/agent-runtime-selection.md:212` 仍写「已知死代码：`sop_mode` 分支……清理时删除」；
   - `docs/AI_SERVICE.md:159` 列 `RETRIEVAL_FINISHED`、`:167` 列 `agent_model_call_seconds`/`agent_tool_seconds` 为 histogram；
   - `docs/DESIGN.md:834` 列 `RETRIEVAL_FINISHED`，`:923`/`:935-936`/`:1021` 列两个已删 histogram；
   - `docs/CODE_GUIDE.md:58` 的任务卡 S8 行标注「待执行」。
3. **残留（本卡范围外，未改）**：`feature_assistant/services/run_event_service.py:40` 仍有 `"RETRIEVAL_FINISHED"` payload 规则（Session 侧字符串键，无 import；该事件已不会产生，可随 S10/S9 评估删除）；`docs/DESIGN.md:618` 的 `RAG_RETRIEVAL_FINISHED` 属另一个仍在使用的事件，不受影响。
