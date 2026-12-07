# 全链路单机部署与一条命令打包

> 日期：2026-12-07
> 范围：`deploy/build_package.py`、`deploy/docker-compose.full.yml`、`deploy/start.sh`、`deploy/verify.sh`、轻量 RAG 镜像。
> 性质：部署/打包变更，不改业务代码、不改数据库迁移。
> 关联：[20261205-feature-knowledge-layered-design.md](20261205-feature-knowledge-layered-design.md)、[20261205-feature-disambiguation.md](20261205-feature-disambiguation.md)。

## 1. 项目如何分、是否要打两个包

保持**两个代码仓库/两个 Python 运行时**，但只发**一个发布包**：

| 组件 | 代码来源 | 镜像/进程 | 职责 |
| --- | --- | --- | --- |
| Session API + worker | 当前仓库 `feature_assistant/` | `feature-assistant-app`，端口 8000 | 会话、轮次、选择 token、worker、迁移 |
| AI-Service | 当前仓库 `ai_service/` | 同镜像不同命令，端口 8100 | 意图、Driver、RAG/目录工具、模型生成 |
| Feature RAG | `knowledge_base` 的 `feature_knowledge/` 最小子集 | `feature-knowledge-rag`，端口 8009 | `/retrieve`、BGE-M3、Milvus 混合召回 |
| PostgreSQL | 官方镜像 | `db` | 业务库；启动时 Alembic 升级 |
| Milvus | **外部已有实例** | 不在本 compose 内 | 特征向量库；地址由 `MILVUS_URL` 指定 |
| BGE-M3 | **宿主机模型目录挂载** | 不打入镜像 | 避免数 GB 模型进入发布包；首次检索懒加载 |

不把 knowledge_base 的通用问答 LangGraph/Mongo/MinIO/Neo4j 带进 RAG 镜像：
新增 `feature_rag_main.py`，只挂载特征 `/retrieve` 与 `/health`。
因此不是“两个部署包”，而是一个 tar.gz 内含三个构建上下文、由同一 compose 编排。

## 2. 一条命令

在开发机（当前仓库根目录）：

```powershell
.\.venv\Scripts\python.exe deploy\build_package.py
```

默认读取同级 `D:\pyproject\knowledge_base`，输出：

```text
dist/feature-assistant-full-<version>.tar.gz
dist/feature-assistant-full-<version>.tar.gz.sha256
```

可选 `--kb-root`、`--version`、`--output`。打包只复制源码/脚本/验收问题并计算 SHA256，
不构建镜像、不连接 Milvus、不部署；排除 `.env*`（只带 `.env.full.example`）、`.venv`、
`__pycache__`、日志、模型与原始数据 CSV。

部署机（需要 Docker Engine + compose v2、curl；能访问 PyPI 镜像、Milvus 与模型服务）：

```bash
tar -xzf feature-assistant-full-<version>.tar.gz
cd feature-assistant-full-<version>
bash deploy/start.sh
```

**覆盖旧服务（2026-12-07 调整）**：compose 项目名保持旧版 `feature-assistant`，
app/ai-service 镜像名保持 `dewu-feature-platform-assistant:<APP_VERSION>`。
启动顺序为「先构建成功 → `docker compose down --remove-orphans` → `up -d`」，
因此会停止并移除旧 `feature-assistant-app-1`、`ai-service-1`、`db-1`，不会因 8000/8100
端口冲突另起一套。`down` 不带 `-v`，不删除任何 bind-mounted 数据目录。

旧版数据目录通常是 `/opt/feature-assistant/pgdata`；新包默认 `PG_DATA_DIR=./data/pgdata`
（相对解压后的包根目录），**不会读取旧 PostgreSQL 数据，也不会删除旧目录**。
确认新版无需旧数据后，旧 `/opt/feature-assistant/pgdata` 可由运维手动备份/清理。
若把 `PG_DATA_DIR` 显式指向旧目录，必须先确保旧 db 容器已停止，禁止两个 PG 同时写同一目录。

首次执行会从 `.env.full.example` 生成 `.env.full` 并退出，要求填写：

- `POSTGRES_PASSWORD`、`INTERNAL_SERVICE_TOKEN`、`JWT_SECRET`、`RAG_RETRIEVAL_TOKEN`；
- `MILVUS_URL`、`FEATURE_CHUNKS_COLLECTION`、`BGE_MODEL_HOST_PATH`；
- 真实 `MODEL_API_KEY`（若 `MODEL_PROVIDER=openai_compatible`）。

再次执行 `bash deploy/start.sh` 构建并启动；`--no-cache` 全量重建，`--skip-build` 只重启。
启动门禁会拒绝 CHANGE_ME 占位密钥、不存在的模型目录和空 Milvus 地址。

## 3. 全链路验收

```bash
bash deploy/verify.sh "user_content_click_list 的序列长度、顺序和去重规则是什么？"
```

脚本依次：

1. `POST /retrieve`，打印 hits/feature_key/resource/status；无 hits 直接失败；
2. `POST /api/v1/chat/messages`（`X-User-Id`，默认 `dev-header`）；
3. 轮询 `GET /api/v1/chat/turns/{turn_id}` 最多 120 秒，打印最终出站回答与 diagnostics。

这验证的是 Web → Session → AI-Service → RAG/模型；不含飞书事件与卡片回调。

## 4. 配置与网络要点

- `RAG_RETRIEVAL_TOKEN` 必填：compose 内 AI-Service 从非 loopback 地址访问 RAG；
  token 为空时 knowledge_base 会按 `LOCAL_ONLY`/`TOKEN_REQUIRED` 拒绝。
- `MILVUS_URL` 不能用容器内的 `127.0.0.1`；若 Milvus 在宿主机，用宿主机可达 IP。
- `BGE_MODEL_HOST_PATH` 必须是宿主机绝对路径，容器只读挂载到 `/models/bge-m3`；
  默认 CPU + FP32。GPU 需另配 NVIDIA Container Toolkit，并调整 Dockerfile 使用 CUDA torch。
- `AUTH_MODE=dev_header` 只适合本机/受控内网验证；公网前必须改 JWT/网关并处理既有越权待决策项。
- `GROUP_COLLECT_SECONDS=0` 让 Web/单机提问立即提交；不影响群聊 30 秒窗口语义。
- `FEATURE_CHUNKS_COLLECTION` 必须是已经导入数据的集合；本包不自动导入 CSV、不重建集合。
- 若只需验证检索/消歧而不验证生成，可把 `MODEL_PROVIDER` 改为 `placeholder`；
  但占位回答不能作为模型质量结论。

## 5. 实测状态（2026-12-07）

- `ruff check deploy/build_package.py`：通过。
- 实际执行打包成功：`feature-assistant-full-0.2.3-fulltest.tar.gz`，约 0.2 MiB，131 个文件；
  tar 内 assistant/knowledge_base/deploy/datasets 必需文件齐全，无 `.env.production`、`.env.full`、
  `.venv`、`__pycache__` 或模型文件。
- 从 tar 解压后的 `knowledge_base/kb_src` 导入轻量 `feature_rag_main` 成功，
  OpenAPI paths 仅 `/health`、`/retrieve`。
- **未执行** `docker compose build/up`：本机没有 docker 命令；未验证镜像构建、CPU torch 安装、
  PostgreSQL 迁移、容器网络、BGE 模型挂载与端到端模型回答。
- 打包脚本在 Windows 上生成 tar.gz；部署脚本为 bash，需在 Linux 部署机执行。

## 6. 已知限制

1. RAG 镜像按 CPU 构建，未做 GPU 镜像与 CUDA 版本矩阵；大模型首次检索加载可能较慢。
2. 未内置 Milvus、模型权重、PostgreSQL 数据备份；这些由现有环境负责。
3. 未实现镜像仓库推送、版本语义自动递增、多架构构建与离线镜像包；当前是源码发布包，
   部署机构建需要外网/内网 PyPI。
4. `verify.sh` 只覆盖 Web 文本问答；澄清后的候选选择需另走 `feature_selection` 流程。
5. 权威目录仍是伪接口，默认 `AGENT_QUERY_FEATURE_ENABLED=false`。
6. 完整全链路尚未在真实部署机跑通，不能宣称生产就绪。
