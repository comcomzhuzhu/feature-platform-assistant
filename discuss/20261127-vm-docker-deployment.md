# 虚拟机 Docker Compose 部署包

> 日期：2026-11-27
> 状态：已生成部署包 `dist/feature-assistant-deploy-20261127.zip`；本机未执行 Docker 构建，
> 需在目标虚拟机完成一次 `docker compose up -d --build` 验证。

## 1. 交付内容

压缩包根目录 `feature-assistant-deploy-20261127/`：

```text
Dockerfile
docker-compose.yml
.dockerignore
.env.production.example
requirements.txt
requirements.lock
alembic.ini
migrations/
feature_assistant/
docker/entrypoint.sh
DEPLOY.md
```

不包含 `.env.production`、测试、文档与本地数据。

## 2. 版本矩阵

| 组件 | 版本/镜像 |
| --- | --- |
| Python | 3.13（镜像 `python:3.13-slim`；开发环境 3.13.13） |
| PostgreSQL | `postgres:16-alpine` |
| FastAPI | 0.165.0 |
| Uvicorn | 0.54.0 |
| SQLAlchemy | 2.1.9 |
| Alembic | 1.20.1 |
| asyncpg | 0.32.0 |
| Pydantic | 2.14.4 |
| httpx | 0.28.1 |
| 应用镜像 | `dewu-feature-platform-assistant:20261127` |
| Docker Engine | 24+（建议） |
| Docker Compose | v2.20+（建议 v2.24+） |

依赖精确版本见 `requirements.lock`；Docker 构建使用
`pip install -r requirements.txt -c requirements.lock`，避免构建时漂移。

## 3. 部署步骤

> 不需要在宿主机安装 PostgreSQL：compose 的 `db` 服务使用 `postgres:16-alpine`，
> 数据在 `postgres_data` 卷。宿主机只需 Docker Engine + Compose v2。

```bash
# 1. 上传并解压
unzip feature-assistant-deploy-20261127.zip
cd feature-assistant-deploy-20261127

# 2. 配置
cp .env.production.example .env.production
vi .env.production   # 至少改 POSTGRES_PASSWORD / DATABASE_URL / 飞书凭据 / 模型

# 3. 构建并启动（国内可加 --build-arg PIP_INDEX_URL=...）
docker compose up -d --build

# 4. 检查
docker compose ps
curl http://127.0.0.1:8000/healthz
curl http://127.0.0.1:8000/api/v1/metrics
docker compose logs -f app
```

entrypoint 会先执行 `alembic upgrade head`，再以单进程启动 API（worker 内嵌）。
不要使用 `--scale app=N` 或多个副本，租约/worker 按单实例设计。

## 4. 关键配置

- `POSTGRES_DB/USER/PASSWORD` 与 `DATABASE_URL` 必须一致；密码建议只用字母数字。
- `DATABASE_URL` 主机固定为 compose 服务名 `db`；密码含特殊字符需 URL 编码。
- `FEISHU_BOT_OPEN_ID` 必须配置，否则群聊 @ 不触发。
- `FEISHU_VERIFICATION_TOKEN` 与飞书后台一致；**不支持加密事件**，后台需关闭 Encrypt Key。
- 飞书权限：`im:message.group_at_msg`、`im:message.group_msg`、`im:message:send_as_bot`、
  `im:message.reaction`（👀 回执）、`contact:user.base:readonly`（姓名，可选）。
- 回调地址：`http(s)://<域名>/api/v1/channels/feishu/events`；默认 app 只绑定
  `127.0.0.1:8000`，需 Nginx/Caddy 反代或改为 `8000:8000`。
- `AUTH_MODE=dev_header` 仅适合内网/已鉴权网关；公网必须加鉴权。

## 5. 备份、升级与回滚

```bash
# 备份
docker compose exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" > backup_$(date +%F).sql

# 升级：替换代码/镜像后
docker compose up -d --build

# 回滚镜像
docker compose down
docker compose up -d   # 使用上一版镜像 tag（需提前保留）
```

数据库迁移只前进；回滚代码前先确认迁移兼容性，必要时从备份恢复。

## 6. 限制与待验证

- 本机无 Docker（此前确认不可用），未执行镜像构建；需在虚拟机首次构建验证。
- 依赖锁定来自 Windows/Python 3.13 开发环境；Linux 下 `uvloop==0.23.0` 等需构建验证。
- 多实例部署不支持：进程内 worker、进程内指标、单实例租约语义。
- 指标 `/api/v1/metrics` 重启清零，不聚合。
- 飞书卡片折叠面板/回执需在测试企业确认渲染与权限。

## 7. 需要目标虚拟机确认的信息

1. CPU 架构：`uname -m`（x86_64 / aarch64）。
2. 系统：`cat /etc/os-release`。
3. Docker：`docker version`、`docker compose version`。
4. 资源：`free -h`、`df -h /var/lib/docker`、`nproc`（建议 ≥2C/4G/20GB）。
5. 端口：8000 是否空闲；是否有 Nginx/Caddy、域名与证书。
6. 网络：能否访问 Docker Hub/PyPI；是否需要国内镜像。
7. 数据库：是否复用外部 PostgreSQL；若复用，提供 host/port/db/user。
8. 飞书：回调公网 URL、是否 HTTPS、是否已有网关。
