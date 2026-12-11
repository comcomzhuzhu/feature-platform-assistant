# 理解层 HTTP 失败日志补 http_status（2026-12-11，联调支撑）

> 背景：真实联调日志只有
> `understanding_finished ... status=degraded attempts=1 reason=HTTP_ERROR error_code=UNDERSTANDING_UNAVAILABLE latency_ms=411`，
> 无法区分 4xx 的具体原因（401 key 无效 / 402 余额不足 / 429 限流 / 400 请求非法 / 3xx 代理拦截）。
> 本变更只补诊断日志，不改行为、不改错误码、不改契约。

## 1. 范围与改动

- `ai_service/understanding/service.py`
  - `_degraded()` 新增仅关键字参数 `http_status: int | None = None`；
  - 5xx 重试耗尽分支与非 2xx（非 5xx）分支传入 `response.status_code`；
  - 降级 warning 日志新增 `http_status=%s`，无状态码时输出 `-`；
  - 其余失败路径（超时/传输错误/JSON/schema/禁止项）行为与日志字段保持兼容。
- 未改：错误码 `UNDERSTANDING_UNAVAILABLE`、重试策略、超时、请求 payload、事件契约。

## 2. 测试

新增于 `tests/test_understanding_main_chain.py`：

| 用例 | 断言 |
| --- | --- |
| `test_http_error_log_includes_http_status`（400/401/402/429，4 例） | `attempts=1`，日志含 `http_status=<status>` |
| `test_server_error_log_includes_http_status`（503） | `attempts=2`，日志含 `http_status=503` |

定向：`tests/test_understanding_main_chain.py tests/test_understanding_service.py` **32 passed**；ruff 全绿。

## 3. 部署与验证状态

- 本变更需重新构建/重启 ai-service 后新日志才生效；**本次未改部署、未重启、未改生产 env**。
- 在重新部署前，可先用宿主机 curl 直接判定状态码（不打印 key）：

```bash
cd /root/feature-assistant-deploy-20261209   # 按实际部署目录
MODEL_BASE_URL=$(grep -m1 '^MODEL_BASE_URL=' .env.production | cut -d= -f2-)
MODEL_NAME=$(grep -m1 '^MODEL_NAME=' .env.production | cut -d= -f2-)
MODEL_API_KEY=$(grep -m1 '^MODEL_API_KEY=' .env.production | cut -d= -f2-)
curl -sS -o /tmp/ds.json -w 'HTTP %{http_code} in %{time_total}s\n' \
  "$MODEL_BASE_URL/chat/completions" \
  -H "Authorization: Bearer $MODEL_API_KEY" \
  -H 'Content-Type: application/json' \
  -d "{\"model\":\"$MODEL_NAME\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"max_tokens\":1}"
sed -n '1,5p' /tmp/ds.json
```

- 判定：401 → key 无效/过期；402 → 余额不足；429 → 限流（当前设计 4xx 不重试，直接
  `HTTP_ERROR`）；400 → 请求非法；3xx/407 → 代理或网关拦截。
- 该问题的完整诊断记录见联调会话；本文件只记录代码侧日志增强。
