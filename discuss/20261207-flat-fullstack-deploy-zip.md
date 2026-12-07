# 平铺版全链路部署 zip：一条 `bash deploy.sh` 启动 app + AI-Service + RAG

> 日期：2026-12-07
> 状态：打包与部署脚本已实现；`ruff` 全绿、`pytest` 通过；未在本机执行 Docker 构建
> 关联：[deploy/build_deploy_zip.py](deploy/build_deploy_zip.py)、[deploy.sh](deploy.sh)、[docker-compose.yml](docker-compose.yml)

## 1. 背景

此前的全链路包是 `feature-assistant-full-*.tar.gz`，解压后是 `assistant/`、
`knowledge_base/`、`deploy/` 三层目录，需要 `.env.full` 与 `bash deploy/start.sh`；
与旧版 `feature-assistant-deploy-*.zip` 的「解压即用、`bash deploy.sh`」不一致。

本次把全链路发布物收敛回旧工作流：

```bash
cd /root
unzip -o feature-assistant-deploy-20261207.zip
cd feature-assistant-deploy-20261207
bash deploy.sh
```

## 2. 包结构（平铺）

```text
feature-assistant-deploy-20261207/
├── feature_assistant/       # Session API + worker
├── ai_service/              # 独立 AI-Service
├── migrations/              # Alembic
├── docker/entrypoint.sh
├── knowledge_base/          # 特征 RAG 最小源码 + Dockerfile
├── datasets/                # 验收问题（可选）
├── Dockerfile
├── docker-compose.yml       # db + feature-rag + app + ai-service
├── deploy.sh                # 配置校验 + 构建 + 启动 + 健康检查
├── verify.sh                # RAG -> Web 问答验收
├── .env.production.example
└── DEPLOY.md
```

打包脚本在开发机读取同级 `D:\pyproject\knowledge_base` 的**最小特征检索源码**，
写入 zip 的 `knowledge_base/`；部署机不再需要该仓库，也不使用 `.env.full`。
Milvus、BGE-M3 模型权重、真实模型 API 仍是外部依赖，不打入发布包。

## 3. 部署行为

`deploy.sh` 依次：

1. 缺少 `.env.production` 时从模板生成并退出，提示需要修改的项；
2. 校验占位值：`POSTGRES_PASSWORD` / `DATABASE_URL` / `INTERNAL_SERVICE_TOKEN`、
   JWT 模式下的 `JWT_SECRET`、RAG 开启时的 `RAG_RETRIEVAL_TOKEN` / `MILVUS_URL` /
   `BGE_MODEL_HOST_PATH`、真实模型下的 `MODEL_API_KEY`；空值、`CHANGE_ME_*`、
   `<openssl rand -hex 32>` 这类模板文本和反引号包裹的 URL 都会被拒绝；
3. 创建并授权 `PG_DATA_DIR`（默认 `/opt/feature-assistant/pgdata`）与 `KB_LOG_DIR`；
4. `docker compose build` 构建 app、ai-service、feature-rag；
5. `docker compose up -d --force-recreate app ai-service feature-rag`，db 不重建；
6. 依次等待 feature-rag `/health`、app `/healthz`、ai-service `/healthz`，并校验版本。

`unzip -o` 不覆盖已有 `.env.production`；旧 PostgreSQL 数据目录默认继续使用。
app 启动前仍由 entrypoint 自动执行 `alembic upgrade head`。

## 4. 配置变化

`.env.production.example` 新增/调整：

- `APP_VERSION`、`PG_DATA_DIR`、`RAG_HOST_PORT`、`KB_LOG_DIR`；
- `INTERNAL_SERVICE_TOKEN`（app 与 ai-service 必须一致）；
- `AGENT_SEARCH_KNOWLEDGE_ENABLED=true`、`RAG_BASE_URL=http://feature-rag:8009`、
  `RAG_RETRIEVAL_TOKEN`；
- `MILVUS_URL`、`FEATURE_CHUNKS_COLLECTION`、`KNOWLEDGE_ENV`；
- `BGE_MODEL_HOST_PATH`、`BGE_DEVICE`、`BGE_FP16`。

## 5. 打包命令

```powershell
.\.venv\Scripts\python.exe deploy\build_deploy_zip.py
```

产物：

```text
dist/feature-assistant-deploy-20261207.zip
dist/feature-assistant-deploy-20261207.zip.sha256
```

可用 `--name` / `--version` / `--kb-root` / `--output` 覆盖默认值。

## 6. 实测状态

- `ruff check deploy/build_deploy_zip.py`：通过；
- 沙箱外完整 `pytest`：**449 passed**；
- 已生成 zip（约 281 KiB，129 个文件），包含 app/ai-service/migrations/RAG 最小源码、
  compose、deploy.sh、verify.sh、DEPLOY.md；不含 `.env.production`、`.env.full`、
  `.venv`、`__pycache__`、模型或数据；
- compose YAML 解析通过；`bash -n deploy.sh` / `bash -n verify.sh` 语法检查通过；
- **未执行** `docker compose build/up`：本机没有 Docker；RAG 镜像的 torch 安装、
  Milvus 连通、BGE 模型挂载与端到端回答需在部署机验证。

## 7. 已知限制

1. RAG 镜像是 CPU 构建，首次构建需下载 torch，耗时较长。
2. Milvus、BGE-M3 模型权重、模型 API 不在包内。
3. 现有 `.env.production` 缺新键时 `deploy.sh` 会失败并列出缺失项，需要人工补齐。
4. `verify.sh` 使用 `X-User-Id`，仅适用于 `AUTH_MODE=dev_header`。

## 8. 2026-12-07 调整：默认 external RAG

knowledge_base 的原生形态是 Windows + CUDA torch + 本地 BGE-M3 + 外部 Milvus；
把 RAG 以 CPU torch 塞进 Linux 包会重复运行时、增大镜像并降低检索速度。因此增加：

| 模式 | 行为 |
| --- | --- |
| `RAG_MODE=external`（默认） | Linux 只跑 app/ai-service/db；不构建 feature-rag、不要求 Milvus/BGE；`RAG_BASE_URL` 指向 Windows GPU RAG |
| `RAG_MODE=builtin` | 叠加 `docker-compose.rag.yml`，在 Linux 本机构建 CPU 版 feature-rag |

`deploy.sh` 在 external 模式只构建 app/ai-service，并先检查外部 `RAG_BASE_URL/health`；
builtin 模式保留原来的本地 RAG 启动与 Milvus/BGE 校验。`verify.sh` 也按 `RAG_MODE`
选择外部 URL 或本机 8009。部署包仍附带 RAG 最小源码与 `docker-compose.rag.yml`，
但默认不构建 CPU torch。

## 9. 2026-12-07 追加：`.env.product` 兼容、关键链路日志与诊断验收

### 9.1 配置文件入口

实际部署机存在把配置保存为 `.env.product` / `.env.product.txt` 的情况。`deploy.sh`
与 `verify.sh` 现在按 `.env.production` → `.env.product` → `.env.product.txt`
顺序探测，也支持 `ENV_FILE=<文件名>` 显式覆盖。`deploy.sh` 导出
`APP_ENV_FILE`，compose 中 app、ai-service、db 的 `env_file` 改为
`${APP_ENV_FILE:-.env.production}`，避免 `docker compose` 固定读取不存在的
`.env.production`。该变量只指定宿主机 env 文件路径，不进入容器环境。

不把真实 `.env.product*` 打入 zip；`.gitignore` 已增加对应规则。

### 9.2 新增日志（不记录问题正文与密钥）

| 位置 | 事件 |
| --- | --- |
| `feature_assistant/app.py` | 启动版本、`app_env`、`log_level`、AI-Service URL、检索开关、预算 |
| `conversation_service.ask` | `question_accepted`：channel/conversation/turn/run/问题长度/是否选择候选 |
| `services/agent_client.py` | `ai_service_request_start`、`ai_service_http_response`、请求异常类型、耗时与 run/attempt |
| `ai_service/app.py` | 实际 model provider/model/base URL、RAG URL、token 是否配置、预算；placeholder 明确警告必降级 |
| `ai_service/runtime/driver.py` | `agent_start/end`、`intent`、`feature_resolution`、既有 `rag_call/model_call`、新增 `claim_validation`、`degraded` 错误码与预算 |
| `ai_service/retrieval.py` | `rag_http_ok/timeout/transport_error/error`：URL、HTTP 状态、命中数、resolution、耗时 |
| 外部 `knowledge_base/.../feature_knowledge/api.py` | `retrieve_start/done`：问题长度、过滤条件、命中、resolution、候选数、耗时、前三个 key |
| `deploy/knowledge_base/feature_rag_main.py` | `[RAG启动]`：实际 collection、Milvus URL、BGE 配置是否存在、device、token 是否配置；空集合警告 |

app 新增 `LOG_LEVEL` 设置（默认 INFO），AI-Service/RAG 继续读取同名环境变量。
`logging.basicConfig(..., force=True)` 保证 uvicorn 启动后应用日志级别生效。
日志只记录 run/turn/conversation id、计数、状态、错误码和耗时，不记录完整问题、
Authorization、模型 key 或 RAG token。

### 9.3 `verify.sh` 诊断与判定

除 RAG 直接检索与 Web 问答外，脚本读取最新 run 的 `run_id`，使用
`INTERNAL_SERVICE_TOKEN` 调用 `GET /internal/v1/agent/diagnostics?run_id=...`，
打印 `error_code`、diagnostics、最近 FAIL/DEGRADED 校验，并输出
`VERDICT=PASS/FAIL`。PASS 要求 turn `COMPLETED`、`outcome_type=ANSWER`，
且回答不含已知降级文案；FAIL 退出码为 1。非 CLARIFY 轮次的 Web TurnDetail
会清空 diagnostics，因此排障必须使用内部诊断接口或容器日志。

### 9.4 Windows 配置覆盖事实与共享桥接

`knowledge_base/com/shizhuang/kb/config/config.py` 在导入时以
`load_dotenv(..., override=True)` 读取 knowledge_base 仓库根目录 `.env`。
因此外部 PowerShell 的 `$env:MILVUS_URL` 等同名变量可能被文件覆盖；这不是
Linux `.env.product` 未生效。

为满足「以 deploy/.env.product 为准」，`feature_rag_main.py` 在导入 KB 配置后
再次应用部署 env：

- 自动探测入口目录、上一级、上两级的 `.env.production` / `.env.product` /
  `.env.product.txt`；`RAG_ENV_FILE` 可显式指定，文件不存在直接启动失败；
- 共享 `RAG_RETRIEVAL_TOKEN`、`FEATURE_CHUNKS_COLLECTION`、`KNOWLEDGE_ENV`、
  `FEATURE_QUALIFIER_PREFIXES`、`LOG_LEVEL`，并同步已导入的配置类属性；
- 不把 Linux `MILVUS_URL` / `BGE_DEVICE` / `BGE_MODEL_HOST_PATH` 直接用于
  Windows；Windows 专用 `RAG_MILVUS_URL`、`RAG_BGE_M3_PATH`、
  `RAG_BGE_DEVICE`、`RAG_BGE_FP16` 非空时覆盖，否则沿用 KB `.env`；
- `[RAG启动]` 打印实际 env 文件、collection、Milvus、BGE 路径/device、
  token 是否配置。只打印 token 配置状态，不打印内容。

没有修改 `D:\pyproject\knowledge_base` 的 `.env`，也没有重启或终止其正在
运行的进程。新入口已在本机以真实 `deploy/.env.product.txt` 执行导入冒烟：
collection、Milvus、BGE 路径、CUDA device、token 配置状态均符合预期。

### 9.5 实测与边界

- `ruff check feature_assistant ai_service tests deploy/build_deploy_zip.py deploy/build_package.py`：通过；
- 使用 `--noconftest` 并显式设置测试 `INTERNAL_SERVICE_TOKEN`，
  `tests/test_agent_client.py tests/test_agent_driver.py tests/test_http_rag_retrieval.py tests/test_production_config.py`
  共 66 passed；其中新增日志脱敏断言；
- 未在真实 Linux/Windows 链路执行新日志版本，未进行 Docker 构建；
- 2026-12-07 较早读取开发机 `deploy/.env.product.txt` 时，`MODEL_PROVIDER=placeholder`、
  `MODEL_API_KEY` 空；后续用户反馈真实飞书联调已跑通，说明部署环境可能已改用真实模型配置。
  本文不据此推断 Linux 当前值，排障以启动日志 `[启动] model_provider=...` 和实际 env 为准。
  `placeholder` 组合不会创建真实模型客户端，预期错误为 `NO_STRUCTURED_DRAFT`。

### 9.6 已有 `.env.production` 的更新口径（2026-12-07 补充）

部署目录已存在 `.env.production` 时，更新包解压不会覆盖该文件；不要把开发机的
`.env.product.txt` 再复制覆盖现网配置。推荐：

```bash
cd /root
unzip -o feature-assistant-deploy-20261207.zip
cd feature-assistant-deploy-20261207
export ENV_FILE=.env.production
export APP_ENV_FILE="$ENV_FILE"
bash deploy.sh
```

只改配置时使用 `bash deploy.sh --skip-build`。`deploy.sh` 自动探测顺序仍是
`.env.production` → `.env.product` → `.env.product.txt`，多文件并存时以显式
`ENV_FILE` 为准。该说明已同步到 `deploy/DEPLOY.flat.md`。

### 9.7 重新打包记录（同日）

- 产物：`dist/feature-assistant-deploy-20261207.zip`；
- 2026-12-07 文档更新后的最终包：132 个复制文件，约 296 KiB；
  SHA256 `baab33291d9449de064239653dcb4ee115e7ae40f0950609202af9835e54667a`；
- 包内包含新增 `ai_service_request_start`、`claim_validation`、`question_accepted`、
  `.env.product.txt` 探测、Windows `RAG_ENV_FILE` 配置桥接和 `VERDICT`；
  不包含真实 `.env` / `.env.product*`；
- `bash -n deploy.sh verify.sh` 通过（Git Bash），compose YAML 解析通过；
- 本机直接执行完整 `pytest` 仍在 Alembic/SQLite 初始化阶段报已知
  `no such table: main.conversations`，450 个 DB fixture 用例为 setup error；
  该结果不能当作本次代码回归结论，需按项目规范在沙箱外重跑完整测试。

