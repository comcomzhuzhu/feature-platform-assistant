# 2026-12-07 临时目录清理加固与一次性清理

## 范围

- 一次性清理：`qoder/tmp/` 临时产物、`dist/` 下的打包 staging 目录（不含任何发布包与密钥文件）。
- 代码修复：`tests/conftest.py`、`pyproject.toml`、`deploy/build_package.py`、`deploy/build_deploy_zip.py`。
- 不涉及 `feature_assistant/`、`migrations/`、数据库 schema 与运行时行为。

## 清理前事实（溯源）

| 路径 | 规模 | 来源 | 处理 |
| --- | --- | --- | --- |
| `qoder/tmp/feature-assistant-tests-*` | 28 个 | `tests/conftest.py` 的 `tempfile.mkdtemp` | 已删 |
| `qoder/tmp/pytest-of-alex/garbage-*` | 64 个 | pytest `tmp_path`，删除失败后 pytest 改名为 `garbage-*` 且不再重试 | 已删 |
| `qoder/tmp/tmp*`、`78z8xlri`、`m2aq4bf9`、`smoke_run.log`、`ragcheck-1akvvw_m` | 其余 277 项 | 空临时文件、12-05 冒烟日志、打包 staging | 已删 |
| `dist/.build-*`、`dist/.build-deploy-*` | 20 个，约 22 MiB | 两个打包脚本的 `mkdtemp` staging | 已删 |
| `dist/lu9_k9gd`、`dist/feature-assistant-full-0.2.3-fulltest/` | 0 / 1.2 MiB | 空临时目录、已解包 staging | 已删 |
| `qoder/tmp/feature_rag_windows.env` | 417 B | `deploy/knowledge_base/start_rag_windows.py` 运行时写出，4 个 RAG 进程在跑 | **保留** |
| `dist/feature-assistant-deploy-20261207.zip` + `.sha256` | 296 KiB | README 推荐的当前发布包 | **保留** |
| `dist/.env.production.txt` | 1157 B | `recover-env.sh` 从旧容器恢复，含真实 `FEISHU_APP_SECRET` / `POSTGRES_PASSWORD`，根目录已无 `.env.production` | **保留** |
| `dist/feature-assistant-deploy-20261127/29`、`dist/feature-assistant-full-0.2.3.tar.gz` | 约 1.3 MiB | 旧发布包，discuss/docs 有引用 | **保留**（用户选择只删可再生项） |

清理结果：`dist/` 24 MiB → 1.6 MiB，`qoder/tmp/` 4.5 MiB → 41 KiB。

## 根因

1. **打包脚本**：`deploy/build_package.py` 与 `deploy/build_deploy_zip.py` 的 staging 只在成功路径末尾 `shutil.rmtree`；中途任一 `raise SystemExit`（缺 assistant 目录/文件、缺 knowledge_base 文件、缺 deploy 文件）或异常都会留下 staging。实测成功路径清理正常，残留全部来自失败/中断路径。
2. **测试临时库目录**：`tests/conftest.py` 在模块导入时 `mkdtemp`，只由 session 夹具 `migrated_db` 的 teardown 清理；建表失败、进程被中断时 teardown 不执行，目录永久残留。
3. **pytest `tmp_path`**：默认 retention 保留最近 3 次运行；删除失败时 pytest 改名为 `garbage-<uuid>` 且不再重试，累积 64 个。

## 改动

| 文件 | 改动 |
| --- | --- |
| `deploy/build_package.py` | staging 创建之后的全部逻辑包进 `try/finally`，`finally` 中 `shutil.rmtree(stage, ignore_errors=True)`；成功路径行为不变 |
| `deploy/build_deploy_zip.py` | 同上 |
| `tests/conftest.py` | 导入时 `atexit.register(shutil.rmtree, _TMP_DIR, True)` 兜底，移除 `migrated_db` teardown 中的重复清理 |
| `pyproject.toml` | `[tool.pytest.ini_options]` 增加 `tmp_path_retention_policy = "none"` |
| `tests/test_package_staging_cleanup.py` | 新增：两个打包脚本在失败路径下不得残留 staging |
| `tests/test_tempdir_config.py` | 新增：子进程导入 `tests.conftest` 后退出，临时库目录必须已被删除 |

## 公开接口与数据契约

- 打包脚本命令行参数、产物路径、包内容、SHA256 文件格式均未变化。
- `tmp_path_retention_policy = "none"` 只影响 pytest `tmp_path` 夹具的保留策略，不影响用例断言。

## 限制

- `atexit` 与 `try/finally` 都覆盖不到进程被强杀（`taskkill /F`、断电）；此类残留仍需人工清理。
- `shutil.rmtree(..., ignore_errors=True)` 在 Windows 文件被占用时仍会静默失败，本次未改这一行为。
- 失败路径残留是依据代码结构判定（staging 仅在成功路径末尾删除）；`deploy/` 未入库，无历史版本可对照复现。

## 实测状态

- `ruff check feature_assistant tests deploy/build_package.py deploy/build_deploy_zip.py sitecustomize.py`：通过。
- `pytest`：454 passed, 2 warnings（`lark_oapi` 弃用提示）。
- 新增用例 5 passed；失败路径下 `dist` 输出目录无 `.build-*` / `.build-deploy-*` 残留。
- 打包成功路径复验：输出目录只有 zip 与 `.sha256`，无 staging。
- 全量 pytest 结束后 `qoder/tmp` 只有 `feature_rag_windows.env`，`pytest-of-alex` 为空。
