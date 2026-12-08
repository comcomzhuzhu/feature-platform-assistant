# 打包流程（Windows 开发机 → Linux 部署包）

> 本文件是当前态流程说明；历史变更见 [20261207-flat-fullstack-deploy-zip.md](../discuss/20261207-flat-fullstack-deploy-zip.md)。
> 部署机的使用说明由 [deploy/DEPLOY.flat.md](../deploy/DEPLOY.flat.md) 生成，打包时写入包内 `DEPLOY.md`。

## 1. 适用范围

- 在 Windows 开发机生成 Linux 一键部署 zip；
- 产物解压后只需：`unzip -o <zip> && cd <目录> && bash deploy.sh`；
- 部署机不需要同级 `knowledge_base` 仓库，不使用 `.env.full` / `deploy/start.sh`。

## 2. 前置条件

| 项 | 要求 |
| --- | --- |
| 项目根目录 | `d:\pyproject\dewu-feature-platform-assistant` |
| Python | 项目根目录 `.venv`（Python 3.12+） |
| knowledge_base | 默认读取同级 `D:\pyproject\knowledge_base`，可用 `--kb-root` 覆盖 |
| 配置 | 仓库内不得出现真实 `.env.production`；包内只带 `.env.production.example` |

## 3. 打包前检查

```powershell
.\.venv\Scripts\python.exe -m ruff check feature_assistant tests ai_service
.\.venv\Scripts\python.exe -m ruff check deploy\build_deploy_zip.py deploy\build_package.py
.\.venv\Scripts\python.exe -m pytest -q
```

全部通过再打包。失败时不要发布，避免把不可运行代码带进生产包。

## 4. 打包命令

```powershell
cd d:\pyproject\dewu-feature-platform-assistant
.\.venv\Scripts\python.exe deploy\build_deploy_zip.py
```

可选参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--name` | `feature-assistant-deploy-20261208` | 顶层目录名 / zip 名（不含 `.zip`） |
| `--version` | `feature_assistant/__init__.py` 的 `__version__` | 包版本，写入 `DEPLOY.md` 与校验 |
| `--kb-root` | `<项目父目录>\knowledge_base` | knowledge_base 仓库根目录 |
| `--output` | `dist` | 输出目录 |

> 换发布日期时同步改脚本里的 `--name` 默认值，避免产物名与实际日期不一致。
> 版本号必须与部署机 `.env.production` 的 `APP_VERSION` 一致：`deploy.sh` 会用 `/healthz` 返回的版本与包内 `__version__` 对比，不一致直接失败。

## 5. 产物

```text
dist/feature-assistant-deploy-20261208.zip
dist/feature-assistant-deploy-20261208.zip.sha256
```

- 只复制源码/脚本/配置模板并计算 SHA256；
- 不构建镜像、不连接 Milvus、不部署；
- 成功或失败都不会在 `dist/` 留下 staging 目录（有对应测试）；
- `dist/` 只保留当前版本与上一个版本的 zip + `.sha256`；旧的 `.build-deploy-*`
  临时目录、历史解压目录、旧格式包（如 `feature-assistant-full-*.tar.gz`）应清理。

## 6. 包内容与排除项

包含：

- 代码目录：`feature_assistant/`、`ai_service/`、`migrations/`、`docker/`、`tests/`；
- 根文件：`Dockerfile`、`requirements.txt`、`requirements.lock`、`requirements-dev.txt`、
  `pyproject.toml`、`sitecustomize.py`、`alembic.ini`、`docker-compose.yml`、
  `docker-compose.rag.yml`、`docker-compose.prometheus.yml`、`deploy.sh`、`verify.sh`、
  `.env.production.example`、`.dockerignore`、`.github/workflows/*.yml`；
- `datasets/`：`feature_csv`、`adversarial_csv`、`raw`、`sop` 目录与 manifest、expected、scripts；
- `knowledge_base/`：最小检索源码、`Dockerfile`、`feature_rag_main.py`、
  `start_rag_windows.py`、`rag_windows.env.example`；
- `deploy/`：`build_package.py`、`build_deploy_zip.py`、`prometheus/prometheus.yml`；
- `DEPLOY.md`：由 `deploy/DEPLOY.flat.md` 替换 `{{PACKAGE_NAME}}` / `{{VERSION}}` 生成。

排除：

- 真实环境文件（`.env`、`.env.*`，只保留 `*.env.example`）；
- `__pycache__`、`.pytest_cache`、`.mypy_cache`、`.ruff_cache`、`logs/`、`*.pyc`、`*.log`、`*.tmp`；
- `dist/` 本身；
- `deploy/ticket_bot/`（Windows 飞书工单机器人，单独在 Windows 启动，不打进 Linux 包）；
- `deploy/patch_ticket_bot.py`（Windows 机器人一次性改造脚本，不进包）。

## 7. 打包后自检

1）核对 SHA256：

```powershell
Get-FileHash dist\feature-assistant-deploy-20261208.zip -Algorithm SHA256
Get-Content dist\feature-assistant-deploy-20261208.zip.sha256
```

2）抽查关键文件（端口绑定与 PG 归属修复必须在包内）：

```powershell
.\.venv\Scripts\python.exe -c "import zipfile; z=zipfile.ZipFile(r'dist\feature-assistant-deploy-20261208.zip'); c=z.read('feature-assistant-deploy-20261208/docker-compose.yml').decode(); d=z.read('feature-assistant-deploy-20261208/deploy.sh').decode(); print('ports 127.0.0.1:8000:8000:', '127.0.0.1:8000:8000' in c); print('compose project:', 'name: feature-assistant' in c); print('pg chown 70:', 'chown -R 70:70' in d)"
```

期望三行都是 `True`。

3）确认包内没有真实密钥：

```powershell
.\.venv\Scripts\python.exe -c "import zipfile; z=zipfile.ZipFile(r'dist\feature-assistant-deploy-20261208.zip'); print([n for n in z.namelist() if n.endswith('/.env.production') or n.endswith('/.env')])"
```

期望输出空列表。

## 8. 部署

上传 zip 到 Linux 后：

```bash
cd /root
unzip -o feature-assistant-deploy-20261208.zip

# 方案 A（推荐）：覆盖到原部署目录，保留已有 .env.production 与 nginx/运维习惯
cp -a feature-assistant-deploy-20261208/. feature-assistant-deploy-20261207/
cd feature-assistant-deploy-20261207

# 方案 B：使用新目录
# cd feature-assistant-deploy-20261208
# cp ../feature-assistant-deploy-20261207/.env.production .

bash deploy.sh
```

部署后验证：

```bash
docker compose --env-file .env.production -f docker-compose.yml ps
curl -s http://127.0.0.1:8000/healthz; echo
```

`ps` 中 app 的端口必须是 `127.0.0.1:8000->8000/tcp`；如果不是（例如被手工改成
`192.168.91.100:8000->8000/tcp`），`deploy.sh` 的 `curl http://127.0.0.1:8000/healthz`
会拿不到响应，最终报“`/healthz` 没有 version 字段”。此时把 compose 改回
`127.0.0.1:8000:8000` 并 `up -d --force-recreate app`，不要靠改 deploy.sh 绕过。

期望 `/healthz` 返回 `"version"` 与包内版本一致，`feishu_event_mode` 符合当前配置。

### 8.1 外部访问：只开放 nginx 8080

Windows 工单机器人和 Windows 评测都不能直连 8000（`dev_header` 身份可伪造）。
在 Linux 上用 nginx 8080 只反代必要路径：

```nginx
server {
    listen 8080;
    server_name _;

    # Windows 工单机器人：建群绑定回调
    location = /api/v1/internal/feishu/ticket-groups/bind {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        client_max_body_size 64k;
    }

    # Windows 评测：内部评测通道 + 诊断
    location /internal/v1/eval/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_read_timeout 180s;
    }
    location = /internal/v1/agent/diagnostics {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_read_timeout 180s;
    }
    location = /healthz {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
    }

    location / { return 404; }
}
```

写入 `/etc/nginx/conf.d/feature-assistant-bind.conf` 后：

```bash
nginx -t && systemctl reload nginx
nginx -T 2>/dev/null | grep -A45 'listen 8080'   # 确认加载了 healthz/eval
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/healthz   # 期望 200
```

Windows 验证与评测：

```powershell
curl.exe http://192.168.91.100:8080/healthz

cd d:\pyproject\dewu-feature-platform-assistant
.\.venv\Scripts\python.exe datasets\scripts\run_eval_suite.py `
  --base-url http://192.168.91.100:8080 `
  --internal-token "<INTERNAL_SERVICE_TOKEN>" `
  --limit 1
```

注意：本实例配置了真实飞书凭据时，评测会话（`external_ref=eval:<id>`）回答后的
飞书投递会失败并写日志，不影响评测快照；要完全干净可用不配飞书凭据的评测实例。

### 8.2 部署失败排查

| 日志/现象 | 处理 |
| --- | --- |
| `deploy.sh` 报“`/healthz` 没有 version 字段” | 先 `docker compose ... ps` 看端口是否 `127.0.0.1:8000->8000/tcp`；再看 `docker compose ... logs --tail=200 app` |
| app 日志 `pg_filenode.map: Permission denied` | `chown -R 70:70 /opt/feature-assistant/pgdata`，`restart db`，再 `up -d --force-recreate app` |
| app 容器 `Exited` 且 `address already in use` | `ss -lntp \| grep 8000` 找到占用进程并停止，再重建 app |
| app 正常但宿主机访问 8000 无响应 | 确认 compose 端口绑定为 `127.0.0.1:8000:8000`，不要手工改成非回环地址 |

## 9. 关键约束与已知坑

| 项 | 说明 |
| --- | --- |
| 端口绑定 | `docker-compose.yml` 中 app 默认 `127.0.0.1:8000:8000`，公网入口交给 Nginx/Caddy；确需直接暴露时谨慎评估 `dev_header` 身份风险 |
| 端口绑定漂移 | `deploy.sh` 固定用 `http://127.0.0.1:8000/healthz` 校验版本；若在服务器上把端口改成 `192.168.91.100:8000:8000` 等非回环地址，宿主机回环访问不到，部署会报“`/healthz` 没有 version 字段”。不要手工改 compose 端口；Windows 机器人等外部调用统一走 nginx 8080 只反代绑定路径 |
| Windows 评测访问 | 不要在 compose 里把 8000 暴露到局域网；在 nginx 8080 增加 `/internal/v1/eval/`、`/internal/v1/agent/diagnostics`、`/healthz` 反代，评测脚本用 `--base-url http://<VM_IP>:8080`，内部 token 走 `--internal-token` |
| PostgreSQL 归属 | `deploy.sh` 必须 `chown -R 70:70 "$PG_DATA_DIR"`。`postgres:16-alpine` 的 postgres 用户是 uid 70；写成 999 会导致运行中的库新连接报 `could not open file "global/pg_filenode.map": Permission denied`，表现为 app 启动失败但 db 健康检查正常 |
| 新目录缺配置 | zip 不含 `.env.production`；换新目录部署前必须先复制旧配置，否则 `deploy.sh` 会生成模板并因 `CHANGE_ME` 退出 |
| 项目名 | `docker-compose.yml` 固定 `name: feature-assistant`；新旧目录不会同时起两套容器，`up` 会替换同名容器 |
| 数据目录 | `PG_DATA_DIR` 在宿主机（默认 `/opt/feature-assistant/pgdata`），覆盖代码不影响数据 |
| knowledge_base | 缺失时打包直接失败，需先准备同级仓库或用 `--kb-root` 指定 |
| Windows 机器人 | `deploy/ticket_bot` 不在 Linux 包内，需在 Windows 单独启动；其 `config.json` 含密钥，已被 `.gitignore` 忽略 |

## 10. 回滚

1. 保留上一个 `dist/*.zip`；
2. 用旧 zip 覆盖到同一部署目录后重新 `bash deploy.sh`；
3. 数据库 schema 不回滚；涉及迁移的变更需先备份 `PG_DATA_DIR` 再升级。

## 11. 变更记录

| 日期 | 变更 |
| --- | --- |
| 2026-12-08 | 补齐外部访问边界：nginx 8080 只反代 bind / eval / diagnostics / healthz；新增部署失败排查表、dist 保留策略、deploy 脚本 ruff 检查 |
| 2026-12-08 | 补充端口绑定漂移排查：服务器手工把 app 端口改成非回环地址会导致 `deploy.sh` 读不到 `/healthz` 版本；明确部署后 `ps` 自检与 nginx 8080 边界 |
| 2026-12-08 | 首版：固化 Windows 打包流程、包内容/排除项、自检命令、部署与回滚、PG uid 70 与端口绑定约束 |
