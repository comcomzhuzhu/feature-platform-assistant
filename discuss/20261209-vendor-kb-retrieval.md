# knowledge_base 检索子集 vendored 到本仓库

## 范围

- 从上游 `D:\pyproject\knowledge_base` 复制**特征检索最小子集**到
  `deploy/knowledge_base/kb_src`，让本项目打包与 Windows RAG 启动不再依赖同级仓库。
- 不搬 `import_process/`、`query_process/`、`web/`、`stf/`、`aicode/`、
  `frontend/`、`learning/`、`data/`、`logs/`。
- BGE-M3 模型目录与 Milvus 服务不搬，仍作为外部资源由环境变量指向。

## 文件与布局

- 共 17 个文件，保持 `kb_src/com/shizhuang/kb/...` 层级；清单与同步日期见
  [deploy/knowledge_base/kb_src/SOURCE.md](../deploy/knowledge_base/kb_src/SOURCE.md)：
  - `com/__init__.py`、`com/shizhuang/__init__.py`、`kb/__init__.py`
  - `kb/config/{__init__,config}.py`
  - `kb/feature_knowledge/{__init__,api,retrieval,schemas,storage,converters,import_data}.py`
  - `kb/tool/{__init__,logger,milvus_client,get_bge_embeddings,json_format}.py`

## 公开接口

- `deploy/knowledge_base/start_rag_windows.py`
  - `--knowledge-root` 默认 `deploy/knowledge_base/kb_src`；
  - `KNOWLEDGE_BASE_ROOT` 环境变量可覆盖；
  - 解释器顺序：当前解释器 → 项目 `.venv` → `deploy/knowledge_base/.venv` →
    旧 `knowledge_base/.venv`（仅兜底）；
  - `kb_src` 缺失时才回退外部 `D:\pyproject\knowledge_base`。
- `deploy/build_deploy_zip.py`、`deploy/build_package.py`
  - `--kb-root` 从“必填默认同级仓库”改为**可选**；
  - 缺省使用仓库内 `deploy/knowledge_base/kb_src`；
  - 包内布局保持 `knowledge_base/kb_src/com/...`，`Dockerfile` 与
    `docker-compose.rag.yml` 无需修改。

## 数据契约与环境变量

仍由部署 env / `rag_windows.env` 注入，代码不硬编码：

- `RAG_MILVUS_URL`、`RAG_BGE_M3_PATH`、`RAG_BGE_DEVICE`、`RAG_BGE_FP16`
- `FEATURE_CHUNKS_COLLECTION`、`RAG_RETRIEVAL_TOKEN`
- `KNOWLEDGE_ENV`、`FEATURE_QUALIFIER_PREFIXES`、`RAG_RETRIEVE_TIMEOUT_SECONDS`

## 限制

- `config.py` 用 `parents[4]/.env` 且 `override=True`：`kb_src` 下**不得**放 `.env`，
  否则会覆盖进程环境；配置统一走 `rag_windows.env` / `.env.production`。
- `tool/logger.py` 用 `parents[4]/logs`：运行日志落在 `kb_src/logs/`，已加入
  `.gitignore`。
- vendored 代码不参与 ruff（`pyproject.toml` 的 `extend-exclude`）；
  上游更新需按 `SOURCE.md` 清单覆盖并更新同步日期。
- Windows 下若项目 `.venv` 仍缺 `FlagEmbedding/pymilvus/torch`，会依次回退本地
  RAG venv 与旧 `knowledge_base/.venv`；彻底脱钩需安装
  `deploy/knowledge_base/requirements.txt`（torch 按 GPU 版本单独装）。

## 实测状态

- ruff：通过（vendored 目录已排除）。
- pytest：581 passed（当前 HEAD / S10 基线）。
- vendored 导入：使用 `knowledge_base/.venv`、`PYTHONPATH=deploy/knowledge_base/kb_src`
  可成功导入 `com.shizhuang.kb.config` 与 `feature_knowledge.api`；
  `config.env_path.parent` 解析为 `kb_src`，日志目录落在 `kb_src/logs`。
- 打包：`deploy/package.ps1` 通过；产物 `dist/feature-assistant-deploy-20261209.zip`
  （270 files / 612 KiB，SHA256 `97e0ae6e0d54c8a202f3a05bc5a8982beb9c2f5531accb204a7904a4ef614f05`）；
  自检端口 `127.0.0.1:8000:8000`、`chown 70:70`、无真实 `.env.production`、
  vendored `kb_src` 在包内、`kb_src/logs` 为空、无 staging 残留。
- Windows RAG 启动器：`--help` 与默认路径解析通过；真实 GPU RAG 进程未在本机重复启动
  （避免与已运行的 8009 实例冲突），部署后以 `/health` 与 `/retrieve` 验证。
