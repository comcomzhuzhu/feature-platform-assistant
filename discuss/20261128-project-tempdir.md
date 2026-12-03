# 2026-11-28 项目临时目录固定

> 状态：已实现；`ruff` 全绿，`pytest` 95 passed；无数据库迁移。

## 范围

- 新增根目录 `sitecustomize.py`，为项目根目录启动的 Python 进程提供临时目录配置。
- 新增 `qoder/install_tempdir_hook.py`，将启动加载器安装到项目 `.venv`。
- 新增 `tests/test_tempdir_config.py`，覆盖临时目录环境变量与实际临时文件落点。
- 更新 `.gitignore`、`.dockerignore`、README、DESIGN、HANDOFF、CODE_GUIDE。

## 公开接口与输入输出

- `sitecustomize.configure_project_tempdir() -> None`
  - 输入：无显式参数。
  - 输出：无返回值；在当前目录为项目根目录时创建 `qoder/tmp`，并设置 `TMP`、`TEMP`、`TMPDIR`、`tempfile.tempdir`。
- `python qoder/install_tempdir_hook.py`
  - 输入：项目根目录下已存在的 `.venv`。
  - 输出：在 `.venv/Lib/site-packages/sitecustomize.py` 写入启动加载器；重复执行结果一致。

## 数据契约

- 临时目录固定为 `<项目根目录>/qoder/tmp`。
- `TMP`、`TEMP`、`TMPDIR` 与 `tempfile.gettempdir()` 返回同一绝对路径。
- 非项目根目录启动的 Python 进程不修改临时目录配置。
- Docker 构建上下文排除 `qoder/` 与根目录 `sitecustomize.py`，生产镜像行为不变。

## 限制

- 重建 `.venv` 后必须重新执行 `python qoder/install_tempdir_hook.py`，README 已纳入启动步骤。
- 系统 Python 不读取项目 `.venv` 的加载器；项目规范要求统一使用根目录 `.venv`。
- 本修复只处理临时目录选址，不改变 Qoder 沙箱对工作区外路径的权限。

## 实测状态

- 全新 Python 进程：`tempfile.gettempdir()` 返回项目 `qoder/tmp`。
- `TMP`、`TEMP`、`TMPDIR` 均为项目 `qoder/tmp`。
- 连续全新进程未在根目录产生随机 `blat` 文件。
- `ruff`：通过。
- `pytest`：95 passed。
