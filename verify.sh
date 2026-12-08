#!/usr/bin/env bash
# 全链路验收：RAG 检索 -> Web 提交问题 -> 轮询 TurnDetail -> 打印回答。
# 用法：bash verify.sh [问题]
set -euo pipefail
cd "$(dirname "$0")"

ENV_FILE="${ENV_FILE:-}"
if [ -z "$ENV_FILE" ]; then
  for candidate in .env.production .env.product .env.product.txt; do
    if [ -f "$candidate" ]; then ENV_FILE="$candidate"; break; fi
  done
fi
ENV_FILE="${ENV_FILE:-.env.production}"
[ -f "$ENV_FILE" ] || { echo "缺少 .env.production/.env.product，先执行 bash deploy.sh"; exit 1; }

env_value() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1; }
RAG_MODE="$(env_value RAG_MODE)"
RAG_MODE="${RAG_MODE:-external}"
RAG_BASE_URL="$(env_value RAG_BASE_URL)"
RAG_HOST_PORT="$(env_value RAG_HOST_PORT)"
RAG_RETRIEVAL_TOKEN="$(env_value RAG_RETRIEVAL_TOKEN)"
INTERNAL_SERVICE_TOKEN="$(env_value INTERNAL_SERVICE_TOKEN)"
VERIFY_BEARER_TOKEN="${VERIFY_BEARER_TOKEN:-$(env_value VERIFY_BEARER_TOKEN)}"
VERIFY_TOKEN_FILE="${VERIFY_TOKEN_FILE:-$(env_value VERIFY_TOKEN_FILE)}"

APP_URL="http://127.0.0.1:8000"
if [ "$RAG_MODE" = "builtin" ] || [ -z "$RAG_BASE_URL" ]; then
  RAG_URL="http://127.0.0.1:${RAG_HOST_PORT:-8009}"
else
  RAG_URL="${RAG_BASE_URL%/}"
fi
QUESTION="${1:-user_content_click_list 的序列长度、顺序和去重规则是什么？}"

command -v curl >/dev/null || { echo "需要 curl"; exit 2; }
command -v python3 >/dev/null || { echo "需要 python3 解析 JSON"; exit 2; }

if [ -z "$VERIFY_BEARER_TOKEN" ] && [ -n "$VERIFY_TOKEN_FILE" ]; then
  [ -f "$VERIFY_TOKEN_FILE" ] || {
    echo "VERIFY_TOKEN_FILE 不存在或不是普通文件：$VERIFY_TOKEN_FILE" >&2
    exit 2
  }
  VERIFY_BEARER_TOKEN="$(tr -d '\r\n' < "$VERIFY_TOKEN_FILE")"
fi
if [ -z "$VERIFY_BEARER_TOKEN" ]; then
  cat >&2 <<'MSG'
缺少 Web 用户 JWT：请设置 VERIFY_BEARER_TOKEN，或用 VERIFY_TOKEN_FILE 指向只含 token 的文件。
生产环境请由 SSO/测试签发方提供有效 token，不要为了验收开启 JWT_ISSUE_ENABLED。
本地联调可在 JWT_ISSUE_ENABLED=true 的非生产环境调用 POST /api/v1/auth/token 获取。
内部诊断使用 INTERNAL_SERVICE_TOKEN，不能用作用户 JWT，也不要用可伪造的用户 ID 请求头替代。
示例：VERIFY_TOKEN_FILE=/root/.verify-jwt bash verify.sh
MSG
  exit 2
fi
USER_AUTH=(-H "Authorization: Bearer $VERIFY_BEARER_TOKEN")

echo "[1/3] RAG /retrieve（$RAG_URL）..."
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

echo "[2/3] 提交 Web 问题（JWT Bearer）..."
ASK_BODY=$(python3 - "$QUESTION" <<'PY'
import json, sys
print(json.dumps({"question": sys.argv[1], "channel": "web"}, ensure_ascii=False))
PY
)
ASK_RESPONSE=$(curl -fsS -X POST "$APP_URL/api/v1/chat/messages" \
  -H 'Content-Type: application/json' \
  "${USER_AUTH[@]}" \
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
RUN_ID=""
for _ in $(seq 1 60); do
  TURN_JSON=$(curl -fsS "$APP_URL/api/v1/chat/turns/$TURN_ID" "${USER_AUTH[@]}")
  FINAL=$(python3 - "$TURN_JSON" <<'PY'
import json, sys
turn = json.loads(sys.argv[1])
status = turn.get("status")
if status in ("COMPLETED", "FAILED", "CANCELLED", "SUPERSEDED"):
    messages = [m for m in turn.get("messages") or [] if m.get("direction") == "OUTBOUND"]
    answer = messages[-1].get("content") if messages else ""
    runs = turn.get("runs") or []
    run = runs[-1] if runs else {}
    print(json.dumps({
        "status": status,
        "answer": answer,
        "run_id": run.get("id"),
        "trace_id": run.get("trace_id"),
        "outcome_type": run.get("outcome_type"),
    }, ensure_ascii=False))
PY
)
  if [ -n "$FINAL" ]; then
    RUN_ID=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("run_id") or "")' "$FINAL")
    break
  fi
  sleep 2
done

if [ -z "$FINAL" ]; then
  echo "  超时：turn 仍未结束。查看：APP_ENV_FILE=$ENV_FILE docker compose --env-file $ENV_FILE -f docker-compose.yml logs --tail=100 app ai-service" >&2
  exit 1
fi

DIAG_JSON=""
if [ -n "$RUN_ID" ] && [ -n "$INTERNAL_SERVICE_TOKEN" ]; then
  DIAG_JSON=$(curl -fsS "$APP_URL/internal/v1/agent/diagnostics?run_id=$RUN_ID" \
    -H "Authorization: Bearer $INTERNAL_SERVICE_TOKEN" || true)
else
  echo "  未取到 run_id 或 INTERNAL_SERVICE_TOKEN，跳过内部诊断"
fi

python3 - "$FINAL" "$DIAG_JSON" "$ENV_FILE" <<'PY'
import json, sys
payload = json.loads(sys.argv[1])
diagnostic = json.loads(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] else {}
env_file = sys.argv[3] if len(sys.argv) > 3 else ".env.production"
runs = diagnostic.get("runs") or []
diag = (runs[-1].get("diagnostics") if runs else {}) or {}
validations = (runs[-1].get("validations") if runs else []) or []
print(
    f"  turn_status={payload['status']} outcome={payload.get('outcome_type')} "
    f"run_id={payload.get('run_id')}"
)
print("  回答：")
print(payload.get("answer") or "(无出站回答)")
if diag:
    print("  error_code=" + str(diag.get("error_code")) + " retryable=" + str(diag.get("retryable")))
    print("  diagnostics：" + json.dumps(diag, ensure_ascii=False)[:2500])
failed = [v for v in validations if v.get("result") in ("FAIL", "DEGRADED")]
for item in failed[-5:]:
    print(
        "  validation="
        + str(item.get("check_name"))
        + " code="
        + str(item.get("error_code"))
        + " result="
        + str(item.get("result"))
    )
answer = payload.get("answer") or ""
outcome = payload.get("outcome_type")
passed = (
    payload["status"] == "COMPLETED"
    and outcome == "ANSWER"
    and "当前资料未能核实" not in answer
    and "暂时无法处理" not in answer
)
print("  VERDICT=" + ("PASS" if passed else "FAIL"))
if not passed:
    print(
        "  下一步：APP_ENV_FILE="
        + env_file
        + " docker compose --env-file "
        + env_file
        + " -f docker-compose.yml logs --tail=200 ai-service"
    )
    raise SystemExit(1)
PY
