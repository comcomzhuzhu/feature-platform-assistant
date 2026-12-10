"""LLM 结构化理解 shadow：只记录，不参与路由，不改变线上答案。

本模块提供结构化理解契约与 OpenAI 兼容实现：

- ``ConversationUnderstanding`` 是服务端枚举/有界字段的结构化理解结果；
- ``UnderstandingShadow`` 调用一次 OpenAI 兼容 Chat Completions，独立短超时；
- 任何失败（超时/HTTP/JSON/schema/禁止内容）都返回 fallback，由调用方保留规则结果；
- shadow 模式只写结构化日志与指标；routing 模式由 driver 读取 understanding，
  但 workflow、claims 与最终答案仍由确定性 policy/claims 层决定。

默认关闭（``AGENT_UNDERSTAND_SHADOW_ENABLED`` / ``AGENT_UNDERSTAND_ROUTING_ENABLED``），
关闭时不发起任何额外调用。
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Sequence

import httpx
from pydantic import Field, ValidationError, field_validator

from ai_service import metrics
from ai_service.contracts.agent import Aspect, ContractModel, TaskIntent
from ai_service.settings import AIServiceSettings

logger = logging.getLogger(__name__)

PROMPT_VERSION = "understanding-shadow-v1"


class MentionSource(StrEnum):
    CURRENT = "current"
    HISTORY = "history"


class SopScenario(StrEnum):
    REGISTER_FEATURE = "register_feature"
    CHANGE_DEFINITION = "change_definition"
    REQUEST_PERMISSION = "request_permission"
    ONCALL = "oncall"
    OTHER = "other"


class ClarificationReason(StrEnum):
    MISSING_SUBJECT = "missing_subject"
    MULTIPLE_NAMES = "multiple_names"
    MIXED_ASPECTS = "mixed_aspects"
    AMBIGUOUS_REF = "ambiguous_ref"
    OTHER = "other"


class ShadowFallbackReason(StrEnum):
    TIMEOUT = "TIMEOUT"
    HTTP_ERROR = "HTTP_ERROR"
    INVALID_JSON = "INVALID_JSON"
    SCHEMA_INVALID = "SCHEMA_INVALID"
    FORBIDDEN_CONTENT = "FORBIDDEN_CONTENT"


_FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("URL", re.compile(r"https?://", re.IGNORECASE)),
    (
        "SQL",
        re.compile(
            r"\b(?:select|insert|update|delete|drop|alter|create|truncate)\b",
            re.IGNORECASE,
        ),
    ),
    ("TOOL", re.compile(r"\b(?:search_knowledge|query_feature)\b", re.IGNORECASE)),
    (
        "WORKFLOW",
        re.compile(
            r"\b(?:knowledge_answer|feature_answer|feature_consultation|"
            r"feature_requirement)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "PERMISSION",
        re.compile(r"(?:permission|权限码|knowledge:read|tool:)", re.IGNORECASE),
    ),
    (
        "EXISTENCE",
        re.compile(
            r"(?:不存在|未被收录|未被登记|未收录|未登记|查无|已存在|已收录|已登记|存在于)"
        ),
    ),
)


def _reject_forbidden(value: str | None, field_name: str) -> str | None:
    """自由文本字段不得夹带工具/URL/SQL/权限/存在性事实结论。"""
    if value is None:
        return None
    for kind, pattern in _FORBIDDEN_PATTERNS:
        if pattern.search(value):
            raise ValueError(f"FORBIDDEN_CONTENT:{kind}:{field_name}")
    return value


# 明确的定义类措辞；与显式数值查询措辞互斥时以数值查询为准。
_DEFINITION_CUES = (
    "了解",
    "含义",
    "是什么",
    "什么意思",
    "介绍",
    "口径",
    "定义",
    "怎么算",
    "如何计算",
    "怎么计算",
    "怎么统计",
    "计算方式",
    "怎么得出",
    "如何得出",
)
_VALUE_QUERY_CUES = (
    "查一下",
    "查询一下",
    "查询结果",
    "统计一下",
    "统计结果",
    "统计值",
    "是多少",
    "数值",
    "给我看",
    "拉数",
    "跑数",
)


def _normalize_understanding(
    understanding: ConversationUnderstanding, question: str
) -> ConversationUnderstanding:
    """修正 LLM 把定义类问题误判为 business_query 的已知形态。

    ``business_query`` 会在策略层被直接拒绝（BUSINESS_QUERY_DISABLED），
    因此只在“有定义措辞且没有显式数值查询措辞”时改回 feature_consultation；
    真实数值查询保持 business_query。该纠偏是确定性的，不依赖模型重试。
    """
    if understanding.task_intent is not TaskIntent.BUSINESS_QUERY:
        return understanding
    lowered = question.lower()
    if any(cue in lowered for cue in _VALUE_QUERY_CUES):
        return understanding
    if any(cue in lowered for cue in _DEFINITION_CUES):
        return understanding.model_copy(
            update={"task_intent": TaskIntent.FEATURE_CONSULTATION}
        )
    return understanding


class FeatureMention(ContractModel):
    """一次特征提及；模型可以给出候选名称，但不得给存在性结论。"""

    text: str = Field(min_length=1, max_length=256)
    resolved_name: str | None = Field(default=None, max_length=256)
    source: MentionSource = MentionSource.CURRENT

    @field_validator("text", "resolved_name")
    @classmethod
    def _check_text(cls, value: str | None, info) -> str | None:
        return _reject_forbidden(value, info.field_name)


class ConversationUnderstanding(ContractModel):
    """服务端枚举/有界字段的结构化理解结果；供 shadow 对照与可选 LLM 路由。"""

    task_intent: TaskIntent
    aspects: list[Aspect] = Field(default_factory=list, max_length=16)
    feature_mentions: list[FeatureMention] = Field(default_factory=list, max_length=20)
    resolved_query: str = Field(default="", max_length=500)
    sop_scenario: SopScenario | None = None
    multi_intent: bool = False
    out_of_scope: bool = False
    needs_clarification: bool = False
    clarification_reason: ClarificationReason | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    provenance: Literal["rule", "llm"] = "llm"

    @field_validator("resolved_query")
    @classmethod
    def _check_resolved_query(cls, value: str) -> str:
        return _reject_forbidden(value, "resolved_query") or ""


@dataclass(frozen=True)
class ShadowResult:
    """一次 shadow 调用的结果；失败时保留 fallback 原因。"""

    understanding: ConversationUnderstanding | None
    fallback_reason: ShadowFallbackReason | None
    latency_ms: int
    prompt_tokens: int | None
    completion_tokens: int | None
    model: str

    @property
    def ok(self) -> bool:
        return self.understanding is not None and self.fallback_reason is None


class UnderstandingShadow:
    """有界、同步、只记录的 LLM 理解调用；失败不抛异常。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float,
        max_tokens: int,
        trust_env_proxy: bool = False,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        normalized = base_url.strip().rstrip("/")
        parsed = httpx.URL(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.host:
            raise ValueError("MODEL_BASE_URL 必须是包含 host 的 http(s) URL")
        if not api_key.strip():
            raise ValueError("理解 shadow 需要 MODEL_API_KEY")
        if not model.strip():
            raise ValueError("理解 shadow 需要 MODEL_NAME")
        if timeout_seconds <= 0 or max_tokens <= 0:
            raise ValueError("理解 shadow 超时和 max_tokens 必须为正数")
        self._url = f"{normalized}/chat/completions"
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(1.0, timeout_seconds))
        self._max_tokens = max_tokens
        self._trust_env_proxy = trust_env_proxy
        self._client = client

    @classmethod
    def from_settings(
        cls,
        settings: AIServiceSettings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> "UnderstandingShadow":
        return cls(
            base_url=settings.model_base_url,
            api_key=settings.model_api_key,
            model=settings.model_name,
            timeout_seconds=settings.agent_understand_timeout_seconds,
            max_tokens=settings.agent_understand_max_tokens,
            trust_env_proxy=settings.ai_model_trust_env_proxy,
            client=client,
        )

    async def understand(
        self,
        question: str,
        history: Sequence[str] = (),
    ) -> ShadowResult:
        """调用一次模型并返回结构化结果；任何失败都转为 fallback。"""
        started = time.perf_counter()
        payload = {
            "model": self._model,
            "messages": self._messages(question, history),
            "temperature": 0,
            "max_tokens": self._max_tokens,
        }
        close_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=self._timeout, trust_env=self._trust_env_proxy
        )
        try:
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
                return self._fallback(
                    ShadowFallbackReason.TIMEOUT, started, None, None
                )
            except httpx.HTTPError:
                return self._fallback(
                    ShadowFallbackReason.HTTP_ERROR, started, None, None
                )
            if not 200 <= response.status_code < 300:
                return self._fallback(
                    ShadowFallbackReason.HTTP_ERROR, started, None, None
                )
            usage = self._usage(response)
            try:
                envelope = response.json()
                content = envelope["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError):
                return self._fallback(
                    ShadowFallbackReason.INVALID_JSON,
                    started,
                    usage[0],
                    usage[1],
                )
            if not isinstance(content, str) or not content.strip():
                return self._fallback(
                    ShadowFallbackReason.INVALID_JSON,
                    started,
                    usage[0],
                    usage[1],
                )
            try:
                decoded = json.loads(self._strip_fence(content))
                understanding = ConversationUnderstanding.model_validate(decoded)
                understanding = _normalize_understanding(understanding, question)
            except json.JSONDecodeError:
                return self._fallback(
                    ShadowFallbackReason.INVALID_JSON,
                    started,
                    usage[0],
                    usage[1],
                )
            except ValidationError as exc:
                reason = (
                    ShadowFallbackReason.FORBIDDEN_CONTENT
                    if "FORBIDDEN_CONTENT" in str(exc)
                    else ShadowFallbackReason.SCHEMA_INVALID
                )
                return self._fallback(reason, started, usage[0], usage[1])
            return ShadowResult(
                understanding=understanding,
                fallback_reason=None,
                latency_ms=self._elapsed_ms(started),
                prompt_tokens=usage[0],
                completion_tokens=usage[1],
                model=self._model,
            )
        except Exception:  # noqa: BLE001 - shadow 永不打断主链路
            return self._fallback(
                ShadowFallbackReason.HTTP_ERROR, started, None, None
            )
        finally:
            if close_client:
                await client.aclose()

    def record(self, result: ShadowResult, *, run_id: str, turn_id: str) -> None:
        """只写结构化日志与已登记维度指标；不写 outcome/diagnostics。"""
        status = "ok" if result.ok else "fallback"
        labels = {"model": result.model, "result": "ok" if result.ok else "error"}
        metrics.incr("understanding_shadow_calls", **labels)
        metrics.observe(
            "understanding_shadow_seconds", result.latency_ms / 1000, **labels
        )
        for direction, tokens in (
            ("input", result.prompt_tokens),
            ("output", result.completion_tokens),
        ):
            if tokens is not None:
                metrics.incr(
                    "understanding_shadow_tokens",
                    tokens,
                    model=result.model,
                    direction=direction,
                )
        understanding = result.understanding
        logger.info(
            "understanding_shadow run=%s turn=%s status=%s reason=%s task=%s "
            "aspects=%s has_ref=%s clarify=%s out_of_scope=%s confidence=%s "
            "latency_ms=%s input_tokens=%s output_tokens=%s",
            run_id,
            turn_id,
            status,
            result.fallback_reason.value if result.fallback_reason else None,
            understanding.task_intent.value if understanding else None,
            [item.value for item in understanding.aspects] if understanding else [],
            bool(
                understanding
                and understanding.feature_mentions
                and (
                    understanding.feature_mentions[0].resolved_name
                    or understanding.feature_mentions[0].text
                )
            ),
            understanding.needs_clarification if understanding else None,
            understanding.out_of_scope if understanding else None,
            understanding.confidence if understanding else None,
            result.latency_ms,
            result.prompt_tokens,
            result.completion_tokens,
        )

    @staticmethod
    def _messages(question: str, history: Sequence[str]) -> list[dict[str, str]]:
        system = (
            "你是特征平台助手的结构化理解器，只输出一个 JSON 对象，不要 Markdown。"
            "字段：task_intent（feature_consultation/feature_requirement/knowledge_qa/"
            "business_query/smalltalk/clarification/unsupported）、"
            "aspects（definition/unit/source/version/lookup/usage/lineage/"
            "quality/existence 数组）、"
            "feature_mentions（数组，每项 text、resolved_name、source=current|history）、"
            "resolved_query（仅用于检索的改写，不得覆盖原问题）、"
            "sop_scenario（register_feature/change_definition/request_permission/"
            "oncall/other 或 null）、"
            "multi_intent（布尔）、out_of_scope（布尔）、needs_clarification（布尔）、"
            "clarification_reason（missing_subject/multiple_names/mixed_aspects/"
            "ambiguous_ref/other 或 null）、"
            "confidence（0 到 1）、provenance=fixed 'llm'。"
            "用户说“了解/含义/是什么/介绍/口径/怎么算/如何计算/怎么统计”并提到特征或指标时，"
            "task_intent 必须是 feature_consultation；"
            "只有明确查询数值/统计结果（如“查一下…是多少”）才用 business_query。"
            "不得输出工具名、workflow 名、URL、SQL、权限码，也不得断言特征存在或不存在。"
        )
        context = "\n".join(f"历史：{item}" for item in history[:3])
        user = f"{context}\n当前问题：{question}".strip()
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

    @staticmethod
    def _strip_fence(text: str) -> str:
        stripped = text.strip()
        if not stripped.startswith("```"):
            return stripped
        body = stripped.strip("`")
        if body.startswith("json"):
            body = body[4:]
        return body.strip()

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

    def _fallback(
        self,
        reason: ShadowFallbackReason,
        started: float,
        prompt_tokens: int | None,
        completion_tokens: int | None,
    ) -> ShadowResult:
        return ShadowResult(
            understanding=None,
            fallback_reason=reason,
            latency_ms=self._elapsed_ms(started),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=self._model,
        )
