#!/usr/bin/env bash
# 全链路验收：直接 RAG 检索 -> Web 提交问题 -> 轮询 TurnDetail -> 打印回答。
# 用法：bash deploy/verify.sh [问题]
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$DEPLOY_DIR/.." && pwd)"
ENV_FILE="$ROOT_DIR/.env.full"
[ -f "$ENV_FILE" ] || { echo "缺少 $ENV_FILE，先执行 bash deploy/start.sh"; exit 1; }

env_value() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1; }
APP_HOST_PORT="$(env_value APP_HOST_PORT)"
RAG_HOST_PORT="$(env_value RAG_HOST_PORT)"
RAG_RETRIEVAL_TOKEN="$(env_value RAG_RETRIEVAL_TOKEN)"
DEV_USER_ID="$(env_value DEV_USER_ID)"

APP_URL="http://127.0.0.1:${APP_HOST_PORT:-8000}"
RAG_URL="http://127.0.0.1:${RAG_HOST_PORT:-8009}"
USER_ID="${DEV_USER_ID:-verify-user}"
QUESTION="${1:-user_content_click_list 的序列长度、顺序和去重规则是什么？}"

command -v curl >/dev/null || { echo "需要 curl"; exit 2; }
command -v python3 >/dev/null || { echo "需要 python3 解析 JSON"; exit 2; }

echo "[1/3] RAG /retrieve ..."
RAG_BODY=$(python3 - "$QUESTION" <<'PY'
import json, sys
print(json.dumps({"query": sys.argv[1], "top_k": 5}, ensure_ascii=False))
PY
)
if [ -n "${RAG_RETRIEVAL_TOKEN:-}" ]; then
  RAG_RESPONSE=$(curl -fsS -X POST "$RAG_URL/retrieve" \
    -H 'Content-Type: application/json' \
    -H "Authorization: Bearer $RAG_RETRIEVAL_TOKEN" \
    -d "$RAG_BODY")
else
  RAG_RESPONSE=$(curl -fsS -X POST "$RAG_URL/retrieve" \
    -H 'Content-Type: application/json' \
    -d "$RAG_BODY")
fi
python3 - "$RAG_RESPONSE" <<'PY'
import json, sys
payload = json.loads(sys.argv[1])
hits = payload.get("hits") or []
print(f"  hits={len(hits)} resolution={payload.get('feature_resolution', {}).get('state')}")
for hit in hits[:3]:
    print(f"  - {hit.get('feature_key')} | {hit.get('resource_id')} | {hit.get('status')}")
if not hits:
    raise SystemExit("RAG 无命中：先检查 FEATURE_CHUNKS_COLLECTION、MILVUS_URL 与模型挂载")
PY

echo "[2/3] 提交 Web 问题（X-User-Id: $USER_ID）..."
ASK_BODY=$(python3 - "$QUESTION" <<'PY'
import json, sys
print(json.dumps({"question": sys.argv[1], "channel": "web"}, ensure_ascii=False))
PY
)
ASK_RESPONSE=$(curl -fsS -X POST "$APP_URL/api/v1/chat/messages" \
  -H 'Content-Type: application/json' \
  -H "X-User-Id: $USER_ID" \
  -d "$ASK_BODY")
read -r CONV_ID TURN_ID < <(python3 - "$ASK_RESPONSE" <<'PY'
import json, sys
p = json.loads(sys.argv[1])
print(p["conversation_id"], p["turn_id"])
PY
)
echo "  conversation=$CONV_ID turn=$TURN_ID"

echo "[3/3] 等待回答/澄清（最多 120 秒）..."
FINAL=""
for _ in $(seq 1 60); do
  TURN_JSON=$(curl -fsS "$APP_URL/api/v1/chat/turns/$TURN_ID" -H "X-User-Id: $USER_ID")
  FINAL=$(python3 - "$TURN_JSON" <<'PY'
import json, sys
turn = json.loads(sys.argv[1])
status = turn.get("status")
if status in ("COMPLETED", "FAILED", "CANCELLED", "SUPERSEDED"):
    messages = [m for m in turn.get("messages") or [] if m.get("direction") == "OUTBOUND"]
    answer = messages[-1].get("content") if messages else ""
    runs = turn.get("runs") or []
    diagnostics = runs[-1].get("diagnostics") if runs else {}
    print(json.dumps({"status": status, "answer": answer, "diagnostics": diagnostics}, ensure_ascii=False))
PY
)
  if [ -n "$FINAL" ]; then break; fi
  sleep 2
done

if [ -z "$FINAL" ]; then
  echo "  超时：turn 仍未结束。查看：docker compose -f deploy/docker-compose.full.yml logs --tail=100 app ai-service" >&2
  exit 1
fi

python3 - "$FINAL" <<'PY'
import json, sys
payload = json.loads(sys.argv[1])
print(f"  turn_status={payload['status']}")
print("  回答：")
print(payload.get("answer") or "(无出站回答)")
diag = payload.get("diagnostics") or {}
if diag:
    print("  diagnostics：" + json.dumps(diag, ensure_ascii=False)[:2000])
PY
