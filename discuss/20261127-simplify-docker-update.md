# 精简 Docker 部署与更新流程

> 日期：2026-11-27
> 状态：已实现，`ruff` 全绿、`pytest` 92 passed；无迁移。

## 1. 背景

原更新流程要求手工把新包里的 `feature_assistant/`、依赖清单逐个拷进旧目录，再手写
`docker compose build --build-arg ...` 与 `up -d`。步骤多、容易漏掉其中一步，出现
“已经更新但运行版本没变”的问题。参考同机电商服务的做法：代码全部进镜像，
`build: .` + `docker compose up -d --build` 一条命令完成。

## 2. 变更

1. **compose 内置构建参数**：`build.args.PIP_INDEX_URL` 默认清华镜像，
   不需要再手写 `--build-arg`；可用环境变量覆盖。
2. **PostgreSQL 数据目录固定为宿主机 bind mount** `/opt/feature-assistant/pgdata`，
   把虚拟机上的 SELinux 修复固化进仓库 compose；覆盖解压不会丢失该配置。
3. **新增 `deploy.sh`**：
   - 检查 `.env.production`；
   - `docker compose build`（可选 `--no-cache`）；
   - `docker compose up -d --force-recreate app`（不动数据库容器）；
   - 轮询 `/healthz`，比对包内 `__version__` 与运行版本，不一致或没有 `version`
     字段时打印 `docker compose logs --tail=120 app` 并以非 0 退出。
4. **更新流程统一为覆盖式**：`unzip -o` 覆盖同名目录，`.env.production` 不在包内、
   不会被覆盖；随后 `bash deploy.sh`。
5. **zip 固定包含顶层目录** `feature-assistant-deploy-20261127/`（此前用
   `ZipFile.CreateFromDirectory` 生成的是平铺包，在 `/root` 解压会把文件散落到 `/root`，
   `deploy.sh` 在 `/root` 执行时找不到 `.env.production`）。`deploy.sh` 找不到配置时
   会打印当前目录与 `/root`、`/opt` 下的候选 `.env.production`。
6. **配置恢复脚本 `recover-env.sh`**：从仍在运行的 app / db 容器环境变量还原
   `.env.production`（数据库密码、飞书与模型密钥），写入时不回显；容器已删除时按
   `DEPLOY.md` §2.1 手工重建并重置数据库密码。

## 3. 使用

首次部署：

```bash
mkdir -p /opt/feature-assistant/pgdata
chown 999:999 /opt/feature-assistant/pgdata
chcon -Rt svirt_sandbox_file_t /opt/feature-assistant/pgdata   # SELinux 开启时
bash deploy.sh
```

日常更新（3 步）：

```bash
cd /root
unzip -o feature-assistant-deploy-20261127.zip
cd feature-assistant-deploy-20261127 && bash deploy.sh
```

## 4. 限制

- `deploy.sh` 依赖宿主机有 `curl`；没有时改用 `docker compose exec -T app python -c ...`。
- 只重建 app 容器；compose 里 db 的结构变化（如改端口）仍需 `docker compose up -d db`。
- 覆盖解压会替换 `docker-compose.yml`；本包已包含虚拟机需要的 bind mount 配置。
- 镜像 tag 随版本变化（当前 `0.2.0`），旧镜像可 `docker tag` 保留用于回滚。

## 5. 涉及文件

| 文件 | 变更 |
| --- | --- |
| `docker-compose.yml` | build args 默认镜像；PG 改宿主机目录；镜像 tag 0.2.0 |
| `deploy.sh` | 新增一键构建、重建与版本校验 |
| `DEPLOY.md` | 首次部署与日常更新改为 `deploy.sh` 流程 |
| `README.md` | §4.2 Docker 部署同步 |
