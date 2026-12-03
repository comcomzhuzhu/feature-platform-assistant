# Docker Compose：db 容器关闭 seccomp 过滤

> 日期：2026-11-28
> 状态：已实现；仅部署配置变更；无迁移、无业务代码变化
> 关联：[docker-compose.yml](docker-compose.yml)、部署包 `dist/feature-assistant-deploy-20261127/`

## 1. 背景

在虚拟机上部署时，`db`（`postgres:16-alpine`）容器无法正常启动，必须手工在
`docker-compose.yml` 的 `db` 服务下增加：

```yaml
security_opt:
  - seccomp:unconfined
```

手工修改会在每次覆盖解压部署包时丢失，因此收敛进仓库与部署包。

## 2. 变更

1. 根目录 `docker-compose.yml` 的 `db` 服务增加上述 `security_opt`；
2. `dist/feature-assistant-deploy-20261127/docker-compose.yml` 同步；
3. 部署包 `DEPLOY.md` 的首次部署说明补充该内置项，避免再次手工修改。

## 3. 范围与取舍

- **只对 `db` 生效**：`app` 仍保留 Docker 默认 seccomp 配置。
- 代价：`db` 容器失去 seccomp 系统调用过滤，安全性略降；数据库不对外暴露端口、
  仅存在于 compose 内网，且运行在受控虚拟机中，风险可接受。
- 触发原因是 CentOS 7 等旧内核与 Docker 默认 seccomp 策略的兼容问题；
  换到新内核宿主机后可评估移除。

## 4. 验证

- `docker compose config` 输出中 `db` 服务包含 `seccomp:unconfined`；
- 重新执行 `bash deploy.sh` 后 `db` 能正常启动并变为 healthy；
- 应用版本仍为 `0.2.2`（本次未改 Python 代码）。
