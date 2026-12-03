#!/bin/sh
# 容器入口：先执行数据库迁移，再以单进程启动 API。
# 注意：运行 worker 与迁移都按单实例设计，不要用 --scale 启动多个 app 副本。
set -eu

if [ -z "${DATABASE_URL:-}" ]; then
    echo "[entrypoint] 缺少 DATABASE_URL，请检查 env_file（.env.production）" >&2
    exit 1
fi

echo "[entrypoint] 执行数据库迁移：alembic upgrade head"
alembic upgrade head

echo "[entrypoint] 启动 API：${API_HOST:-0.0.0.0}:${API_PORT:-8000}"
exec uvicorn feature_assistant.app:app \
    --host "${API_HOST:-0.0.0.0}" \
    --port "${API_PORT:-8000}"
