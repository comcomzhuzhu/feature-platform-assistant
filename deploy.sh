#!/usr/bin/env bash
# 一键部署/更新：配置校验 -> 构建 app/ai-service（builtin 模式含 feature-rag）-> 启动 -> 健康检查。
# 用法：bash deploy.sh [--no-cache] [--skip-build]
# 预算覆盖（生产配置变更，需授权）：APPLY_BUDGET_DEFAULTS=true bash deploy.sh
#
# RAG_MODE=external（默认）：RAG 在外部（如 Windows GPU 服务），本包不构建 torch；
# RAG_MODE=builtin：叠加 docker-compose.rag.yml，在 Linux 本机跑 CPU 版 RAG。
set -euo pipefail
cd "$(dirname "$0")"

# 兼容历史命名：标准为 .env.production；本地也可能保存为 .env.product(.txt)。
ENV_FILE="${ENV_FILE:-}"
if [ -z "$ENV_FILE" ]; then
    for candidate in .env.production .env.product .env.product.txt; do
        if [ -f "$candidate" ]; then ENV_FILE="$candidate"; break; fi
    done
fi
ENV_FILE="${ENV_FILE:-.env.production}"

if [ ! -f "$ENV_FILE" ]; then
    cp .env.production.example "$ENV_FILE"
    echo "[deploy] 已生成 $ENV_FILE"
    echo "[deploy] 请先替换 CHANGE_ME_* 占位值，至少配置："
    echo "  POSTGRES_PASSWORD / DATABASE_URL"
    echo "  INTERNAL_SERVICE_TOKEN（app 与 ai-service 必须一致）"
    echo "  JWT_SECRET（Web 用户 JWT 必需）"
    echo "  RAG_MODE=external 时：RAG_BASE_URL / RAG_RETRIEVAL_TOKEN"
    echo "  RAG_MODE=builtin 时：RAG_RETRIEVAL_TOKEN / MILVUS_URL / BGE_MODEL_HOST_PATH"
    echo "  MODEL_API_KEY / MODEL_BASE_URL / MODEL_NAME（AI-Service 必需）"
    echo "[deploy] 修改后重新执行 bash deploy.sh"
    exit 1
fi

env_value() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1; }
is_placeholder() {
    case "${1:-}" in
        "" | *CHANGE_ME*) return 0 ;;
        *) return 1 ;;
    esac
}
has_template_syntax() {
    case "${1:-}" in
        '<'*'>' | '`'*'`' | *'openssl rand'*) return 0 ;;
        *) return 1 ;;
    esac
}
require_real() {
    if is_placeholder "$2" || has_template_syntax "$2"; then
        fail "$1 未配置，或仍是 CHANGE_ME/模板文本（如 <openssl rand -hex 32>、反引号）"
    fi
}
fail() { echo "[deploy] 配置错误：$*" >&2; exit 1; }

# 只补缺失的新配置项，不覆盖现网已有值；用于老 .env.production 升级新代码。
add_default() {
    local key="$1" value="$2"
    if ! grep -q "^${key}=" "$ENV_FILE"; then
        printf '\n# %s（deploy.sh 自动补齐，可手工修改）\n%s=%s\n' \
            "$key" "$key" "$value" >> "$ENV_FILE"
        echo "[deploy] + $key=$value"
        added=$((added + 1))
    fi
}
sync_env_defaults() {
    local added=0
    add_default AGENT_UNDERSTAND_TIMEOUT_SECONDS 3
    add_default AGENT_UNDERSTAND_MAX_TOKENS 512
    add_default AGENT_RUN_BUDGET_SECONDS 24
    add_default RAG_RETRIEVAL_TIMEOUT_SECONDS 5
    add_default AI_MODEL_TIMEOUT_SECONDS 12
    add_default AGENT_QUERY_FEATURE_ENABLED false
    add_default CATALOG_BASE_URL ""
    if [ "$added" -gt 0 ]; then
        echo "[deploy] 已向 $ENV_FILE 补齐 $added 个新配置项（未覆盖已有值）"
    fi
}
warn_budget_diff() {
    local key="$1" recommended="$2" current
    current="$(env_value "$key")"
    if [ -n "$current" ] && [ "$current" != "$recommended" ]; then
        echo "[deploy] 注意：$key=$current（卡 F 推荐 $recommended），未自动覆盖"
    fi
}
# 卡 F 预算覆盖：属生产配置变更，默认只提示；
# 需显式授权并记录现值后，用 APPLY_BUDGET_DEFAULTS=true bash deploy.sh 覆盖。
apply_budget_default() {
    local key="$1" value="$2" current
    current="$(env_value "$key")"
    if [ -z "$current" ]; then
        printf '\n# %s（deploy.sh 显式覆盖，可手工修改）\n%s=%s\n' \
            "$key" "$key" "$value" >> "$ENV_FILE"
        echo "[deploy] budget + $key=$value"
    elif [ "$current" != "$value" ]; then
        sed -i "s/^${key}=.*/${key}=${value}/" "$ENV_FILE"
        echo "[deploy] budget $key: $current -> $value"
    fi
}
apply_budget_defaults() {
    apply_budget_default AGENT_RUN_BUDGET_SECONDS 24
    apply_budget_default RAG_RETRIEVAL_TIMEOUT_SECONDS 5
    apply_budget_default AI_MODEL_TIMEOUT_SECONDS 12
    apply_budget_default AGENT_UNDERSTAND_TIMEOUT_SECONDS 3
}

sync_env_defaults

report_missing_template_keys() {
    local template=".env.production.example"
    [ -f "$template" ] || return 0
    local missing
    missing="$(comm -23 \
        <(grep -oE '^[A-Z0-9_]+' "$template" | sort -u) \
        <(grep -oE '^[A-Z0-9_]+' "$ENV_FILE" | sort -u))"
    [ -z "$missing" ] && return 0
    echo "[deploy] 提示：模板中有以下键未在 $ENV_FILE 设置（将使用代码默认值）："
    printf '%s\n' "$missing" | sed 's/^/  - /'
    echo "[deploy] 需要覆盖默认值时：bash deploy/env_sync.sh --append-missing，填好后重新部署"
    if [ "${STRICT_ENV_CHECK:-false}" = "true" ]; then
        fail "STRICT_ENV_CHECK=true 且存在未设置的模板键"
    fi
}
report_missing_template_keys

if [ "${APPLY_BUDGET_DEFAULTS:-false}" = "true" ]; then
    apply_budget_defaults
else
    warn_budget_diff AGENT_RUN_BUDGET_SECONDS 24
    warn_budget_diff RAG_RETRIEVAL_TIMEOUT_SECONDS 5
    warn_budget_diff AI_MODEL_TIMEOUT_SECONDS 12
    warn_budget_diff AGENT_UNDERSTAND_TIMEOUT_SECONDS 3
fi

POSTGRES_PASSWORD="$(env_value POSTGRES_PASSWORD)"
DATABASE_URL="$(env_value DATABASE_URL)"
INTERNAL_SERVICE_TOKEN="$(env_value INTERNAL_SERVICE_TOKEN)"
JWT_SECRET="$(env_value JWT_SECRET)"
JWT_ISSUE_ENABLED="$(env_value JWT_ISSUE_ENABLED)"
MODEL_API_KEY="$(env_value MODEL_API_KEY)"
MODEL_BASE_URL="$(env_value MODEL_BASE_URL)"
MODEL_NAME="$(env_value MODEL_NAME)"
AGENT_SEARCH_KNOWLEDGE_ENABLED="$(env_value AGENT_SEARCH_KNOWLEDGE_ENABLED)"
RAG_MODE="${RAG_MODE:-$(env_value RAG_MODE)}"
RAG_MODE="${RAG_MODE:-external}"
RAG_BASE_URL="$(env_value RAG_BASE_URL)"
RAG_RETRIEVAL_TOKEN="$(env_value RAG_RETRIEVAL_TOKEN)"
MILVUS_URL="$(env_value MILVUS_URL)"
BGE_MODEL_HOST_PATH="$(env_value BGE_MODEL_HOST_PATH)"
PG_DATA_DIR="$(env_value PG_DATA_DIR)"
KB_LOG_DIR="$(env_value KB_LOG_DIR)"
RAG_HOST_PORT="$(env_value RAG_HOST_PORT)"

case "$RAG_MODE" in
    external | builtin) ;;
    *) fail "RAG_MODE 只能是 external 或 builtin，当前为：$RAG_MODE" ;;
esac

require_real "POSTGRES_PASSWORD" "$POSTGRES_PASSWORD"
require_real "DATABASE_URL" "$DATABASE_URL"
require_real "INTERNAL_SERVICE_TOKEN" "$INTERNAL_SERVICE_TOKEN"
require_real "JWT_SECRET" "$JWT_SECRET"
[ "$JWT_ISSUE_ENABLED" = "false" ] || fail "生产环境必须设置 JWT_ISSUE_ENABLED=false"
require_real "MODEL_API_KEY" "$MODEL_API_KEY"
require_real "MODEL_BASE_URL" "$MODEL_BASE_URL"
require_real "MODEL_NAME" "$MODEL_NAME"
if [ "$AGENT_SEARCH_KNOWLEDGE_ENABLED" = "true" ]; then
    require_real "RAG_RETRIEVAL_TOKEN" "$RAG_RETRIEVAL_TOKEN"
    if [ "$RAG_MODE" = "external" ]; then
        require_real "RAG_BASE_URL" "$RAG_BASE_URL"
    else
        [ -n "$MILVUS_URL" ] || fail "RAG_MODE=builtin 时必须配置 MILVUS_URL"
        has_template_syntax "$MILVUS_URL" && fail "MILVUS_URL 含反引号或模板文本：$MILVUS_URL"
        has_template_syntax "$BGE_MODEL_HOST_PATH" && fail "BGE_MODEL_HOST_PATH 含反引号或模板文本"
        [ -n "$BGE_MODEL_HOST_PATH" ] && [ -d "$BGE_MODEL_HOST_PATH" ] \
            || fail "BGE_MODEL_HOST_PATH 不存在或不是目录：${BGE_MODEL_HOST_PATH:-<空>}"
    fi
fi

PG_DATA_DIR="${PG_DATA_DIR:-/opt/feature-assistant/pgdata}"
KB_LOG_DIR="${KB_LOG_DIR:-/opt/feature-assistant/kb-logs}"
mkdir -p "$PG_DATA_DIR"
if [ "$RAG_MODE" = "builtin" ]; then
    mkdir -p "$KB_LOG_DIR"
fi
if [ "$(id -u)" = "0" ]; then
    # postgres:16-alpine 的 postgres 用户是 uid/gid 70（Debian 镜像才是 999）。
    # 写错会把运行中的数据目录 chown 走，新连接报
    # "could not open file global/pg_filenode.map: Permission denied"。
    chown -R 70:70 "$PG_DATA_DIR"
    if [ "$RAG_MODE" = "builtin" ]; then
        chown -R 10002:10002 "$KB_LOG_DIR"
    fi
fi

export APP_ENV_FILE="$ENV_FILE"
echo "[deploy] 使用配置文件：$ENV_FILE"
COMPOSE=(docker compose --env-file "$ENV_FILE" -f docker-compose.yml)
if [ "$RAG_MODE" = "builtin" ]; then
    COMPOSE+=(-f docker-compose.rag.yml)
fi

EXPECTED=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' feature_assistant/__init__.py)
echo "[deploy] 包内版本：${EXPECTED:-unknown}；RAG_MODE=${RAG_MODE}；RAG 开关：${AGENT_SEARCH_KNOWLEDGE_ENABLED:-false}；链路：LLM 理解 → 策略 → 执行 → 生成 → 校验 → 渲染"

if [ "${1:-}" != "--skip-build" ]; then
    echo "[deploy] 构建镜像 ..."
    if [ "${1:-}" = "--no-cache" ]; then
        "${COMPOSE[@]}" build --no-cache
    else
        "${COMPOSE[@]}" build
    fi
else
    echo "[deploy] --skip-build：跳过镜像构建。"
fi

if [ "$RAG_MODE" = "builtin" ]; then
    echo "[deploy] 启动/更新 feature-rag ..."
    "${COMPOSE[@]}" up -d feature-rag
    echo "[deploy] 等待 feature-rag /health ..."
    RAG_READY=""
    for _ in $(seq 1 90); do
        if curl -fsS "http://127.0.0.1:${RAG_HOST_PORT:-8009}/health" >/dev/null 2>&1; then
            RAG_READY="yes"
            break
        fi
        sleep 2
    done
    if [ -z "$RAG_READY" ]; then
        echo "[deploy] 失败：feature-rag 未就绪" >&2
        "${COMPOSE[@]}" logs --tail=120 feature-rag || true
        exit 1
    fi
elif [ "$AGENT_SEARCH_KNOWLEDGE_ENABLED" = "true" ]; then
    echo "[deploy] 检查外部 RAG：${RAG_BASE_URL%/}/health ..."
    RAG_READY=""
    for _ in $(seq 1 30); do
        if curl -fsS "${RAG_BASE_URL%/}/health" >/dev/null 2>&1; then
            RAG_READY="yes"
            break
        fi
        sleep 2
    done
    if [ -z "$RAG_READY" ]; then
        echo "[deploy] 失败：外部 RAG 不可达：${RAG_BASE_URL%/}/health" >&2
        echo "[deploy] 检查 Windows RAG 是否启动、防火墙 8009、RAG_BASE_URL 是否为 Windows 局域网 IP" >&2
        exit 1
    fi
fi

echo "[deploy] 重建 app / ai-service（db 数据目录不动）..."
# external 模式下旧包可能留有 feature-rag 容器，--remove-orphans 会清理掉。
"${COMPOSE[@]}" up -d --remove-orphans --force-recreate app ai-service

echo "[deploy] 等待 app /healthz（首次会执行 Alembic 迁移）..."
VERSION=""
for _ in $(seq 1 90); do
    BODY=$(curl -fsS http://127.0.0.1:8000/healthz 2>/dev/null || true)
    VERSION=$(printf '%s' "$BODY" | sed -n 's/.*"version":"\([^"]*\)".*/\1/p')
    if [ -n "$VERSION" ]; then
        break
    fi
    sleep 2
done
if [ -z "$VERSION" ]; then
    echo "[deploy] 失败：/healthz 没有 version 字段" >&2
    "${COMPOSE[@]}" ps || true
    "${COMPOSE[@]}" logs --tail=160 app || true
    exit 1
fi
if [ -n "$EXPECTED" ] && [ "$VERSION" != "$EXPECTED" ]; then
    echo "[deploy] 失败：运行版本 ${VERSION} 与包内版本 ${EXPECTED} 不一致" >&2
    "${COMPOSE[@]}" logs --tail=160 app || true
    exit 1
fi

echo "[deploy] 等待 ai-service /healthz ..."
AI_READY=""
for _ in $(seq 1 90); do
    if curl -fsS http://127.0.0.1:8100/healthz >/dev/null 2>&1; then
        AI_READY="yes"
        break
    fi
    sleep 2
done
if [ -z "$AI_READY" ]; then
    echo "[deploy] 失败：ai-service 未就绪" >&2
    "${COMPOSE[@]}" logs --tail=160 ai-service || true
    exit 1
fi

echo "[deploy] 完成，运行版本：${VERSION}"
echo "  Session API : http://127.0.0.1:8000/docs"
echo "  AI-Service  : http://127.0.0.1:8100/healthz"
if [ "$RAG_MODE" = "builtin" ]; then
    echo "  RAG         : http://127.0.0.1:${RAG_HOST_PORT:-8009}/health（builtin）"
else
    echo "  RAG         : ${RAG_BASE_URL%/}/health（external）"
fi
echo "  下一步      : bash verify.sh   # 可选全链路验收"
