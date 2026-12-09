#!/usr/bin/env bash
# 全链路一键启动：配置校验 -> 构建镜像 -> 启动 db/rag/app/ai-service -> 健康检查。
# 用法：bash deploy/start.sh [--no-cache] [--skip-build]
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$DEPLOY_DIR/.." && pwd)"
cd "$ROOT_DIR"

ENV_FILE="$ROOT_DIR/.env.full"
if [ ! -f "$ENV_FILE" ]; then
  cp "$DEPLOY_DIR/.env.full.example" "$ENV_FILE"
  echo "[start] 已生成 $ENV_FILE"
  echo "[start] 请先修改 CHANGE_ME 密码/密钥、MILVUS_URL、BGE_MODEL_HOST_PATH、MODEL_API_KEY，再重新执行。"
  exit 1
fi

# 只按 KEY=VALUE 读取需要的项，不 source 整个文件：密码里的 $、空格、引号
# 不应被 shell 当作代码执行或展开。
env_value() {
  sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1
}

# 只补缺失的新配置项，不覆盖现网已有值。
add_default() {
    local key="$1" value="$2"
    if ! grep -q "^${key}=" "$ENV_FILE"; then
        printf '\n# %s（start.sh 自动补齐，可手工修改）\n%s=%s\n' \
            "$key" "$key" "$value" >> "$ENV_FILE"
        echo "[start] + $key=$value"
        added=$((added + 1))
    fi
}
sync_env_defaults() {
    local added=0
    add_default AGENT_UNDERSTAND_SHADOW_ENABLED false
    add_default AGENT_UNDERSTAND_ROUTING_ENABLED false
    add_default AGENT_UNDERSTAND_TIMEOUT_SECONDS 3
    add_default AGENT_UNDERSTAND_MAX_TOKENS 512
    add_default AGENT_RUN_BUDGET_SECONDS 24
    add_default RAG_RETRIEVAL_TIMEOUT_SECONDS 5
    add_default AI_MODEL_TIMEOUT_SECONDS 12
    add_default AGENT_QUERY_FEATURE_ENABLED false
    add_default CATALOG_BASE_URL ""
    if [ "$added" -gt 0 ]; then
        echo "[start] 已向 $ENV_FILE 补齐 $added 个新配置项（未覆盖已有值）"
    fi
}
warn_budget_diff() {
    local key="$1" recommended="$2" current
    current="$(env_value "$key")"
    if [ -n "$current" ] && [ "$current" != "$recommended" ]; then
        echo "[start] 注意：$key=$current（卡 F 推荐 $recommended），未自动覆盖"
    fi
}

sync_env_defaults
warn_budget_diff AGENT_RUN_BUDGET_SECONDS 24
warn_budget_diff RAG_RETRIEVAL_TIMEOUT_SECONDS 5
warn_budget_diff AI_MODEL_TIMEOUT_SECONDS 12

POSTGRES_PASSWORD="$(env_value POSTGRES_PASSWORD)"
INTERNAL_SERVICE_TOKEN="$(env_value INTERNAL_SERVICE_TOKEN)"
AGENT_UNDERSTAND_ROUTING_ENABLED="$(env_value AGENT_UNDERSTAND_ROUTING_ENABLED)"
JWT_SECRET="$(env_value JWT_SECRET)"
RAG_RETRIEVAL_TOKEN="$(env_value RAG_RETRIEVAL_TOKEN)"
MILVUS_URL="$(env_value MILVUS_URL)"
BGE_MODEL_HOST_PATH="$(env_value BGE_MODEL_HOST_PATH)"
MODEL_API_KEY="$(env_value MODEL_API_KEY)"
RAG_HOST_PORT="$(env_value RAG_HOST_PORT)"
APP_HOST_PORT="$(env_value APP_HOST_PORT)"
AI_HOST_PORT="$(env_value AI_HOST_PORT)"
PG_DATA_DIR="$(env_value PG_DATA_DIR)"
KB_LOG_DIR="$(env_value KB_LOG_DIR)"

fail() { echo "[start] 配置错误：$*" >&2; exit 1; }

case "${POSTGRES_PASSWORD:-}" in
  ""|CHANGE_ME*) fail "POSTGRES_PASSWORD 未修改" ;;
esac
case "${INTERNAL_SERVICE_TOKEN:-}" in
  ""|CHANGE_ME*) fail "INTERNAL_SERVICE_TOKEN 未修改（openssl rand -hex 32）" ;;
esac
case "${JWT_SECRET:-}" in
  ""|CHANGE_ME*) fail "JWT_SECRET 未修改（openssl rand -hex 32）" ;;
esac
case "${RAG_RETRIEVAL_TOKEN:-}" in
  ""|CHANGE_ME*) fail "RAG_RETRIEVAL_TOKEN 未修改；容器间访问 /retrieve 必须配置同一个真实随机串" ;;
esac
[ -n "${MILVUS_URL:-}" ] || fail "MILVUS_URL 为空"
[ -n "${BGE_MODEL_HOST_PATH:-}" ] || fail "BGE_MODEL_HOST_PATH 为空"
[ -d "$BGE_MODEL_HOST_PATH" ] || fail "BGE_MODEL_HOST_PATH 不是目录：$BGE_MODEL_HOST_PATH"
case "${MODEL_API_KEY:-}" in
  ""|CHANGE_ME*) fail "必须配置真实 MODEL_API_KEY；AI-Service 不再提供 placeholder 生成兜底" ;;
esac

mkdir -p "${PG_DATA_DIR:-./data/pgdata}" "${KB_LOG_DIR:-./data/kb-logs}"
# 容器内 uid：postgres=999，raguser=10002。bind mount 目录需可写。
if [ "$(id -u)" = "0" ]; then
  chown -R 999:999 "${PG_DATA_DIR:-./data/pgdata}"
  chown -R 10002:10002 "${KB_LOG_DIR:-./data/kb-logs}"
fi

COMPOSE=(docker compose --project-directory "$ROOT_DIR" -f "$DEPLOY_DIR/docker-compose.full.yml" --env-file "$ENV_FILE")

if [ "${1:-}" != "--skip-build" ]; then
  echo "[start] 先构建新镜像（此阶段不停止旧服务）..."
  if [ "${1:-}" = "--no-cache" ]; then
    "${COMPOSE[@]}" build --no-cache
  else
    "${COMPOSE[@]}" build
  fi
else
  echo "[start] --skip-build：跳过镜像构建，直接替换容器。"
fi

# 与旧版使用同一 compose 项目名；down 会停止并移除旧 app/ai-service/db 容器，
# 但不会删除 bind-mounted 的 PG_DATA_DIR，也不加 -v 删除卷。
# 构建已成功后再 down，避免镜像构建失败时先把旧服务拆掉。
echo "[start] 替换旧容器（不删除宿主机数据目录）..."
"${COMPOSE[@]}" down --remove-orphans

echo "[start] 启动新服务..."
"${COMPOSE[@]}" up -d

echo "[start] 等待 feature-rag /health ..."
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${RAG_HOST_PORT:-8009}/health" >/dev/null 2>&1; then break; fi
  sleep 2
done
curl -fsS "http://127.0.0.1:${RAG_HOST_PORT:-8009}/health" >/dev/null \
  || { "${COMPOSE[@]}" logs --tail=120 feature-rag; fail "feature-rag 未就绪"; }

echo "[start] 等待 app /healthz（首次会执行 Alembic 迁移）..."
for _ in $(seq 1 90); do
  if curl -fsS "http://127.0.0.1:${APP_HOST_PORT:-8000}/healthz" >/dev/null 2>&1; then break; fi
  sleep 2
done
curl -fsS "http://127.0.0.1:${APP_HOST_PORT:-8000}/healthz" >/dev/null \
  || { "${COMPOSE[@]}" logs --tail=160 app; fail "app 未就绪"; }

echo "[start] 等待 ai-service /healthz ..."
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${AI_HOST_PORT:-8100}/healthz" >/dev/null 2>&1; then break; fi
  sleep 2
done
curl -fsS "http://127.0.0.1:${AI_HOST_PORT:-8100}/healthz" >/dev/null \
  || { "${COMPOSE[@]}" logs --tail=160 ai-service; fail "ai-service 未就绪"; }

echo "[start] 全部进程健康。理解路由开关：${AGENT_UNDERSTAND_ROUTING_ENABLED:-false}"
echo "  Session API : http://127.0.0.1:${APP_HOST_PORT:-8000}/docs"
echo "  AI-Service  : http://127.0.0.1:${AI_HOST_PORT:-8100}/healthz（仅本机）"
echo "  RAG         : http://127.0.0.1:${RAG_HOST_PORT:-8009}/health（仅本机）"
echo "  下一步      : bash deploy/verify.sh"
