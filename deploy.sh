#!/usr/bin/env bash
# 一键部署/更新：构建镜像 -> 重建 app 容器 -> 校验运行版本。
# 用法：bash deploy.sh [--no-cache]
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -f .env.production ]; then
    echo "[deploy] 当前目录：$(pwd)"
    echo "[deploy] 缺少 .env.production。已找到的候选：" >&2
    find /root /opt -maxdepth 4 -name .env.production 2>/dev/null | head -5 || true
    echo "[deploy] 修复：确认在部署目录执行，或 cp <上面的路径> ./.env.production 后重试" >&2
    exit 1
fi

EXPECTED=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' feature_assistant/__init__.py)
echo "[deploy] 包内版本：${EXPECTED:-unknown}"

if [ "${1:-}" = "--no-cache" ]; then
    echo "[deploy] 构建镜像（--no-cache）..."
    docker compose build --no-cache
else
    echo "[deploy] 构建镜像..."
    docker compose build
fi

echo "[deploy] 重建 app 容器（数据库容器不动）..."
docker compose up -d --force-recreate app

echo "[deploy] 等待 /healthz ..."
VERSION=""
for _ in $(seq 1 60); do
    BODY=$(curl -fsS http://127.0.0.1:8000/healthz 2>/dev/null || true)
    VERSION=$(printf '%s' "$BODY" | sed -n 's/.*"version":"\([^"]*\)".*/\1/p')
    if [ -n "$VERSION" ]; then
        break
    fi
    sleep 2
done

if [ -z "$VERSION" ]; then
    echo "[deploy] 失败：/healthz 没有 version 字段，容器可能没启动或仍是旧代码" >&2
    docker compose ps || true
    docker compose logs --tail=120 app || true
    exit 1
fi

echo "[deploy] 运行版本：${VERSION}"
if [ -n "$EXPECTED" ] && [ "$VERSION" != "$EXPECTED" ]; then
    echo "[deploy] 失败：运行版本与包内版本不一致（期望 ${EXPECTED}）" >&2
    docker compose logs --tail=120 app || true
    exit 1
fi

echo "[deploy] 完成。查看日志：docker compose logs -f app"
