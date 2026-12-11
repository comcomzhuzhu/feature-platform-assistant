# Vendored knowledge_base 检索源码

本目录是从上游 `knowledge_base` 仓库复制的**特征检索最小子集**，只服务
`deploy/knowledge_base/feature_rag_main.py` 的 `/retrieve` 与 `/health`。

## 来源

- 上游仓库：`D:\pyproject\knowledge_base`
- 同步日期：2026-12-09
- 同步范围（17 个文件）：
  - `com/__init__.py`、`com/shizhuang/__init__.py`
  - `com/shizhuang/kb/__init__.py`
  - `com/shizhuang/kb/config/{__init__,config}.py`
  - `com/shizhuang/kb/feature_knowledge/{__init__,api,retrieval,schemas,storage,converters,import_data}.py`
  - `com/shizhuang/kb/tool/{__init__,logger,milvus_client,get_bge_embeddings,json_format}.py`

不包含上游的 `import_process/`、`query_process/`、`web/`、`stf/`、`aicode/`、
`frontend/`、`learning/`、`data/`、`logs/`，避免引入 Mongo/MinIO/Neo4j/LangGraph、
LoRA 模型与前端等无关依赖。

## 约束

- 本目录代码视为第三方 vendored 代码，不参与本项目 ruff 检查
  （`pyproject.toml` 的 `extend-exclude`）。
- 目录布局必须保持 `kb_src/com/shizhuang/kb/...`：
  - `config/config.py` 用 `parents[4]` 定位 `.env`；
  - `tool/logger.py` 用 `parents[4]` 定位 `logs/`。
  两者的 `parents[4]` 都等于 `kb_src`，因此不要在 `kb_src` 下放 `.env`，
  日志会落在 `kb_src/logs/`（已 gitignore）。
- 上游代码更新时，按上面的文件清单覆盖本目录，并更新本文件的同步日期。
- BGE-M3 模型目录与 Milvus 服务是外部资源，不进入本目录；
  分别由 `RAG_BGE_M3_PATH` / `RAG_MILVUS_URL` 指向。
