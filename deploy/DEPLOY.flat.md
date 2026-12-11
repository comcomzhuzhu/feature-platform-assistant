# 特征平台助手：全链路部署手册（external RAG / builtin RAG）

> 发布包：`{{PACKAGE_NAME}}.zip`；应用版本：`{{VERSION}}`

## 1. 包内包含什么

| 组件 | 目录/镜像 | 端口 | 说明 |
| --- | --- | --- | --- |
| Session API + worker | `feature_assistant/`，镜像 `dewu-feature-platform-assistant` | 8000 | 会话、轮次、worker、迁移 |
| AI-Service | `ai_service/`，同一镜像不同命令 | 8100 | 意图、Agent、RAG/目录工具、模型生成 |
| Feature RAG（可选） | `knowledge_base/` + `docker-compose.rag.yml` | 8009 | 仅 `RAG_MODE=builtin` 时构建；CPU torch |
| PostgreSQL | `postgres:16-alpine` | 仅内网 | 业务库；启动时自动执行 Alembic 迁移 |

RAG 有两种模式：

| 模式 | 说明 | Linux 侧需要 |
| --- | --- | --- |
| `RAG_MODE=external`（默认） | RAG 跑在外部，例如 Windows GPU 服务 | `RAG_BASE_URL`、`RAG_RETRIEVAL_TOKEN` |
| `RAG_MODE=builtin` | 本包在 Linux 本机构建 CPU 版 RAG | `RAG_RETRIEVAL_TOKEN`、`MILVUS_URL`、`BGE_MODEL_HOST_PATH` |

外部分离模式不会构建 `feature-rag`，不会下载 CPU torch，也不会要求 Linux 上有 Milvus 或 BGE 模型。

## 2. 首次部署（推荐 external）

要求 Docker Engine + Compose v2、curl、可访问 PyPI（或内网镜像）。

```bash
unzip {{PACKAGE_NAME}}.zip
cd {{PACKAGE_NAME}}
cp .env.production.example .env.production
vi .env.production
bash deploy.sh
```

external 模式至少修改：

```bash
RAG_MODE=external
AGENT_SEARCH_KNOWLEDGE_ENABLED=true
RAG_BASE_URL=http://<Windows局域网IP>:8009
RAG_RETRIEVAL_TOKEN=<与 Windows RAG 一致>
```

同时保留/配置：

- `POSTGRES_PASSWORD` 与 `DATABASE_URL`（两处密码一致，且与已有 `PG_DATA_DIR` 中的库一致）；
- `INTERNAL_SERVICE_TOKEN`（app 与 ai-service 必须一致）；
- 真实 `JWT_SECRET`，并保持 `JWT_ISSUE_ENABLED=false`；
- 真实 `MODEL_API_KEY`、`MODEL_BASE_URL`、`MODEL_NAME`（AI-Service 启动必需，无 placeholder 兜底）；
- 飞书配置（如继续使用）。

`deploy.sh` 会先校验配置，再构建 `app`、`ai-service`，检查外部 RAG `/health`，
启动 `db → app → ai-service`，等待健康检查并校验 `/healthz` 版本。

## 3. Windows 侧启动 RAG（GPU）

在装有 CUDA torch 与 BGE-M3 模型的 Windows 机器上执行。检索代码已 vendored 到
`deploy/knowledge_base/kb_src`，**不再需要外部 knowledge_base 仓库**；启动器优先
使用本项目 `.venv`，缺依赖时依次回退 `deploy/knowledge_base/.venv` 和旧
`knowledge_base/.venv`。

**配置覆盖注意**：vendored 的 `kb_src/com/shizhuang/kb/config/config.py` 会用
`override=True` 加载 `kb_src/.env`；该文件不应存在。本入口在其后再次应用
部署 env 中的共享项，因此可以直接以 `deploy/.env.product.txt` 为准：

- 自动探测：当前目录、上一级（`deploy/`）、上两级（项目根）下的
  `.env.production` / `.env.product` / `.env.product.txt`；
- 也可显式指定：`$env:RAG_ENV_FILE = "D:\...\deploy\.env.product.txt"`；
- 共享：`RAG_RETRIEVAL_TOKEN`、`FEATURE_CHUNKS_COLLECTION`、`KNOWLEDGE_ENV`、
  `FEATURE_QUALIFIER_PREFIXES`、`LOG_LEVEL`；
- Windows 专用：`RAG_MILVUS_URL`、`RAG_BGE_M3_PATH`、`RAG_BGE_DEVICE`、
  `RAG_BGE_FP16`，避免误用 Linux builtin 的 `MILVUS_URL=host.docker.internal`
  和 `BGE_DEVICE=cpu`；这些专用键为空时沿用进程环境 / 部署 env；
- 启动日志 `[RAG启动]` 会打印实际生效的配置来源、集合、Milvus、BGE 路径、
  device 和 token 是否配置，不打印 token 内容。

启动命令（脚本自动设置 `PYTHONPATH` 与 RAG 环境变量，不需要手工拼 uvicorn）：

```powershell
cd <项目目录>\deploy\knowledge_base
python start_rag_windows.py
```

常用参数：

- `--token <64位hex>`：临时指定 `RAG_RETRIEVAL_TOKEN`；
- `--env-file <路径>`：共享部署 env，默认 `deploy/knowledge_base/rag_windows.env`；
- `--knowledge-root <路径>`：检索源码根目录，默认本目录 `kb_src`；
- `--python <python.exe>`：显式指定包含 RAG 依赖的解释器。

停止旧进程后再启动，确保加载新代码；不要同时保留两个监听 8009 的进程。
放通 Windows 防火墙 8009（管理员 PowerShell）：

```powershell
New-NetFirewallRule -DisplayName "Feature RAG 8009" `
  -Direction Inbound -Protocol TCP -LocalPort 8009 -Action Allow
```

在 Windows 本机验证：

```powershell
curl http://127.0.0.1:8009/health
```

在 Linux 上验证外部 RAG：

```bash
curl http://<Windows局域网IP>:8009/health
```

生产使用 Windows 时，要求：固定 IP、常开、防火墙仅放通内网、NSSM/计划任务守护进程、日志可查。
如果 Windows 只是开发机，不建议作为生产 RAG；改用 Linux GPU 或 `RAG_MODE=builtin`。

## 4. 日常更新

### 4.1 已有 `.env.production`（保留现网配置）

如果配置已经在 `/root/{{PACKAGE_NAME}}/.env.production`，上传新 zip 后**不要从模板覆盖它**，
也不要执行 `cp /root/.env.product.txt .env.production`。直接解压到同一目录并指定该文件：

```bash
cd /root
unzip -o {{PACKAGE_NAME}}.zip
cd {{PACKAGE_NAME}}

export ENV_FILE=.env.production
export APP_ENV_FILE="$ENV_FILE"
bash deploy.sh
```

`unzip -o` 只覆盖包内源码与脚本，不会覆盖已有 `.env.production`（该文件不在 zip 内）。
若新代码引入了配置项，按下面流程处理（不会覆盖现网已有值）：

```bash
# 1) 部署时自动提示缺失键（只列键名，不打印值）
bash deploy.sh

# 2) 需要覆盖默认值时：备份并把缺失键以注释追加到 env 末尾
bash deploy/env_sync.sh --append-missing

# 3) 编辑 .env.production，取消注释并填值，然后重新部署
bash deploy.sh

# 可选：发布门禁，存在缺失键时直接失败
STRICT_ENV_CHECK=true bash deploy.sh
```

- `.env.production.example` 是唯一随包分发的模板；代码新增配置项必须同时写入它。
- 真实 `.env.production` 不在 zip 内，`unzip -o` 不会覆盖；`env_sync.sh` 只追加缺失键，不动已有值。
- 只新增了带默认值的可选配置项时，可以跳过第 2 步，直接部署（使用代码默认值）。

只改配置、不重新构建镜像时：

```bash
export ENV_FILE=.env.production
bash deploy.sh --skip-build
```

`--skip-build` 仍会执行 `up -d --force-recreate app ai-service`，因此会重新创建容器并读取
`env_file`。手工运维时必须区分：

- `docker compose restart app ai-service` 只重启**现有容器**，不重建容器，也不会重新读取
  `env_file`；修改 `.env.production` 后这样重启不会让新变量生效。
- `docker compose ... up -d --force-recreate app ai-service` 会重建容器并重新读取 `env_file`，
  但使用现有镜像，**不会编译新代码**。
- 修改 Python 源码或镜像依赖后必须先 build：执行 `bash deploy.sh`；仅执行
  `up -d --force-recreate` 或 `--skip-build` 仍会运行旧镜像。

手工重建 app/ai-service 的完整命令（自定义 env 文件名时先替换）：

```bash
export ENV_FILE=.env.production
export APP_ENV_FILE="$ENV_FILE"
docker compose --env-file "$ENV_FILE" -f docker-compose.yml \
  up -d --force-recreate app ai-service
```

### 4.2 配置在 `/root/.env.product.txt`

只有现网配置确实保存在包外 `/root/.env.product.txt` 时，才复制为包内配置：

```bash
cd /root/{{PACKAGE_NAME}}
cp /root/.env.product.txt .env.product.txt
chmod 600 .env.product.txt
export ENV_FILE=.env.product.txt
bash deploy.sh
```

`deploy.sh` 也会自动探测 `.env.production` → `.env.product` → `.env.product.txt`；
当目录中同时存在多个文件时，显式 `ENV_FILE` 最稳妥。

`db` 容器与 `PG_DATA_DIR` 不会被重建或删除；app 启动前自动执行迁移。
怀疑构建缓存时执行 `bash deploy.sh --no-cache`。

## 5. 验证与关键日志

```bash
curl -s http://127.0.0.1:8000/healthz
curl -s http://127.0.0.1:8100/healthz
curl -s http://<Windows局域网IP>:8009/health

# 可选：RAG 检索 -> Web 提问 -> 轮询回答 + 内部诊断
# 二选一：VERIFY_BEARER_TOKEN=<用户 JWT>，或 VERIFY_TOKEN_FILE=<只含 JWT 的文件>
VERIFY_TOKEN_FILE=/root/.verify-jwt bash verify.sh \
  "user_content_click_list 的序列长度、顺序和去重规则是什么？"
```

`verify.sh` 自动识别 `.env.production`、`.env.product`、`.env.product.txt`，
也可用 `ENV_FILE=.env.product.txt bash verify.sh ...` 显式指定。它需要宿主机有
`python3`、`curl`，以及有效用户 JWT：优先读取环境变量 `VERIFY_BEARER_TOKEN`，
未设置时读取 `VERIFY_TOKEN_FILE`（文件内容只含 token，首尾换行会被去除），
也可把这两个键写入 `ENV_FILE`。两者都为空时脚本会在提问前报错退出。

生产环境的 JWT 由 SSO 或测试签发方提供，**不要为了验收把生产
`JWT_ISSUE_ENABLED` 改为 true**。非生产且已开启签发端点时，可调用
`POST /api/v1/auth/token` 获取测试 token。用户请求只发送
`Authorization: Bearer <VERIFY_BEARER_TOKEN>`；内部 diagnostics 继续使用
`INTERNAL_SERVICE_TOKEN`，两种 token 不能混用。

按 `run_id` 串联 Linux 两侧日志（`ENV_FILE` 换成实际文件名）：

```bash
export ENV_FILE=.env.product.txt   # 按实际文件名调整
export APP_ENV_FILE="$ENV_FILE"
docker compose --env-file "$ENV_FILE" -f docker-compose.yml logs --tail=500 app ai-service \
  | grep -E 'question_accepted|worker 领取|ai_service_request|agent_start|intent run|feature_resolution|rag_call|rag_http|model_call|claim_validation|degraded run|Agent 结算'
```

Windows RAG 控制台应出现 `retrieve_start` 与 `retrieve_done`；Linux AI-Service
应出现 `rag_http_ok`。各日志含义：

| 日志 | 定位段 |
| --- | --- |
| `question_accepted` / `worker 领取执行` | Web/飞书是否入队、worker 是否领取 |
| `ai_service_request_start` / `ai_service_http_response` | Session → AI-Service 网络、鉴权与 HTTP 状态 |
| `agent_start` / `intent run` / `feature_resolution` | 问题、意图、特征过滤与候选数 |
| `rag_http_*` / `rag_call` | Linux → Windows RAG 的 HTTP 状态、耗时、命中与过滤 |
| `model_call` | 是否真实调用模型、错误码与耗时 |
| `claim_validation` / `degraded run` | 证据校验失败码、修复结果和最终降级原因 |
| `Agent 结算` | run 最终 `outcome_type`、turn 状态和耗时 |

AI-Service 只有 OpenAI 兼容结构化模型链路；缺少以下任一配置时会拒绝启动，
不会退化为空草稿或占位回答。验收事实答案前必须设置：

```bash
MODEL_API_KEY=<真实密钥>
MODEL_BASE_URL=<OpenAI 兼容地址>
MODEL_NAME=<模型名>
```

存在性问答还必须设置 `AGENT_QUERY_FEATURE_ENABLED=true`、`CATALOG_BASE_URL` 与
`CATALOG_READ_TOKEN`，并由真实目录返回完整 coverage 和 `snapshot_version`；未就绪时
“有没有”类问题会降级，而不是由 RAG 或模型猜测不存在。

修改配置后执行 `bash deploy.sh --skip-build` 重新创建 app/ai-service 容器；
`docker compose restart` 不会重新读取 `env_file`，代码变更则必须重新 build。
详见 §4.1。

### 5.1 可选：Prometheus 长期指标

默认部署不启动 Prometheus。需要长期趋势时，在解压目录执行（`ENV_FILE` 按实际文件名调整）：

```bash
export ENV_FILE=.env.production
mkdir -p /opt/feature-assistant/prometheus deploy/prometheus/credentials
chown 65534:65534 /opt/feature-assistant/prometheus
INTERNAL_SERVICE_TOKEN="$(sed -n 's/^INTERNAL_SERVICE_TOKEN=//p' "$ENV_FILE" | tail -n 1)"
printf '%s' "$INTERNAL_SERVICE_TOKEN" > deploy/prometheus/credentials/internal_service_token
chown 65534:65534 deploy/prometheus/credentials/internal_service_token
chmod 600 deploy/prometheus/credentials/internal_service_token
docker compose --env-file "$ENV_FILE" \
  -f docker-compose.yml -f docker-compose.prometheus.yml up -d
```

抓取配置位于 `deploy/prometheus/prometheus.yml`，凭据文件不进入发布包；Prometheus
默认只绑定宿主机 `127.0.0.1:9090`。指标在应用进程内仍会于重启后清零。

## 6. 可选：builtin CPU RAG

没有外部 RAG 时，可让 Linux 包自己跑 CPU 版 RAG：

```bash
RAG_MODE=builtin
AGENT_SEARCH_KNOWLEDGE_ENABLED=true
RAG_RETRIEVAL_TOKEN=<真实随机串>
MILVUS_URL=http://<Milvus地址>:19530
FEATURE_CHUNKS_COLLECTION=kb_feature_chunks_evidence_20261205
BGE_MODEL_HOST_PATH=/opt/models/bge-m3
BGE_DEVICE=cpu
BGE_FP16=False
```

然后执行 `bash deploy.sh`。该模式会构建 `feature-rag` 镜像，首次需要下载 CPU torch，
镜像更大、检索更慢；BGE 模型不会打进镜像，需要提前放到宿主机目录。

## 7. 配置要点

| 变量 | 说明 |
| --- | --- |
| `ENV_FILE` | 部署/验收脚本外部覆盖配置文件名；自动探测 `.env.production` / `.env.product` / `.env.product.txt` |
| `VERIFY_BEARER_TOKEN` | `verify.sh` 使用的用户 JWT；与 `VERIFY_TOKEN_FILE` 二选一，优先于文件 |
| `VERIFY_TOKEN_FILE` | 只含用户 JWT 的本地文件路径；不要提交或打入发布包 |
| `LOG_LEVEL` | app 与 AI-Service 日志级别，默认 `INFO`；Windows RAG 也用同名变量 |
| `RAG_MODE` | `external`（默认）或 `builtin` |
| `AGENT_SEARCH_KNOWLEDGE_ENABLED` | `true` 时启用 RAG 工具 |
| `RAG_BASE_URL` | external 必填，例如 `http://192.168.91.101:8009`；不要带反引号 |
| `RAG_RETRIEVAL_TOKEN` | AI-Service 与 RAG 必须一致；生产不能为空 |
| `MILVUS_URL` | 仅 builtin 使用；容器内不能写 `127.0.0.1` |
| `FEATURE_CHUNKS_COLLECTION` | 已导入数据的 Milvus 集合；也共享给 Windows RAG 入口 |
| `BGE_MODEL_HOST_PATH` | 仅 builtin 使用；宿主机模型目录 |
| `BGE_DEVICE` / `BGE_FP16` | builtin 默认 CPU / False |
| `RAG_ENV_FILE` | 仅 Windows 启动前设置，显式指定共享部署 env；文件不存在会启动失败 |
| `RAG_MILVUS_URL` / `RAG_BGE_*` | 仅 Windows external RAG 使用；为空时沿用进程环境 / 部署 env |
| `PG_DATA_DIR` | PostgreSQL 数据目录，默认 `/opt/feature-assistant/pgdata` |
| `KB_LOG_DIR` | 仅 builtin 使用的 RAG 日志目录 |

## 8. 常见问题

| 现象 | 排查 |
| --- | --- |
| `deploy.sh` 报配置错误 | 按输出补齐 `.env.production` 中缺失或 `CHANGE_ME_*` 的项 |
| external 模式 RAG 不可达 | Windows RAG 是否启动、`RAG_BASE_URL` 是否为局域网 IP、防火墙 8009 |
| `/retrieve` 返回 401 | `RAG_RETRIEVAL_TOKEN` 在 AI-Service 与 RAG 两侧不一致 |
| `/retrieve` 返回 503 `RAG_RETRIEVAL_TOKEN_REQUIRED` | RAG 侧 `KNOWLEDGE_ENV=production` 但 token 为空 |
| `/retrieve` 无命中 | 检查 `MILVUS_URL`、集合名、BGE 模型目录与集合数据 |
| builtin 模式构建慢/镜像大 | 首次安装 CPU torch；没有 GPU 时属预期 |
| app 启动失败 | `docker compose --env-file .env.production logs --tail=200 app` |
| 升级后群不回复 | 检查工单群是否已绑定（日志“未绑定群”），补绑定回调 |

## 9. 安全

- 不要提交 `.env.production`；本包不包含真实密钥。
- PostgreSQL、AI-Service 默认只绑定 `127.0.0.1`。
- 外部 RAG 必须配置 token，并只在内网暴露 8009。
- Web 用户接口只接受有效 Bearer JWT；不要依赖可伪造的用户 ID 请求头，内部 token 也不能当用户 JWT。
- 定期备份 `PG_DATA_DIR` 与 Milvus 集合。
