# S1：目录契约扩展与 mock 权威后端

> 依据：[docs/agent-runtime-selection.md](../docs/agent-runtime-selection.md) §7；
> 任务卡：[20261210-task-card-s1-catalog-contract-and-mock-backend.md](20261210-task-card-s1-catalog-contract-and-mock-backend.md)。
> 范围：只做目录契约扩展、mock 后端与联调；不改理解/策略/生成/校验/渲染语义。

## 1. 开卡记录

| 项 | 值 |
| --- | --- |
| `git status --porcelain` | 开卡时非空：`.gitignore`、`README.md`、`deploy/DEPLOY.flat.md`、`deploy/build_package.py`、`deploy/knowledge_base/start_rag_windows.py`、`pyproject.toml` 已修改；`deploy/knowledge_base/kb_src/`、`deploy/package.ps1`、`discuss/20261209-vendor-kb-retrieval.md` 未跟踪（均为其他会话改动，本卡未触碰） |
| `git rev-parse HEAD` | `39f4acc824e281ae27fb93b8c9ba2fe97d4fe9d6` |
| 基线 ruff | `All checks passed!` |
| 基线 pytest | `472 passed, 2 warnings in 31.30s` |

## 2. 契约变化（T1）

`ai_service/tools/catalog.py` 的 `CatalogRecord` 新增可选、有界字段（`extra="ignore"` 不变）：

| 字段 | 边界 | 来源 |
| --- | --- | --- |
| `description` | ≤ 2000 | CSV 特征含义 |
| `feature_set` | ≤ 255 | **SYNTHETIC**：`feature_id` SHA-256 确定性生成 |
| `qps` | int ≥ 0 | **SYNTHETIC**：`feature_id` SHA-256 确定性生成 |
| `resource_id` | ≤ 255 | CSV 资源ID |
| `granularity` | ≤ 64 | CSV 统计粒度 |
| `window` | ≤ 64 | CSV 统计窗口 |
| `data_type` | ≤ 64 | CSV 数据类型 |
| `unit` | ≤ 32 | CSV 单位 |
| `doc_url` | ≤ 512 | CSV 文档链接 |
| `trust` | ≤ 32 | CSV 可信等级（仅审计，不改 Evidence 契约） |
| `visibility` | ≤ 32 | CSV 可见范围（仅审计，不改 Evidence 契约） |

- `record_summary` 增加上述字段；`feature_set` / `qps` 明确渲染为
  `（SYNTHETIC）`，避免被当作真实口径。
- `not_found` / `INSUFFICIENT_COVERAGE` / `CATALOG_MISSING_SNAPSHOT` /
  `CATALOG_SCOPE_DENIED` / `CATALOG_DENIED` 判定与失败码**未改动**。
- 新增字段缺失时按旧契约工作（`test_legacy_payload_without_new_fields_still_works`）。
- Evidence 的 `trust=authoritative` / `visibility=INTERNAL` 仍按 R1 契约固定；
  `trust` / `visibility` 目录字段只保留在记录与审计层，避免改变校验语义。

## 3. mock 权威后端（T2）

位置：`datasets/mock_catalog/`，不进入 `ai_service/`。

| 文件 | 作用 |
| --- | --- |
| `data.py` | CSV 加载、别名拆分、token 匹配、资源/业务域过滤、SYNTHETIC 字段生成 |
| `app.py` | FastAPI `create_app(...)`；`POST /api/v1/catalog/features/resolve`、`GET /health` |
| `__main__.py` | `python -m datasets.mock_catalog`，默认 `127.0.0.1:8010` |
| `README.md` | 启动、端点、匹配规则、SYNTHETIC 警告、测试场景注入 |

关键行为：

- 数据源 `datasets/feature_csv/*.csv`（只读），当前加载 21 条唯一记录；
- **token 匹配**：按 `_` / `.` / `-` / 空白分词，查询 token 全命中候选即匹配；
  `user_click_list` → `user_content_click_list`；
- 精确匹配 `feature_name` / `feature_id` / `aliases` 优先；最多返回 `top_k`（≤20）；
- `resource_ids` / `resource_id` / `feature_domains` 在匹配前过滤；
- 未命中但 coverage 完整时 `resolved=[]`，供工具合法产出 `not_found`；
- `create_app` 支持测试注入：`complete=False`、`snapshot_version=""`、
  `token="secret"`、`delay_seconds=...`；
- 响应含 `synthetic_fields=["feature_set","qps"]` 与 `synthetic_notice`。

启动冒烟（真实 uvicorn，端口 8011）：

```text
GET /health -> {"status":"ok","record_count":21,"snapshot_version":"mock-catalog-20261210"}
POST resolve refs=["user_click_list"] -> resolved[0]=F_USER_CONTENT_CLICK_LIST
```

## 4. 测试（T3）

新增 `tests/test_catalog_mock_backend.py`，**15 passed**（含参数化 2 例）：

| 测试 | 覆盖 |
| --- | --- |
| `test_token_match_and_data_loading` | token 模糊匹配、CSV 加载、记录唯一、SYNTHETIC 字段 |
| `test_resource_and_domain_filters_apply_before_matching` | 资源/业务域过滤 |
| `test_tool_hits_content_click_list_via_mock_backend` | 命中 + 扩展字段进入证据摘要 |
| `test_exact_name_and_multiple_candidates` | 精确名命中、多候选 |
| `test_complete_empty_is_not_found` | 完整 coverage 未命中 → `not_found` |
| `test_incomplete_coverage_is_not_not_found` | 覆盖不足 → `INSUFFICIENT_COVERAGE` |
| `test_missing_snapshot_is_failure_not_not_found` | 快照缺失 → `CATALOG_MISSING_SNAPSHOT` |
| `test_unauthorized_is_not_not_found` | mock 401 → `CATALOG_DENIED` |
| `test_timeout_is_not_not_found` | 超时 → `CATALOG_TIMEOUT` |
| `test_extended_fields_are_parsed_and_synthetic_is_labeled` | 9 个扩展字段解析 + SYNTHETIC 标注 |
| `test_legacy_payload_without_new_fields_still_works` | 旧响应缺字段仍可用 |
| `test_scope_prefilter_makes_no_http_call`（2 例） | 空范围/来源不允许 → 零 HTTP |
| `test_health_reports_record_count` | mock `/health` |
| `test_record_summary_is_bounded_and_marks_synthetic` | 摘要上限与 SYNTHETIC 标记 |

**超时说明**：`httpx.ASGITransport` 不执行客户端超时，因此超时用例在
`CatalogTool` 边界用 `httpx.MockTransport` 抛真实 `ReadTimeout` 验证；
mock 的 `delay_seconds` 供真实 uvicorn 联调使用。401 / 覆盖不足 / 快照缺失
均通过 mock app 的 ASGI 端点验证。

## 5. 待裁定项决策

| 编号 | 选择 | 理由 |
| --- | --- | --- |
| §6-1 mock 运行形态 | **A 独立 FastAPI 脚本** | 与真实后端形态一致，可验证状态码/鉴权/延迟 |
| §6-2 SYNTHETIC 规则 | **A `feature_id` 哈希确定性生成** | 可复现、无外部依赖，响应显式标注 |
| §6-3 trust/visibility | **A 从 CSV 映射为可选字段** | 仅审计；Evidence 仍按 R1 契约固定 authoritative/INTERNAL |

## 6. 变更文件与哈希

| 文件 | SHA-256 |
| --- | --- |
| `ai_service/tools/catalog.py` | `0b3d9c69e09c4a8909b613401ad06f8aa2d3d1c3bfb33042a400567b1f3c7d52` |
| `datasets/mock_catalog/data.py` | `7b3dbf548d5d7c501b50d51048854088297a912fa62a0c3e33a0f807c35131a6` |
| `datasets/mock_catalog/app.py` | `685f88c57410087a3909e984cee7b18433a9bf422d4d7ad4d947024a953d3458` |
| `datasets/mock_catalog/__init__.py` | `c1af0ac110a3f2989f8a8baf93396535c7ade6a1190ccfff0c35cf41acc49a00` |
| `datasets/mock_catalog/__main__.py` | `e2668aaa9b8d858c6f4285792adf591547981a1ba10774bab47f6c95f304bca5` |
| `datasets/mock_catalog/README.md` | `17f2b27edd92509b0e72e2ee6c29ad8573650b21d6edba62714a761a6af4c0c2` |
| `tests/test_catalog_mock_backend.py` | `5eb8cf5ad9512675670539895f6df995b8ae755355e4e58ecac2a050caaa35b4` |

## 6.1 交付门禁

- `ruff check feature_assistant ai_service tests datasets`：`All checks passed!`
- `pytest -q`：`487 passed, 2 warnings in 34.33s`（基线 472 + 新增 15）。

不可改文件复核：`git status --porcelain` 对 `ai_service/contracts`、`policy`、
`understanding`、`execution`、`verification`、`render`、`runtime`、`app.py`、
`settings.py`、`migrations`、`datasets/feature_csv`、`datasets/gold`、
`requirements*.txt` 无输出；`pyproject.toml` 的修改为开卡前已存在的其他会话改动。

## 7. 未验证项

1. 真实权威目录接口未接入；mock 只覆盖 HTTP 契约与判定语义；
2. mock 的 `feature_set` / `qps` 为 SYNTHETIC，不能用于真实业务口径；
3. `trust` / `visibility` 仅解析与审计，未改变 Evidence 契约与校验；
4. mock 真实 uvicorn 只做了 health + resolve 冒烟，未做 401/超时/覆盖不足的进程级联调
   （这些场景由 ASGI 注入测试覆盖）；
5. 未验证多实例、鉴权轮换与真实网络超时；
6. 本卡未改部署配置，mock 不进入生产部署包。
