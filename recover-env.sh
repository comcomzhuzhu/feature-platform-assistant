#!/usr/bin/env bash
# 从仍在运行的旧容器恢复 .env.production。
# 只读取容器环境变量写入文件，不向终端回显任何密钥。
set -euo pipefail
cd "$(dirname "$0")"

if [ -f .env.production ]; then
    echo "[recover] .env.production 已存在；如需重来：mv .env.production .env.production.bak" >&2
    exit 1
fi

find_container() {
    svc="$1"
    id=$(docker ps -aq \
        --filter "label=com.docker.compose.project=feature-assistant" \
        --filter "label=com.docker.compose.service=${svc}" | head -1)
    if [ -z "$id" ]; then
        id=$(docker ps -aq --filter "label=com.docker.compose.service=${svc}" | head -1)
    fi
    if [ -z "$id" ]; then
        id=$(docker ps -aq --filter "name=feature-assistant-${svc}" | head -1)
    fi
    printf '%s' "$id"
}

APP_ID=$(find_container app)
DB_ID=$(find_container db)

if [ -z "$APP_ID" ] && [ -z "$DB_ID" ]; then
    echo "[recover] 没找到旧容器，无法恢复原始密钥。" >&2
    echo "[recover] 请按 DEPLOY.md §2.1 的手工流程重建；数据库密码必须与现有 pgdata 一致。" >&2
    exit 1
fi

env_of() { docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" 2>/dev/null || true; }
pick() { printf '%s\n' "$2" | sed -n "s/^$1=//p" | head -1; }

APP_ENV=$(env_of "$APP_ID")
DB_ENV=$(env_of "$DB_ID")

db_user=$(pick POSTGRES_USER "$DB_ENV")
db_pass=$(pick POSTGRES_PASSWORD "$DB_ENV")
db_name=$(pick POSTGRES_DB "$DB_ENV")
database_url=$(pick DATABASE_URL "$APP_ENV")

[ -n "$db_user" ] || db_user=feature_assistant
[ -n "$db_name" ] || db_name=feature_assistant
if [ -z "$db_pass" ]; then
    echo "[recover] 未从 db 容器读到 POSTGRES_PASSWORD，无法恢复；请按 DEPLOY.md §2.1 手工处理" >&2
    exit 1
fi
if [ -z "$database_url" ]; then
    database_url="postgresql+asyncpg://${db_user}:${db_pass}@db:5432/${db_name}"
    echo "[recover] 警告：未读到 app 容器 DATABASE_URL，已按 db 变量拼接；密码含 @ : / 时需手工 URL 编码" >&2
fi
if [ -z "$APP_ID" ]; then
    echo "[recover] 警告：未找到 app 容器，飞书与模型配置需要手工补全" >&2
fi

copy_if() {
    key="$1"
    val=$(pick "$key" "$APP_ENV")
    if [ -n "$val" ]; then
        printf '%s=%s\n' "$key" "$val"
    fi
}

umask 077
{
    echo "# 由 recover-env.sh 从旧容器恢复；请勿提交到版本库"
    echo "POSTGRES_DB=${db_name}"
    echo "POSTGRES_USER=${db_user}"
    echo "POSTGRES_PASSWORD=${db_pass}"
    echo "DATABASE_URL=${database_url}"
    for key in \
        API_HOST API_PORT SQL_ECHO CORS_ORIGINS AUTH_MODE DEV_USER_ID \
        WORKER_ENABLED WORKER_POLL_INTERVAL_SECONDS RUN_LEASE_SECONDS \
        MAX_ATTEMPTS RETRY_DELAY_SECONDS GROUP_COLLECT_SECONDS \
        MAX_DELIVERY_ATTEMPTS DELIVERY_RETRY_DELAY_SECONDS \
        CONVERSATION_REMINDER_MINUTES CONVERSATION_AUTO_CLOSE_HOURS CONVERSATION_CLOSE_GRACE_MINUTES \
        CSAT_ENABLED CSAT_MAX_AGE_DAYS \
        FEISHU_APP_ID FEISHU_APP_SECRET FEISHU_API_BASE FEISHU_VERIFICATION_TOKEN \
        FEISHU_BOT_OPEN_ID FEISHU_RECEIPT_REACTION_ENABLED FEISHU_HANDOFF_CHAT_ID \
        MODEL_PROVIDER MODEL_BASE_URL MODEL_API_KEY MODEL_NAME MODEL_TIMEOUT_SECONDS \
        RETRIEVAL_PROVIDER; do
        copy_if "$key"
    done
    echo "FEISHU_LONG_CONNECTION_ENABLED=true"
} > .env.production
chmod 600 .env.production

echo "[recover] 已生成 .env.production（未回显密钥）"
echo "[recover] 下一步：bash deploy.sh"
