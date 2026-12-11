"""LLM 结构化理解服务：一次调用、独立超时/token、失败降级。

设计依据：``docs/agent-runtime-selection.md`` §5。

失败语义（D1）：

- 网络/超时/5xx：重试 1 次；
- JSON 非法 / schema 失败 / 禁止项命中：不重试；
- 最终失败返回 ``UnderstandingResult(understanding=None)``，``error_code`` 为
  ``UNDERSTANDING_UNAVAILABLE``；调用方必须结算为 DEGRADED，不得落半可信答案；
- 本模块不抛未捕获异常，也不解析/改写模型自由文案。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Sequence

import httpx
from pydantic import ValidationError

from ai_service.contracts.request import HistoryMessage
from ai_service.contracts.understanding import Understanding
from ai_service.observability import metrics
from ai_service.settings import AIServiceSettings
from ai_service.understanding.prompt import PROMPT_VERSION, build_messages
from ai_service.utils import load_first_json_object

logger = logging.getLogger(__name__)

UNDERSTANDING_UNAVAILABLE = "UNDERSTANDING_UNAVAILABLE"
MAX_ATTEMPTS = 2


class UnderstandingFailure(StrEnum):
    """降级原因；只用于诊断与事件，不直接作为用户文案。"""

    TIMEOUT = "TIMEOUT"
    HTTP_ERROR = "HTTP_ERROR"
    INVALID_JSON = "INVALID_JSON"
    SCHEMA_INVALID = "SCHEMA_INVALID"
    FORBIDDEN_CONTENT = "FORBIDDEN_CONTENT"


@dataclass(frozen=True)
class UnderstandingResult:
    """一次理解调用的结果；成功与降级互斥。"""

    understanding: Understanding | None
    failure: UnderstandingFailure | None
    attempts: int
    latency_ms: int
    prompt_tokens: int | None
    completion_tokens: int | None
    model: str
    prompt_version: str = PROMPT_VERSION

    @property
    def ok(self) -> bool:
        return self.understanding is not None

    @property
    def error_code(self) -> str | None:
        return None if self.ok else UNDERSTANDING_UNAVAILABLE


class UnderstandingService:
    """OpenAI 兼容 Chat Completions 的结构化理解器；单次调用产出全部字段。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float,
        max_tokens: int,
        trust_env_proxy: bool = False,
        json_mode: bool = False,
        client: httpx.AsyncClient | None = None,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        normalized = base_url.strip().rstrip("/")
        parsed = httpx.URL(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.host:
            raise ValueError("MODEL_BASE_URL 必须是包含 host 的 http(s) URL")
        if not api_key.strip():
            raise ValueError("理解层需要 MODEL_API_KEY")
        if not model.strip():
            raise ValueError("理解层需要 MODEL_NAME")
        if timeout_seconds <= 0 or max_tokens <= 0:
            raise ValueError("理解层超时和 max_tokens 必须为正数")
        if max_attempts < 1:
            raise ValueError("理解层 max_attempts 必须 >= 1")
        self._url = f"{normalized}/chat/completions"
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._timeout_seconds = timeout_seconds
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(1.0, timeout_seconds))
        self._max_tokens = max_tokens
        self._trust_env_proxy = trust_env_proxy
        self._json_mode = json_mode
        self._client = client
        self._max_attempts = max_attempts

    @classmethod
    def from_settings(
        cls,
        settings: AIServiceSettings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> "UnderstandingService":
        """使用独立的理解层超时与 token 上限，不占用回答模型预算。"""

        return cls(
            base_url=settings.model_base_url,
            api_key=settings.model_api_key,
            model=settings.model_name,
            timeout_seconds=settings.agent_understand_timeout_seconds,
            max_tokens=settings.agent_understand_max_tokens,
            trust_env_proxy=settings.ai_model_trust_env_proxy,
            json_mode=settings.ai_model_json_mode_enabled,
            client=client,
        )

    @property
    def model(self) -> str:
        return self._model

    @property
    def timeout_seconds(self) -> float:
        return self._timeout_seconds

    @property
    def max_tokens(self) -> int:
        return self._max_tokens

    async def understand(
        self,
        question: str,
        history: Sequence[HistoryMessage] = (),
        *,
        run_id: str = "",
        turn_id: str = "",
    ) -> UnderstandingResult:
        """调用一次模型并返回结构化结果；任何失败都转为降级结果。"""

        started = time.perf_counter()
        payload: dict[str, object] = {
            "model": self._model,
            "messages": build_messages(question, history),
            "temperature": 0,
            "max_tokens": self._max_tokens,
        }
        if self._json_mode:
            payload["response_format"] = {"type": "json_object"}
        close_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=self._timeout, trust_env=self._trust_env_proxy
        )
        attempts = 0
        try:
            while attempts < self._max_attempts:
                attempts += 1
                try:
                    response = await client.post(
                        self._url,
                        json=payload,
                        headers={
                            "Authorization": f"Bearer {self._api_key}",
                            "Content-Type": "application/json",
                        },
                        timeout=self._timeout,
                    )
                except (httpx.TimeoutException, TimeoutError):
                    if attempts < self._max_attempts:
                        continue
                    return self._degraded(
                        UnderstandingFailure.TIMEOUT, attempts, started, run_id, turn_id
                    )
                except httpx.HTTPError:
                    if attempts < self._max_attempts:
                        continue
                    return self._degraded(
                        UnderstandingFailure.HTTP_ERROR, attempts, started, run_id, turn_id
                    )

                if 500 <= response.status_code <= 599:
                    if attempts < self._max_attempts:
                        continue
                    return self._degraded(
                        UnderstandingFailure.HTTP_ERROR,
                        attempts,
                        started,
                        run_id,
                        turn_id,
                        http_status=response.status_code,
                    )
                if not 200 <= response.status_code < 300:
                    return self._degraded(
                        UnderstandingFailure.HTTP_ERROR,
                        attempts,
                        started,
                        run_id,
                        turn_id,
                        http_status=response.status_code,
                    )

                prompt_tokens, completion_tokens = self._usage(response)
                try:
                    envelope = response.json()
                    choice = envelope["choices"][0]
                    content = choice["message"]["content"]
                except (ValueError, KeyError, IndexError, TypeError):
                    return self._degraded(
                        UnderstandingFailure.INVALID_JSON,
                        attempts,
                        started,
                        run_id,
                        turn_id,
                        prompt_tokens,
                        completion_tokens,
                    )
                finish_reason = choice.get("finish_reason")
                if not isinstance(finish_reason, str):
                    finish_reason = None
                if not isinstance(content, str) or not content.strip():
                    return self._degraded(
                        UnderstandingFailure.INVALID_JSON,
                        attempts,
                        started,
                        run_id,
                        turn_id,
                        prompt_tokens,
                        completion_tokens,
                        finish_reason=finish_reason,
                    )
                decoded = load_first_json_object(content)
                if decoded is None:
                    return self._degraded(
                        UnderstandingFailure.INVALID_JSON,
                        attempts,
                        started,
                        run_id,
                        turn_id,
                        prompt_tokens,
                        completion_tokens,
                        finish_reason=finish_reason,
                        preview=content,
                    )
                try:
                    understanding = Understanding.model_validate(decoded)
                except ValidationError as exc:
                    failure = (
                        UnderstandingFailure.FORBIDDEN_CONTENT
                        if "FORBIDDEN_CONTENT" in str(exc)
                        else UnderstandingFailure.SCHEMA_INVALID
                    )
                    return self._degraded(
                        failure,
                        attempts,
                        started,
                        run_id,
                        turn_id,
                        prompt_tokens,
                        completion_tokens,
                        finish_reason=finish_reason,
                        preview=content,
                    )

                latency_ms = self._elapsed_ms(started)
                metrics.incr("agent_understanding", result="ok")
                logger.info(
                    "understanding_finished run=%s turn=%s status=ok attempts=%d "
                    "task=%s aspects=%d mentions=%d clarify=%s clarify_reason=%s "
                    "confidence=%.2f latency_ms=%d prompt_tokens=%s completion_tokens=%s",
                    run_id,
                    turn_id,
                    attempts,
                    understanding.task_intent.value,
                    len(understanding.aspects),
                    len(understanding.feature_mentions),
                    understanding.needs_clarification,
                    (
                        understanding.clarification_reason.value
                        if understanding.clarification_reason is not None
                        else "-"
                    ),
                    understanding.confidence,
                    latency_ms,
                    prompt_tokens,
                    completion_tokens,
                )
                return UnderstandingResult(
                    understanding=understanding,
                    failure=None,
                    attempts=attempts,
                    latency_ms=latency_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    model=self._model,
                )

            return self._degraded(
                UnderstandingFailure.HTTP_ERROR, attempts, started, run_id, turn_id
            )
        except Exception as exc:  # noqa: BLE001 - 理解失败不得打断主链路
            logger.warning(
                "understanding_finished run=%s turn=%s status=degraded attempts=%d "
                "reason=UNEXPECTED_ERROR error_type=%s latency_ms=%d",
                run_id,
                turn_id,
                attempts,
                type(exc).__name__,
                self._elapsed_ms(started),
            )
            return self._degraded(
                UnderstandingFailure.HTTP_ERROR, attempts, started, run_id, turn_id
            )
        finally:
            if close_client:
                await client.aclose()

    def _degraded(
        self,
        failure: UnderstandingFailure,
        attempts: int,
        started: float,
        run_id: str,
        turn_id: str,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        *,
        http_status: int | None = None,
        finish_reason: str | None = None,
        preview: str | None = None,
    ) -> UnderstandingResult:
        latency_ms = self._elapsed_ms(started)
        metrics.incr(
            "agent_understanding",
            result="error",
            error_code=failure.value,
        )
        if failure in (
            UnderstandingFailure.INVALID_JSON,
            UnderstandingFailure.SCHEMA_INVALID,
        ):
            metrics.incr(
                "agent_schema_failures",
                stage="understanding",
                error_code=failure.value,
            )
        logger.warning(
            "understanding_finished run=%s turn=%s status=degraded attempts=%d "
            "reason=%s error_code=%s http_status=%s latency_ms=%d finish_reason=%s "
            "preview=%s",
            run_id,
            turn_id,
            attempts,
            failure.value,
            UNDERSTANDING_UNAVAILABLE,
            http_status if http_status is not None else "-",
            latency_ms,
            finish_reason or "-",
            _preview(preview),
        )
        return UnderstandingResult(
            understanding=None,
            failure=failure,
            attempts=attempts,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=self._model,
        )

    @staticmethod
    def _usage(response: httpx.Response) -> tuple[int | None, int | None]:
        try:
            usage = response.json().get("usage")
        except ValueError:
            return None, None
        if not isinstance(usage, dict):
            return None, None
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        return (
            prompt if isinstance(prompt, int) and not isinstance(prompt, bool) else None,
            completion
            if isinstance(completion, int) and not isinstance(completion, bool)
            else None,
        )

    @staticmethod
    def _elapsed_ms(started: float) -> int:
        return max(0, int((time.perf_counter() - started) * 1000))


def _preview(text: str | None, limit: int = 240) -> str:
    """把模型原文压成单行短预览，便于定位解析失败原因（截断/前后说明）。"""

    if not text:
        return "-"
    compact = " ".join(text.split())
    return compact[:limit] + ("…" if len(compact) > limit else "")
