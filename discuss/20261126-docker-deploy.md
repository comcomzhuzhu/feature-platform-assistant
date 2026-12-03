# Docker Compose 部署（app + PostgreSQL）

> 日期：2026-11-26
> 状态：现行；新增部署文件，无业务代码变更
> 关联：[docker-compose.yml](../docker-compose.yml)、[Dockerfile](../Dockerfile)、[.env.production.example](../.env.production.example)

## 1. 目标与约束

生产部署形态：**单个 app 容器（FastAPI + 内嵌运行 worker）+ 单个 PostgreSQL 容器**，HTTPS 由宿主机上的 Nginx/Caddy 终结。

必须先遵守的约束：

1. **只能单实例**：运行 worker 与 `RunService` 的租约语义按单实例设计，`docker compose up --scale app=N` 会破坏领取与结算逻辑。
2. **迁移随启动执行**：`docker/entrypoint.sh` 先跑 `alembic upgrade head` 再启动 uvicorn；不要绕过入口脚本直接 `uvicorn`。
3. **数据库用 PostgreSQL**：SQLite 仅用于本地验证单写场景。
4. **飞书回调必须是 IPv4 公网可访问地址**：官方支持 `http://` 与 `https://` 两种协议，不强制 HTTPS。
   容器默认只绑定 `127.0.0.1:8000`，对外入口二选一：改成 `"8000:8000"` 直接暴露，
   或用 Nginx/Caddy 反代后提供 `http(s)://<IP或域名>/api/v1/channels/feishu/events`。
5. **身份仍是开发态**：`AUTH_MODE=dev_header` 允许请求头伪造用户，公网暴露前必须放在已鉴权的网关之后，或先接入 SSO/JWT（替换点见 `services/auth.py`）。

## 2. 部署文件

| 文件 | 作用 |
| --- | --- |
| `Dockerfile` | Python 3.12 slim 镜像，安装依赖 + `asyncpg`，非 root 用户运行 |
| `docker/entrypoint.sh` | 启动前执行迁移，再以单进程启动 uvicorn |
| `docker-compose.yml` | app + db 编排、健康检查、数据卷、端口绑定 |
| `.env.production.example` | 生产配置模板（PostgreSQL、飞书、模型、worker） |
| `.dockerignore` | 排除虚拟环境、测试、数据、密钥文件 |

## 3. 首次部署

### 3.1 服务器准备

需要 Docker Engine 与 Compose 插件，并放通 80/443：

```bash
docker --version
docker compose version
```

### 3.2 上传代码

把项目放到服务器任意目录（示例 `/opt/feature-assistant`），至少包含：

```text
Dockerfile
docker-compose.yml
docker/entrypoint.sh
alembic.ini
migrations/
feature_assistant/
requirements.txt
.env.production.example
```

无需上传 `.venv/`、`data/`、`tests/`。

### 3.3 生成生产配置

```bash
cd /opt/feature-assistant
cp .env.production.example .env.production
chmod 600 .env.production
```

必须修改的项：

- `POSTGRES_PASSWORD` 与 `DATABASE_URL` 中的密码，两处保持一致；
- `CORS_ORIGINS` 改成真实前端域名（JSON 数组，不要加外层引号）；
- `FEISHU_APP_ID` / `FEISHU_APP_SECRET` / `FEISHU_VERIFICATION_TOKEN` / `FEISHU_BOT_OPEN_ID`；
- 如已确定工单群，填 `FEISHU_WORK_ORDER_CHAT_IDS`（JSON 数组）。

### 3.4 构建并启动

```bash
docker compose up -d --build
docker compose ps
```

首次启动会依次：初始化 PostgreSQL → app 等待 db 健康 → 执行迁移 → 启动 API。

### 3.5 验证

```bash
curl -s http://127.0.0.1:8000/healthz
# {"status":"ok","worker_enabled":true,"model_provider":"placeholder",...}

docker compose logs -f app
```

### 3.6 目录与数据

- PostgreSQL 数据保存在命名卷 `feature-assistant_postgres_data`；
- 不要执行 `docker compose down -v`，会删除数据库卷。

## 4. HTTPS 反向代理

飞书回调支持 `http://` 与 `https://` 的 IPv4 公网地址，没有域名时可先用 `http://<公网IP>:端口` 跑通。
推荐在宿主机用 Nginx 或 Caddy 反代到 `127.0.0.1:8000`，把 80/443 作为唯一对外入口。

Nginx 示例（证书自行申请）：

```nginx
server {
    listen 80;
    server_name assistant.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    http2 on;
    server_name assistant.example.com;

    ssl_certificate     /etc/nginx/ssl/assistant.example.com.pem;
    ssl_certificate_key /etc/nginx/ssl/assistant.example.com.key;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # 模型调用可能较慢，读超时不要低于 MODEL_TIMEOUT_SECONDS
        proxy_read_timeout 120s;
    }
}
```

Caddy 等价配置：

```caddyfile
assistant.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

## 5. 飞书后台配置

1. 事件订阅请求地址：`http://<公网IP>:8000/api/v1/channels/feishu/events`（直接暴露）
   或 `https://<域名>/api/v1/channels/feishu/events`（反向代理）；无域名时可用 `<公网IP>.nip.io` 配合 Caddy 自动签发证书；
2. Verification Token 与 `.env.production` 的 `FEISHU_VERIFICATION_TOKEN` 一致；
3. **关闭事件加密**：当前实现收到 `encrypt` 字段会返回 400；
4. 订阅群消息事件并申请全量群消息权限（`im:message.group_msg` 等），权限未获批时自动退化为仅 @ 触发；
5. 应用发布后拉机器人进工单群，按 [20261126-thread-session-window.md](20261126-thread-session-window.md) 的约定发布合规告知。

## 6. 日常运维

### 6.1 升级

```bash
# 上传/拉取新代码后
docker compose build app
docker compose up -d app
```

迁移由 entrypoint 自动执行；新增迁移前先在本地 `alembic upgrade head` 验证。

### 6.2 回滚

```bash
# 切回上一版代码后重建
docker compose build app
docker compose up -d app
```

数据库迁移**不会自动回滚**。确需回退 schema 时手动执行 `alembic downgrade -1`，并先备份数据。

### 6.3 备份与恢复

```bash
# 备份
docker compose exec -T db pg_dump -U feature_assistant feature_assistant > backup_$(date +%F_%H%M).sql

# 恢复（会覆盖同名表结构外的数据前，先停 app 避免写入）
docker compose stop app
cat backup.sql | docker compose exec -T db psql -U feature_assistant -d feature_assistant
docker compose start app
```

### 6.4 修改配置

```bash
vim .env.production
docker compose up -d   # 环境变量变更需要重建容器才生效
```

## 7. 排障

| 现象 | 排查 |
| --- | --- |
| app 容器反复重启 | `docker compose logs app`；确认 `.env.production` 存在、`DATABASE_URL` 密码与 db 一致 |
| 日志提示缺少表 | 迁移未成功：手动执行 `docker compose run --rm app alembic upgrade head` 查看报错 |
| `/healthz` 不健康 | 数据库连通性检查失败：看 db 健康状态与密码；健康检查依赖 `SELECT 1` |
| 飞书 URL 校验失败 | 检查公网可达（http/https 均可）、端口/安全组、`FEISHU_VERIFICATION_TOKEN`；返回 400 时确认未开启事件加密 |
| 改了密码后连不上 | PostgreSQL 只在空数据目录初始化；旧卷需 `ALTER USER ... PASSWORD` 或重建卷（会丢数据） |
| 回答不投递 | 检查 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` 与机器人是否在群；看 `app` 日志中的投递重试 |

## 8. 已知限制

- worker 内嵌、单实例；多副本需要先切消息队列并补并发约束；
- 身份为 `dev_header`，不具备生产鉴权能力；
- 检索与模型默认仍是 placeholder，接入真实模型需配置 `MODEL_PROVIDER=openai_compatible` 等变量；
- 未支持飞书事件加密与交互卡片。
