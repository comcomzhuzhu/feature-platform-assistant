r"""真实模型网关能力探针（阶段 0）。

仅验证 OpenAI 兼容 Chat Completions 的工具调用与多轮回传，不参与线上路由。
默认使用 ``MockTransport`` 做离线协议自检；``--live`` 才读取 AI-Service 配置
发起真实请求。报告只含模型名、状态、用量和错误类别，不保存密钥、问题正文、
响应正文或 Authorization。

用法（项目根目录）：

```powershell
.\.venv\Scripts\python.exe -m ai_service.gateway_probe
.\.venv\Scripts\python.exe -m ai_service.gateway_probe --live
.\.venv\Scripts\python.exe -m ai_service.gateway_probe --live --output qoder/gateway-probe.json
```
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from ai_service.settings import AIServiceSettings, get_ai_settings

PROBE_VERSION = "gateway-tool-calling-v1"
PROBE_TOOL = {
    "type": "function",
    "function": {
        "name": "lookup_feature",
        "description": "按精确特征名查询目录；探针不会执行真实查询。",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "feature_ref": {"type": "string", "minLength": 1, "maxLength": 128},
                "limit": {"type": "integer", "minimum": 1, "maximum": 5},
            },
            "required": ["feature_ref"],
        },
    },
}
PROBE_MESSAGES = [
    {
        "role": "system",
        "content": "你是协议探针。需要查询时必须调用 lookup_feature，不要直接回答。",
    },
    {"role": "user", "content": "请查询特征 user_gender。"},
]


@dataclass(frozen=True)
class ProbeResult:
    """单项探测结果；不包含响应正文。"""

    name: str
    status: str
    http_status: int | None = None
    latency_ms: int | None = None
    detail: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": self.name, "status": self.status}
        if self.http_status is not None:
            payload["http_status"] = self.http_status
        if self.latency_ms is not None:
            payload["latency_ms"] = self.latency_ms
        if self.detail:
            payload["detail"] = self.detail
        return payload


class GatewayProbe:
    """执行两轮 Chat Completions，验证工具调用及工具结果回传。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 20.0,
        trust_env_proxy: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        normalized = base_url.strip().rstrip("/")
        parsed = httpx.URL(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.host:
            raise ValueError("MODEL_BASE_URL 必须是包含 host 的 http(s) URL")
        self._url = f"{normalized}/chat/completions"
        self._api_key = api_key
        self._model = model
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(5.0, timeout_seconds))
        self._trust_env_proxy = trust_env_proxy
        self._transport = transport

    async def run(self) -> dict[str, Any]:
        """返回可持久化的脱敏报告；网络/协议失败转为 failed 项而非异常。"""
        started = time.monotonic()
        results: list[ProbeResult] = []
        messages = [dict(item) for item in PROBE_MESSAGES]
        first: dict[str, Any] | None = None
        async with httpx.AsyncClient(
            transport=self._transport,
            timeout=self._timeout,
            trust_env=self._trust_env_proxy,
        ) as client:
            first, first_result = await self._first_call(client, messages)
            results.append(first_result)
            if first_result.status != "passed" or first is None:
                return self._report(started, results)
            messages.append(first["assistant_message"])
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": first["tool_call_id"],
                    "content": json.dumps(
                        {"ok": True, "feature_ref": first["arguments"].get("feature_ref")},
                        ensure_ascii=False,
                    ),
                }
            )
            second_result = await self._second_call(client, messages)
            results.append(second_result)
        return self._report(started, results)

    async def _first_call(
        self, client: httpx.AsyncClient, messages: list[dict[str, Any]]
    ) -> tuple[dict[str, Any] | None, ProbeResult]:
        payload = {
            "model": self._model,
            "messages": messages,
            "temperature": 0,
            "tools": [PROBE_TOOL],
            "tool_choice": "auto",
        }
        status, envelope, error = await self._post(client, payload)
        if error is not None:
            return None, error
        assert envelope is not None
        message = self._assistant_message(envelope)
        calls = message.get("tool_calls") if isinstance(message, dict) else None
        if not isinstance(calls, list) or not calls:
            return None, ProbeResult(
                "first_tool_call",
                "unsupported",
                http_status=status,
                detail="HTTP 成功但未返回 tool_calls",
            )
        call = calls[0]
        try:
            function = call["function"]
            name = function["name"]
            raw_arguments = function.get("arguments", "{}")
            arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else None
            call_id = call["id"]
        except (KeyError, TypeError, json.JSONDecodeError):
            return None, ProbeResult(
                "first_tool_call",
                "failed",
                http_status=status,
                detail="tool_calls 结构或 arguments JSON 非法",
            )
        if name != PROBE_TOOL["function"]["name"] or not isinstance(arguments, dict):
            return None, ProbeResult(
                "first_tool_call",
                "failed",
                http_status=status,
                detail="工具名或参数对象不符合探针 schema",
            )
        if not isinstance(arguments.get("feature_ref"), str) or not arguments["feature_ref"]:
            return None, ProbeResult(
                "first_tool_call",
                "failed",
                http_status=status,
                detail="缺少 feature_ref",
            )
        if not isinstance(call_id, str) or not call_id:
            return None, ProbeResult(
                "first_tool_call", "failed", http_status=status, detail="缺少 tool_call_id"
            )
        return (
            {
                "assistant_message": message,
                "tool_call_id": call_id,
                "arguments": arguments,
                "usage": self._usage(envelope),
            },
            ProbeResult("first_tool_call", "passed", http_status=status),
        )

    async def _second_call(
        self, client: httpx.AsyncClient, messages: list[dict[str, Any]]
    ) -> ProbeResult:
        payload = {
            "model": self._model,
            "messages": messages,
            "temperature": 0,
            "tools": [PROBE_TOOL],
            "tool_choice": "auto",
        }
        status, envelope, error = await self._post(client, payload)
        if error is not None:
            return error
        assert envelope is not None
        message = self._assistant_message(envelope)
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            return ProbeResult(
                "tool_result_followup",
                "unsupported",
                http_status=status,
                detail="工具结果回传后没有文本 content（可能继续请求工具）",
            )
        return ProbeResult("tool_result_followup", "passed", http_status=status)

    async def _post(
        self, client: httpx.AsyncClient, payload: dict[str, Any]
    ) -> tuple[int | None, dict[str, Any] | None, ProbeResult | None]:
        started = time.perf_counter()
        try:
            response = await client.post(
                self._url,
                json=payload,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
            )
        except httpx.TimeoutException:
            return None, None, ProbeResult(
                "chat_completion", "failed", detail="timeout", latency_ms=self._ms(started)
            )
        except httpx.TransportError as exc:
            return None, None, ProbeResult(
                "chat_completion",
                "failed",
                detail=f"transport:{type(exc).__name__}",
                latency_ms=self._ms(started),
            )
        latency = self._ms(started)
        if not 200 <= response.status_code < 300:
            category = "rate_limited" if response.status_code == 429 else "http_error"
            return response.status_code, None, ProbeResult(
                "chat_completion",
                "failed",
                http_status=response.status_code,
                latency_ms=latency,
                detail=category,
            )
        try:
            envelope = response.json()
        except ValueError:
            return response.status_code, None, ProbeResult(
                "chat_completion",
                "failed",
                http_status=response.status_code,
                latency_ms=latency,
                detail="响应不是合法 JSON",
            )
        if not isinstance(envelope, dict):
            return response.status_code, None, ProbeResult(
                "chat_completion",
                "failed",
                http_status=response.status_code,
                latency_ms=latency,
                detail="响应顶层不是对象",
            )
        return response.status_code, envelope, None

    @staticmethod
    def _assistant_message(envelope: dict[str, Any]) -> dict[str, Any] | None:
        try:
            message = envelope["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            return None
        return message if isinstance(message, dict) else None

    @staticmethod
    def _usage(envelope: dict[str, Any]) -> dict[str, Any]:
        usage = envelope.get("usage")
        if not isinstance(usage, dict):
            return {}
        return {
            key: usage[key]
            for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            if isinstance(usage.get(key), int) and not isinstance(usage[key], bool)
        }

    @staticmethod
    def _ms(started: float) -> int:
        return max(0, int((time.perf_counter() - started) * 1000))

    def _report(self, started: float, results: list[ProbeResult]) -> dict[str, Any]:
        statuses = {item.name: item.status for item in results}
        if not results:
            overall = "failed"
        elif any(item.status == "failed" for item in results):
            overall = "failed"
        elif any(item.status == "unsupported" for item in results):
            overall = "unsupported"
        elif all(item.status == "passed" for item in results) and len(results) == 2:
            overall = "passed"
        else:
            overall = "inconclusive"
        return {
            "probe_version": PROBE_VERSION,
            "mode": "live",
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "model": self._model,
            "overall": overall,
            "checks": [item.as_dict() for item in results],
            "statuses": statuses,
            "elapsed_ms": self._ms(started),
            "privacy": "不包含密钥、请求问题、工具参数值或响应正文",
        }


def offline_report() -> dict[str, Any]:
    """用合成响应验证探针自身能识别合法/缺失 tool_calls，不访问网络。"""

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        messages = payload.get("messages") or []
        if any(item.get("role") == "tool" for item in messages):
            message = {"role": "assistant", "content": "已完成协议探针。"}
        else:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_probe_1",
                        "type": "function",
                        "function": {
                            "name": "lookup_feature",
                            "arguments": json.dumps({"feature_ref": "user_gender"}),
                        },
                    }
                ],
            }
        return httpx.Response(
            200,
            json={
                "model": "offline-mock",
                "choices": [{"index": 0, "message": message}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
        )

    async def run() -> dict[str, Any]:
        probe = GatewayProbe(
            base_url="http://probe.invalid/v1",
            api_key="offline-not-a-secret",
            model="offline-mock",
            transport=httpx.MockTransport(handler),
        )
        report = await probe.run()
        report["mode"] = "offline_self_check"
        return report

    return asyncio.run(run())


def _live_report() -> dict[str, Any]:
    settings: AIServiceSettings = get_ai_settings()
    if not settings.model_api_key.strip():
        raise SystemExit("MODEL_API_KEY 未配置；未发起请求。可先运行默认离线自检。")
    probe = GatewayProbe(
        base_url=settings.model_base_url,
        api_key=settings.model_api_key,
        model=settings.model_name,
        timeout_seconds=settings.ai_model_timeout_seconds,
        trust_env_proxy=settings.ai_model_trust_env_proxy,
    )
    return asyncio.run(probe.run())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="向配置的真实模型网关发请求")
    parser.add_argument("--output", type=Path, help="把脱敏 JSON 报告写入指定路径")
    args = parser.parse_args()
    report = _live_report() if args.live else offline_report()
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["overall"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
