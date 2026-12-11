# S4：README 与入口文档同步

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md)、
> [docs/AI_SERVICE.md](../docs/AI_SERVICE.md)；任务卡：
> [20261210-task-card-s4-readme-sync.md](20261210-task-card-s4-readme-sync.md)。
> 本卡只改文档，不改代码、`.env*` 与 `deploy/**`。

## 1. 开卡记录

| 项 | 值 |
| --- | --- |
| `git status --porcelain` | 非空（其他会话改动）：`.gitignore`、`README.md`、`deploy/DEPLOY.flat.md`、`deploy/build_package.py`、`deploy/knowledge_base/start_rag_windows.py`、`pyproject.toml`；未跟踪 `deploy/knowledge_base/kb_src/`、`deploy/package.ps1`、`discuss/20261209-vendor-kb-retrieval.md` |
| `git rev-parse HEAD` | `92f8080accbf5dd814c67015c136a08bb9fbe8c1` |
| 基线 ruff | `All checks passed!` |
| 基线 pytest | `524 passed, 2 warnings in 29.38s` |

## 2. README 他人改动核对

`git diff README.md` 显示他人未提交改动集中在：

1. §4.2 打包/部署段落（vendored `knowledge_base`、`package.ps1`、SHA256、重新打包命令）；
2. §4.4 第 2 步 RAG 启动脚本（`deploy/knowledge_base/start_rag_windows.py`）。

本卡改动位于：标题状态、状态速览、文档地图、§4.5 新增联调段落、§5 目录树、
§6 接口、§9 测试、§10 替换点、§11.1 未接线清单。

**冲突判断**：不直接冲突；但 §4.5 插入点紧邻 §4.4 的他人改动，`git diff` 会把两者
合并到同一 hunk。提交时只暂存本卡 hunk（保留 HEAD 版本的 §4.4 第 2 步），
他人改动继续留在工作区未暂存，未被回滚或覆盖。

## 3. 改动内容

### T1 架构与目录树

- 状态说明改为「LLM 理解 → 确定性策略 → 执行（含生成）→ 校验 → 渲染 → 结算」；
- 明确旧规则意图层、Phase Driver、shadow/routing 开关已删除；
- 目录树重写 `ai_service/`：`contracts/`、`understanding/`、`policy/`、`execution/`、
  `tools/`、`verification/`、`render/`、`runtime/agent_runtime.py`、`observability/`、
  `cancellation.py`、`attempt_registry.py`、`http_clients.py`、`gateway_probe.py`、`utils.py`；
- 新增 `datasets/` 子树：`feature_csv/`、`gold/`、`sop/`、`mock_catalog/`、`scripts/`；
- 删除对 `contracts/agent.py`、`runtime/` 旧编排、`event_sink.py` 等旧文件的引用。

### T2 快速开始与接口

- 新增 §4.5：mock 权威目录启动
  `.\.venv\Scripts\python.exe -m datasets.mock_catalog`（默认 `127.0.0.1:8010`，
  `MOCK_CATALOG_TOKEN` 非空时要求 Bearer）；
- 补 SOP 来源 `datasets/sop/feature_platform_sop.jsonl` 与飞书手册链接；
- 补现役配置：`AGENT_UNDERSTAND_TIMEOUT_SECONDS`、`AGENT_GENERATION_TIMEOUT_SECONDS`、
  `AGENT_GENERATION_MAX_TOKENS`、`AGENT_ALLOWED_SOURCE_TYPES`（必须含 `SOP`）；
- §6 补 AI-Service 三端点：`POST /v1/agent/execute`、`GET /healthz`、`GET /metrics`；
- §9 测试命令补 `datasets`，测试说明改为目标态模块；
- §10 替换点改为 `tools/rag.py`、`execution/generation.py`。

### T3 未接线 / 未验证

§11.1 新增 7 项，全部按实际状态写为未接线/未验证：

| 项 | 写法 |
| --- | --- |
| 渠道/人群前置门控 | 装配支持，但 `app.py` 未传规则函数，默认不拦截；规则表待运营提供 |
| JSON mode / structured outputs | 未启用，仅离线可达性验证 |
| 结构化 SOP 证据字段 | 契约已加，`LocalSopSource` 仍只写 `snippet`，渲染仍消费固定标签 |
| 真实权威目录 | 未接入，当前为 `datasets/mock_catalog` |
| SOP 真实 KB | 未接入，当前为本地手册供给 |
| 门控原因码可追溯 | 未写入 `ExecutionPlan`/事件，仅用于诊断 |
| `deploy/.env.full.example` | 不含 `AGENT_ALLOWED_SOURCE_TYPES`，以 `.env*.example` 为准 |

### T4 链接与一致性

- 脚本核对 README 全部 Markdown 相对链接：**52 个链接，0 个缺失**；
- 模块命名与 `docs/AI_SERVICE.md`、`docs/agent-runtime-selection.md` 一致；
- 未把目标态未实施部分写成已实现。

## 4. 交付门禁

- `ruff check feature_assistant ai_service tests datasets`：`All checks passed!`
- `pytest -q`：`524 passed, 2 warnings in 33.14s`（本卡只改文档，结果不变）

## 5. 未验证项 / 后续

1. `deploy/.env.full.example` 仍不含 `AGENT_ALLOWED_SOURCE_TYPES`；部署以
   `.env.example` / `.env.production.example` 为准。
2. 渠道/人群前置门控规则表未提供，`app.py` 未接线。
3. JSON mode 未接真实网关；结构化 SOP 字段未被生产；真实目录/SOP KB 未接入。
4. README 中历史 `details` 折叠入口保留；若历史文档移动，需再次跑链接核对。
5. 本卡未改 `docs/AI_SERVICE.md`、`docs/agent-runtime-selection.md` 的正文，只读对照。
