#!/usr/bin/env bash
# 对比 .env.production.example 与当前 env，列出模板中新增但线上未设置的键。
#
# 用法（在包根目录执行）：
#   bash deploy/env_sync.sh                  # 只列出缺失键
#   bash deploy/env_sync.sh --append-missing # 备份后把缺失键以注释形式追加到 env 末尾
#   bash deploy/env_sync.sh --strict         # 有缺失键时退出码 1（可用于发布门禁）
#
# 环境变量：ENV_FILE（默认 .env.production）、TEMPLATE（默认 .env.production.example）
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

ENV_FILE="${ENV_FILE:-.env.production}"
TEMPLATE="${TEMPLATE:-.env.production.example}"
APPEND=false
STRICT=false

usage() {
    echo "用法: bash deploy/env_sync.sh [--append-missing] [--strict]"
}

for arg in "$@"; do
    case "$arg" in
        --append-missing) APPEND=true ;;
        --strict) STRICT=true ;;
        -h|--help) usage; exit 0 ;;
        *) echo "[env_sync] 未知参数：$arg" >&2; usage; exit 2 ;;
    esac
done

if [ ! -f "$TEMPLATE" ]; then
    echo "[env_sync] 缺少模板：$TEMPLATE" >&2
    exit 1
fi
if [ ! -f "$ENV_FILE" ]; then
    echo "[env_sync] 缺少 env：$ENV_FILE" >&2
    exit 1
fi

key_list() {
    grep -oE '^[A-Z0-9_]+' "$1" | sort -u
}

missing="$(comm -23 <(key_list "$TEMPLATE") <(key_list "$ENV_FILE"))"
if [ -z "$missing" ]; then
    echo "[env_sync] $ENV_FILE 已包含模板中的全部键"
    exit 0
fi

count="$(printf '%s\n' "$missing" | wc -l | tr -d ' ')"
echo "[env_sync] 模板中有 $count 个键未在 $ENV_FILE 设置（将使用代码默认值）："
printf '%s\n' "$missing" | sed 's/^/  - /'
echo "[env_sync] 需要覆盖默认值时：--append-missing 追加注释行，填好后重新部署。"

if [ "$APPEND" = true ]; then
    backup="${ENV_FILE}.bak.$(date +%Y%m%d%H%M%S)"
    cp "$ENV_FILE" "$backup"
    echo "[env_sync] 已备份：$backup"
    {
        printf '\n# ==== env_sync %s 追加：取消注释并填值后重新部署 ====\n' \
            "$(date '+%Y-%m-%d %H:%M:%S')"
        while IFS= read -r key; do
            [ -n "$key" ] || continue
            # 已经写过（含注释形式）的键不重复追加。
            if grep -qE "^#?[[:space:]]*${key}=" "$ENV_FILE"; then
                continue
            fi
            line="$(grep -m1 -E "^${key}=" "$TEMPLATE" || true)"
            printf '# %s\n' "${line:-${key}=}"
        done <<< "$missing"
    } >> "$ENV_FILE"
    echo "[env_sync] 已把缺失键以注释形式追加到 $ENV_FILE；编辑后执行 bash deploy.sh。"
fi

if [ "$STRICT" = true ]; then
    exit 1
fi
